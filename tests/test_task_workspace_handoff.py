"""A settled stage releases its process before the independent successor starts."""
from pathlib import Path
from contextlib import ExitStack, suppress

import pytest

from tests.test_role_lifecycle_runtime import _runtime
from zf.core.config.schema import RoleConfig, RoleLifecycleConfig
from zf.core.events import ZfEvent
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.core.task.schema import Task
from zf.runtime.environment_usage import EnvironmentInUse
from zf.runtime.task_pipeline_runtime import _activate_task_stage_binding, TaskPipelineWaiting


@pytest.mark.parametrize('condition', ['closed', 'open_turn', 'active_operation', 'other_task', 'residual_child', 'new_activity'])
def test_stage_handoff_releases_only_its_settled_predecessor(tmp_path, monkeypatch, condition):
    runtime, predecessor, transport = _runtime(tmp_path)
    successor = RoleConfig(name='verify', instance_id='verify-1', backend='claude-code',
                           lifecycle=RoleLifecycleConfig(mode='on_demand'))
    runtime.config.roles.append(successor)
    workspace = tmp_path / 'task-workspace'
    workspace.mkdir()
    registry = RoleSessionRegistry(runtime.state_dir / 'role_sessions.yaml', project_root=str(tmp_path))
    binding = registry.bind_task_stage_session(workflow_run_id='run', task_id='T1', stage='impl',
        rework_affinity_id='map:impl', role_instance=predecessor.instance_id,
        role_config_digest='impl-digest', workspace_generation=1, placement_epoch=1, backend='claude-code')
    registry.activate_task_stage_session(binding_key=binding['binding_key'], role_instance=predecessor.instance_id)
    registry.update_instance_meta(predecessor.instance_id, active_task_workspace=str(workspace), lifecycle_state='active')
    transport.alive.add(predecessor.instance_id)
    identity = {'operation_id': 'impl-1', 'role_instance': predecessor.instance_id,
                'workflow_run_id': 'run', 'task_id': 'T1', 'task_map_generation': 'map',
                'task_pipeline_stage': 'impl', 'task_stage_session_binding': binding['binding_key']}
    runtime.event_log.append(ZfEvent(type='workflow.operation.requested', payload=identity))
    if condition != 'active_operation':
        runtime.event_log.append(ZfEvent(type='workflow.call.result.admitted', payload={**identity, 'semantic_verdict': 'passed'}))
        runtime.event_log.append(ZfEvent(type='workflow.operation.settled', payload=identity))
    if condition != 'open_turn':
        runtime.event_log.append(ZfEvent(type='provider.turn.closed', actor=predecessor.instance_id,
                                        payload={'provider_status': 'completed'}))
    if condition == 'new_activity':
        runtime.event_log.append(ZfEvent(type='agent.tool.use', actor=predecessor.instance_id))
    def idle(path):
        if predecessor.instance_id in transport.alive or condition == 'residual_child':
            raise EnvironmentInUse('process holder')
    monkeypatch.setattr('zf.runtime.environment_usage.assert_workspace_idle', idle)
    args = dict(runtime=runtime, role=successor, task=Task(id='OTHER' if condition == 'other_task' else 'T1'),
        workflow_run_id='run', task_map_generation='map', stage='verify', workspace_generation=1,
        placement_epoch=2, role_config_digest='verify-digest', project_path=workspace, workspace_root=tmp_path)
    if condition == 'closed':
        _activate_task_stage_binding(**args)
        assert transport.terminated == [predecessor.instance_id]
        assert transport.spawned[-1][0] == successor.instance_id
        assert registry.task_stage_bindings()[binding['binding_key']]['session_id'] == binding['session_id']
    else:
        with pytest.raises(TaskPipelineWaiting):
            _activate_task_stage_binding(**args)
        assert not transport.spawned
        assert transport.terminated == ([predecessor.instance_id] if condition == 'residual_child' else [])


@pytest.mark.parametrize('condition', ['transferred', 'unknown_holder', 'unadmitted_writer',
                                      'stale_reader_binding', 'target_occupied',
                                      'wrong_generation', 'reader_exited', 'unknown_transport'])
def test_impl_slot_reuse_preserves_active_verify_in_prior_workspace(tmp_path, monkeypatch, condition):
    """A real reader lock on T1 must not consume T2's independent Impl slot."""
    from zf.runtime.environment_usage import environment_in_use

    runtime, writer, transport = _runtime(tmp_path)
    reader = RoleConfig(name='verify', instance_id='verify-1', backend='claude-code',
                        lifecycle=RoleLifecycleConfig(mode='on_demand'))
    runtime.config.roles.append(reader)
    prior, target = tmp_path / 'T1', tmp_path / 'T2'
    prior.mkdir()
    target.mkdir()
    registry = RoleSessionRegistry(runtime.state_dir / 'role_sessions.yaml', project_root=str(tmp_path))
    for role, stage in [(writer, 'impl'), (reader, 'verify')]:
        binding = registry.bind_task_stage_session(workflow_run_id='run', task_id='T1', stage=stage,
            rework_affinity_id='map:' + stage, role_instance=role.instance_id,
            role_config_digest=stage, workspace_generation=1, placement_epoch=1, backend='claude-code')
        registry.activate_task_stage_session(binding_key=binding['binding_key'], role_instance=role.instance_id)
        registry.update_instance_meta(role.instance_id, active_task_workspace=str(prior),
                                      lifecycle_state='active' if stage == 'verify' else 'suspended')
        identity = {'operation_id': stage + '-1', 'role_instance': role.instance_id,
                    'workflow_run_id': 'run', 'task_id': 'T1', 'task_map_generation': 'map',
                    'operation_generation': 1, 'workspace_generation': 1,
                    'task_pipeline_stage': stage, 'task_stage_session_binding': binding['binding_key']}
        if stage == 'verify' and condition == 'unknown_holder':
            continue
        if stage == 'verify' and condition == 'stale_reader_binding':
            identity['task_stage_session_binding'] = 'stale'
        if stage == 'verify' and condition == 'wrong_generation':
            identity['workspace_generation'] = 2
        runtime.event_log.append(ZfEvent(type='workflow.operation.requested', payload=identity))
        runtime.event_log.append(ZfEvent(type='workflow.operation.started', payload=identity))
        if stage == 'impl':
            if condition != 'unadmitted_writer':
                runtime.event_log.append(ZfEvent(type='workflow.call.result.admitted',
                    payload={**identity, 'semantic_verdict': 'passed'}))
            runtime.event_log.append(ZfEvent(type='workflow.operation.settled', payload=identity))
            runtime.event_log.append(ZfEvent(type='provider.turn.closed', actor=role.instance_id))
    if condition != 'reader_exited':
        transport.alive.add(reader.instance_id)
    if condition == 'unknown_transport':
        original = transport.is_alive
        def unknown_reader(role_name):
            if role_name == reader.instance_id:
                raise RuntimeError('reader liveness unavailable')
            return original(role_name)
        monkeypatch.setattr(transport, 'is_alive', unknown_reader)
    with ExitStack() as holders:
        holders.enter_context(environment_in_use(prior))
        if condition == 'target_occupied':
            holders.enter_context(environment_in_use(target))
        args = dict(runtime=runtime, role=writer, task=Task(id='T2'),
            workflow_run_id='run', task_map_generation='map', stage='impl', workspace_generation=1,
            placement_epoch=2, role_config_digest='impl', project_path=target, workspace_root=tmp_path)
        if condition == 'transferred':
            _activate_task_stage_binding(**args)
            assert transport.spawned[-1][0] == writer.instance_id
            assert transport.spawned[-1][2] == target
        else:
            with pytest.raises(TaskPipelineWaiting):
                _activate_task_stage_binding(**args)
            assert not transport.spawned
        assert (reader.instance_id in transport.alive) == (condition != 'reader_exited')
        assert reader.instance_id not in transport.terminated


@pytest.mark.parametrize('transport_kind', ['tmux', 'codex-app-server'])
def test_task_browser_is_private_and_has_a_bounded_idle_lifetime(tmp_path, monkeypatch, transport_kind):
    """Reproduce two orphaned probe sessions holding a completed Impl workspace."""
    import os
    import tomllib

    from zf.runtime import provider_home_shared
    from zf.runtime.ledger_slimming import extract_role_env_from_argv

    project = tmp_path / 'app'
    project.mkdir()
    home = tmp_path / 'home'
    home.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('AGENT_BROWSER_SOCKET_DIR', str(home))
    monkeypatch.setenv('AGENT_BROWSER_IDLE_TIMEOUT_MS', '0')
    monkeypatch.setattr(provider_home_shared, '_default_codex_bootstrap', lambda _: True)
    runtime, worker, transport = _runtime(project)
    worker.backend = 'codex'
    worker.transport = transport_kind
    monkeypatch.setattr('zf.runtime.environment_usage.assert_workspace_idle', lambda path: None)
    directories = set()
    for task_id in ('T1', 'T2'):
        root = runtime.state_dir / 'workdirs' / 'tasks' / 'run' / task_id / 'g1'
        workspace = root / 'project'
        workspace.mkdir(parents=True)
        _activate_task_stage_binding(
            runtime=runtime, role=worker, task=Task(id=task_id), workflow_run_id='run',
            task_map_generation='map', stage='impl', workspace_generation=1, placement_epoch=1,
            role_config_digest='impl', project_path=workspace, workspace_root=root,
        )
        _, argv, cwd = transport.spawned[-1]
        assert cwd == workspace
        env = extract_role_env_from_argv(argv)
        assert env.get('AGENT_BROWSER_IDLE_TIMEOUT_MS') == '60000'
        socket = Path(env['AGENT_BROWSER_SOCKET_DIR'])
        assert socket not in directories and not socket.is_relative_to(project)
        assert socket.stat().st_mode & 0o777 == 0o700
        assert not list(socket.iterdir())
        directories.add(socket)
        if transport_kind == 'tmux':
            config = tomllib.loads('\n'.join(a for a in argv if a.startswith('shell_environment_policy.')))
            shell = config['shell_environment_policy']['set']
            for key in ('AGENT_BROWSER_SOCKET_DIR', 'AGENT_BROWSER_IDLE_TIMEOUT_MS'):
                assert f'{key}={shell[key]}' in argv and shell[key] == env[key]
        assert 'PATH' not in env
    assert len(directories) == len(transport.spawned) == 2
    assert os.environ['AGENT_BROWSER_SOCKET_DIR'] == str(home)
    assert os.environ['AGENT_BROWSER_IDLE_TIMEOUT_MS'] == '0'
    for directory in directories:
        directory.rmdir()


def test_unrelated_worker_launch_does_not_acquire_task_browser_environment(tmp_path, monkeypatch):
    monkeypatch.setattr("zf.runtime.spawn_coordinator._uuid_used_by_live_process", lambda _: False)
    monkeypatch.setenv("HOME", str(tmp_path))
    runtime, worker, transport = _runtime(tmp_path)
    runtime._ensure_role_active(worker, spawn_cwd=tmp_path)
    assert not any('AGENT_BROWSER_' in arg for arg in transport.spawned[-1][1])


def test_workspace_handoff_waits_for_all_probe_holders_and_retries(tmp_path, monkeypatch):
    monkeypatch.setattr("zf.runtime.spawn_coordinator._uuid_used_by_live_process", lambda _: False)
    monkeypatch.setenv("HOME", str(tmp_path))
    runtime, role, transport = _runtime(tmp_path)
    workspace = tmp_path / 'task-workspace'
    workspace.mkdir()
    holders = [3883452, 3885260]

    def idle(path):
        assert path == workspace
        if holders:
            raise EnvironmentInUse('busy', diagnostics={
                'resource_paths': [str(path)], 'holder_pids': holders,
                'holder_reasons': ['declared_resource'],
            })

    monkeypatch.setattr('zf.runtime.environment_usage.assert_workspace_idle', idle)
    args = dict(runtime=runtime, role=role, task=Task(id='T1'), workflow_run_id='run',
                task_map_generation='map', stage='verify', workspace_generation=1,
                placement_epoch=2, role_config_digest='verify', project_path=workspace,
                workspace_root=tmp_path)
    while holders:
        with pytest.raises(TaskPipelineWaiting) as waiting:
            _activate_task_stage_binding(**args)
        assert waiting.value.reason == 'waiting_for_worker_exit'
        assert 'check for lingering test processes' in waiting.value.detail
        assert str(workspace) not in waiting.value.detail
        assert not transport.spawned and not transport.terminated
        holders.pop()
    _activate_task_stage_binding(**args)
    assert len(transport.spawned) == 1
    assert not transport.terminated


@pytest.mark.host
def test_native_browser_daemons_expire_before_verify_activation(tmp_path, monkeypatch):
    """Opt in with ZF_TEST_AGENT_BROWSER_DAEMON=/absolute/path/to/agent-browser on Linux."""
    import os
    import subprocess
    import sys
    import time

    from zf.runtime import provider_home_shared
    from zf.runtime.environment_exec import resource_environment
    from zf.runtime.environment_usage import environment_lock_plan
    from zf.runtime.ledger_slimming import extract_role_env_from_argv

    binary = os.getenv('ZF_TEST_AGENT_BROWSER_DAEMON')
    if not binary or sys.platform != 'linux':
        pytest.skip('requires an explicitly selected Linux Agent Browser daemon')
    assert Path(binary).is_absolute() and os.access(binary, os.X_OK)
    home = tmp_path / 'home'
    home.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setattr(provider_home_shared, '_default_codex_bootstrap', lambda _: True)
    project = tmp_path / 'app'
    project.mkdir()
    runtime, writer, transport = _runtime(project)
    writer.backend = 'codex'
    reader = RoleConfig(name='verify', instance_id='verify-1', backend='codex',
                        lifecycle=RoleLifecycleConfig(mode='on_demand'))
    runtime.config.roles.append(reader)
    root = runtime.state_dir / 'workdirs' / 'tasks' / 'run' / 'T1' / 'g1'
    workspace = root / 'project'
    workspace.mkdir(parents=True)
    args = dict(runtime=runtime, task=Task(id='T1'), workflow_run_id='run', task_map_generation='map',
                workspace_generation=1, project_path=workspace, workspace_root=root)
    binding = _activate_task_stage_binding(**args, role=writer, stage='impl', placement_epoch=1,
                                           role_config_digest='impl')
    argv = transport.spawned[-1][1]
    env = extract_role_env_from_argv(argv)
    socket_dir = Path(env['AGENT_BROWSER_SOCKET_DIR'])
    assert socket_dir.is_dir() and not list(socket_dir.iterdir())
    assert env['AGENT_BROWSER_IDLE_TIMEOUT_MS'] == '60000'
    # Only the real idle daemons run. No live provider, network or page is needed.
    probe = {key: env[key] for key in ('AGENT_BROWSER_SOCKET_DIR', 'AGENT_BROWSER_IDLE_TIMEOUT_MS',
                                        'ZF_ROLE_INSTANCE', 'ZF_STATE_DIR')}
    probe.update(HOME=str(home), PATH=os.defpath, AGENT_BROWSER_NO_VERSION_CHECK='1',
                 AGENT_BROWSER_DAEMON='1', **resource_environment(environment_lock_plan(workspace)))
    started = time.monotonic()
    daemons = []
    try:
        for session in ('probe-a', 'probe-b'):
            daemons.append(subprocess.Popen([binary], cwd=workspace, stdin=subprocess.DEVNULL,
                                            env={**probe, 'AGENT_BROWSER_SESSION': session}))
        while time.monotonic() - started < 5 and sum(p.is_socket() for p in socket_dir.iterdir()) < 2:
            assert all(p.poll() is None for p in daemons)
            time.sleep(.05)
        assert sum(p.is_socket() for p in socket_dir.iterdir()) == 2
        identity = dict(operation_id='impl-1', role_instance=writer.instance_id, workflow_run_id='run',
                        task_id='T1', task_map_generation='map', workspace_generation=1,
                        task_pipeline_stage='impl', task_stage_session_binding=binding['binding_key'])
        for kind in ('workflow.operation.requested', 'workflow.call.result.admitted', 'workflow.operation.settled'):
            runtime.event_log.append(ZfEvent(type=kind, payload={**identity, 'semantic_verdict': 'passed'}))
        runtime.event_log.append(ZfEvent(type='provider.turn.closed', actor=writer.instance_id,
                                        payload={'provider_status': 'completed'}))
        verify = dict(args, role=reader, stage='verify', placement_epoch=2, role_config_digest='verify')
        with pytest.raises(TaskPipelineWaiting) as waiting:
            _activate_task_stage_binding(**verify)
        assert waiting.value.reason == 'waiting_for_worker_exit'
        assert transport.terminated == [writer.instance_id]
        assert all(p.poll() is None for p in daemons)
        for daemon in daemons:
            assert daemon.wait(timeout=max(1, started + 80 - time.monotonic())) == 0
        elapsed = time.monotonic() - started
        assert 59 <= elapsed <= 80
        _activate_task_stage_binding(**verify)
        assert [r for r, _, _ in transport.spawned] == [writer.instance_id, reader.instance_id]
        print(f'Two native browser daemons expired after {elapsed:.1f}s. Verify dispatched once.')
    finally:
        for daemon in daemons:
            if daemon.poll() is None:
                daemon.terminate()
                daemon.wait(timeout=5)
        for _, launch, _ in transport.spawned:
            sockets = extract_role_env_from_argv(launch).get('AGENT_BROWSER_SOCKET_DIR')
            if sockets:
                with suppress(FileNotFoundError):
                    Path(sockets).rmdir()
