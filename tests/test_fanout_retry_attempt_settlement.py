"""A repaired CallResult retains its call identity, not its retry dispatch."""
from pathlib import Path

import pytest

from zf.core.events.model import ZfEvent
from zf.core.state.task_attempts import TaskAttemptStore
from zf.runtime.task_attempt_runtime import reconcile_task_attempts
from tests.test_scheduler_task_attempt import _runtime, _send


def _case(tmp_path: Path, *, failed=False, verdict=""):
    runtime, _, state = _runtime(tmp_path)
    first = _send(runtime, state, dispatch_id="first")
    retry = _send(runtime, state, dispatch_id="retry")
    assert first and retry and first.operation_id == retry.operation_id
    source = runtime.event_writer.append(ZfEvent(
        type="flow.verify.child.failed" if failed else "flow.verify.child.completed", origin="worker", task_id="TASK-1",
        payload={"workflow_run_id": "RUN-1", "operation_id": first.operation_id,
                 "attempt_id": "first", "dispatch_id": "first"},
    ))
    ref = {"source_event_id": source.id}
    if verdict:
        ref.update(kind="call_result_envelope", ref="envelopes/reader.json", sha256="a" * 64)
    admitted = runtime.event_writer.append(ZfEvent(
        type="workflow.operation.settled", origin="kernel", task_id="TASK-1",
        payload={"workflow_run_id": "RUN-1", "operation_id": first.operation_id,
                 "admitted_call_result_ref": ref},
    ))
    child = ZfEvent(
        type="fanout.child.failed" if failed else "fanout.child.completed", origin="kernel", task_id="TASK-1",
        causation_id=source.id,
        payload={"workflow_run_id": "RUN-1", "operation_id": first.operation_id,
                 "result_event_id": source.id, "run_id": "retry", "attempt_id": "first",
                 "status": "completed"},
    )
    if verdict:
        child.type = "fanout.child.failed"
        child.payload.update(semantic_verdict=verdict, admitted_call_result_ref=dict(ref))
    if failed or verdict:
        child.payload.pop("result_event_id")
        child.payload["task_id"] = "TASK-1"
        child.task_id = None
    return runtime, TaskAttemptStore(state / "task_attempts.json"), first, retry, admitted, child


@pytest.mark.parametrize("recover", [False, True])
def test_admitted_retry_settles_correct_attempt_and_preserves_old_history(tmp_path, recover):
    runtime, store, first, retry, admitted, child = _case(tmp_path)
    if recover:
        store.update(retry.attempt_id, status="failed", updated_at=child.ts,
                     failure_class="lease_expired", failure_reason="lease_expired_shadow_only")
    runtime.event_writer.append(child)
    if recover:
        reconcile_task_attempts(runtime)
    else:
        runtime._settle_task_attempt_result(admitted)
    assert store.get(retry.attempt_id)["status"] == "succeeded"
    assert store.get(first.attempt_id)["status"] == "superseded"
    assert reconcile_task_attempts(runtime) == 0
    successes = [e for e in runtime.event_log.read_all() if e.type == "task.attempt.succeeded"]
    assert len(successes) == 1
    assert successes[0].payload["attempt_id"] == retry.attempt_id
    assert successes[0].payload["reconciled_shadow_expiry"] is recover


@pytest.mark.parametrize("field", ["origin", "causation_id", "task_id", "workflow_run_id", "operation_id", "run_id", "result_event_id"])
def test_unrelated_completion_cannot_settle_retry(tmp_path, field):
    runtime, store, _, retry, admitted, child = _case(tmp_path)
    if field in {"origin", "causation_id", "task_id"}:
        setattr(child, field, "unrelated")
    else:
        child.payload[field] = "unrelated"
    runtime.event_writer.append(child)
    runtime._settle_task_attempt_result(admitted)
    assert store.get(retry.attempt_id)["status"] == "sent"


def test_delayed_admission_cannot_close_newer_retry(tmp_path):
    runtime, store, _, retry, admitted, child = _case(tmp_path)
    runtime.event_writer.append(child)
    newer = _send(runtime, runtime.state_dir, dispatch_id="retry-2")
    runtime._settle_task_attempt_result(admitted)
    assert store.get(retry.attempt_id)["status"] == "superseded"
    assert store.get(newer.attempt_id)["status"] == "sent"


@pytest.mark.parametrize("recover", [False, True])
def test_admitted_failure_settles_retry_and_does_not_trigger_duplicate_diagnosis(tmp_path, recover):
    from zf.runtime.task_attempt_recovery import pending_task_attempt_recovery_actions

    runtime, store, first, retry, admitted, child = _case(tmp_path, failed=True)
    if recover:
        store.update(retry.attempt_id, status="failed", updated_at=child.ts,
                     failure_class="lease_expired", recovery_owner="scheduler")
    runtime.event_writer.append(child)
    reconcile_task_attempts(runtime)
    current = store.get(retry.attempt_id)
    assert current["status"] == "failed"
    assert current["failure_class"] == "semantic_result_failed"
    assert current["recovery_owner"] == "workflow"
    assert store.get(first.attempt_id)["status"] == "superseded"
    assert pending_task_attempt_recovery_actions(runtime.state_dir / "projections",
        canonical_store_path=store.path) == []
    assert reconcile_task_attempts(runtime) == 0


@pytest.mark.parametrize("field", ["origin", "causation_id", "task_id", "workflow_run_id", "operation_id"])
def test_unbound_failed_result_cannot_close_retry(tmp_path, field):
    runtime, store, _, retry, admitted, child = _case(tmp_path, failed=True)
    if field in {"origin", "causation_id", "task_id"}:
        setattr(child, field, "unrelated")
    else:
        child.payload[field] = "unrelated"
    runtime.event_writer.append(child)
    runtime._settle_task_attempt_result(admitted)
    assert store.get(retry.attempt_id)["status"] == "sent"


@pytest.mark.parametrize("verdict", ["blocked", "rejected"])
@pytest.mark.parametrize("expired", [False, True])
def test_completed_negative_report_ends_the_retry_without_changing_its_verdict(tmp_path, verdict, expired):
    runtime, store, first, retry, admitted, child = _case(tmp_path, verdict=verdict)
    # The call is admitted before fanout attributes it to the retry.
    runtime._settle_task_attempt_result(admitted)
    assert store.get(retry.attempt_id)["status"] == "sent"
    if expired:
        store.update(retry.attempt_id, status="failed", updated_at=child.ts, failure_class="lease_expired")
    runtime.event_writer.append(child)
    assert reconcile_task_attempts(runtime) == 1
    assert reconcile_task_attempts(runtime) == 0
    assert store.get(first.attempt_id)["status"] == "superseded"
    assert store.get(retry.attempt_id)["status"] == "succeeded"
    events = runtime.event_log.read_all()
    assert [e.payload["semantic_verdict"] for e in events if e.type == "fanout.child.failed"] == [verdict]
    receipts = [e.payload for e in events if e.type == "task.attempt.succeeded"]
    assert [r["attempt_id"] for r in receipts] == [retry.attempt_id]
    assert receipts[0]["reconciled_shadow_expiry"] is expired


@pytest.mark.parametrize("problem", [
    "missing", "wrong_digest", "conflicting_event", "other_run", "untrusted", "ambiguous", "positive",
])
def test_unbound_negative_verdict_cannot_settle_redelivery(tmp_path, problem):
    runtime, store, _, retry, admitted, child = _case(tmp_path, verdict="blocked")
    if problem == "missing":
        child.payload.pop("admitted_call_result_ref")
    elif problem == "wrong_digest":
        child.payload["admitted_call_result_ref"]["sha256"] = "b" * 64
    elif problem == "conflicting_event":
        child.payload["result_event_id"] = "unrelated"
    elif problem == "other_run":
        child.payload["workflow_run_id"] = "other"
    elif problem == "untrusted":
        child.origin = "worker"
    elif problem == "ambiguous":
        runtime.event_writer.append(ZfEvent(type=child.type, origin="kernel", causation_id=child.causation_id,
                                           payload={**child.payload, "run_id": "other-dispatch"}))
    else:
        child.payload["semantic_verdict"] = "passed"
    runtime.event_writer.append(child)
    runtime._settle_task_attempt_result(admitted)
    assert store.get(retry.attempt_id)["status"] == "sent"
