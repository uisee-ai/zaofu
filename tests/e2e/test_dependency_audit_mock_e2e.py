"""A read-only successor must audit its upstream delivery in the real Git workspace."""
from pathlib import Path

import pytest

from tests.e2e.test_verification_eight_slots_mock_e2e import _runtime
from tests.test_candidate_incremental import _git
from zf.core.events import ZfEvent
from zf.runtime.candidates import CandidateRebuilder
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_contract_snapshot import effective_contract_revision
from zf.runtime.task_pipeline_runtime import reconcile_task_pipeline_runtime
from zf.runtime.task_refs import TaskRefManager


def _handover(root, monkeypatch, *, pin=False, integrate=True, change_before_archive=False):
    runtime, delivered, base = _runtime(root, monkeypatch, "verify", task_count=2)
    store = runtime.task_store
    writer = store.get("TASK-0")
    audit = store.get("TASK-1")
    writer.contract.scope = ["handover.py", "test_handover.py"]
    writer.contract.evidence_contract["task_pipeline_entry_mode"] = "standard"
    writer.contract.validation = {"commands": [{
        "id": "handover-smoke", "command": "test -f handover.py", "tier": "runtime", "rolling_smoke": True,
    }]}
    audit.contract.scope = []
    audit.contract.evidence_contract.update(runtime_only=True, write_free=True)
    if not pin:
        audit.contract.evidence_contract.pop("candidate_target")
    store.update(writer.id, contract=writer.contract)
    store.update(audit.id, contract=audit.contract, blocked_by=[writer.id])
    for task in (writer, audit):
        runtime.event_writer.append(ZfEvent(
            type="task.created", task_id=task.id, payload={"feature_id": "F-11111111"}))
    _git(root, "checkout", "-qb", "worker/handover")
    (root / "handover.py").write_text("def handover(): return 15\n")
    (root / "test_handover.py").write_text(
        "from handover import handover\nassert handover() == 15\n")
    _git(root, "add", "handover.py", "test_handover.py")
    _git(root, "commit", "-qm", "feat: add handover")
    source = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "main")
    kwargs = dict(state_dir=runtime.state_dir, project_root=root, config=runtime.config)
    result = TaskRefManager(**kwargs).process_dev_build_done(ZfEvent(
        type="dev.build.done", actor="impl-0", task_id=writer.id,
        payload={"source_commit": source, "source_branch": "worker/handover",
                 "feature_id": "F-11111111", "files_touched": writer.contract.scope}))
    assert result.status == "updated"
    head = None
    if integrate:
        receipt = CandidateRebuilder(**kwargs, event_log=runtime.event_log).integrate_task_pipeline_task(
            task_id=writer.id, workflow_run_id="run-8", task_map_generation="map-8",
            operation_generation=1, pipeline_key="upstream", dispatch_base_commit=base,
            contract_revision=effective_contract_revision(store.get(writer.id)),
            event_writer=runtime.event_writer, causation_id="fixture")
        assert receipt.status == "integrated", receipt
        event = next(e for e in runtime.event_log.read_all() if e.type == "integration.queue.integrated")
        integrated = hydrate_sidecar_ref(runtime.state_dir, event.payload["receipt_ref"]).payload
        head = integrated["new_candidate_head"]
    if change_before_archive:
        writer.contract.scope.append("different.py")
        store.update(writer.id, contract=writer.contract)
        assert effective_contract_revision(store.get(writer.id)) != integrated["contract_revision"]
    store.update(writer.id, status="done")
    return runtime, delivered, base, head


@pytest.mark.parametrize("pin", [False, True])
def test_verify_only_dispatch_binds_integrated_dependency_unless_explicitly_pinned(tmp_path, monkeypatch, pin):
    runtime, delivered, base, head = _handover(tmp_path, monkeypatch, pin=pin)
    assert head and head != base
    assert not (tmp_path / "handover.py").exists()
    reconcile_task_pipeline_runtime(runtime)
    dispatched = [e for e in runtime.event_log.read_all() if e.type == "task.pipeline.stage.dispatched"]
    assert len(dispatched) == len(delivered) == 1
    payload = dispatched[0].payload
    assert dispatched[0].task_id == "TASK-1" and payload["task_pipeline_stage"] == "verify"
    target = base if pin else head
    assert payload["target_commit"] == target
    assert payload["target_snapshot_digest"]
    workdir = Path(payload["workdir"])
    assert _git(workdir, "rev-parse", "HEAD") == target
    assert runtime._task_ref_entry("TASK-1")["source_commit"] == target
    assert (workdir / "handover.py").exists() is (not pin)
    reconcile_task_pipeline_runtime(runtime)
    assert len(delivered) == 1


def test_done_dependency_without_integration_proof_cannot_dispatch_audit(tmp_path, monkeypatch):
    runtime, delivered, _, _ = _handover(tmp_path, monkeypatch, integrate=False)
    reconcile_task_pipeline_runtime(runtime)
    assert not delivered


def test_changed_dependency_contract_invalidates_prior_integration(tmp_path, monkeypatch):
    runtime, delivered, _, _ = _handover(tmp_path, monkeypatch, change_before_archive=True)
    reconcile_task_pipeline_runtime(runtime)
    assert not delivered


def _finished_audit(runtime, root, commit, verdict):
    from zf.runtime.call_result_envelope import write_immutable_json_sidecar
    from zf.runtime.task_contract_snapshot import effective_contract_revision
    from zf.runtime.task_workspaces import TaskWorkspaceManager

    task = runtime.task_store.get("TASK-1")
    kwargs = dict(state_dir=runtime.state_dir, project_root=root, config=runtime.config)
    workspace = TaskWorkspaceManager(**kwargs).prepare(
        role=runtime.config.roles[-1], workflow_run_id="run-8", task_id=task.id,
        task_map_generation="map-8", workspace_generation=1, base_ref=commit)
    TaskRefManager(**kwargs).admit_read_only_target(
        task_id=task.id, source_commit=commit, trigger_event_id="fixture",
        trace_id="run-8", workdir=str(workspace.project_path))
    identity = {
        "workflow_run_id": "run-8", "task_map_generation": "map-8", "task_id": task.id,
        "operation_id": "first-audit", "request_hash": "first-audit-request", "operation_generation": 1,
        "task_pipeline_stage": "verify", "active_attempt_id": "first-attempt",
        "contract_revision": effective_contract_revision(task), "target_commit": commit,
    }

    def emit(kind, **kwargs):
        return runtime.event_writer.append(ZfEvent(type=kind, task_id=task.id, origin="kernel",
                                                  payload={**identity, **kwargs}))

    request = write_immutable_json_sidecar(
        runtime.state_dir, {"request": identity}, root="test-requests", kind="workflow_operation_request",
        schema_version="workflow-operation-request.v1", created_by="test", source_event_id="fixture")
    emit("workflow.operation.requested", request_ref=request)
    source = emit("task.pipeline.verify.completed", status="completed", attempt_id="first-attempt")
    descriptor = write_immutable_json_sidecar(
        runtime.state_dir, {**identity, "schema_version": "verification-result.v1",
                            "attempt_id": "first-attempt", "verdict": verdict, "execution_status": "completed"},
        root="test-results", kind="call_control_result", schema_version="verification-result.v1",
        created_by="test", source_event_id=source.id)
    emit("workflow.call.result.admitted", semantic_verdict=verdict, control_result_ref=descriptor)
    emit("workflow.operation.settled")
    return Path(workspace.project_path)


@pytest.mark.parametrize("verdict", ["rejected", "passed"])
def test_pre_upgrade_baseline_audit_rebinds_once_without_writer(tmp_path, monkeypatch, verdict):
    runtime, delivered, base, head = _handover(tmp_path, monkeypatch)
    old = _finished_audit(runtime, tmp_path, base, verdict)
    reconcile_task_pipeline_runtime(runtime)
    reconcile_task_pipeline_runtime(runtime)
    events = runtime.event_log.read_all()
    assert len([e for e in events if e.type == "workflow.operation.superseded"]) == 1
    assert len(delivered) == 1
    new = next(e.payload for e in events if e.type == "task.pipeline.stage.dispatched")
    assert new["target_commit"] == head and new["task_pipeline_stage"] == "verify"
    assert new["operation_generation"] == 2
    assert _git(Path(new["workdir"]), "rev-parse", "HEAD") == head
    assert _git(old, "rev-parse", "HEAD") == base
    assert not any(e.type == "integration.queue.integrated" and e.task_id == "TASK-1" for e in events)


@pytest.mark.parametrize("pin", [False, True])
def test_rejection_at_correct_target_never_retries(tmp_path, monkeypatch, pin):
    runtime, delivered, base, head = _handover(tmp_path, monkeypatch, pin=pin)
    _finished_audit(runtime, tmp_path, base if pin else head, "rejected")
    reconcile_task_pipeline_runtime(runtime)
    assert not delivered
    assert not any(e.type == "workflow.operation.superseded" for e in runtime.event_log.read_all())
