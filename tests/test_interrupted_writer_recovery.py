"""Graceful stop -> replay must not strip a Writer of its child identity."""

from pathlib import Path

import pytest

from tests.test_writer_fanout_runtime import _start, _state, provision_role_submit_credential
from zf.core.events.model import ZfEvent
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.shutdown import requeue_stale_inflight_tasks
from zf.runtime.workflow_operation import interrupt_active_workflow_operations, reduce_workflow_operations


def _stopped_writer(tmp_path, boot=False):
    state, log, transport, runtime = _state(tmp_path, synthesize_canonical=True)
    runtime.config.workflow.flow_metadata = {
        "result_protocol": {"mode": "blocking", "semantic_submit_profiles": {"implementation": "blocking"}}
    }
    for role in ("dev-1", "dev-2"):
        provision_role_submit_credential(state, role)
    _start(runtime, payload={"rework_feedback": ["Repair task scope."]})
    first = _dispatches(log)[0]
    if boot:
        from zf.cli.start import _requeue_inflight_for_start

        assert _requeue_inflight_for_start(state_dir=state, config=runtime.config, control_plane_only=False)
    else:
        _stop(runtime, log)
    return Orchestrator(state, runtime.config, transport), log, first


def _stop(runtime, log):
    state = runtime.state_dir
    interrupt_active_workflow_operations(
        state_dir=state, event_log=log, event_writer=runtime.event_writer, reason="graceful_stop",
    )
    assert requeue_stale_inflight_tasks(
        state, log, source="graceful_stop_inflight_cleanup", reason="stop",
    )


def _dispatches(log):
    return [e for e in log.read_all()
            if e.type == "fanout.child.dispatched" and e.payload["task_id"] == "TASK-1"]


@pytest.mark.parametrize("boot", [False, True])
def test_replay_preserves_interrupted_blocking_writer(tmp_path, boot):
    runtime, log, old = _stopped_writer(tmp_path, boot)
    progress = Path(old.payload["workdir"]) / "a.txt"
    progress.write_text("uncommitted Writer progress")
    runtime.run_once(events=[])
    runtime.run_once(events=[])
    assert not any(e.type == "task.dispatched" and e.task_id == "TASK-1" for e in log.read_all())
    first, retry = _dispatches(log)
    assert progress.read_text() == "uncommitted Writer progress"
    for key in ("workflow_run_id", "fanout_id", "child_id", "role_instance", "task_id",
                "stage_id", "workdir", "base_commit", "task_map_generation", "contract_snapshot_digest"):
        assert retry.payload[key] == old.payload[key]
    for key in ("operation_id", "dispatch_id", "lease_id", "attempt_id"):
        assert retry.payload[key] and retry.payload[key] != first.payload[key]
    assert retry.payload["retry_of_operation_id"] == old.payload["operation_id"]
    assert runtime.task_store.get("TASK-1").active_dispatch_id == retry.payload["dispatch_id"]
    operations = reduce_workflow_operations(log.read_all())
    assert operations[old.payload["operation_id"]]["status"] == "suspended"
    assert operations[retry.payload["operation_id"]]["status"] == "running"
    context = next(r for r in old.payload["required_reads"] if r["source_id"] == "critical-reader-repair-context")
    assert context in retry.payload["required_reads"]
    assert retry.payload["attempt_source_manifest"] != old.payload["attempt_source_manifest"]
    history = log.read_all()
    superseded = [e for e in history if e.type == "task.attempt.superseded" and e.task_id == "TASK-1"]
    assert len(superseded) == 1 and history.index(superseded[0]) < history.index(retry)
    released = [e for e in history if e.type == "fanout.child.dispatch_lost" and e.task_id == "TASK-1"]
    assert len(released) == 1 and released[0].payload["source"] == "interrupted_writer_recovery"
    assert any(e.type == "workflow.operation.interrupted" and e.id == released[0].payload["interruption_event_id"]
               and e.payload["operation_id"] == old.payload["operation_id"] for e in history)


def test_writer_retry_rejects_damaged_context_before_releasing_dispatch(tmp_path):
    runtime, log, old = _stopped_writer(tmp_path)
    p = old.payload
    context = next(r for r in p["required_reads"] if r["source_id"] == "critical-reader-repair-context")
    artifact = runtime.state_dir / "artifacts/reader-repair-context" / context["artifact_id"]
    artifact.write_text("{}")
    runtime.run_once(events=[])
    runtime.run_once(events=[])
    assert len(_dispatches(log)) == 1
    blocked = [e for e in log.read_all() if e.type == "dispatch.blocked" and e.task_id == "TASK-1"]
    assert len(blocked) == 1
    assert "writer retry preparation failed" in blocked[0].payload["reason"]
    assert blocked[0].payload["owner"] == "operator"
    assert "rerun_fanout_child" in blocked[0].payload["recommended_action"]
    assert not any(e.type in {"fanout.child.dispatch_lost", "task.dispatched"} and e.task_id == "TASK-1"
                   for e in log.read_all())


def test_later_plain_submission_is_never_replayed_as_fanout(tmp_path):
    runtime, log, old = _stopped_writer(tmp_path)
    for kind in ("task.dispatched", "dev.build.done", "task.ref.updated"):
        runtime.event_writer.append(ZfEvent(
            type=kind, actor="dev-1", task_id="TASK-1",
            payload={"workflow_run_id": old.payload["workflow_run_id"], "dispatch_id": "disp-ordinary",
                     "source_commit": "c" * 40, "task_ref": "task/TASK-1", "role_instance": "dev-1"},
        ))
    runtime.run_once(events=[])
    assert len(_dispatches(log)) == 1
    assert not any(e.type == "fanout.child.completed" for e in log.read_all())
    assert any(e.type == "dispatch.blocked" and e.payload.get("reason") == "writer_has_later_work"
               for e in log.read_all())


def test_repeated_stop_requires_owner_after_one_slot_recovery(tmp_path):
    runtime, log, old = _stopped_writer(tmp_path)
    runtime.run_once(events=[])
    _stop(runtime, log)
    runtime.run_once(events=[])
    runtime.run_once(events=[])
    assert len(_dispatches(log)) == 2
    assert not any(e.type == "task.dispatched" and e.task_id == "TASK-1" for e in log.read_all())
    assert any(e.type == "dispatch.blocked" and e.task_id == "TASK-1"
               and e.payload.get("reason") == "writer_recovery_exhausted" for e in log.read_all())


def test_interrupted_writer_stays_behind_owner_gate(tmp_path):
    runtime, log, old = _stopped_writer(tmp_path)
    run_id = old.payload["workflow_run_id"]
    runtime.event_writer.append(ZfEvent(
        type="human.escalate", actor="run-manager", origin="kernel", task_id="TASK-1", correlation_id=run_id,
        payload={"workflow_run_id": run_id, "blocking_scope": "task", "decision_token": "confirm-recovery",
                 "question": "Rebuild this Writer?"},
    ))
    runtime.run_once(events=[])
    assert len(_dispatches(log)) == 1
    assert any(e.type == "dispatch.blocked" and e.task_id == "TASK-1"
               and e.payload.get("reason") == "writer_recovery_requires_owner_decision" for e in log.read_all())
