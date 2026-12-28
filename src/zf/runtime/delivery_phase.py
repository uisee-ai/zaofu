"""Bind delivery-only human checks to the admitted plan, never to a Judge's prose."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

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


def delivery_requires_ship(policy: str) -> bool:
    return str(policy or "").strip().lower() in {
        "ship", "ship_candidate", "candidate_ship", "code_merge", "merge",
    }


def legacy_light_delivery(runtime: Any, events: list[ZfEvent], claim: ZfEvent,
                          contract: Mapping, metadata: Mapping) -> bool:
    """Recognize the original unbound PRD contract, never a damaged task launch."""
    from zf.runtime.run_contract import stable_json_sha256
    from zf.runtime.run_scope import events_for_run

    if metadata.get("flow_kind") != "prd" or metadata.get("delivery_policy") != "ship_candidate":
        return False
    body = {
        "schema_version": "run-contract.v1",
        "workflow": {"kind": "prd"},
        "project": {"root": str(runtime.project_root), "state_dir": str(runtime.state_dir)},
    }
    if contract != {**body, "contract_digest": stable_json_sha256(body)}:
        return False
    run_id = claim.payload.get("run_id")
    if not run_id or claim.payload.get("run_contract_digest") not in (None, "", contract["contract_digest"]):
        return False
    scoped = events_for_run(events, run_id=run_id)
    if any(e.type == "workflow.invoke.accepted" or e.payload.get("task_input_binding")
           or e.payload.get("workflow_input_manifest_ref") for e in scoped):
        return False
    return any(e.type == "run.goal.started" and e.actor == "orchestrator"
               and e.payload.get("goal_id") == claim.payload.get("goal_id") for e in scoped)


def delivery_approval_fields(config: Any, metadata: Mapping, inputs: Mapping) -> dict:
    """Bind the same Light delivery decision in the proposal and the launch contract."""
    if not inputs.get("task_input_binding") or metadata.get("topology") != "light":
        return {}
    if not delivery_requires_ship(metadata.get("delivery_policy") or ""):
        return {"delivery_approval": "disabled"}
    git = config.runtime.git
    auto = git.auto_ship_on_judge_passed or git.auto_ship_on_candidate_complete
    return {"delivery_approval": "automatic" if auto else "before_delivery"}


APPROVAL_FIELDS = ("run_id", "claim_id", "claim_event_id", "task_map_generation", "candidate_ref",
                   "target_commit", "branch")


def approval_hold(events: list[ZfEvent], claim_id: str) -> ZfEvent | None:
    return next((e for e in reversed(events) if e.origin == "kernel" and e.type == "run.goal.completion.blocked"
                 and e.payload.get("claim_id") == claim_id
                 and e.payload.get("blockers") == ["pre_delivery_human_approval"]), None)


def has_pending_pre_delivery_approval(events: list[ZfEvent], *, run_id: str = "") -> bool:
    """Return True when a run is paused solely on an active pre-delivery human approval hold."""
    from zf.runtime.run_admission import fold_terminal_run_scope

    aliases, terminal = fold_terminal_run_scope(events)
    target_run = aliases.get(run_id, run_id) if run_id else ""
    if target_run and target_run in terminal:
        return False

    hold_index = -1
    hold_event: ZfEvent | None = None
    for idx in range(len(events) - 1, -1, -1):
        event = events[idx]
        if event.origin not in {"", "kernel"} or event.type != "run.goal.completion.blocked":
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if payload.get("blockers") != ["pre_delivery_human_approval"]:
            continue
        ev_run = str(
            payload.get("run_id")
            or payload.get("workflow_run_id")
            or event.correlation_id
            or ""
        )
        canonical_run = aliases.get(ev_run, ev_run) if ev_run else ""
        if target_run and canonical_run != target_run:
            continue
        if canonical_run and canonical_run in terminal:
            return False
        hold_index = idx
        hold_event = event
        break

    if hold_event is None:
        return False
    claim_id = str((hold_event.payload or {}).get("claim_id") or "")
    for event in events[hold_index + 1 :]:
        if event.origin not in {"", "kernel"}:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if claim_id and payload.get("claim_id") not in ("", None, claim_id):
            continue
        if event.type in {
            "run.delivery.approved",
            "run.delivery.requested",
            "run.delivery.settled",
            "run.goal.completed",
            "run.goal.completion.rejected",
        }:
            return False
    return True


def pre_delivery_gate(events: list[ZfEvent], contract: Mapping, shared: dict) -> str:
    """An existing hold survives a restart even if its contract is unavailable."""
    protocol = (contract.get("protocols") or {}).get("goal_closure") or {}
    hold = approval_hold(events, shared["claim_id"])
    if protocol.get("delivery_approval") != "before_delivery":
        return "pre_delivery_human_approval" if hold else ""
    shared["branch"] = protocol.get("target_ref")
    approved = ""
    if hold:
        for event in events:
            if event.origin != "kernel" or event.payload.get("claim_id") != shared["claim_id"]:
                continue
            if event.type == "run.goal.completion.blocked":
                approved = ""
            elif (event.type == "run.delivery.approved" and event.actor == "web"
                    and event.causation_id == hold.id and event.payload.get("evidence")
                    and all(shared.get(k) and shared[k] == hold.payload.get(k) == event.payload.get(k)
                            for k in APPROVAL_FIELDS)):
                approved = event.id
            elif (approved and event.type == "run.delivery.requested"
                  and event.payload.get("delivery_approval_event_id") == approved
                  and event.causation_id == shared["claim_event_id"]
                  and all(event.payload.get(k) == shared[k] for k in APPROVAL_FIELDS)):
                # Once consumed, the same operation can recover its receipt after a restart.
                break
    if approved:
        shared["delivery_approval_event_id"] = approved
        return ""
    return "pre_delivery_human_approval"


def approved_delivery_matches(events: list[ZfEvent], shared: dict, receipt: str) -> bool:
    """Match the authorization, kernel operation and local Git receipt."""
    request = next((e for e in reversed(events) if e.origin == "kernel" and e.type == "run.delivery.requested"
                    and e.payload.get("claim_id") == shared["claim_id"]), None)
    settled = next((e for e in events if e.id == receipt and e.origin == "kernel" and e.type == "run.delivery.settled"), None)
    if not request or not settled:
        return False
    p = settled.payload
    ship = p.get("ship_result") or {}
    return (request.causation_id == shared["claim_event_id"]
            and request.payload.get("delivery_approval_event_id") == shared["delivery_approval_event_id"]
            and all(request.payload.get(k) == shared[k] for k in APPROVAL_FIELDS)
            and all(p.get(k) == request.payload.get(k) for k in
                    ("delivery_operation_id", "claim_id", "target_commit", "candidate_ref", "run_id"))
            and p.get("ship_event_type") == "ship.completed" and ship.get("target_branch") == shared["branch"]
            and ship.get("source_commit") == shared["target_commit"] and bool(ship.get("final_commit")))


def delivery_approval_error(state: Path, log: Any, run: str, branch: str, target: str, commit: str) -> str:
    """Guard retries and direct ship calls under the same lock as the Git mutation."""
    from zf.runtime.run_contract import load_run_contract

    contract = load_run_contract(state) or {}
    protocol = (contract.get("protocols") or {}).get("goal_closure") or {}
    if protocol.get("delivery_approval") == "disabled":
        return "Report-only delivery does not permit a local merge"
    events = log.read_all()
    hold = next((e for e in reversed(events) if e.origin == "kernel" and e.type == "run.goal.completion.blocked"
                 and e.payload.get("blockers") == ["pre_delivery_human_approval"]
                 and (e.payload.get("run_id") == run or (not run and e.payload.get("candidate_ref") == target))), None)
    if not hold and protocol.get("delivery_approval") != "before_delivery":
        return ""
    if not hold or protocol.get("delivery_approval") != "before_delivery":
        return "Local delivery requires the approved candidate and its active run contract"
    from zf.runtime.run_admission import fold_terminal_run_scope
    aliases, terminal = fold_terminal_run_scope(events)
    if aliases.get(run, run) in terminal or any(
        e.origin == "kernel" and e.payload.get("claim_id") == hold.payload["claim_id"]
        and (e.type in {"run.delivery.settled", "run.goal.completion.rejected"}
             or (e.type == "run.delivery.blocked" and e.payload.get("effect_state") == "unknown"))
        for e in events
    ):
        return "Local delivery approval is no longer active"
    request = next((e for e in reversed(events) if e.origin == "kernel" and e.type == "run.delivery.requested"
                    and e.payload.get("claim_id") == hold.payload["claim_id"]), None)
    if (request and run and commit and branch and run == request.payload.get("run_id")
            and branch == request.payload.get("branch") == protocol.get("target_ref")
            and commit == request.payload.get("target_commit") and target == request.payload.get("candidate_ref")):
        from zf.runtime.run_manager import run_goal_completion_gate_event

        claim = next((e for e in events if e.id == request.causation_id and e.origin == "kernel"
                      and e.type == "run.goal.completion.claimed"), None)
        # Retry can clear the previous failure only. New blockers or a superseding
        # candidate must still invalidate this operation before Git is touched.
        current = [e for e in events if not (e.type in {"run.delivery.failed", "run.delivery.blocked"}
                                             and e.payload.get("claim_id") == hold.payload["claim_id"])]
        operation = contract["protocols"].get("workflow_operation") or {}
        outcome = claim and run_goal_completion_gate_event(
            current, claim=claim, redrive_request_id=request.id, state_dir=state,
            run_contract=contract, delivery_policy=protocol["delivery_policy"],
            required_operation_ids=operation.get("required_operation_ids") or [])
        if (outcome and outcome.type == "run.delivery.requested" and request.payload.get("delivery_approval_event_id")
                and outcome.payload.get("delivery_approval_event_id") == request.payload["delivery_approval_event_id"]):
            return ""
    return "Local delivery must match the Web-approved run, branch and candidate"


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
