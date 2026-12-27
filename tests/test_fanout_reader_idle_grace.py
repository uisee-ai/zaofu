"""Reader liveness through the actual fanout timeout sweep."""
import pytest

from tests.test_reader_stuck_dispatch_identity import _stuck_reader


def _idle_reader(tmp_path, monkeypatch, *, retry=False, age=1193, budget=0):
    runtime, log, role, dispatch, op, _ = _stuck_reader(tmp_path, monkeypatch, retry=retry)
    role.backend = "antigravity"
    role.stuck_threshold_seconds = 600
    now = runtime._event_epoch(dispatch) + age
    monkeypatch.setattr(runtime, "_now", lambda: now)
    monkeypatch.setattr(runtime, "_fanout_timeout_seconds", lambda *_args, **_kwargs: budget)
    return runtime, log, role, dispatch, op


@pytest.mark.parametrize("retry", [False, True])
def test_busy_reader_survives_idle_sweep_on_shared_anchor(tmp_path, monkeypatch, retry):
    runtime, log, role, dispatch, op = _idle_reader(tmp_path, monkeypatch, retry=retry)
    assert runtime._provider_turn_stuck_grace_seconds(role.instance_id) == 2400
    assert runtime._fanout_child_idle_threshold(dispatch.payload) == 900
    before = len(log.read_all())
    runtime._check_fanout_timeouts()
    assert not [e.type for e in log.read_all()[before:] if e.type.startswith(
        ("fanout.", "workflow.operation.", "worker.heartbeat", "task.attempt.")
    )]


@pytest.mark.parametrize(("age", "budget", "reason"), [(2400, 0, "idle"), (1193, 1100, "timeout")])
def test_reader_idle_grace_does_not_erase_deadlines(tmp_path, monkeypatch, age, budget, reason):
    runtime, log, role, dispatch, op = _idle_reader(tmp_path, monkeypatch, age=age, budget=budget)
    runtime._check_fanout_timeouts()
    assert [e.payload.get("reason") for e in log.read_all()
            if e.type == "fanout.child.failed" and e.payload["role_instance"] == role.instance_id] == [reason]


@pytest.mark.parametrize("guard", ["different_dispatch", "wrong_hash", "paused", "terminal", "future"])
def test_grace_requires_a_current_admitted_turn(tmp_path, monkeypatch, guard):
    runtime, log, role, dispatch, op = _idle_reader(tmp_path, monkeypatch)
    current = runtime._active_fanout_child_for_instance(role.instance_id)
    if guard in {"different_dispatch", "wrong_hash"}:
        key = "event_id" if guard == "different_dispatch" else "request_hash"
        monkeypatch.setattr(runtime, "_active_fanout_child_for_instance", lambda _: {**current, key: "other"})
    elif guard == "paused":
        runtime.event_writer.emit("run.paused", payload={"workflow_run_id": "run-durable"})
    elif guard == "terminal":
        runtime.event_writer.emit("workflow.operation.settled", payload={
            "operation_id": op["operation_id"], "status": "completed",
        })
    epoch = runtime._event_epoch(dispatch)
    assert not runtime._fanout_child_idle_grace_active(
        current, dispatch=dispatch, dispatch_epoch=epoch, idle_threshold=900,
        now=epoch - 1 if guard == "future" else runtime._now(),
        last_activity_epoch=epoch, events=log.read_all(),
    )
