"""A sibling's newer dispatch cannot strand a live Reader's recovery."""
from types import SimpleNamespace

import pytest

from tests.test_reader_fanout_runtime import _durable_reader_state
from zf.core.events import ZfEvent
from zf.core.task.schema import Task
from zf.runtime.workflow_operation import load_workflow_operation


def _stuck_reader(tmp_path, monkeypatch, *, spawn_fails=False, retry=False):
    state, log, transport, runtime, config, _child = _durable_reader_state(tmp_path)
    role = config.roles[0]
    dispatch = next(e for e in log.read_all() if e.type == 'fanout.child.dispatched')
    identity = dispatch.payload
    op = load_workflow_operation(log, identity['operation_id'])
    task_id = op['task_id']
    runtime.task_store.add(Task(id=task_id, title='candidate anchor', status='in_progress',
                                assigned_to=role.instance_id, active_dispatch_id='sibling-attempt'))
    runtime.event_writer.emit('run.started', payload={'workflow_run_id': 'run-durable'})
    if retry:
        # Native retry carrier: TaskAttempt is renewed; immutable Reader call stays nested.
        retried = {**identity, 'run_id':'reader-transport-retry',
                   'dispatch_id':'reader-transport-retry', 'attempt_id':'ta-transport-retry',
                   'retry_of_run_id':identity['run_id'], 'attempt':2}
        retried.pop('request_hash', None)
        dispatch = runtime.event_writer.append(ZfEvent(type='fanout.child.dispatched',
            actor='zf-cli', origin='kernel', task_id=task_id, correlation_id='run-durable',
            payload=retried))
        identity = dispatch.payload
        assert identity['payload']['attempt_id'] == op['active_attempt_id']
    runtime.event_writer.append(ZfEvent(type='fanout.child.dispatched', actor='zf-cli', origin='kernel',
        task_id=task_id, correlation_id='run-durable', payload={**identity,
        'child_id':'sibling', 'role_instance':'verify-2', 'run_id':'sibling-attempt',
        'attempt_id':'sibling-attempt', 'dispatch_id':'sibling-attempt', 'operation_id':'sibling-op'}))
    runtime.event_writer.append(ZfEvent(type='workflow.operation.started', actor='zf-cli', origin='kernel',
        task_id=task_id, payload={'task_id':task_id, 'role_instance':'verify-2',
        'operation_id':'sibling-op','attempt_id':'sibling-attempt','dispatch_id':'sibling-attempt'}))
    alive = [True]
    stopped = []
    def stop(name):
        stopped.append(name)
        alive[0] = False
    def spawn(_role, **kwargs):
        if spawn_fails:
            raise RuntimeError('mock provider unavailable')
        alive[0] = True
    monkeypatch.setattr(transport, 'terminate', stop, raising=False)
    monkeypatch.setattr(transport, 'is_alive', lambda name: alive[0])
    monkeypatch.setattr(runtime, '_get_spawn_coordinator', lambda: SimpleNamespace(spawn=spawn))
    monkeypatch.setattr(runtime, '_wait_role_ready', lambda role: True)
    return runtime, log, role, dispatch, op, stopped


@pytest.mark.parametrize('retry', [False, True])
def test_silent_reader_resumes_own_operation_with_newer_sibling(tmp_path, monkeypatch, retry):
    runtime, log, role, dispatch, op, stopped = _stuck_reader(tmp_path, monkeypatch, retry=retry)
    result = runtime._report_stuck_worker(role, source='heartbeat_sweep', heartbeat_age_s=3000)
    assert result.action == 'respawn'
    assert stopped == [role.instance_id]
    signal = next(e for e in log.read_all() if e.type == 'worker.stuck')
    assert signal.causation_id == dispatch.id
    assert signal.payload['dispatch_id'] == dispatch.payload['run_id']
    assert signal.payload['operation_id'] == op['operation_id']
    assert signal.payload['attempt_id'] == op['active_attempt_id']
    assert signal.payload['workflow_run_id'] == op['workflow_run_id']
    recovered = next(e for e in log.read_all() if e.type == 'worker.recovery.injected')
    assert recovered.payload['recovered_dispatch_event_id'] == dispatch.id
    assert recovered.payload['operation_id'] == op['operation_id']
    after = load_workflow_operation(log, op['operation_id'])
    assert after['status'] == 'running'
    for key in ('request_hash','active_attempt_id','request_ref'):
        assert after[key] == op[key]
    assert not any(e.type in {'task.requeued','task.done','verify.child.completed'} for e in log.read_all())
    assert runtime.task_store.get(op['task_id']).active_dispatch_id == 'sibling-attempt'


@pytest.mark.parametrize('guard', ['paused','settled','wrong_hash','circuit','terminal_fanout'])
def test_reader_stuck_preserves_lifecycle_fences(tmp_path, monkeypatch, guard):
    runtime, log, role, dispatch, op, stopped = _stuck_reader(tmp_path, monkeypatch)
    if guard == 'paused':
        runtime.event_writer.emit('run.paused', payload={'workflow_run_id':'run-durable'})
    elif guard == 'terminal_fanout':
        runtime.event_writer.emit('fanout.aggregate.completed', payload={
            'fanout_id':dispatch.payload['fanout_id'], 'status':'failed'})
    elif guard == 'settled':
        runtime.event_writer.emit('workflow.operation.settled', payload={
            'operation_id':op['operation_id'], 'status':'completed'})
    elif guard == 'wrong_hash':
        original = runtime._active_fanout_child_for_instance(role.instance_id)
        monkeypatch.setattr(runtime, '_active_fanout_child_for_instance', lambda name: {**original,'request_hash':'wrong'})
    else:
        runtime._respawn_success_circuit_opened.add(role.instance_id)
    runtime._report_stuck_worker(role, source='heartbeat_sweep', heartbeat_age_s=3000)
    assert not stopped
    assert not any(e.type == 'task.requeued' for e in log.read_all())


@pytest.mark.parametrize('retry', [False, True])
def test_reader_respawn_failure_is_bound_to_own_operation(tmp_path, monkeypatch, retry):
    runtime, log, role, dispatch, op, stopped = _stuck_reader(tmp_path, monkeypatch, spawn_fails=True, retry=retry)
    result = runtime._report_stuck_worker(role, source='heartbeat_sweep', heartbeat_age_s=3000)
    assert result.action == 'respawn_failed'
    failed = next(e for e in log.read_all() if e.type == 'worker.respawn.failed')
    assert failed.payload['operation_id'] == op['operation_id']
    assert failed.payload['dispatch_id'] == dispatch.payload['run_id']
    assert failed.payload['attempt_id'] == op['active_attempt_id']
    assert load_workflow_operation(log, op['operation_id'])['status'] == 'running'


@pytest.mark.parametrize('field', ['request_hash','attempt_id','workflow_run_id'])
def test_retry_cannot_replace_immutable_reader_identity(tmp_path, monkeypatch, field):
    runtime, log, role, dispatch, op, stopped = _stuck_reader(tmp_path, monkeypatch, retry=True)
    bad = {**dispatch.payload, 'payload':{**dispatch.payload['payload'], field:'foreign'}}
    runtime.event_writer.append(ZfEvent(type='fanout.child.dispatched', actor='zf-cli',
        origin='kernel', task_id=op['task_id'], correlation_id=op['workflow_run_id'], payload=bad))
    runtime._report_stuck_worker(role, source='heartbeat_sweep', heartbeat_age_s=3000)
    assert not stopped
    assert not any(e.type == 'task.requeued' for e in log.read_all())


def _heartbeat_probe(runtime, role, monkeypatch):
    from zf.runtime.heartbeat_sweep import HeartbeatSweepResult

    probes, recoveries = [], []
    result = HeartbeatSweepResult(stuck_instances=[role.instance_id], examined={role.instance_id: 646})
    monkeypatch.setattr("zf.runtime.heartbeat_sweep.sweep_heartbeats", lambda **kw: result)
    monkeypatch.setattr(runtime, "_heartbeat_current_task_still_owned", lambda *_: True)
    monkeypatch.setattr(runtime, "_emit_provider_turn_probe", lambda **kw: probes.append(kw["turn"]))
    monkeypatch.setattr(runtime, "_report_stuck_worker", lambda *a, **kw: recoveries.append(kw["source"]))
    monkeypatch.setattr("zf.runtime.liveness_guards.should_exempt_stuck_for_active_work",
                        lambda *_: (False, ""))
    runtime._run_heartbeat_sweep()
    return probes, recoveries


@pytest.mark.parametrize("status", ["todo", "in_progress"])
@pytest.mark.parametrize("retry", [True, False])
def test_sweep_uses_reader_operation_turn_for_shared_prd(tmp_path, monkeypatch, status, retry):
    runtime, _, role, dispatch, op, _ = _stuck_reader(tmp_path, monkeypatch, retry=retry)
    role.backend = "antigravity"
    runtime.task_store.update(op["task_id"], status=status)
    probes, recoveries = _heartbeat_probe(runtime, role, monkeypatch)
    assert not recoveries
    assert [p["turn_id"] for p in probes] == [dispatch.payload["run_id"]]
    assert probes[0]["started_at"] == dispatch.ts
    assert probes[0]["provider"] == "antigravity"


@pytest.mark.parametrize("guard", ["wrong_hash", "terminal", "paused", "expired", "codex", "future", "invalid"])
def test_reader_heartbeat_grace_is_bound_and_finite(tmp_path, monkeypatch, guard):
    runtime, _, role, dispatch, op, _ = _stuck_reader(tmp_path, monkeypatch)
    role.backend = "codex" if guard == "codex" else "antigravity"
    runtime.task_store.update(op["task_id"], status="todo")
    if guard == "wrong_hash":
        current = runtime._active_fanout_child_for_instance(role.instance_id)
        monkeypatch.setattr(runtime, "_active_fanout_child_for_instance",
                            lambda _: {**current, "request_hash": "wrong"})
    elif guard == "terminal":
        runtime.event_writer.emit("workflow.operation.settled", payload={
            "operation_id": op["operation_id"], "status": "completed"})
    elif guard == "paused":
        runtime.event_writer.emit("run.paused", payload={"workflow_run_id": "run-durable"})
    elif guard in {"future", "invalid"}:
        from dataclasses import replace

        event = replace(dispatch, ts="2999-01-01T00:00:00Z" if guard == "future" else "bad-date")
        monkeypatch.setattr("zf.runtime.reader_stuck_recovery.live_reader_dispatch", lambda *_: event)
    elif guard == "expired":
        monkeypatch.setattr(runtime, "_provider_turn_stuck_grace_seconds", lambda _: 0)
    assert _heartbeat_probe(runtime, role, monkeypatch) == ([], ["heartbeat_sweep"])


def test_reader_heartbeat_preserves_native_codex_hooks(tmp_path, monkeypatch):
    runtime, _, role, _, op, _ = _stuck_reader(tmp_path, monkeypatch)
    runtime.task_store.update(op["task_id"], status="todo")
    role.backend = "codex"
    runtime.event_writer.append(ZfEvent(
        type="codex.hook.user_prompt_submit", actor=role.instance_id,
        payload={"session_id": "reader", "turn_id": "native-turn"},
    ))
    probes, recoveries = _heartbeat_probe(runtime, role, monkeypatch)
    assert [p["turn_id"] for p in probes] == ["native-turn"]
    assert not recoveries
