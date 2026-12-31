"""Bind bounded Candidate findings to their approved owner and the integration reader."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from zf.core.events.model import ZfEvent
from zf.runtime.call_result_envelope import canonical_json_sha256, write_immutable_json_sidecar
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def reader_fanout_trigger(
    events: Sequence[ZfEvent], by_id: Mapping[str, ZfEvent], fanout_id: str,
) -> ZfEvent | None:
    if not fanout_id:
        return None
    start = next((e for e in reversed(events) if e.type == "fanout.started" and e.origin == "kernel"
                  and e.payload.get("fanout_id") == fanout_id), None)
    return by_id.get(start.payload.get("trigger_event_id")) if start else None


def _candidate_observations(spec: Mapping[str, Any], journeys: list[dict]) -> list[dict]:
    """Reserve only explicitly staged live QA checks. Full-product admission still uses the full spec."""
    from zf.runtime.candidate_reader_assignments import external_preview_journey
    from zf.runtime.product_acceptance_agent import check_policy

    preview = external_preview_journey(spec)
    live = next((row for row in journeys if row["journey_id"] == preview), None)
    if not live:
        return journeys
    try:
        entry = check_policy(spec)["entrypoint_id"]
    except ValueError:
        return journeys
    if live.get("entrypoint_id") != entry or live.get("stage") not in (None, "product-acceptance"):
        return journeys
    separate = live.get("stage") == "product-acceptance"
    if separate and any(a.get("stage") not in (None, "product-acceptance") for a in live["assertions"]):
        return journeys
    # A live preview cannot replace this Reader's mandatory frozen browser observation.
    if not any(
        row.get("entrypoint_id") == entry and row.get("verification_owner") == "candidate_verify"
        and row.get("stage") in (None, "candidate_verify") and (row is not live if separate else row is live)
        and assertion.get("mandatory", True) and assertion["observation_kind"] in ("dom", "interaction", "visual")
        and assertion.get("stage", "candidate_verify" if separate else None) == "candidate_verify"
        for row in journeys for assertion in row["assertions"]
    ):
        return journeys
    if separate:
        return [row for row in journeys if row is not live]
    current = [row for row in live["assertions"] if row.get("stage") != "product-acceptance"]
    return [{**row, "assertions": current} if row is live else row for row in journeys]


def partition_candidate_journeys(spec: Mapping[str, Any], scope: Mapping[str, Any]) -> tuple[dict, bool]:
    """Derive a report view; an explicitly assigned journey is required for this Reader."""
    ids = set(scope["journey_ids"])
    journeys = [{**row, "mandatory": True} for row in spec["user_journeys"] if row["journey_id"] in ids]
    if len(journeys) != len(ids):
        raise ValueError("Candidate Reader scope references an unknown journey")
    projected = _candidate_observations(spec, journeys)
    return {**spec, "user_journeys": projected}, projected != journeys


def scoped_journey_spec(spec: Mapping[str, Any], scope: Mapping[str, Any]) -> dict:
    return partition_candidate_journeys(spec, scope)[0]


def _validate_observations(report: Mapping, spec: Mapping, scope: Mapping, expected: Mapping) -> None:
    from zf.runtime.product_acceptance import validate_product_acceptance_report

    scoped, deferred = partition_candidate_journeys(spec, scope)
    validate_product_acceptance_report(report, spec=scoped, expected=expected)
    if not deferred or report["verdict"] != "passed":
        return
    # A waiver cannot stand in for mandatory evidence when live QA is deferred.
    required = {
        journey["journey_id"]: {a["assertion_id"] for a in journey["assertions"] if a.get("mandatory", True)}
        for journey in scoped["user_journeys"]
    }
    for row in report["journey_results"]:
        passed = {a["assertion_id"] for a in row["assertion_results"] if a["status"] == "passed"}
        if row["status"] != "passed" or not required[row["journey_id"]] <= passed:
            raise ValueError("deferring live QA requires passing mandatory frozen observations")


def _verify_assignment(
    spec: Mapping[str, Any], scope: Mapping[str, Any], role: str,
    target: str, package_digest: str,
) -> set[str]:
    from zf.runtime.candidate_reader_assignments import candidate_acceptance_id, integration_acceptance_id

    assignments = spec.get("candidate_reader_assignments") or []
    assignment = next((row for row in assignments if row["role_instance"] == role), None)
    if (not assignment or not isinstance(scope, Mapping) or scope.get("role_instance") != role
            or not target or scope.get("target_commit") != target
            or not package_digest or scope.get("plan_artifact_package_digest") != package_digest
            or not scope.get("candidate_event_id")
            or scope.get("stage_obligation") != assignment.get("stage_obligation")
            or scope.get("assignments_digest") != canonical_json_sha256(assignments)):
        raise ValueError("Candidate Reader assignment does not match the frozen target, Plan or owner")
    expected = {candidate_acceptance_id(row["task_id"], row["acceptance_id"])
                for row in assignment["acceptance"]}
    integrations = set(assignment.get("integration_check_ids", []))
    expected.update(integration_acceptance_id(i) for i in integrations)
    if (set(scope.get("integration_check_ids", [])) != integrations or set(scope.get("acceptance_ids") or []) != expected
            or set(scope.get("journey_ids") or []) != set(assignment["journey_ids"])):
        raise ValueError("Candidate Reader scope does not match its approved acceptance or journeys")
    return expected


def bind_scoped_report(
    adapted: Any, state: Path, operation: Mapping[str, Any], result: dict[str, Any],
    spec: Mapping[str, Any], expected: Mapping[str, str], scope: Mapping[str, Any],
    *, source_event_id: str, persist: bool,
) -> Any:
    role = operation.get("role_instance") or (operation.get("result_identity") or {}).get("role_instance")
    assigned = _verify_assignment(spec, scope, role, expected["target_commit"],
                                  result.get("plan_artifact_package_digest"))
    rows = result.get("requirement_results") or []
    if (not isinstance(rows, list) or len(rows) != len(assigned)
            or any(not isinstance(row, Mapping) for row in rows)
            or {row.get("acceptance_id") for row in rows} != assigned):
        raise ValueError("Candidate Reader result must cover exactly its assigned acceptance IDs")
    from zf.runtime.candidate_reader_assignments import integration_acceptance_id

    checks = {integration_acceptance_id(key) for key in scope.get("integration_check_ids", [])}
    if any(row["acceptance_id"] in checks and row.get("status") == "passed"
           and not (isinstance(row.get("evidence_refs"), list) and any(isinstance(ref, str) and ref.strip()
                    for ref in row["evidence_refs"])) for row in rows):
        raise ValueError("passed Candidate integration checks must cite evidence for their own assertion")
    # Only the kernel-pinned operation scope can defer a human row. Integration
    # checks and journey assertions always require their own evidence.
    human_ids = set(scope.get("human_acceptance_ids", []))
    if not human_ids <= assigned - checks:
        raise ValueError("Candidate Reader human ownership outside assigned task acceptance")
    if result.get("verdict") == "passed" and any(
        (row.get("status") != "not_applicable" or row.get("verification_owner") != "human")
        if row["acceptance_id"] in human_ids
        else (row.get("status") != "passed" or row.get("verification_owner") == "human")
        for row in rows
    ):
        raise ValueError("passed Candidate Reader requires passing evidence for every assigned acceptance ID")
    if any(result.get(key) for key in ("product_acceptance_report_ref", "product_acceptance_report_digest")):
        raise ValueError("bounded Candidate Reader cannot supply a full-product report reference")
    report = result.pop("product_acceptance_report", result.get("candidate_reader_journeys") or None)
    if scope["journey_ids"] or report is not None:
        if not isinstance(report, Mapping):
            raise ValueError("Candidate Reader must submit its assigned journey observations")
        _validate_observations(report, spec, scope, expected)
        if result.get("verdict") == "passed" and report["verdict"] != "passed":
            raise ValueError("passed Candidate Reader has a nonpassing journey report")
    for field in ("product_acceptance_required", "product_acceptance_verdict",
                  "provider_qualification_required", "provider_qualification_status",
                  "provider_qualification_receipt_refs"):
        result.pop(field, None)
    result.update(candidate_reader_scope=dict(scope),
                  candidate_reader_journeys=(dict(report) if report is not None else {}),
                  product_acceptance_spec_ref=expected["product_acceptance_spec_ref"],
                  product_acceptance_spec_digest=expected["product_acceptance_spec_digest"])
    if not persist:
        return replace(adapted, payload=result)
    descriptor = write_immutable_json_sidecar(
        state, result, root=f"call-results/control/{adapted.schema_version}", kind="call_control_result",
        schema_version=adapted.schema_version, created_by="call-result-admission:candidate-reader",
        source_event_id=source_event_id,
    )
    return replace(adapted, payload=result, descriptor=descriptor)


def validate_integration_readers(
    state: Path, events: Sequence[ZfEvent], operation: Mapping[str, Any],
    spec: Mapping[str, Any], expected: Mapping[str, str], package_digest: str,
) -> list[dict[str, str]]:
    """Require admitted results of all and only the owners in this discovery's predecessor."""
    from zf.runtime.candidate_verification_authority import frozen_candidate_for_payload
    from zf.runtime.flow_discovery_context import _admitted_verify_results
    from zf.runtime.fanout_retrigger_guard import stall_trigger_original

    run = expected["workflow_run_id"]
    fanout = operation.get("fanout_id") or (operation.get("result_identity") or {}).get("fanout_id")
    if not fanout:
        raise ValueError("Candidate integration needs a frozen discovery fanout")
    by_id = {event.id: event for event in events}

    discovery = reader_fanout_trigger(events, by_id, fanout)
    if (not discovery or discovery.type != "flow.discovery.requested" or discovery.origin != "kernel"
            or discovery.payload.get("workflow_run_id") != run):
        raise ValueError("Candidate integration lacks its exact discovery request")
    source = by_id.get(discovery.payload.get("verification_event_id") or discovery.causation_id)
    if (not source or source.type not in {"test.passed", "verify.passed"} or source.origin != "kernel"
            or source.payload.get("workflow_run_id") != run):
        raise ValueError("Candidate integration lacks a successful Candidate fanout")
    readers = source.payload.get("fanout_id")
    trigger = reader_fanout_trigger(events, by_id, readers)
    if not trigger or trigger.type != "candidate.ready" or trigger.origin != "kernel":
        raise ValueError("Candidate integration lacks a frozen Candidate fanout trigger")
    history = list(events)
    freeze = frozen_candidate_for_payload(history, run, payload={"candidate_event_id": trigger.id})
    current = frozen_candidate_for_payload(history, run, payload={})
    # A Stall redelivery has its own dispatch ID, but the accepted results still own
    # the original freeze. A genuinely new publication, even at the same Git SHA, must differ.
    source_freeze = stall_trigger_original(history, freeze) if freeze else None
    active_freeze = stall_trigger_original(history, current) if current else None
    if (not source_freeze or not active_freeze or source_freeze.id != active_freeze.id
            or freeze.origin != "kernel" or source_freeze.origin != "kernel"
            or freeze.payload.get("candidate_head_commit") != expected["target_commit"]
            or freeze.payload.get("plan_artifact_package_digest") != package_digest):
        raise ValueError("Candidate Reader fanout does not match the active freeze event, Git target or Plan digest; "
                         "the kernel must reconcile its receipts before this report can pass")
    admissions = [e for e in events if e.type != "workflow.call.result.admitted" or e.origin == "kernel"]
    refs = _admitted_verify_results(admissions, payload=discovery.payload, fanout_id=readers)
    offered = {(row.get("ref"), row.get("sha256")) for row in discovery.payload.get("result_refs") or []
               if isinstance(row, Mapping)}
    by_role = {}
    for ref in refs:
        if ref.get("kind") != "call_control_result":
            continue
        if (ref["ref"], ref["sha256"]) not in offered:
            raise ValueError("Candidate integration is missing the admitted Reader input")
        body = hydrate_sidecar_ref(state, ref).payload
        role = body.get("role_instance")
        scope = body.get("candidate_reader_scope") or {}
        _verify_assignment(spec, scope, role, expected["target_commit"], package_digest)
        seat = by_id.get(scope["candidate_event_id"])
        seat_freeze = stall_trigger_original(history, seat) if seat and seat.type == "candidate.ready" and seat.origin == "kernel" else None
        if (role in by_role or body.get("fanout_id") != readers
                or not seat_freeze or seat_freeze.id != source_freeze.id or body.get("target_commit") != expected["target_commit"]
                or body.get("workflow_run_id") != run or body.get("task_map_generation") != expected["task_map_generation"]
                or body.get("product_acceptance_spec_digest") != expected["product_acceptance_spec_digest"]
                or body.get("execution_status") != "completed" or body.get("verdict") != "passed"):
            raise ValueError("Candidate integration has duplicate, stale or nonpassing Reader evidence")
        by_role[role] = {"role_instance": role, "ref": ref["ref"], "sha256": ref["sha256"]}
    if set(by_role) != {row["role_instance"] for row in spec["candidate_reader_assignments"]}:
        raise ValueError("Candidate integration has incomplete assigned Reader coverage")
    return [by_role[role] for role in sorted(by_role)]


def local_reader_report(
    state: Path, refs: Sequence[Mapping[str, Any]], *, spec: Mapping[str, Any], expected: Mapping[str, str],
    package_digest: str, freeze_id: str, fanout_id: str, flow_kind: str,
) -> dict:
    """Join local admitted journey partitions without replacing any Reader judgment."""
    from zf.runtime.product_acceptance import PRODUCT_ACCEPTANCE_REPORT_SCHEMA, validate_product_acceptance_report

    provider = spec.get("provider_qualification") or {}
    if (flow_kind not in {"refactor", "prd", "issue"} or spec.get("flow_kind") != flow_kind
            or provider.get("required_for_goal") or provider.get("providers")
            or not freeze_id or not fanout_id or not package_digest or not refs):
        raise ValueError("local acceptance requires a frozen Reader batch without provider qualification")
    owners = {}
    journeys = []
    verdicts = set()
    if any(not isinstance(ref, Mapping) or not ref.get("ref") or not ref.get("sha256") for ref in refs):
        raise ValueError("local acceptance requires digest-pinned Reader controls")
    for ref in sorted(refs, key=lambda item: str(item["ref"])):
        body = hydrate_sidecar_ref(state, ref).payload
        role = body.get("role_instance")
        scope = body.get("candidate_reader_scope") or {}
        if (not role or role in owners or body.get("fanout_id") != fanout_id
                or body.get("schema_version") != "verification-result.v1" or body.get("flow_kind") != flow_kind
                or body.get("output_profile_id") != "candidate-verify" or body.get("execution_status") != "completed"
                or body.get("verdict") != "passed" or scope.get("candidate_event_id") != freeze_id
                or body.get("plan_artifact_package_digest") != package_digest
                or any(not v or body.get(k) != v for k, v in expected.items())):
            raise ValueError("Candidate Reader result is duplicate, stale or nonpassing")
        _verify_assignment(spec, scope, role, expected["target_commit"], package_digest)
        owners[role] = {"role_instance": role, "ref": ref["ref"], "sha256": ref["sha256"]}
        part = body.get("candidate_reader_journeys") or {}
        if not part and not scope["journey_ids"]:
            continue
        _validate_observations(part, spec, scope, expected)
        if part["verdict"] != body["verdict"] or part.get("provider_qualification_receipts"):
            raise ValueError("Candidate Reader journey verdict or provider scope differs")
        verdicts.add(part["verdict"])
        journeys.extend(part["journey_results"])
    assigned = spec.get("candidate_reader_assignments") or []
    if (len(assigned) != len(owners) or set(owners) != {row["role_instance"] for row in assigned}
            or len(verdicts) != 1 or not journeys):
        raise ValueError("local acceptance has incomplete Reader coverage")
    report = {
        **expected, "schema_version": PRODUCT_ACCEPTANCE_REPORT_SCHEMA, "verdict": verdicts.pop(),
        "journey_results": journeys, "provider_qualification_receipt_refs": [],
        "candidate_reader_result_refs": [owners[role] for role in sorted(owners)],
    }
    validate_product_acceptance_report(report, spec=spec, expected=expected)
    return report
