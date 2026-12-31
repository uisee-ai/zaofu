from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock
from types import SimpleNamespace
import json
import os
import subprocess
import sys
import time

import pytest

from zf.core.events import EventLog, EventWriter
from zf.runtime import workflow_runtime_start as runtime
from zf.runtime.workflow_runtime_start import ensure_project_runtime


@pytest.fixture(autouse=True)
def isolated_subprocess_module(monkeypatch):
    # Patching the shared stdlib module mutates subprocess for every thread.
    monkeypatch.setattr(runtime, 'subprocess', SimpleNamespace(
        Popen=subprocess.Popen, DEVNULL=subprocess.DEVNULL, STDOUT=subprocess.STDOUT,
    ))


def _context(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    state = root / ".custom-state"
    state.mkdir()
    return root, state, EventWriter(EventLog(state / "events.jsonl"))


def test_existing_runtime_is_reused_without_spawning(tmp_path, monkeypatch):
    root, state, writer = _context(tmp_path)
    spawn = Mock(side_effect=AssertionError("must not spawn"))
    monkeypatch.setattr(runtime, "_ready_owner", lambda _: 777)
    monkeypatch.setattr(runtime.subprocess, "Popen", spawn)
    result = ensure_project_runtime(project_root=root, state_dir=state, writer=writer)
    assert result == {"ok": True, "status": "running", "pid": 777, "launched": False}
    assert writer.event_log.read_all() == []


def test_launch_is_detached_project_scoped_and_waits_for_readiness(tmp_path, monkeypatch):
    root, state, writer = _context(tmp_path)
    monkeypatch.setenv("ZF_WORKFLOW_ACTION_TOKEN", "operator-only")
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "web-only")
    monkeypatch.setenv("ZF_PROJECT_ROOT", "/outer/project")
    monkeypatch.setenv("ZF_STATE_DIR", "/outer/project/.runtime")
    monkeypatch.setenv("ZF_TMUX_SESSION", "outer-session")
    monkeypatch.setattr(runtime, "_ready_owner", Mock(side_effect=[0, 0, 777]))
    monkeypatch.setattr(runtime, "_runtime_owner", lambda _: {})
    monkeypatch.setattr(runtime, "_process_identity", lambda _: "birth-777")
    child = Mock(pid=777, poll=Mock(return_value=None))
    spawn = Mock(return_value=child)
    monkeypatch.setattr(runtime.subprocess, "Popen", spawn)
    result = ensure_project_runtime(project_root=root, state_dir=state, writer=writer)
    assert result["ok"] and result["launched"]
    kwargs = spawn.call_args.kwargs
    assert kwargs["cwd"] == root
    assert kwargs["start_new_session"] is True
    assert kwargs["stdin"] == runtime.subprocess.DEVNULL
    assert "ZF_WORKFLOW_ACTION_TOKEN" not in kwargs["env"]
    assert "ZF_WEB_ACTION_TOKEN" not in kwargs["env"]
    assert kwargs["env"]["ZF_PROJECT_ROOT"] == str(root)
    assert kwargs["env"]["ZF_STATE_DIR"] == str(state)
    assert "ZF_TMUX_SESSION" not in kwargs["env"]
    assert spawn.call_args.args[0][-1] == "start"
    assert Path(result["log_ref"]).stat().st_mode & 0o777 == 0o600
    assert [e.type for e in writer.event_log.read_all()] == ["runtime.start.requested"]


@pytest.mark.parametrize("exit_code, expected_status", [(3, "failed"), (None, "starting")])
def test_failed_or_slow_start_does_not_report_running(tmp_path, monkeypatch, exit_code, expected_status):
    root, state, writer = _context(tmp_path)
    monkeypatch.setattr(runtime, "_ready_owner", lambda _: 0)
    monkeypatch.setattr(runtime, "_runtime_owner", lambda _: {})
    monkeypatch.setattr(runtime, "_process_identity", lambda _: "birth")
    monkeypatch.setattr(runtime.subprocess, "Popen", Mock(return_value=Mock(pid=777, poll=Mock(return_value=exit_code))))
    result = ensure_project_runtime(project_root=root, state_dir=state, writer=writer, timeout_seconds=0)
    assert result["ok"] is False
    assert result["status"] == expected_status
    assert writer.event_log.read_all()[-1].payload.get("exit_code") == exit_code
    assert writer.event_log.read_all()[-1].type == (
        "runtime.start.failed" if exit_code is not None else "runtime.start.requested"
    )


def test_slow_start_keeps_accepted_submission_pending(tmp_path, workflow_runtime_launcher):
    from tests.test_web_workflow_proposals import _write_config

    path = tmp_path / "zf.yaml"
    _write_config(path)
    workflow_runtime_launcher.return_value = {
        "ok": False, "status": "starting", "pid": 777, "launched": True,
        "reason": "project runtime is still starting", "log_ref": "startup.log",
    }
    accepted = {"ok": True, "status": "accepted", "workflow_invoke_event_id": "invoke-one",
                "workflow_invoke_status": "pending_consumer"}
    result = runtime.ensure_submitted_workflow_runtime(accepted, config_path=path)
    assert result["ok"] is True
    assert result["status"] == "accepted"
    assert result["_status_code"] == 202
    assert result["workflow_invoke_event_id"] == "invoke-one"
    assert result["workflow_invoke_status"] == "pending_consumer"
    assert result["runtime_start"]["status"] == "starting"
    assert not result.get("blockers")
    assert "ready" not in result["next_action"]


@pytest.mark.parametrize("web_restart", [False, True])
def test_web_start_exits_after_202_and_retries_only_original_approval(tmp_path, monkeypatch, web_restart):
    from fastapi.testclient import TestClient
    from tests.test_web_workflow_proposals import _action_body, _client
    from zf.web.server import create_app

    client, state = _client(tmp_path, monkeypatch)
    events = EventLog(state / "events.jsonl")
    base = "/api/projects/default/"
    path = base + "workflow-requests/REQ-LATE"

    def action(name, key, payload):
        headers = {"x-zf-web-token": "test-token", "x-idempotency-key": key}
        return client.post(base + "actions/" + name, headers=headers, json=_action_body(key, payload))

    prepared = action("workflow-request", "prepare", {
        "request_id": "REQ-LATE", "kind": "issue", "backend": "mock", "allow_missing_env": True,
        "objective": "Fix checkout expiry and add a regression test",
        "acceptance": ["Checkout remains valid for an active session."],
    }).json()
    approval = {k: prepared[k] for k in ("request_id", "proposal_digest", "proposal_ref", "intake_ref")}
    approval.update(kind="issue", allow_missing_env=True)
    # Hold the real detached process until the HTTP handler and its EventLog have closed.
    children = []

    def launch(argv, **kwargs):
        assert argv[-1] == "start"
        script = "import time, pathlib\nwhile not pathlib.Path('release').exists(): time.sleep(.02)\nraise SystemExit(1)"
        child = subprocess.Popen([sys.executable, "-c", script], **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(runtime, "ensure_project_runtime", ensure_project_runtime)
    monkeypatch.setattr(runtime.subprocess, "Popen", launch)
    if web_restart:
        # Simulate the Web process losing its observer before the child exits.
        monkeypatch.setattr(runtime, "threading", SimpleNamespace(Thread=Mock()))
    try:
        submitted = action("workflow-submit", "approve", approval)
        assert submitted.status_code == 202, submitted.text
        assert submitted.json()["runtime_start"]["status"] == "starting"
        assert not client.get(path).json()["lifecycle"]["runtime_start_failed"]
    finally:
        (tmp_path / "release").touch()
        for child in children:
            assert child.wait(timeout=5) == 1
    start, = [e for e in events.read_all() if e.type == "runtime.start.requested"]
    assert start.causation_id == submitted.json()["workflow_invoke_event_id"]
    if web_restart:
        client = TestClient(create_app(state, config=runtime.load_config(tmp_path / "zf.yaml"), project_root=tmp_path))
        assert not client.get(path).json()["lifecycle"]["runtime_start_failed"]
        with monkeypatch.context() as lost:
            lost.setattr(runtime, "_process_identity", lambda pid: "reused")
            lost.setattr(runtime, "_runtime_owner", lambda _: {"owner_pid": 321})
            assert not client.get(path).json()["lifecycle"]["runtime_start_failed"]
        monkeypatch.setattr(runtime, "_process_identity", lambda pid: "reused")
        recovery_id = start.id
    else:
        deadline = time.monotonic() + 3
        while not any(e.type == "runtime.start.failed" for e in events.read_all()) and time.monotonic() < deadline:
            time.sleep(.03)
        failure, = [e for e in events.read_all() if e.type == "runtime.start.failed"]
        assert failure.causation_id == start.causation_id
        assert failure.payload["start_event_id"] == start.id
        assert "exit_code=1" in failure.payload["reason"]
        assert failure.payload["exit_code"] == 1
        recovery_id = failure.id
    before = events.read_all()
    lifecycle = client.get(path).json()["lifecycle"]
    assert lifecycle["runtime_start_failed"] and lifecycle["submitted"] and not lifecycle["run_started"]
    assert lifecycle["runtime_start_failure_event_id"] == ("" if web_restart else recovery_id)
    assert lifecycle["runtime_start_recovery_event_id"] == (recovery_id if web_restart else "")
    assert lifecycle["runtime_start_exit_code"] == (None if web_restart else 1)
    assert before == events.read_all()
    retry = Mock(return_value=Mock(pid=777, poll=Mock(return_value=None)))
    monkeypatch.setattr(runtime.subprocess, "Popen", retry)
    monkeypatch.setattr(runtime, "_ready_owner", lambda _: 777 if retry.called else 0)
    key = "web-recover-" + recovery_id
    restarted = action("workflow-submit", key, approval)
    assert restarted.status_code == 202, restarted.text
    assert restarted.json()["workflow_invoke_event_id"] == start.causation_id
    assert not client.get(path).json()["lifecycle"]["runtime_start_failed"]
    assert action("workflow-submit", key, approval).json()["idempotency"]["status"] == "replayed"
    retry.assert_called_once()
    kinds = [e.type for e in events.read_all()]
    assert kinds.count("workflow.request.approved") == kinds.count("workflow.invoke.requested") == 1
    assert kinds.count("runtime.start.requested") == 2
    assert kinds.count("runtime.start.failed") == int(not web_restart)


@pytest.mark.parametrize("outcome", ["ready_then_idle", "replaced", "consumed"])
def test_late_observer_does_not_fail_a_resolved_launch(tmp_path, monkeypatch, outcome):
    root, state, writer = _context(tmp_path)
    monitor = Mock()
    monkeypatch.setattr(runtime, "threading", SimpleNamespace(Thread=monitor))
    child = Mock(pid=os.getpid(), poll=Mock(return_value=None))
    monkeypatch.setattr(runtime.subprocess, "Popen", Mock(return_value=child))
    args = dict(project_root=root, state_dir=state, writer=writer, timeout_seconds=0, causation_id="invoke")
    assert ensure_project_runtime(**args)["status"] == "starting"
    start, = writer.event_log.read_all()
    captured = monitor.call_args.kwargs
    child.poll.return_value = 1
    if outcome == "ready_then_idle":
        processes = state / "processes"
        guard = {"owner_pid": child.pid, "epoch": "current"}
        (processes / "watcher.pid.json").write_text(json.dumps(guard))
        runtime.mark_runtime_ready(state)
        (processes / "runtime-ready.json").unlink()
        monkeypatch.setattr(runtime, "_process_identity", lambda _: "")
        assert not runtime.orphaned_start_event_id(state, start, writer.event_log.read_all())
    elif outcome == "replaced":
        monkeypatch.setattr(runtime, "_process_identity", lambda _: "new-process")
        child.poll.return_value = None
        assert ensure_project_runtime(**args)["launched"]
        child.poll.return_value = 1
        assert not runtime.orphaned_start_event_id(state, start, writer.event_log.read_all())
    else:
        writer.emit("workflow.invoke.accepted", actor="kernel", payload={"source_event_id": "invoke"})
    captured["target"](*captured["args"])
    assert not any(e.type == "runtime.start.failed" for e in writer.event_log.read_all())


def test_concurrent_requests_share_one_launcher(tmp_path, monkeypatch):
    root, state, writer = _context(tmp_path)
    ready = []
    def spawn(*args, **kwargs):
        ready.append(777)
        return Mock(pid=777, poll=Mock(return_value=None))
    launch = Mock(side_effect=spawn)
    monkeypatch.setattr(runtime, "_ready_owner", lambda _: ready[0] if ready else 0)
    monkeypatch.setattr(runtime, "_runtime_owner", lambda _: {})
    monkeypatch.setattr(runtime, "_process_identity", lambda _: "birth")
    monkeypatch.setattr(runtime.subprocess, "Popen", launch)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: ensure_project_runtime(project_root=root, state_dir=state, writer=writer), range(4)))
    assert all(r["ok"] for r in results)
    assert launch.call_count == 1


def test_retry_waits_for_existing_start_and_does_not_duplicate(tmp_path, monkeypatch):
    root, state, writer = _context(tmp_path)
    record = state / "processes" / "workflow-runtime-start.json"
    record.parent.mkdir()
    record.write_text(json.dumps({"pid": 777, "process_identity": "birth"}))
    monkeypatch.setattr(runtime, "_ready_owner", Mock(side_effect=[0, 777]))
    monkeypatch.setattr(runtime, "_runtime_owner", lambda _: {})
    monkeypatch.setattr(runtime, "_process_identity", lambda _: "birth")
    spawn = Mock(side_effect=AssertionError("existing startup must be reused"))
    monkeypatch.setattr(runtime.subprocess, "Popen", spawn)
    result = ensure_project_runtime(project_root=root, state_dir=state, writer=writer)
    assert result["ok"] and not result["launched"]


def test_readiness_is_bound_to_the_live_watcher_epoch(tmp_path, monkeypatch):
    _, state, _ = _context(tmp_path)
    processes = state / "processes"
    processes.mkdir()
    guard = {"owner_pid": os.getpid(), "epoch": "current"}
    (processes / "watcher.pid.json").write_text(json.dumps(guard))
    monkeypatch.setattr(runtime, "_runtime_owner", lambda _: guard)
    (processes / "runtime-ready.json").write_text(json.dumps({**guard, "epoch": "stale"}))
    assert runtime._ready_owner(state) == 0
    runtime.mark_runtime_ready(state)
    assert runtime._ready_owner(state) == os.getpid()


def test_rejected_submit_never_starts_runtime(tmp_path, workflow_runtime_launcher):
    result = {"status": "STOP", "blockers": [{"kind": "invalid_source"}]}
    assert runtime.ensure_submitted_workflow_runtime(result, config_path=tmp_path / "missing.yaml") == result
    workflow_runtime_launcher.assert_not_called()


def test_failed_start_preserves_proposal_for_retry_without_duplicate_invoke(
    tmp_path, monkeypatch, capsys, workflow_runtime_launcher,
):
    from tests.e2e.test_light_dual_entry_mock_e2e import _setup
    from zf.cli.main import main
    from zf.runtime.workflow_start import WorkflowStartService

    service, task, _ = _setup(tmp_path, "kanban")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZF_WORKFLOW_ACTION_TOKEN", "retry-test-only")
    start = WorkflowStartService(service.state_dir, service.config, project_root=tmp_path)
    route = next(r for r in start.routes(task_id=task.id)["routes"] if r.get("entry_class") == "light_adapter")
    proposed = start.propose(service.writer, {
        "task_id": task.id, "route_id": route["route_id"], "objective": task.contract.behavior,
        "parameters": {"target_root": str(tmp_path)},
    }, actor="operator", origin="cli")
    assert proposed["ok"], proposed
    workflow_runtime_launcher.assert_not_called()
    workflow_runtime_launcher.side_effect = [
        {"ok": False, "status": "failed", "reason": "tmux unavailable", "log_ref": "startup.log"},
        {"ok": True, "status": "running", "pid": 123, "launched": True},
    ]
    args = ["workflow", "start", "--apply", "--proposal-event-id", proposed["proposal_event_id"],
            "--authorization-ref", "operator:test", "--authorization-token", "retry-test-only", "--format", "json"]
    assert main(args) != 0
    failed = json.loads(capsys.readouterr().out)
    assert failed["runtime_start"]["status"] == "failed"
    assert failed["ok"] is False
    tampered = {**proposed["payload"], "parameters": {**proposed["payload"]["parameters"], "target_root": "/different"}}
    assert start.preview(tampered, require_bindings=True)["ok"] is False
    assert main(args) == 0
    retried = json.loads(capsys.readouterr().out)
    assert retried["runtime_start"]["status"] == "running"
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "already_resolved"
    assert workflow_runtime_launcher.call_count == 2
    assert sum(e.type == "workflow.invoke.requested" for e in service.writer.event_log.read_all()) == 1


def test_cold_start_declares_resources_before_detaching(tmp_path, monkeypatch):
    from zf.runtime.environment_resources import read_resource_paths
    root, state, writer = _context(tmp_path)
    (root / "zf.yaml").write_text(
        'version: "1.0"\nproject: {name: demo, state_dir: .custom-state}\n'
        'runtime:\n  workdirs:\n    enabled: true\n    provision_paths: [deps]\n    copy_paths: [seed]\n'
    )
    monkeypatch.chdir(root)
    monkeypatch.setattr(runtime, "_ready_owner", Mock(side_effect=[0, 123]))
    monkeypatch.setattr(runtime, "_process_identity", lambda _: "runtime")

    def launch(*args, **kwargs):
        assert read_resource_paths(root) == ["deps", "seed"]
        return Mock(pid=123)

    monkeypatch.setattr(runtime.subprocess, "Popen", launch)
    result = ensure_project_runtime(project_root=root, state_dir=state, writer=writer)
    assert result["ok"], result


@pytest.fixture
def cold_pool(tmp_path, monkeypatch):
    import sys
    from zf.web import codex_app_server_pool as pools
    from zf.web.codex_rpc_mux import CodexSharedServerKey

    root, state, writer = _context(tmp_path)
    (root / "zf.yaml").write_text(
        'version: "1.0"\nproject: {name: demo, state_dir: .custom-state}\n'
        'runtime:\n  workdirs:\n    enabled: true\n    provision_paths: [deps]\n'
    )
    pool = pools.CodexAppServerPool()
    monkeypatch.setattr(pools, 'CODEX_APP_SERVER_POOL', pool)
    spawn = Mock(return_value=Mock(pid=123))
    monkeypatch.setattr(runtime.subprocess, 'Popen', spawn)
    monkeypatch.setattr(runtime, '_ready_owner', lambda _: 123 if spawn.called else 0)
    monkeypatch.setattr(runtime, '_process_identity', lambda _: 'runtime')

    def acquire(directory):
        echo = """import sys,json
for line in sys.stdin:
    body=json.loads(line)
    if 'id' in body:
        print(json.dumps({'jsonrpc':'2.0','id':body['id'],'result':{}}),flush=True)
"""
        return pool.acquire(key=CodexSharedServerKey.build(binary_path=sys.executable, skill_root=directory),
                            args=[sys.executable, '-u', '-c', echo], cwd=directory, env=None, init_params={})

    def launch(timeout=1.5):
        return ensure_project_runtime(project_root=root, state_dir=state, writer=writer,
                                      causation_id='invoke-original', timeout_seconds=timeout)
    try:
        yield root, writer, spawn, pool, acquire, launch
    finally:
        pool.shutdown_all()


def test_start_reclaims_only_the_blocking_idle_pool_child(cold_pool):
    root, writer, spawn, pool, acquire, launch = cold_pool
    sibling = acquire(root.parent)
    sibling.release_handle()
    idle = acquire(root)
    idle.release_handle()
    assert launch()['ok']
    assert sibling.is_alive() and not idle.is_alive()
    assert launch()['ok']
    spawn.assert_called_once()
    events = writer.event_log.read_all()
    assert [(e.type, e.causation_id) for e in events] == [('runtime.start.requested', 'invoke-original')]
    assert events[0].payload['environment_retries'] == 1


@pytest.mark.parametrize('bound', [True, False])
def test_active_handles_and_threads_remain_fenced_on_timeout(cold_pool, bound):
    root, writer, spawn, pool, acquire, launch = cold_pool
    active = acquire(root)
    if bound:
        pool.bind_thread('busy', active)
        active.release_handle()
    failed = launch(0.01)
    assert not failed['ok'] and active.is_alive()
    spawn.assert_not_called()
    assert failed['failure_class'] == 'environment_resource_busy'
    assert failed['holder_pids'] == [active.process.pid]
    assert failed['resource_paths'] == [str(root)]
    failure = writer.event_log.read_all()[-1]
    assert failure.causation_id == 'invoke-original'
    assert failure.payload['holder_pids'] == failed['holder_pids']
    if bound:
        pool.unbind_thread('busy', active)
    else:
        active.release_handle()
    assert launch()['ok']
    spawn.assert_called_once()


def test_transient_external_holder_is_retried_without_terminating_it(cold_pool, monkeypatch):
    from zf.runtime import environment_resources

    root, writer, spawn, _, _, launch = cold_pool
    with subprocess.Popen(['cat'], cwd=root, stdin=subprocess.PIPE) as proc:
        def release(_):
            assert proc.poll() is None
            proc.communicate(timeout=3)
            assert proc.returncode == 0

        monkeypatch.setattr(environment_resources, 'time', SimpleNamespace(
            sleep=release, monotonic=runtime.time.monotonic,
        ), raising=False)
        result = launch()
    assert result['ok'], result
    spawn.assert_called_once()
    assert writer.event_log.read_all()[0].payload['environment_retries'] == 1


def test_registration_retry_rejects_config_drift(cold_pool, monkeypatch):
    root, writer, spawn, _, _, launch = cold_pool
    config = root / "zf.yaml"

    def change_config(*args, **kwargs):
        config.write_text(config.read_text().replace("[deps]", "[new-path]"))
        return 1

    monkeypatch.setattr(runtime, "register_with_recovery", change_config)
    result = launch()
    assert not result["ok"] and "configuration changed" in result["reason"]
    spawn.assert_not_called()
    assert [e.type for e in writer.event_log.read_all()] == ["runtime.start.failed"]


def test_registration_retry_adopts_a_watcher_that_started_while_waiting(cold_pool, monkeypatch):
    _, writer, spawn, _, _, launch = cold_pool
    monkeypatch.setattr(runtime, "register_with_recovery", lambda *a, **kw: 1)
    monkeypatch.setattr(runtime, "_runtime_owner", Mock(side_effect=[{}, {"owner_pid": 314}]))
    result = launch()
    assert result["status"] == "starting" and result["pid"] == 314
    assert result["environment_retries"] == 1
    spawn.assert_not_called()
    assert not writer.event_log.read_all()


def test_handoff_keeps_live_bound_thread_but_evicts_a_dead_process(cold_pool):
    root, _, _, pool, acquire, _ = cold_pool
    bound = acquire(root)
    pool.bind_thread("busy", bound)
    bound.release_handle()
    assert pool.reap_idle(project_root=root) == 0
    assert bound.is_alive()
    bound.close()
    assert pool.reap_idle(project_root=root) == 1
    assert pool.stats()["active_threads"] == 0
