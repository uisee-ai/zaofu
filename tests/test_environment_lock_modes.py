"""Verify mixed dependency locks and contention diagnostics with native holders."""

import os
import subprocess
import sys

import pytest

from tests.test_environment_resources import shared_workspaces
from zf.runtime.environment_resources import register_environment_resources
from zf.runtime.environment_usage import environment_in_use, environment_mutation


def test_read_only_link_preserves_both_writer_fences(tmp_path):
    source, first, second = shared_workspaces(tmp_path)
    with environment_in_use(first):
        with environment_mutation(second, read_only_paths=['node_modules']):
            with pytest.raises(TimeoutError):
                with environment_mutation(source):
                    pytest.fail('the shared dependency must still reject a writer')
            with pytest.raises(RuntimeError):
                with environment_in_use(second):
                    pytest.fail('the workspace must remain exclusive')
    with environment_mutation(source):
        with pytest.raises(TimeoutError) as error:
            with environment_mutation(second, read_only_paths=['node_modules']):
                pytest.fail('a dependency installer is active')
        assert str(source / 'node_modules') in error.value.diagnostics['resource_paths']
        assert error.value.diagnostics['lock_path']


@pytest.mark.parametrize('alias', ['node_modules', 'node_modules/child'])
def test_writable_alias_prevents_shared_lock(tmp_path, alias):
    source, first, second = shared_workspaces(tmp_path)
    (source / 'node_modules' / 'child').mkdir()
    (second / 'other').symlink_to(source / alias)
    register_environment_resources(second, ['other'])
    with environment_in_use(first), pytest.raises(TimeoutError):
        with environment_mutation(second, read_only_paths=['node_modules']):
            pytest.fail('a writable alias must block reuse')


def test_cwd_holder_is_identified_without_reporting_open_files_or_environment(tmp_path):
    proc = subprocess.Popen([sys.executable, '-c', "print('ready',flush=True);input()"],
                            cwd=tmp_path, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            env={**os.environ,'TEST_SECRET':'do-not-report'}, text=True)
    try:
        assert proc.stdout.readline().strip() == 'ready'
        with pytest.raises(TimeoutError) as error:
            register_environment_resources(tmp_path, ['deps'])
        details = error.value.diagnostics
        assert details['resource_paths'] == [str(tmp_path)]
        assert details['holder_pids'] == [proc.pid]
        assert details['holder_reasons'] == ['open_resource']
        assert str(proc.pid) in str(error.value)
        assert 'do-not-report' not in str(details)
    finally:
        proc.communicate('\n', timeout=5)


def test_invalid_unregistered_and_project_local_read_only_paths_fail_closed(tmp_path):
    (tmp_path / 'deps').mkdir()
    register_environment_resources(tmp_path, ['deps'])
    with pytest.raises(ValueError), environment_mutation(tmp_path, read_only_paths=['../outside']):
        pytest.fail('invalid path')
    with pytest.raises(ValueError), environment_mutation(tmp_path, read_only_paths=['missing']):
        pytest.fail('undeclared path')
    with environment_in_use(tmp_path), pytest.raises(TimeoutError):
        with environment_mutation(tmp_path, read_only_paths=['deps']):
            pytest.fail('the workspace lock must never be downgraded')


def test_mixed_plan_protects_the_shared_target_without_another_consumer(tmp_path):
    from zf.runtime.environment_usage import EnvironmentResourceBusy
    source, _, second = shared_workspaces(tmp_path)
    with environment_mutation(second, read_only_paths=['node_modules']):
        with pytest.raises(EnvironmentResourceBusy) as conflict, environment_mutation(source):
            pytest.fail('another installer cannot replace a shared dependency')
        assert conflict.value.diagnostics['resource_paths'] == [str(source / 'node_modules')]


def test_workspace_lock_cannot_be_selected_as_a_shared_dependency(tmp_path):
    import fcntl
    from zf.runtime.environment_exec import resource_locks
    from zf.runtime.environment_resources import environment_lock_plan

    plan = environment_lock_plan(tmp_path)
    with pytest.raises(ValueError), resource_locks(
        plan, fcntl.LOCK_EX, shared_locks=frozenset(plan['locks'][:1]),
    ):
        pytest.fail('must retain a writer lock on the workspace')


def test_known_holder_survives_closed_descriptors_and_reports_declared_target(tmp_path):
    from zf.runtime.environment_usage import EnvironmentResourceBusy, guarded_provider_argv
    source, first, second = shared_workspaces(tmp_path)
    code = "import os; os.closerange(3,65536); print('ready',flush=True); input()"
    argv = guarded_provider_argv(first, [sys.executable, '-c', code])
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        assert proc.stdout.readline().strip() == 'ready'
        with pytest.raises(EnvironmentResourceBusy) as conflict, environment_mutation(second):
            pytest.fail('the provider receipt must survive descriptor closure')
        assert conflict.value.diagnostics['resource_paths'] == [str(source / 'node_modules')]
        assert conflict.value.diagnostics['holder_pids'] == [proc.pid]
        assert 'registered_provider' in conflict.value.diagnostics['holder_reasons']
        with environment_mutation(second, read_only_paths=['node_modules']):
            assert proc.poll() is None
        proc.communicate('\n', timeout=5)


def test_open_dependency_reports_most_specific_declared_directory(tmp_path):
    from zf.runtime.environment_usage import EnvironmentResourceBusy

    (tmp_path / 'deps').mkdir()
    register_environment_resources(tmp_path, ['deps'])
    with subprocess.Popen(['cat'], cwd=tmp_path / 'deps', stdin=subprocess.PIPE) as proc:
        with pytest.raises(EnvironmentResourceBusy) as conflict, environment_mutation(tmp_path):
            pytest.fail('cannot overwrite an active dependency')
        assert conflict.value.diagnostics['resource_paths'] == [str(tmp_path / 'deps')]
        assert conflict.value.diagnostics['holder_pids'] == [proc.pid]
