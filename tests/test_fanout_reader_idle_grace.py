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


def _admitted_reader(tmp_path, monkeypatch, verdict):
    from tests.test_reader_fanout_runtime import _durable_reader_state, _durable_verification_payload
    from zf.core.events import ZfEvent
    from zf.runtime.artifact_read_ledger import read_attempt_artifact
    from zf.runtime.call_result_runtime import admit_runtime_call_result
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    state, log, transport, runtime, config, child = _durable_reader_state(tmp_path)
    config.roles[0].backend = "antigravity"
    manifest = hydrate_sidecar_ref(state, child["payload"]["attempt_source_manifest"]).payload
    read_attempt_artifact(state, manifest=manifest, source_id="context", artifact_id="context", json_path="$.facts")
    dispatch = next(e for e in log.read_all() if e.type == "fanout.child.dispatched")
    source = ZfEvent(
        type="verify.child.completed", actor="verify-1", task_id="T-VERIFY", correlation_id="run-durable",
        payload=_durable_verification_payload(child, state_dir=state, verdict=verdict),
    )
    # Semantic submit admits the envelope before the worker event reaches the watcher.
    result = admit_runtime_call_result(runtime, source, mode="blocking", dispatch_correction=False)
    assert result.admitted
    admission = next(e for e in log.read_all() if e.type == "workflow.call.result.admitted")
    log.append(source)
    monkeypatch.setattr(runtime, "_now", lambda: runtime._event_epoch(dispatch) + 1380)
    monkeypatch.setattr(runtime, "_fanout_timeout_seconds", lambda *_args, **_kwargs: 0)
    return runtime, log, dispatch, source, admission, transport


@pytest.mark.parametrize("verdict", ["passed", "rejected"])
def test_idle_sweep_replays_admitted_reader_before_timing_out(tmp_path, monkeypatch, verdict):
    runtime, log, dispatch, source, admission, transport = _admitted_reader(tmp_path, monkeypatch, verdict)
    before = len(transport.sent)
    runtime._check_fanout_timeouts()
    runtime._check_fanout_timeouts()
    events = log.read_all()
    terminals = [e for e in events if e.type in {"fanout.child.completed", "fanout.child.failed"}]
    assert len(terminals) == 1
    terminal = terminals[0]
    assert terminal.type == ("fanout.child.completed" if verdict == "passed" else "fanout.child.failed")
    assert terminal.payload.get("semantic_verdict") == verdict
    assert terminal.payload["admitted_call_result_ref"]["ref"] == admission.payload["envelope_ref"]["ref"]
    assert len(transport.sent) == before
    assert not any(e.type == "fanout.timed_out" for e in events)


@pytest.mark.parametrize("guard", [
    "foreign_actor", "foreign_origin", "different_attempt", "different_role", "different_child",
    "different_operation", "different_run", "different_hash", "missing_source", "after_deadline",
])
def test_reader_timeout_rejects_unbound_or_late_admission(tmp_path, monkeypatch, guard):
    runtime, log, dispatch, source, admission, _ = _admitted_reader(tmp_path, monkeypatch, "passed")
    manifest = runtime._fanout_manifest(dispatch.payload["fanout_id"])
    events = log.read_all()
    receipt = next(e for e in events if e.id == admission.id)
    result = next(e for e in events if e.id == source.id)
    if guard == "foreign_actor":
        receipt.actor = "worker"
    elif guard == "foreign_origin":
        receipt.origin = ""
    elif guard == "different_attempt":
        receipt.payload["attempt_id"] = "stale"
    elif guard == "different_role":
        result.actor = "another"
    elif guard == "different_child":
        result.payload["child_id"] = "another"
    elif guard == "different_operation":
        result.payload["operation_id"] = "another"
    elif guard == "different_run":
        receipt.payload["workflow_run_id"] = "old"
    elif guard == "different_hash":
        receipt.payload["request_hash"] = "different"
    elif guard == "missing_source":
        events.remove(result)
    deadline = runtime._event_epoch(receipt) if guard == "after_deadline" else 0
    monkeypatch.setattr(runtime.event_log, "read_all", lambda: events)
    monkeypatch.setattr(runtime, "_maybe_update_reader_fanout", lambda e: pytest.fail("unbound projection"))
    assert not runtime._reader_result_preempts_timeout(manifest, dispatch, deadline=deadline, now=runtime._now())


def test_receipt_before_source_is_bounded_and_does_not_extend_deadline(tmp_path, monkeypatch):
    runtime, log, dispatch, source, admission, _ = _admitted_reader(tmp_path, monkeypatch, "passed")
    manifest = runtime._fanout_manifest(dispatch.payload["fanout_id"])
    tail = [e for e in log.read_all() if e.id != source.id]
    monkeypatch.setattr(runtime.event_log, "read_all", lambda: tail)
    now = runtime._event_epoch(admission) + 1
    monkeypatch.setattr(runtime, "_now", lambda: now)
    assert runtime._reader_result_preempts_timeout(manifest, dispatch, deadline=0, now=now - 5)
    assert not runtime._reader_result_preempts_timeout(manifest, dispatch, deadline=now, now=now)
    assert not runtime._reader_result_preempts_timeout(manifest, dispatch, deadline=0, now=now + 2400)
