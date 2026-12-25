"""Bind delivery-only human checks to the admitted plan, never to a Judge's prose."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from zf.core.events.model import ZfEvent
from zf.runtime.goal_judge_admissions import JudgeAdmissionError


def _rows(value: object) -> list[dict]:
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def delivery_claims(claims: list[dict], plan: dict, matrix: dict, sources: dict) -> dict[str, dict]:
    """Resolve both the plan claim and its canonical objective by exact source evidence."""
    criteria: dict[str, dict] = {}
    for task in _rows(plan.get("tasks")):
        for row in _rows(task.get("acceptance_criteria")):
            key = row.get("id") or row.get("acceptance_id")
            if not key:
                continue
            if key in criteria and "post_delivery" in (row.get("evidence_stage"), criteria[key].get("evidence_stage")):
                raise JudgeAdmissionError(f"ambiguous delivery criterion: {key}")
            criteria[key] = row
    checks: dict[str, dict] = {}
    for key, row in criteria.items():
        if row.get("evidence_stage") != "post_delivery" or not row.get("mandatory", True):
            continue
        if row.get("verification_owner") != "human" or row.get("verification_tier") != "manual_evidence":
            raise JudgeAdmissionError(f"delivery criterion must be owned by a human: {key}")
        matches = [a for a in _rows(matrix.get("acceptance")) if (a.get("acceptance_id") or a.get("id")) == key]
        if matrix and (len(matches) != 1 or any(matches[0].get(k) != row.get(k)
                for k in ("evidence_stage", "verification_owner", "verification_tier"))):
            raise JudgeAdmissionError(f"inconsistent delivery matrix: {key}")
        checks[key] = {"acceptance_id": key, "owner": "human",
                       "statement": str(row.get("statement") or row.get("text") or key)}
    if not checks:
        return {}

    ids = {c["goal_claim_id"] for c in claims}
    bound = {key: check for key, check in checks.items() if key in ids}
    for item in _rows(plan.get("goal_claims")):
        key = item.get("goal_claim_id") or item.get("id")
        links = item.get("acceptance_ids")
        if key in ids and isinstance(links, list) and len(links) == 1 and links[0] in checks:
            bound[key] = checks[links[0]]
    # A generated objective ID is not an ordinal mapping to an AC number.
    for item in _rows(sources.get("acceptance")):
        key = item.get("acceptance_id")
        if key not in checks or item.get("verification_owner") != "human" or not item.get("source_excerpt"):
            continue
        matches = [c["goal_claim_id"] for c in claims if c["goal_claim_id"].startswith("OBJECTIVE-")
                   and c.get("text") == item["source_excerpt"]]
        if len(matches) == 1:
            claim = matches[0]
            if claim in bound and bound[claim] != checks[key]:
                raise JudgeAdmissionError("ambiguous delivery objective")
            bound[claim] = checks[key]
    if set(checks) != {v["acceptance_id"] for v in bound.values()}:
        raise JudgeAdmissionError("mandatory delivery criterion has no pinned goal claim")
    return bound


def pinned_delivery_claims(state: Path, events: list[ZfEvent], *, run: str, goal: str,
                           generation: str, package: dict) -> dict[str, dict]:
    from zf.runtime.goal_claim_set import pinned_goal_claim_refs
    from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    if not package.get("plan_artifact_package_ref"):
        return {}
    pin = pinned_goal_claim_refs(events, workflow_run_id=run, goal_id=goal, task_map_generation=generation)
    if not pin:
        return {}
    try:
        data = hydrate_plan_artifact_package(state, {"ref": package["plan_artifact_package_ref"],
                                                     "sha256": package["plan_artifact_package_digest"]})
        ports = {p["logical_name"]: p for p in [*data["produced"], *data["inherited"]]}
        def read(name: str) -> dict:
            if name not in ports:
                return {}
            ref = ports[name]
            value = hydrate_sidecar_ref(state, {"ref": ref["ref"], "sha256": ref["sha256"]}).payload
            return value if isinstance(value, dict) else {}

        plan = read("planning_result")
        if not any(c.get("evidence_stage") == "post_delivery" for t in _rows(plan.get("tasks"))
                   for c in _rows(t.get("acceptance_criteria"))):
            return {}
        claims = hydrate_sidecar_ref(state, {"ref": pin["goal_claim_set_ref"],
                                              "sha256": pin["goal_claim_set_digest"]}).payload
        return delivery_claims(claims["claims"], plan, read("acceptance_matrix"), read("source_index"))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise JudgeAdmissionError(f"cannot bind post-delivery evidence: {exc}") from exc


def phase_issues(result: dict, current: dict | None) -> list[dict[str, str]]:
    required = set((current or {}).get("post_delivery_claims") or {})
    deferred = {r.get("goal_claim_id") for r in _rows(result.get("goal_coverage"))
                if r.get("status") == "open" and r.get("evidence_stage") == "post_delivery"}
    if deferred - required or (str(result.get("verdict")).strip().lower() == "passed" and deferred != required):
        return [{"field": "goal_coverage", "code": "delivery_phase_mismatch",
                 "message": "Only the exact pinned human checks may remain open for post_delivery."}]
    return []


def pending_checks(payload: dict) -> list[str]:
    return sorted(r["goal_claim_id"] for r in _rows(payload.get("goal_coverage"))
                  if r.get("status") == "open" and r.get("evidence_stage") == "post_delivery" and r.get("goal_claim_id"))


def receipt_issue(delivery: ZfEvent, claim: dict) -> str:
    d = delivery.payload
    ship = d.get("ship_result") or {}
    target = claim.get("target_commit")
    if (delivery.type != "run.delivery.settled" or delivery.origin != "kernel"
            or d.get("ship_event_type") != "ship.completed" or not target or not d.get("delivery_operation_id")
            or any(d.get(k) != claim.get(k) for k in ("run_id", "claim_id", "target_commit", "candidate_ref"))
            or not isinstance(ship, dict) or not ship.get("target_branch")
            or ship.get("source_commit") != target or ship.get("final_commit") != target):
        return "delivery_commit_mismatch"
    return ""


def post_delivery_gate(events: list[ZfEvent], claim: dict, delivery_status: str, delivery_id: str,
                       shared: dict[str, Any]) -> str:
    """Hold the completion claim until the exact settlement has a kernel-recorded human review."""
    pending = pending_checks(claim)
    if not pending:
        return ""
    if delivery_status == "not_required":
        return "post_delivery_requires_shipment"
    if delivery_status != "settled":
        return ""
    settlement = next((e for e in events if e.id == delivery_id), None)
    if not settlement or receipt_issue(settlement, claim):
        return "delivery_commit_mismatch"
    for event in reversed(events):
        if event.id == delivery_id:
            break
        if event.type != "run.delivery.reviewed" or event.origin != "kernel" or event.actor != "web":
            continue
        p = event.payload
        if (event.causation_id != delivery_id or p.get("reviewed_claim_ids") != pending
                or p.get("delivery_event_id") != delivery_id or not p.get("evidence")
                or p.get("delivery_operation_id") != settlement.payload["delivery_operation_id"]
                or any(p.get(k) != claim.get(k) for k in ("run_id", "claim_id", "target_commit", "task_map_generation"))):
            continue
        shared["delivery_review_event_id"] = event.id
        for row in shared["goal_coverage"]:
            if row["goal_claim_id"] in pending:
                row.update(status="closed", delivery_review_event_id=event.id)
        return ""
    return "post_delivery_human_review"


def review_supplement(state: Path, events: list[ZfEvent], blocked: ZfEvent, prior: ZfEvent,
                      sources: list[dict], note: str) -> dict:
    """Require a material addition to the previous Judge's read scope, even for operator requests."""
    from zf.runtime.call_result_envelope import hydrate_call_result_envelope
    from zf.runtime.goal_task_verify_evidence import candidate_report_locator

    p = prior.payload
    run, generation, target = p["workflow_run_id"], p["task_map_generation"], p["candidate_head_commit"]
    scoped = [e for e in events if e.payload.get("workflow_run_id") == run]
    package = next((e for e in reversed(scoped) if e.origin == "kernel"
                    and e.type == "plan.artifact_package.admitted" and e.payload.get("package_slot") == "execution_plan"), None)
    if not package or package.payload.get("package_digest") != p["plan_artifact_package_digest"]:
        raise ValueError("expected the active execution plan package")
    checks = pinned_delivery_claims(state, events, run=run, goal=p["goal_id"], generation=generation, package=p)
    granted = {(s["ref"], s["sha256"]) for s in sources}
    reports = []
    for key in p["judge_batch_admissions"]["readers"]:
        reader = next((e for e in scoped if e.id == key and e.type == "workflow.call.result.admitted"), None)
        if not reader:
            raise ValueError("admitted reader is unavailable")
        descriptor = reader.payload["envelope_ref"]
        if (descriptor["ref"], descriptor["sha256"]) not in granted:
            raise ValueError("candidate admission not in original Judge grant")
        envelope = hydrate_call_result_envelope(state, descriptor)
        report = candidate_report_locator(state, reader, envelope, run=run, generation=generation, target=target)
        if report and (report["ref"], report["sha256"]) not in granted:
            reports.append(report)
    new_inputs = {}
    from zf.runtime.goal_claim_set import pinned_goal_claim_refs
    pin = pinned_goal_claim_refs(events, workflow_run_id=run, goal_id=p["goal_id"],
                                 task_map_generation=generation)
    if not pin or any(p.get(k) != value for k, value in pin.items()):
        raise ValueError("the approved goal claim set has changed")
    source = next((e for e in scoped if e.id == prior.causation_id and e.origin == "kernel"), None)
    if source and source.type == "flow.discovery.completed":
        old = source.payload.get("goal_claim_set_digest")
        if old and old != pin["goal_claim_set_digest"] and not p.get("review_supplement"):
            if (source.payload.get("candidate_head_commit") != target
                    or source.payload.get("task_map_generation") != generation
                    or source.payload.get("plan_artifact_package_digest") != p["plan_artifact_package_digest"]):
                raise ValueError("discovery no longer binds to this candidate")
            new_inputs["claim_set_correction"] = {
                "source_event_id": source.id, "historical_digest": old, "current_pin": pin,
            }
    if reports:
        new_inputs["candidate_reports"] = reports
    if checks and not p.get("post_delivery_claims"):
        new_inputs["delivery_claim_ids"] = sorted(checks)
    if not new_inputs:
        raise ValueError("no newly bound candidate evidence or delivery checks")
    return {"blocked_event_id": blocked.id, "previous_closure": p["closure_identity"],
            "new_inputs": new_inputs, "operator_note": note, "authorizes_completion": False}
