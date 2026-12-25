"""Exercise resource reuse and bootstrap admission through real reader checkouts."""
from __future__ import annotations

import json
from pathlib import Path
import select
import subprocess
import sys
from contextlib import contextmanager

import pytest

from tests.test_workdirs import _git, _git_output, _init_repo, _reader_manager
from zf.runtime import worktree_env as env
from zf.runtime.environment_preparation import environment_preparation_dir
from zf.runtime.environment_resources import register_environment_resources
from zf.runtime.environment_usage import environment_in_use, guarded_provider_argv
from zf.runtime.required_environment import RequiredEnvironmentError, require_workspace_environment
from zf.runtime.setup_execution import ProcessCommandResult


MODULES = "web/node_modules"
PATHS = [".venv", MODULES]


def reader(root: Path, *, required: bool = False):
    _init_repo(root)
    (root / MODULES).mkdir(parents=True)
    (root / "pyproject.toml").write_text('[project]\nname="sample"\nversion="1.0"\n')
    (root / ".gitignore").write_text(".venv\nweb/node_modules\n")
    _git(root, "add", "pyproject.toml", ".gitignore")
    _git(root, "commit", "-qm", "test: declare dependencies")
    config = _reader_manager(root)
    wc = config.config.runtime.workdirs
    wc.mode = "worktree"
    wc.provision_paths = PATHS.copy()
    wc.required_paths = [".venv"] if required else []
    role = config.config.roles[0]
    register_environment_resources(root, PATHS)
    return config, role, _git_output(root, "rev-parse", "HEAD"), Path(config.plan(role).project_path)


@contextmanager
def provider(root: Path):
    argv = guarded_provider_argv(root, [sys.executable, "-c", "print('ready',flush=True);input()"])
    child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=root)
    try:
        assert select.select([child.stdout], [], [], 5)[0]
        assert child.stdout.readline().strip() == "ready"
        yield
    finally:
        child.communicate("\n", timeout=5)


def test_pin_reader_can_install_local_python_while_shared_modules_in_use(tmp_path, monkeypatch):
    manager, role, sha, checkout = reader(tmp_path)
    manager.config.project.python_setup_extras = ["web"]
    modules = tmp_path / MODULES
    (modules / "anchor").write_text("untouched")
    with monkeypatch.context() as initial:
        initial.setattr(env, "_bootstrap_uv_dev_env", lambda *a, **kw: False)
        manager.prepare(role, require_checkout=True)
    manager.config.runtime.workdirs.required_paths = [".venv"]
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(modules))
    calls = []

    def install(command, *, cwd, env, **kw):
        assert Path(env["UV_PROJECT_ENVIRONMENT"]) == checkout / ".venv"
        assert cwd == checkout
        calls.append(command)
        (cwd / ".venv").mkdir()
        return ProcessCommandResult(True, 0, "")

    monkeypatch.setattr(env, "run_process_group_command", install)
    with provider(tmp_path):
        assert manager.pin_reader_target(role, sha) == sha
        assert manager.pin_reader_target(role, sha) == sha
        blocked = env.run_project_setup(checkout, "touch web/node_modules/written")
        assert blocked.waiting_for_resources and not blocked.ran and blocked.diagnostics
    assert calls == [["uv", "sync", "--extra", "web"]]
    assert (checkout / MODULES).resolve() == modules
    assert list(modules.iterdir()) == [modules / "anchor"]


@pytest.mark.parametrize("required", [False, True])
def test_pin_preserves_install_failure_with_shared_reader(tmp_path, monkeypatch, required, caplog):
    manager, role, sha, checkout = reader(tmp_path, required=required)

    def fail(*args, **kwargs):
        return ProcessCommandResult(False, 19, "resolver failed\nAPI_TOKEN=do-not-copy https://user:private@packages.invalid/demo")

    monkeypatch.setattr(env, "run_process_group_command", fail)
    with provider(tmp_path):
        if required:
            with pytest.raises(RequiredEnvironmentError) as exc:
                manager.pin_reader_target(role, sha)
            error = exc.value
            assert error.failure_class == "environment_install_failed"
            assert error.resource_path == ".venv"
            assert Path(error.receipt_ref).name == "uv-bootstrap.json"
            assert "uv sync" in str(error) and "19" in str(error)
            assert "do-not-copy" not in str(error)
        else:
            assert manager.pin_reader_target(role, sha) == sha
    receipt = json.loads((environment_preparation_dir(checkout) / "uv-bootstrap.json").read_text())
    assert receipt["failure_class"] == "environment_install_failed"
    assert receipt["exit_code"] == 19
    assert "environment_install_failed" in caplog.text
    for secret in ("do-not-copy", "user:private"):
        assert secret not in receipt["detail"] + caplog.text


@pytest.mark.parametrize("bad_receipt", ["{}", "malformed", '{"status":"failed","digest":"stale"}', '{"status":[]}'])
def test_invalid_receipt_is_unready_not_failed(tmp_path, bad_receipt):
    (tmp_path / "pyproject.toml").write_text("[project]")
    (tmp_path / ".venv").mkdir()
    register_environment_resources(tmp_path, [".venv"])
    receipt = environment_preparation_dir(tmp_path) / "uv-bootstrap.json"
    receipt.write_text(bad_receipt)
    assert not env._bootstrap_uv_dev_env(tmp_path, runner=lambda *a, **kw: pytest.fail("untrusted receipt"))
    with pytest.raises(RequiredEnvironmentError) as exc:
        require_workspace_environment(tmp_path, [".venv"], bootstrap_uv_dev=True)
    assert exc.value.failure_class == "environment_not_ready"
    assert exc.value.resource_path == ".venv"
    assert Path(exc.value.receipt_ref).name == receipt.name


def test_external_venv_never_receives_local_bootstrap(tmp_path):
    source, checkout = tmp_path / "source", tmp_path / "checkout"
    source.mkdir()
    checkout.mkdir()
    (checkout / "pyproject.toml").write_text("[project]")
    (checkout / ".venv").symlink_to(tmp_path / "missing")
    env.provision_worktree_env(checkout, source, [".venv"], bootstrap_uv_dev=True,
                              runner=lambda *_a, **_k: pytest.fail("external bootstrap"))
    assert not (tmp_path / "missing").exists()


def test_retarget_during_mixed_lock_cannot_be_reused(tmp_path, monkeypatch):
    source, checkout = tmp_path / "source", tmp_path / "checkout"
    (source / MODULES).mkdir(parents=True)
    checkout.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    env.provision_worktree_env(checkout, source, PATHS)
    original = env.environment_mutation

    @contextmanager
    def redirect(*args, **kwargs):
        (checkout / MODULES).unlink()
        (checkout / MODULES).symlink_to(other)
        with original(*args, **kwargs):
            yield

    monkeypatch.setattr(env, "environment_mutation", redirect)
    with pytest.raises(RequiredEnvironmentError) as exc:
        env.provision_worktree_env(checkout, source, PATHS)
    assert exc.value.failure_class == "environment_not_ready"
    assert exc.value.resource_path == MODULES


def test_workspace_reader_still_fences_local_install(tmp_path):
    source, checkout = tmp_path / "source", tmp_path / "checkout"
    (source / MODULES).mkdir(parents=True)
    checkout.mkdir()
    env.provision_worktree_env(checkout, source, PATHS)
    (checkout / "pyproject.toml").write_text("[project]")
    with environment_in_use(checkout), pytest.raises(TimeoutError):
        env.provision_worktree_env(checkout, source, PATHS, bootstrap_uv_dev=True,
                                  runner=lambda *_a, **_k: pytest.fail("workspace held"))


@pytest.mark.parametrize("copy", [False, True])
def test_external_parent_cannot_redirect_provision_writes(tmp_path, copy):
    source, checkout, outside = tmp_path / "source", tmp_path / "checkout", tmp_path / "external"
    (source / MODULES).mkdir(parents=True)
    checkout.mkdir()
    outside.mkdir()
    (checkout / "web").symlink_to(outside)
    with pytest.raises(RequiredEnvironmentError) as exc:
        env.provision_worktree_env(checkout, source, [MODULES], copy_paths=[MODULES] if copy else [])
    assert exc.value.resource_path == MODULES
    assert not list(outside.iterdir())


def test_failed_install_has_priority_over_busy_reuse(tmp_path):
    source, checkout = tmp_path / "source", tmp_path / "checkout"
    (source / MODULES).mkdir(parents=True)
    checkout.mkdir()
    (checkout / "pyproject.toml").write_text("[project]")

    def fail(command, **kwargs):
        return subprocess.CompletedProcess(command, 1, "", "resolver failed")

    env.provision_worktree_env(checkout, source, PATHS, bootstrap_uv_dev=True, runner=fail)
    with environment_in_use(checkout), pytest.raises(RequiredEnvironmentError) as error:
        env.provision_worktree_env(checkout, source, PATHS, bootstrap_uv_dev=True,
                                  runner=lambda *_a, **_k: pytest.fail("installer ran under shared access"))
    assert error.value.failure_class == "environment_install_failed"


def test_installer_success_without_local_environment_is_unready(tmp_path):
    source, checkout = tmp_path / "source", tmp_path / "checkout"
    source.mkdir()
    checkout.mkdir()
    (checkout / "pyproject.toml").write_text("[project]")
    env.provision_worktree_env(checkout, source, [".venv"], bootstrap_uv_dev=True,
                              runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", ""))
    with pytest.raises(RequiredEnvironmentError) as error:
        require_workspace_environment(checkout, [".venv"], bootstrap_uv_dev=True)
    assert error.value.failure_class == "environment_not_ready"


def test_setup_timeout_cannot_be_reclassified_as_contention(tmp_path, monkeypatch):
    def timeout(*args, **kwargs):
        raise TimeoutError("installation output must remain private")

    monkeypatch.setattr(env, "run_process_group_command", timeout)
    result = env.run_project_setup(tmp_path, "installation-command")
    assert not result.ok and result.ran and result.timed_out
    assert not result.waiting_for_resources
    assert "private" not in result.detail


def test_bad_failure_receipt_cannot_claim_failed_install(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]")
    register_environment_resources(tmp_path, [".venv"])
    receipt = environment_preparation_dir(tmp_path) / "uv-bootstrap.json"
    digest = env._setup_digest(tmp_path, env._uv_bootstrap_digest_key(["dev"]))
    receipt.write_text(json.dumps({"status": "failed", "digest": digest, "exit_code": "not-a-number"}))
    with pytest.raises(RequiredEnvironmentError) as exc:
        require_workspace_environment(tmp_path, [".venv"], bootstrap_uv_dev=True)
    assert exc.value.failure_class == "environment_not_ready"


def test_unchanged_link_path_with_replaced_target_is_not_reused(tmp_path, monkeypatch):
    source, checkout = tmp_path / "source", tmp_path / "checkout"
    (source / MODULES).mkdir(parents=True)
    checkout.mkdir()
    env.provision_worktree_env(checkout, source, PATHS)
    original = env.environment_mutation

    @contextmanager
    def replace_target(*args, **kwargs):
        (source / MODULES).rename(source / "previous-modules")
        (source / MODULES).mkdir()
        with original(*args, **kwargs):
            yield

    monkeypatch.setattr(env, "environment_mutation", replace_target)
    with pytest.raises(RequiredEnvironmentError, match="changed") as exc:
        env.provision_worktree_env(checkout, source, PATHS)
    assert exc.value.resource_path == MODULES


def test_fallback_does_not_follow_venv_replaced_by_a_symlink(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]")
    outside = tmp_path / "unrelated"
    outside.mkdir()
    calls = []

    def poison(command, **kw):
        calls.append(command)
        (tmp_path / ".venv").symlink_to(outside)
        return subprocess.CompletedProcess(command, 7, "", "failure")

    assert not env._bootstrap_uv_dev_env(tmp_path, runner=poison)
    assert len(calls) == 1
    assert not list(outside.iterdir())
    receipt = json.loads((environment_preparation_dir(tmp_path) / "uv-bootstrap.json").read_text())
    assert receipt["status"] == "failed"
    assert receipt["failure_class"] == "environment_not_ready"


def test_external_uv_lock_is_never_written(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]")
    target = tmp_path / "separate.lock"
    target.write_text("unchanged")
    (tmp_path / "uv.lock").symlink_to(target)
    assert not env._bootstrap_uv_dev_env(tmp_path, runner=lambda *a, **k: pytest.fail("uv should not run"))
    assert target.read_text() == "unchanged"


def test_python_provision_alias_does_not_link_external_venv(tmp_path):
    source, checkout = tmp_path / "source", tmp_path / "checkout"
    (source / ".venv").mkdir(parents=True)
    checkout.mkdir()
    (checkout / "pyproject.toml").write_text("[project]")

    def install(command, **kw):
        (checkout / ".venv").mkdir()
        return subprocess.CompletedProcess(command, 0, "", "")

    assert env.provision_worktree_env(checkout, source, ["./.venv"], bootstrap_uv_dev=True, runner=install) == [".venv"]
    assert not (checkout / ".venv").is_symlink()


def test_installer_cannot_replace_uv_lock_with_external_symlink(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]")
    target = tmp_path / "external.lock"
    target.write_text("unchanged")

    def install(command, **kw):
        (tmp_path / ".venv").mkdir()
        (tmp_path / "uv.lock").symlink_to(target)
        return subprocess.CompletedProcess(command, 0, "", "")

    assert not env._bootstrap_uv_dev_env(tmp_path, runner=install, python_extras=[])
    receipt = json.loads((environment_preparation_dir(tmp_path) / "uv-bootstrap.json").read_text())
    assert receipt["failure_class"] == "environment_not_ready"
    assert target.read_text() == "unchanged"


def test_changed_dependency_parent_after_install_cannot_redirect_write(tmp_path):
    source, checkout, outside = tmp_path / "source", tmp_path / "checkout", tmp_path / "external"
    (source / MODULES).mkdir(parents=True)
    checkout.mkdir()
    outside.mkdir()
    (checkout / "pyproject.toml").write_text("[project]")

    def install(command, **kw):
        (checkout / ".venv").mkdir()
        (checkout / "web").symlink_to(outside)
        return subprocess.CompletedProcess(command, 0, "", "")

    with pytest.raises(RequiredEnvironmentError) as exc:
        env.provision_worktree_env(checkout, source, PATHS, bootstrap_uv_dev=True, runner=install)
    assert exc.value.resource_path == MODULES
    assert not list(outside.iterdir())


def test_failed_bootstrap_can_retry_for_the_same_inputs(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]")

    def install(command, **kw):
        venv = tmp_path / ".venv"
        if not venv.exists():
            venv.mkdir()
            return subprocess.CompletedProcess(command, 7, "", "installation failed")
        return subprocess.CompletedProcess(command, 0, "", "")

    assert not env._bootstrap_uv_dev_env(tmp_path, runner=install, python_extras=[])
    assert env._bootstrap_uv_dev_env(tmp_path, runner=install, python_extras=[])
    require_workspace_environment(tmp_path, [".venv"], bootstrap_uv_dev=True, python_extras=[])
