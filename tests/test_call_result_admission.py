from pathlib import Path

import pytest

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.task.schema import Task, TaskContract
from zf.core.task.store import TaskStore
from zf.runtime.call_result_admission import CallResultAdmissionService
from zf.runtime.call_result_adapters import AdaptedControlResult
from zf.runtime.call_result_envelope import (
    normalize_call_result_envelope,
    write_immutable_json_sidecar,
)
from zf.runtime.task_contract_snapshot import (
    build_target_snapshot,
    build_task_contract_snapshot,
    current_task_contract_identity,
    write_target_snapshot,
    write_task_contract_snapshot,
)
from zf.runtime.workflow_operation import (
    WorkflowOperationService,
    load_workflow_operation,
)


def _runtime(tmp_path: Path) -> tuple[CallResultAdmissionService, WorkflowOperationService]:
    log = EventLog(tmp_path / "events.jsonl")
    writer = EventWriter(log)
    operations = WorkflowOperationService(
        state_dir=tmp_path,
        event_log=log,
        event_writer=writer,
    )
    admission = CallResultAdmissionService(
        state_dir=tmp_path,
        event_log=log,
        event_writer=writer,
        operation_service=operations,
    )
    return admission, operations


def _append_admitted_upstream(
    tmp_path: Path,
    operations: WorkflowOperationService,
    *,
    generation: str = "generation-1",
    target_commit: str = "c" * 40,
    task_id: str = "",
) -> str:
    control = write_immutable_json_sidecar(
        tmp_path,
        {"schema_version": "test-result.v1", "status": "passed"},
        root="call-results/control",
        kind="test_control_result",
        schema_version="test-result.v1",
        created_by="test",
    )
    envelope = normalize_call_result_envelope(
        source_payload={
            "run_id": "attempt-upstream-1",
            "role_instance": "verify-lane-0",
            "task_map_generation": generation,
            "target_commit": target_commit,
            "task_id": task_id,
        },
        control_result={
            "schema_version": "test-result.v1",
            "ref": control["ref"],
            "sha256": control["sha256"],
        },
        workflow_run_id="run-1",
        operation_id="upstream-op-1",
        request_hash="upstream-request-1",
        source_event_id="upstream-result-1",
        source_event_type="verify.child.completed",
        actor="verify-lane-0",
        task_id=task_id,
    )
    descriptor = write_immutable_json_sidecar(
        tmp_path,
        envelope,
        root="call-results/envelopes",
        kind="call_result_envelope",
        schema_version="call-result-envelope.v1",
        created_by="test",
    )
    operations.event_log.append(ZfEvent(
        type="workflow.call.result.admitted",
        correlation_id="run-1",
        payload={
            "workflow_run_id": "run-1",
            "envelope_ref": descriptor,
        },
    ))
    return str(descriptor["ref"])


def _verification_payload(verdict: str = "rejected") -> dict:
    status = "failed" if verdict == "rejected" else "passed"
    return {
        "workflow_run_id": "run-1",
        "task_id": "T1",
        "run_id": "attempt-1",
        "stage_id": "verify",
        "role_instance": "verify-1",
        "contract_revision": "contract-1",
        "task_map_generation": "generation-1",
        "base_commit": "base-1",
        "task_ref": "artifacts/task-ref.json",
        "contract_snapshot_ref": "artifacts/contract.json",
        "contract_snapshot_digest": "a" * 64,
        "target_snapshot_ref": "artifacts/target.json",
        "target_snapshot_digest": "b" * 64,
        "target_commit": "target-1",
        "verification_result": {
            "schema_version": "verification-result.v1",
            "execution_status": "completed",
            "verdict": verdict,
            "failure_class": "product_rejection" if verdict == "rejected" else "none",
            "workflow_run_id": "run-1",
            "task_id": "T1",
            "contract_revision": "contract-1",
            "task_map_generation": "generation-1",
            "base_commit": "base-1",
            "task_ref": "artifacts/task-ref.json",
            "contract_snapshot_ref": "artifacts/contract.json",
            "contract_snapshot_digest": "a" * 64,
            "target_snapshot_ref": "artifacts/target.json",
            "target_snapshot_digest": "b" * 64,
            "target_commit": "target-1",
            "verification_owner": "task_verify",
            "verification_tier": "runtime",
            "requirement_results": [{
                "acceptance_id": "AC-1",
                "status": status,
                "verification_owner": "task_verify",
                "verification_tier": "runtime",
                "evidence_refs": ["test:one"],
                "findings": [{"message": "not complete"}] if status == "failed" else [],
                "reproduction_commands": ["pytest"],
            }],
        },
    }


def _persisted_verification_payload(
    state_dir: Path, verdict: str = "rejected", *, identity: dict | None = None,
) -> dict:
    from tests.test_typed_result_admission import _contract

    payload = _verification_payload(verdict)
    result = payload["verification_result"]
    payload.update(identity or {})
    result.update(identity or {})
    contract = _contract()
    contract.update({key: payload[key] for key in (
        "workflow_run_id", "task_id", "contract_revision", "task_map_generation",
        "base_commit", "task_ref",
    )})
    result["verification_tier"] = "task_non_smoke"
    for item in result["requirement_results"]:
        item["verification_tier"] = "task_non_smoke"
    descriptor = write_task_contract_snapshot(state_dir, contract)
    target = write_target_snapshot(state_dir, build_target_snapshot(
        descriptor, target_commit=payload["target_commit"], contract_snapshot=contract,
    ))
    identity = {
        "contract_snapshot_ref": descriptor["ref"],
        "contract_snapshot_digest": descriptor["sha256"],
        "target_snapshot_ref": target["ref"], "target_snapshot_digest": target["sha256"],
    }
    payload.update(identity)
    result.update(identity)
    result["evidence_refs"] = ["mock://verification/report"]
    command = contract["verification_commands"][0]
    result["probe_receipts"] = [{
        **{key: command[key] for key in ("command_id", "command", "command_digest")},
        "probe_id": "probe-1", "target_commit": payload["target_commit"],
        "status": "passed", "exit_code": 0, "evidence_refs": ["mock://verification/probe"],
    }] if verdict == "passed" else []
    return payload


def _goal_closure_payload(
    *,
    claim_descriptor: dict,
    generation: str = "generation-1",
    upstream_ref: str = "artifacts/call-results/upstream.json",
) -> dict:
    result = {
        "schema_version": "goal-closure-result.v1",
        "workflow_run_id": "run-1",
        "goal_id": "GOAL-1",
        "flow_kind": "prd",
        "task_map_generation": generation,
        "target_commit": "c" * 40,
        "objective_ref": "docs/prd.md",
        "goal_claim_set_ref": claim_descriptor["ref"],
        "goal_claim_set_digest": claim_descriptor["sha256"],
        "planning_result_ref": "artifacts/task-map.json",
        "candidate_ref": "candidate/GOAL-1",
        "closure_fact_ref": "artifacts/goal-closure/fact.json",
        "closure_fact_digest": "d" * 64,
        "input_result_refs": [upstream_ref],
        "goal_coverage": [{
            "goal_claim_id": "GOAL-AC-1",
            "status": "closed",
            "supporting_result_refs": [upstream_ref],
        }],
        "open_gap_refs": [],
        "verdict": "passed",
        "recommended_action": "complete",
        "summary": "all Goal claims are closed",
    }
    return {
        "workflow_run_id": "run-1",
        "run_id": "attempt-judge-1",
        "stage_id": "flow-final-judge",
        "role_instance": "judge-prd",
        "task_map_generation": generation,
        "contract_snapshot_ref": "artifacts/goal-closure/contract.json",
        "contract_snapshot_digest": "a" * 64,
        "target_snapshot_ref": "artifacts/goal-closure/target.json",
        "target_snapshot_digest": "b" * 64,
        "target_commit": "c" * 40,
        "goal_closure_result": result,
    }


def test_admitted_rejected_result_settles_call_without_semantic_rework(tmp_path: Path) -> None:
    admission, operations = _runtime(tmp_path)
    ensured = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="op-1",
        operation_type="agent",
        request={"prompt": "verify"},
        task_id="T1",
    )
    event = ZfEvent(
        type="verify.child.completed",
        actor="verify-1",
        task_id="T1",
        payload=_persisted_verification_payload(tmp_path),
    )
    outcome = admission.report_legacy_result(
        event,
        mode="blocking",
        operation={
            "workflow_run_id": "run-1",
            "operation_id": "op-1",
            "request_hash": ensured.request_hash,
        },
    )
    assert outcome.admitted is True
    events = operations.event_log.read_all()
    assert any(event.type == "workflow.operation.settled" for event in events)
    assert not any("rework" in event.type for event in events)
    admitted = next(event for event in events if event.type == "workflow.call.result.admitted")
    assert admitted.payload["semantic_verdict"] == "rejected"


def test_pinned_handoff_requires_receipt_before_result_admission(tmp_path: Path) -> None:
    admission, operations = _runtime(tmp_path)
    operations.ensure_operation(
        workflow_run_id="run-1", operation_id="op-1", operation_type="agent",
        request={"required_reads": [{"source_id": "task-handoff", "artifact_sha256": "a" * 64}]},
        task_id="T1",
    )
    outcome = admission.report_legacy_result(
        ZfEvent(type="verify.child.completed", actor="verify-1", task_id="T1",
                payload=_persisted_verification_payload(tmp_path)),
        mode="blocking", operation={"workflow_run_id": "run-1", "operation_id": "op-1",
            "request_hash": load_workflow_operation(operations.event_log, "op-1")["request_hash"]},
    )
    assert not outcome.admitted
    assert any(issue["code"] == "handoff_receipt_required" for issue in outcome.issues)
    assert not any(event.type == "workflow.operation.settled" for event in operations.event_log.read_all())


def test_admitted_result_binds_provider_operation_summary(tmp_path: Path) -> None:
    admission, operations = _runtime(tmp_path)
    ensured = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="op-1",
        operation_type="agent",
        request={"prompt": "verify"},
        task_id="T1",
    )
    payload = _persisted_verification_payload(tmp_path, verdict="passed")
    payload["provider_operation_summary"] = {
        "schema_version": "provider-operation-summary.v1",
        "workflow_run_id": "run-1",
        "operation_id": "op-1",
        "provider_session_id": "provider-session-1",
        "settlement": "settled",
        "child_count": 2,
        "child_status_counts": {"completed": 2},
        "active_child_count": 0,
        "peak_parallel_agents": 2,
        "usage": {"input_tokens": 100, "output_tokens": 20},
        "cost_usd": 0.2,
    }
    outcome = admission.report_legacy_result(
        ZfEvent(
            type="verify.child.completed",
            actor="verify-1",
            task_id="T1",
            payload=payload,
        ),
        mode="blocking",
        operation={
            "workflow_run_id": "run-1",
            "operation_id": "op-1",
            "request_hash": ensured.request_hash,
            "provider_session_max_parallel_agents": 4,
            "budget_snapshot": {"remaining_usd": 1.0},
        },
    )

    assert outcome.admitted is True
    assert outcome.provider_operation_summary_ref
    events = operations.event_log.read_all()
    recorded = next(
        event for event in events
        if event.type == "provider.operation.summary.recorded"
    )
    assert recorded.payload["provider_operation_summary_ref"] == (
        outcome.provider_operation_summary_ref
    )
    assert "child_status_counts" not in recorded.payload
    operation = load_workflow_operation(operations.event_log, "op-1")
    assert operation is not None
    assert operation["provider_operation_summary_ref"] == (
        outcome.provider_operation_summary_ref
    )


def test_invalid_provider_operation_summary_uses_output_repair(
    tmp_path: Path,
) -> None:
    admission, operations = _runtime(tmp_path)
    ensured = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="op-1",
        operation_type="agent",
        request={"prompt": "verify"},
        task_id="T1",
    )
    payload = _verification_payload(verdict="passed")
    payload["provider_operation_summary"] = {
        "schema_version": "provider-operation-summary.v1",
        "workflow_run_id": "run-1",
        "operation_id": "op-1",
        "provider_session_id": "provider-session-1",
        "settlement": "settled",
        "child_count": 1,
        "child_status_counts": {"completed": 1},
        "active_child_count": 0,
        "peak_parallel_agents": 5,
        "usage": {"input_tokens": 10},
        "cost_usd": 0.1,
    }
    outcome = admission.report_legacy_result(
        ZfEvent(
            type="verify.child.completed",
            actor="verify-1",
            task_id="T1",
            payload=payload,
        ),
        mode="blocking",
        operation={
            "workflow_run_id": "run-1",
            "operation_id": "op-1",
            "request_hash": ensured.request_hash,
            "provider_session_max_parallel_agents": 4,
        },
    )

    assert outcome.repair_requested is True
    assert any(
        issue["code"] == "concurrency_ceiling_exceeded"
        for issue in outcome.issues
    )
    assert not any(
        event.type == "provider.operation.summary.recorded"
        for event in operations.event_log.read_all()
    )


def test_malformed_result_uses_output_repair_without_semantic_attempt(tmp_path: Path) -> None:
    admission, operations = _runtime(tmp_path)
    ensured = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="op-1",
        operation_type="agent",
        request={"prompt": "verify"},
        task_id="T1",
    )
    payload = _verification_payload()
    payload["verification_result"].pop("target_commit")
    event = ZfEvent(
        type="verify.child.completed",
        actor="verify-1",
        task_id="T1",
        payload=payload,
    )
    outcome = admission.report_legacy_result(
        event,
        mode="blocking",
        operation={
            "workflow_run_id": "run-1",
            "operation_id": "op-1",
            "request_hash": ensured.request_hash,
        },
    )
    assert outcome.repair_requested is True
    repair = next(
        item for item in operations.event_log.read_all()
        if item.type == "workflow.call.result.repair.requested"
    )
    assert repair.payload["semantic_attempt_incremented"] is False
    assert not any("task.attempt" in item.type for item in operations.event_log.read_all())


def test_replayed_malformed_result_reuses_pending_repair_round(tmp_path: Path) -> None:
    admission, operations = _runtime(tmp_path)
    ensured = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="op-1",
        operation_type="agent",
        request={"prompt": "verify"},
        task_id="T1",
    )
    payload = _verification_payload()
    payload["verification_result"].pop("target_commit")
    event = ZfEvent(
        type="verify.child.completed",
        actor="verify-1",
        task_id="T1",
        payload=payload,
    )
    operation = {
        "workflow_run_id": "run-1",
        "operation_id": "op-1",
        "request_hash": ensured.request_hash,
    }

    first = admission.report_legacy_result(
        event,
        mode="blocking",
        operation=operation,
    )
    replay = admission.report_legacy_result(
        event,
        mode="blocking",
        operation=operation,
    )

    assert first.repair_round == replay.repair_round == 1
    assert first.correction_dispatch_required is True
    assert replay.correction_dispatch_required is False
    repairs = [
        item for item in operations.event_log.read_all()
        if item.type == "workflow.call.result.repair.requested"
    ]
    assert len(repairs) == 1
    assert repairs[0].payload["result_digest"]


def test_selected_fanout_aggregate_without_child_refs_requires_output_repair(
    tmp_path: Path,
) -> None:
    admission, operations = _runtime(tmp_path)
    ensured = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="op-fanout-1",
        operation_type="workflow",
        request={"pattern_id": "nested-review"},
        task_id="T1",
    )
    event = ZfEvent(
        type="fanout.aggregate.completed",
        actor="zf-cli",
        task_id="T1",
        correlation_id="run-1",
        payload={
            "workflow_run_id": "run-1",
            "workflow_operation_id": "op-fanout-1",
            "workflow_operation_request_hash": ensured.request_hash,
            "fanout_id": "fanout-1",
            "stage_id": "nested-review",
            "status": "completed",
            "child_call_result_refs": [],
        },
    )

    outcome = admission.report_legacy_result(
        event,
        mode="blocking",
        operation={
            "workflow_run_id": "run-1",
            "operation_id": "op-fanout-1",
            "request_hash": ensured.request_hash,
        },
    )

    assert outcome.status == "repair_pending"
    assert any(
        issue["field"] == "control_result.child_call_result_refs"
        for issue in outcome.issues
    )
    operation = load_workflow_operation(operations.event_log, "op-fanout-1")
    assert operation is not None
    assert operation["status"] != "settled"


@pytest.mark.parametrize("snapshot_defaults", [False, True])
def test_goal_closure_admission_accepts_current_identity_and_rejects_stale(
    tmp_path: Path, snapshot_defaults: bool,
) -> None:
    admission, operations = _runtime(tmp_path)
    claim_descriptor = write_immutable_json_sidecar(
        tmp_path,
        {
            "schema_version": "goal-claim-set.v1",
            "workflow_run_id": "run-1",
            "goal_id": "GOAL-1",
            "task_map_generation": "generation-1",
            "claim_set_digest": "content-digest",
            "claims": [{
                "goal_claim_id": "GOAL-AC-1",
                "mandatory": True,
                "text": "deliver the requested behavior",
            }],
        },
        root="goal-closure/claim-sets",
        kind="goal_claim_set",
        schema_version="goal-claim-set.v1",
        created_by="test",
    )
    upstream_ref = _append_admitted_upstream(tmp_path, operations)

    def append_closure(generation: str) -> None:
        operations.event_log.append(ZfEvent(
            type="flow.goal.closed",
            correlation_id="run-1",
            payload={
                "workflow_run_id": "run-1",
                "goal_id": "GOAL-1",
                "task_map_generation": generation,
                "candidate_head_commit": "c" * 40,
                "goal_claim_set_ref": claim_descriptor["ref"],
                "goal_claim_set_digest": claim_descriptor["sha256"],
                "closure_fact_ref": "artifacts/goal-closure/fact.json",
                "closure_fact_digest": "d" * 64,
            },
        ))

    append_closure("generation-1")
    first_operation = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="goal-judge-1",
        operation_type="agent",
        request={"goal": "GOAL-1", "generation": "generation-1"},
    )
    payload = _goal_closure_payload(claim_descriptor=claim_descriptor, upstream_ref=upstream_ref)
    if snapshot_defaults:
        payload["goal_closure_result"].update(
            product_acceptance_required=False,
            provider_qualification_required=False,
            provider_qualification_status="not_required",
            product_acceptance_spec_ref="",
            product_acceptance_spec_digest="",
            product_acceptance_report_ref="",
            product_acceptance_report_digest="",
            product_acceptance_verdict="",
        )
    current = admission.report_legacy_result(
        ZfEvent(
            type="judge.child.completed",
            actor="judge-prd",
            correlation_id="run-1",
            payload=payload,
        ),
        mode="blocking",
        operation={
            "workflow_run_id": "run-1",
            "operation_id": "goal-judge-1",
            "request_hash": first_operation.request_hash,
        },
    )
    assert current.admitted is True

    append_closure("generation-2")
    stale_operation = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="goal-judge-stale",
        operation_type="agent",
        request={"goal": "GOAL-1", "generation": "generation-1"},
    )
    stale = admission.report_legacy_result(
        ZfEvent(
            type="judge.child.completed",
            actor="judge-prd",
            correlation_id="run-1",
            payload=_goal_closure_payload(
                claim_descriptor=claim_descriptor,
                upstream_ref=upstream_ref,
            ),
        ),
        mode="blocking",
        operation={
            "workflow_run_id": "run-1",
            "operation_id": "goal-judge-stale",
            "request_hash": stale_operation.request_hash,
        },
    )

    assert stale.repair_requested is True
    assert any(
        issue["code"] == "stale_closure_identity"
        and issue["field"] == "control_result.task_map_generation"
        for issue in stale.issues
    )


def test_goal_closure_admission_requires_active_waiver(tmp_path: Path) -> None:
    admission, operations = _runtime(tmp_path)
    claim_descriptor = write_immutable_json_sidecar(
        tmp_path,
        {
            "schema_version": "goal-claim-set.v1",
            "workflow_run_id": "run-1",
            "goal_id": "GOAL-1",
            "task_map_generation": "generation-1",
            "claim_set_digest": "content-digest",
            "claims": [{
                "goal_claim_id": "GOAL-AC-1",
                "mandatory": True,
                "text": "deliver the requested behavior",
            }],
        },
        root="goal-closure/claim-sets",
        kind="goal_claim_set",
        schema_version="goal-claim-set.v1",
        created_by="test",
    )
    upstream_ref = _append_admitted_upstream(tmp_path, operations)
    operations.event_log.append(ZfEvent(
        type="flow.goal.closed",
        correlation_id="run-1",
        payload={
            "workflow_run_id": "run-1",
            "goal_id": "GOAL-1",
            "task_map_generation": "generation-1",
            "candidate_head_commit": "c" * 40,
            "goal_claim_set_ref": claim_descriptor["ref"],
            "goal_claim_set_digest": claim_descriptor["sha256"],
            "closure_fact_ref": "artifacts/goal-closure/fact.json",
            "closure_fact_digest": "d" * 64,
        },
    ))
    operations.event_log.append(ZfEvent(
        id="waiver-event-1",
        type="verification.waived",
        actor="operator",
        payload={
            "task_ids": ["GOAL-AC-1"],
            "signature": "waiver:goal-ac-1",
            "reason": "approved product exception",
        },
    ))
    payload = _goal_closure_payload(
        claim_descriptor=claim_descriptor,
        upstream_ref=upstream_ref,
    )
    coverage = payload["goal_closure_result"]["goal_coverage"][0]
    coverage.update({"status": "waived", "waiver_ref": "waiver:goal-ac-1"})
    first_operation = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="goal-judge-waived",
        operation_type="agent",
        request={"goal": "GOAL-1", "waiver": "active"},
    )

    admitted = admission.report_legacy_result(
        ZfEvent(
            type="judge.child.completed",
            actor="judge-prd",
            correlation_id="run-1",
            payload=payload,
        ),
        mode="blocking",
        operation={
            "workflow_run_id": "run-1",
            "operation_id": "goal-judge-waived",
            "request_hash": first_operation.request_hash,
        },
    )
    assert admitted.admitted is True

    operations.event_log.append(ZfEvent(
        type="verification.waiver.revoked",
        actor="operator",
        payload={
            "task_ids": ["GOAL-AC-1"],
            "signature": "waiver:goal-ac-1",
        },
    ))
    revoked_operation = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="goal-judge-revoked-waiver",
        operation_type="agent",
        request={"goal": "GOAL-1", "waiver": "revoked"},
    )
    revoked = admission.report_legacy_result(
        ZfEvent(
            type="judge.child.completed",
            actor="judge-prd",
            correlation_id="run-1",
            payload=payload,
        ),
        mode="blocking",
        operation={
            "workflow_run_id": "run-1",
            "operation_id": "goal-judge-revoked-waiver",
            "request_hash": revoked_operation.request_hash,
        },
    )

    assert revoked.repair_requested is True
    assert any(issue["code"] == "waiver_not_active" for issue in revoked.issues)


def test_goal_closure_admission_rejects_stale_admitted_input(
    tmp_path: Path,
) -> None:
    admission, operations = _runtime(tmp_path)
    claim_descriptor = write_immutable_json_sidecar(
        tmp_path,
        {
            "schema_version": "goal-claim-set.v1",
            "workflow_run_id": "run-1",
            "goal_id": "GOAL-1",
            "task_map_generation": "generation-1",
            "claim_set_digest": "content-digest",
            "claims": [{
                "goal_claim_id": "GOAL-AC-1",
                "mandatory": True,
                "text": "deliver the requested behavior",
            }],
        },
        root="goal-closure/claim-sets",
        kind="goal_claim_set",
        schema_version="goal-claim-set.v1",
        created_by="test",
    )
    stale_ref = _append_admitted_upstream(
        tmp_path,
        operations,
        generation="generation-0",
        target_commit="b" * 40,
    )
    operations.event_log.append(ZfEvent(
        type="flow.goal.closed",
        correlation_id="run-1",
        payload={
            "workflow_run_id": "run-1",
            "goal_id": "GOAL-1",
            "task_map_generation": "generation-1",
            "candidate_head_commit": "c" * 40,
            "goal_claim_set_ref": claim_descriptor["ref"],
            "goal_claim_set_digest": claim_descriptor["sha256"],
            "closure_fact_ref": "artifacts/goal-closure/fact.json",
            "closure_fact_digest": "d" * 64,
        },
    ))
    operation = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="goal-judge-stale-input",
        operation_type="agent",
        request={"goal": "GOAL-1", "generation": "generation-1"},
    )

    outcome = admission.report_legacy_result(
        ZfEvent(
            type="judge.child.completed",
            actor="judge-prd",
            correlation_id="run-1",
            payload=_goal_closure_payload(
                claim_descriptor=claim_descriptor,
                upstream_ref=stale_ref,
            ),
        ),
        mode="blocking",
        operation={
            "workflow_run_id": "run-1",
            "operation_id": "goal-judge-stale-input",
            "request_hash": operation.request_hash,
        },
    )

    assert outcome.repair_requested is True
    assert any(
        issue["code"] == "result_not_admitted"
        and issue["field"] == "control_result.input_result_refs"
        for issue in outcome.issues
    )


def test_goal_closure_admission_accepts_integrated_task_commit_input(
    tmp_path: Path,
) -> None:
    admission, operations = _runtime(tmp_path)
    task_commit = "b" * 40
    candidate_commit = "c" * 40
    task_id = "T1"
    claim_descriptor = write_immutable_json_sidecar(
        tmp_path,
        {
            "schema_version": "goal-claim-set.v1",
            "workflow_run_id": "run-1",
            "goal_id": "GOAL-1",
            "task_map_generation": "generation-1",
            "claim_set_digest": "content-digest",
            "claims": [{
                "goal_claim_id": "GOAL-AC-1",
                "mandatory": True,
                "text": "deliver the requested behavior",
            }],
        },
        root="goal-closure/claim-sets",
        kind="goal_claim_set",
        schema_version="goal-claim-set.v1",
        created_by="test",
    )
    upstream_ref = _append_admitted_upstream(
        tmp_path,
        operations,
        target_commit=task_commit,
        task_id=task_id,
    )
    operations.event_log.append(ZfEvent(
        type="task.ref.updated",
        task_id=task_id,
        correlation_id="run-1",
        payload={
            "workflow_run_id": "run-1",
            "task_id": task_id,
            "source_commit": task_commit,
        },
    ))
    operations.event_log.append(ZfEvent(
        type="candidate.ready",
        correlation_id="run-1",
        payload={
            "workflow_run_id": "run-1",
            "candidate_head_commit": candidate_commit,
            "completed_task_ids": [task_id],
        },
    ))
    operations.event_log.append(ZfEvent(
        type="flow.goal.closed",
        correlation_id="run-1",
        payload={
            "workflow_run_id": "run-1",
            "goal_id": "GOAL-1",
            "task_map_generation": "generation-1",
            "candidate_head_commit": candidate_commit,
            "goal_claim_set_ref": claim_descriptor["ref"],
            "goal_claim_set_digest": claim_descriptor["sha256"],
            "closure_fact_ref": "artifacts/goal-closure/fact.json",
            "closure_fact_digest": "d" * 64,
        },
    ))
    operation = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="goal-judge-integrated-task-result",
        operation_type="agent",
        request={"goal": "GOAL-1", "generation": "generation-1"},
    )

    outcome = admission.report_legacy_result(
        ZfEvent(
            type="judge.child.completed",
            actor="judge-prd",
            correlation_id="run-1",
            payload=_goal_closure_payload(
                claim_descriptor=claim_descriptor,
                upstream_ref=upstream_ref,
            ),
        ),
        mode="blocking",
        operation={
            "workflow_run_id": "run-1",
            "operation_id": "goal-judge-integrated-task-result",
            "request_hash": operation.request_hash,
        },
    )

    assert outcome.admitted is True


def test_goal_closure_admission_rejects_unbound_task_commit_input(
    tmp_path: Path,
) -> None:
    admission, operations = _runtime(tmp_path)
    task_id = "T1"
    claim_descriptor = write_immutable_json_sidecar(
        tmp_path,
        {
            "schema_version": "goal-claim-set.v1",
            "workflow_run_id": "run-1",
            "goal_id": "GOAL-1",
            "task_map_generation": "generation-1",
            "claim_set_digest": "content-digest",
            "claims": [{
                "goal_claim_id": "GOAL-AC-1",
                "mandatory": True,
                "text": "deliver the requested behavior",
            }],
        },
        root="goal-closure/claim-sets",
        kind="goal_claim_set",
        schema_version="goal-claim-set.v1",
        created_by="test",
    )
    upstream_ref = _append_admitted_upstream(
        tmp_path,
        operations,
        target_commit="b" * 40,
        task_id=task_id,
    )
    operations.event_log.append(ZfEvent(
        type="task.ref.updated",
        task_id=task_id,
        correlation_id="run-1",
        payload={
            "workflow_run_id": "run-1",
            "task_id": task_id,
            "source_commit": "a" * 40,
        },
    ))
    operations.event_log.append(ZfEvent(
        type="candidate.ready",
        correlation_id="run-1",
        payload={
            "workflow_run_id": "run-1",
            "candidate_head_commit": "c" * 40,
            "completed_task_ids": [task_id],
        },
    ))
    operations.event_log.append(ZfEvent(
        type="flow.goal.closed",
        correlation_id="run-1",
        payload={
            "workflow_run_id": "run-1",
            "goal_id": "GOAL-1",
            "task_map_generation": "generation-1",
            "candidate_head_commit": "c" * 40,
            "goal_claim_set_ref": claim_descriptor["ref"],
            "goal_claim_set_digest": claim_descriptor["sha256"],
            "closure_fact_ref": "artifacts/goal-closure/fact.json",
            "closure_fact_digest": "d" * 64,
        },
    ))
    operation = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="goal-judge-unbound-task-result",
        operation_type="agent",
        request={"goal": "GOAL-1", "generation": "generation-1"},
    )

    outcome = admission.report_legacy_result(
        ZfEvent(
            type="judge.child.completed",
            actor="judge-prd",
            correlation_id="run-1",
            payload=_goal_closure_payload(
                claim_descriptor=claim_descriptor,
                upstream_ref=upstream_ref,
            ),
        ),
        mode="blocking",
        operation={
            "workflow_run_id": "run-1",
            "operation_id": "goal-judge-unbound-task-result",
            "request_hash": operation.request_hash,
        },
    )

    assert outcome.repair_requested is True
    assert any(
        issue["code"] == "result_not_admitted"
        and issue["field"] == "control_result.input_result_refs"
        for issue in outcome.issues
    )


def test_invalid_event_replay_is_idempotent(tmp_path: Path) -> None:
    """ZF-REVIEW-140-B2:repair cap 耗尽产生 invalid 后,restart 清扫重放
    同一 terminal 事件不得追加第二个 workflow.call.result.invalid。"""
    admission, operations = _runtime(tmp_path)
    ensured = operations.ensure_operation(
        workflow_run_id="run-1", operation_id="op-1",
        operation_type="agent", request={"prompt": "verify"}, task_id="T1",
    )
    operation = {"workflow_run_id": "run-1", "operation_id": "op-1",
                 "request_hash": ensured.request_hash}
    for marker in ("m1", "m2", "m3"):
        payload = _verification_payload()
        payload["verification_result"].pop("target_commit")
        payload["verification_result"]["marker"] = marker
        event = ZfEvent(type="verify.child.completed", actor="verify-1",
                        task_id="T1", payload=payload)
        admission.report_legacy_result(event, mode="blocking", operation=operation)
    invalids = [e for e in operations.event_log.read_all()
                if e.type == "workflow.call.result.invalid"]
    assert len(invalids) == 1

    replay_payload = _verification_payload()
    replay_payload["verification_result"].pop("target_commit")
    replay_payload["verification_result"]["marker"] = "m3"
    replay = ZfEvent(type="verify.child.completed", actor="verify-1",
                     task_id="T1", payload=replay_payload)
    outcome = admission.report_legacy_result(replay, mode="blocking", operation=operation)
    assert outcome.status == "invalid"
    invalids2 = [e for e in operations.event_log.read_all()
                 if e.type == "workflow.call.result.invalid"]
    assert len(invalids2) == 1, "重放不得累积重复 invalid 事件"


def test_plan_domain_result_is_not_bound_to_previous_plan_package(
    tmp_path: Path,
) -> None:
    admission, operations = _runtime(tmp_path)
    operations.event_log.append(ZfEvent(
        type="plan.artifact_package.admitted",
        correlation_id="run-plan",
        payload={
            "workflow_run_id": "run-plan",
            "package_id": "planpkg-old",
            "package_ref": "artifacts/plan-packages/old.json",
            "package_digest": "old-digest",
            "mode": "blocking",
            "status": "admitted",
        },
    ))
    envelope = {
        "control_result": {"schema_version": "plan-synthesis-result.v1"},
        "identity": {"workflow_run_id": "run-plan"},
    }

    assert admission._plan_package_currentness_issues(envelope) == []
    assert admission._operation_result_currentness_issues(
        envelope,
        {
            "result_identity": {
                "workflow_run_id": "run-plan",
                "plan_artifact_package_id": "planpkg-old",
                "plan_artifact_package_ref": "artifacts/plan-packages/old.json",
                "plan_artifact_package_digest": "old-digest",
            },
        },
    ) == []

    planner_envelope = {
        "control_result": {"schema_version": "workflow-read-result.v1"},
        "identity": {
            "workflow_run_id": "run-plan",
            "attempt_domain": "plan",
        },
    }
    assert admission._plan_package_currentness_issues(planner_envelope) == []

    implementation_envelope = {
        "control_result": {"schema_version": "implementation-result.v1"},
        "identity": {
            "workflow_run_id": "run-plan",
            "attempt_domain": "task",
        },
    }
    assert {
        issue["code"]
        for issue in admission._plan_package_currentness_issues(
            implementation_envelope,
        )
    } == {"stale_plan_artifact_package"}


def test_task_result_uses_package_bound_to_its_task_map_generation(
    tmp_path: Path,
) -> None:
    admission, operations = _runtime(tmp_path)
    for generation, package in (
        ("generation-1", "old"),
        ("generation-2", "current"),
    ):
        operations.event_log.append(ZfEvent(
            type="plan.artifact_package.admitted",
            correlation_id="run-task",
            payload={
                "workflow_run_id": "run-task",
                "task_map_generation": generation,
                "package_id": f"planpkg-{package}",
                "package_ref": f"artifacts/plan-packages/{package}.json",
                "package_digest": f"{package}-digest",
                "mode": "blocking",
                "status": "admitted",
            },
        ))
    task_identity = {
        "workflow_run_id": "run-task",
        "attempt_domain": "task",
        "task_map_generation": "generation-1",
        "plan_artifact_package_id": "planpkg-old",
        "plan_artifact_package_ref": "artifacts/plan-packages/old.json",
        "plan_artifact_package_digest": "old-digest",
    }

    assert admission._plan_package_currentness_issues(
        {"identity": task_identity},
    ) == []
    assert admission._plan_package_currentness_issues(
        {
            "identity": {
                **task_identity,
                "attempt_domain": "candidate",
            },
        },
    ) != []


def test_task_and_global_verify_use_pinned_target_without_weakening_candidate_verify(
    tmp_path: Path,
) -> None:
    admission, operations = _runtime(tmp_path)
    task = Task(
        id="T-rescan",
        title="Audit continuation",
        status="in_progress",
        contract=TaskContract(
            behavior="audit one reusable checkpoint",
            verification="pytest -q",
            acceptance_criteria=["report remaining gaps"],
            evidence_contract={
                "source_refs": {
                    "task_map_generation": "generation-checkpoint",
                    "task_map_ref": "artifacts/task-maps/checkpoint.json",
                },
            },
        ),
    )
    TaskStore(tmp_path / "kanban.json").add(task)
    current = current_task_contract_identity(task)
    contract = build_task_contract_snapshot(
        task,
        workflow_run_id="run-rescan",
        task_map_generation_id=current["task_map_generation"],
        base_commit="base-checkpoint",
        task_ref="refs/zf/tasks/T-rescan",
    )
    contract_ref = write_task_contract_snapshot(tmp_path, contract)
    checkpoint_commit = "a" * 40
    target_ref = write_target_snapshot(
        tmp_path,
        build_target_snapshot(
            contract_ref,
            target_commit=checkpoint_commit,
            contract_snapshot=contract,
        ),
    )
    operations.event_log.append(ZfEvent(
        type="candidate.ready",
        correlation_id="run-rescan",
        payload={
            "workflow_run_id": "run-rescan",
            "task_map_generation": "generation-current-candidate",
            "candidate_head_commit": "c" * 40,
        },
    ))
    identity = {
        **current,
        "workflow_run_id": "run-rescan",
        "base_commit": "base-checkpoint",
        "task_ref": "refs/zf/tasks/T-rescan",
        "contract_snapshot_ref": contract_ref["ref"],
        "contract_snapshot_digest": contract_ref["sha256"],
        "target_snapshot_ref": target_ref["ref"],
        "target_snapshot_digest": target_ref["sha256"],
        "target_commit": checkpoint_commit,
    }
    envelope = {"identity": identity}
    adapted = AdaptedControlResult(
        adapter_id="verification-result-v1-explicit",
        schema_version="verification-result.v1",
        payload=dict(identity),
        descriptor={},
    )

    assert admission._task_result_currentness_issues(
        envelope,
        adapted,
        {
            "output_profile_id": "global-rescan",
            "output_profile_revision": "1",
        },
    ) == []
    assert admission._task_result_currentness_issues(
        envelope,
        adapted,
        {
            "output_profile_id": "task-verify",
            "output_profile_revision": "1",
        },
    ) == []
    assert admission._task_result_currentness_issues(
        envelope,
        adapted,
        {
            "operation_type": "task-stage",
            "task_pipeline_stage": "verify",
        },
    ) == []
    strict_codes = {
        issue["code"]
        for issue in admission._task_result_currentness_issues(
            envelope,
            adapted,
            {
                "output_profile_id": "candidate-verify",
                "output_profile_revision": "1",
            },
        )
    }
    assert strict_codes == {"stale_task_map_generation", "stale_target_commit"}
    scoped_codes = {
        issue["code"]
        for issue in admission._task_result_currentness_issues(
            envelope, adapted,
            {
                "output_profile_id": "task-verify",
                "handoff_authority_contract": {"requires_candidate_lineage": True},
            },
        )
    }
    assert scoped_codes == strict_codes
