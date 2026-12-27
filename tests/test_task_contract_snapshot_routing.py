"""Final acceptance ownership must not swallow explicit module verification."""

from types import SimpleNamespace

import pytest

from zf.core.task.schema import Task, TaskContract
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_pipeline_briefing import verification_result_template
from zf.runtime.task_pipeline_targets import prepare_contract_snapshot
from zf.runtime.verification_result import (
    VerificationResultError,
    validate_verification_acceptance,
)


def _prepare(tmp_path, *, local_owner="task_verify", producer="MODULE"):
    task = Task(id="MODULE", title="module", contract=TaskContract(
        behavior="implement module before final assembly",
        verification="check module",
        verification_tiers=["runtime"],
        acceptance_criteria=[{
            "id": "AC-FINAL", "statement": "real assembled system works",
            "mandatory": True, "verification_owner": "candidate_verify",
            "verification_tier": "e2e",
            "verification_command_ids": ["LOCAL", "FINAL"],
        }],
        validation={"commands": [
            {"id": "LOCAL", "command": "check module", "owner": local_owner,
             "tier": "runtime", "producer_task_id": producer},
            {"id": "FINAL", "command": "check assembled system",
             "owner": "candidate_verify", "tier": "e2e"},
        ]},
    ))
    runtime = SimpleNamespace(state_dir=tmp_path, config=SimpleNamespace(
        runtime=SimpleNamespace(git=SimpleNamespace(task_ref_prefix="task")),
    ))
    snapshot, descriptor = prepare_contract_snapshot(
        runtime, task=task, workspace=SimpleNamespace(base_commit="a" * 40),
        generation_context={"workflow_run_id": "run-1",
                            "task_map_generation": "map-1",
                            "generation_admitted_event_id": "evt-plan"},
    )
    assert hydrate_sidecar_ref(tmp_path, descriptor).payload == snapshot
    return snapshot


@pytest.mark.parametrize("producer", ["", "MODULE"])
def test_task_pipeline_keeps_local_check_before_candidate_acceptance(tmp_path, producer):
    snapshot = _prepare(tmp_path, producer=producer)
    assert snapshot["verification_owner"] == "task_verify"
    assert snapshot["verification_tier"] == "task_non_smoke"
    result = verification_result_template(snapshot)
    assert [p["command_id"] for p in result["probe_receipts"]] == ["LOCAL"]
    criterion = result["requirement_results"][0]
    assert criterion["status"] == "not_applicable"
    assert criterion["verification_owner"] == "candidate_verify"
    assert criterion["evidence_refs"] == []
    assert snapshot["acceptance_criteria"][0]["verification_command_ids"] == ["LOCAL", "FINAL"]
    assert snapshot["verification_commands"][1]["owner"] == "candidate_verify"
    validate_verification_acceptance(result, snapshot)
    # The exact same deferred row cannot close final candidate acceptance.
    with pytest.raises(VerificationResultError, match="mandatory"):
        validate_verification_acceptance(
            {**result, "verification_owner": "candidate_verify"}, snapshot,
        )


@pytest.mark.parametrize("owner,producer", [
    ("task_verify", "UPSTREAM"),
    ("impl_self_check", "MODULE"),
    ("candidate_verify", "MODULE"),
    ("human", "MODULE"),
])
def test_candidate_stage_is_not_demoted_by_other_checks(tmp_path, owner, producer):
    snapshot = _prepare(tmp_path, local_owner=owner, producer=producer)
    assert snapshot["verification_owner"] == "candidate_verify"
    assert snapshot["verification_tier"] == "real_e2e"
    result = verification_result_template(snapshot)
    assert result["requirement_results"][0]["status"] == "passed"
    assert "FINAL" in [p["command_id"] for p in result["probe_receipts"]]


@pytest.mark.parametrize("fault,expected", [
    ("", "passed"), ("stale", "stale"), ("wrong_owner", "unverified"),
    ("wrong_target", "unverified"), ("missing_admission", "unverified"),
    ("corrupt_contract", "unverified"), ("foreign_run", "unverified"),
    ("unbound_candidate", "stale"), ("foreign_event", "unverified"),
])
def test_dossier_binds_candidate_owned_task_checks_to_integrated_task(tmp_path, fault, expected):
    from zf.core.events import ZfEvent
    from zf.runtime.goal_coverage_graph import build_goal_coverage_graph
    from zf.runtime.sidecar_refs import write_sidecar_json
    from zf.runtime.task_contract_snapshot import (
        build_target_snapshot, snapshot_payload_fields, target_payload_fields,
        write_target_snapshot, write_task_contract_snapshot,
    )

    owner = "task_verify" if fault == "wrong_owner" else "candidate_verify"
    snapshot = _prepare(tmp_path, local_owner=owner)
    contract = write_task_contract_snapshot(tmp_path, snapshot)
    source, head = "b" * 40, "c" * 40
    target = build_target_snapshot(contract, target_commit=source, contract_snapshot=snapshot)
    pins = {key: snapshot[key] for key in (
        "task_id", "workflow_run_id", "task_map_generation", "contract_revision", "task_ref", "base_commit",
    )}
    pins.update(snapshot_payload_fields(contract))
    pins.update(target_payload_fields(write_target_snapshot(tmp_path, target)))
    pins.update(target_commit=source, task_pipeline_stage="verify", output_profile_id="task-verify")
    result = {**verification_result_template(snapshot), **pins, "verification_owner": "candidate_verify"}
    if fault == "corrupt_contract":
        (tmp_path / contract["ref"]).write_text("{}")
    if fault == "foreign_run":
        result["workflow_run_id"] = "foreign"
    if fault == "wrong_target":
        result["target_commit"] = pins["target_commit"] = head
    ref = write_sidecar_json(
        tmp_path, "artifacts/verify.json", result, source_event_id="publication",
        kind="call_control_result", schema_version="verification-result.v1", created_by="test",
    )
    admitted = ZfEvent(type="workflow.call.result.admitted", task_id="MODULE", origin="kernel", payload={
        "admission_status": "admitted", "workflow_run_id": "run-1", "source_event_id": "publication",
        "control_result_schema": "verification-result.v1", "control_result_ref": ref,
        "envelope_ref": {"ref": "artifacts/envelope.json", "sha256": "e" * 64},
    })
    events = [
        ZfEvent(id="publication", type="task.pipeline.verify.completed", task_id="MODULE",
                payload={**pins, "control_result_ref": ref}),
        ZfEvent(type="task.ref.updated", task_id="MODULE", payload={
            "workflow_run_id": "run-1", "source_commit": "d" * 40 if fault == "stale" else source,
        }),
        ZfEvent(type="candidate.ready", payload={
            "workflow_run_id": "run-1", "completed_task_ids": ["MODULE"], "candidate_head_commit": head,
        }),
    ]
    if fault == "unbound_candidate":
        events[-1].payload["completed_task_ids"] = ["ANOTHER-MODULE"]
    if fault == "foreign_event":
        events[0].payload["task_map_generation"] = "another-plan"
    if fault != "missing_admission":
        events.insert(0, admitted)
    graph = build_goal_coverage_graph(
        state_dir=tmp_path, project_id="test", feature_id="F", tasks={},
        events=list(enumerate(events, start=1)), task_map={
            "feature_id": "F", "workflow_run_id": "run-1", "task_map_generation": "map-1",
            "target_commit": head, "goal_claims": [{"goal_claim_id": "AC-FINAL", "text": "Final"}],
            "tasks": [{"task_id": "MODULE", "goal_claim_ids": ["AC-FINAL"]}],
        },
    )
    claim = next(n for n in graph["nodes"] if n["kind"] == "goal_claim")
    assert claim["task_verification"] == expected, graph["diagnostics"]
    assert claim["closure"] == "unknown"
    if not fault:
        assert claim["verification_owner"] == "candidate_verify"
        assert not graph["diagnostics"]
    else:
        assert graph["diagnostics"]
