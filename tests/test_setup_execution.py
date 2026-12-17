"""Tests for hardened setup execution, process-tree cleanup, CoW copy, and trust gate (ZF-SPEC-005)."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from zf.core.config.loader import ConfigError, load_config
from zf.runtime.setup_execution import (
    MiddleTruncationLog,
    SetupTrustStore,
    build_setup_env,
    collapse_carriage_returns,
    copy_worktree_path,
    evaluate_setup_trust,
    heal_empty_worktree_shell,
    run_process_group_command,
    run_teardown_hook,
    script_content_sha256,
)
from zf.runtime.worktree_env import (
    _bootstrap_uv_dev_env,
    provision_worktree_env,
    run_project_setup,
)


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_middle_truncation_keeps_head_tail_and_collapses_cr() -> None:
    log = MiddleTruncationLog(max_bytes=512)
    log.append("HEADER_START: installing deps\n")
    log.append("progress 10%\rprogress 50%\rprogress 100%\n")
    log.append("x" * 2000 + "\n")
    log.append("TAIL_ROOT_CAUSE: missing package foo\n")

    rendered = log.render()
    assert log.truncated is True
    assert "HEADER_START: installing deps" in rendered
    assert "TAIL_ROOT_CAUSE: missing package foo" in rendered
    assert "...<output truncated in the middle>..." in rendered
    assert collapse_carriage_returns("a\rb\rc\nkeep") == "c\nkeep"


def test_build_setup_env_sanitizes_venv_and_incoherent_conda(tmp_path: Path) -> None:
    project_root = tmp_path / "repo"
    worktree = tmp_path / "wt"
    state_dir = tmp_path / ".zf"
    project_root.mkdir()
    worktree.mkdir()
    state_dir.mkdir()

    env = build_setup_env(
        project_root=project_root,
        worktree=worktree,
        state_dir=state_dir,
        workspace_kind="commit_snapshot",
        target_ref="abc123",
        base_env={
            "PATH": os.environ.get("PATH", ""),
            "VIRTUAL_ENV": "/leaked/other/.venv",
            "PYTHONHOME": "/leaked/python",
            "CONDA_SHLVL": "2",
            "CONDA_DEFAULT_ENV": "broken",
            "CONDA_PREFIX_1": "/old/conda",
            "CONDA_PREFIX": "",
        },
    )
    assert "VIRTUAL_ENV" not in env
    assert "PYTHONHOME" not in env
    assert "CONDA_SHLVL" not in env
    assert "CONDA_DEFAULT_ENV" not in env
    assert "CONDA_PREFIX_1" not in env
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GCM_INTERACTIVE"] == "never"
    assert env["GIT_ASKPASS"] == ""
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert env["ZF_ROOT_PATH"] == str(project_root.resolve())
    assert env["ZF_WORKTREE_PATH"] == str(worktree.resolve())
    assert env["ZF_STATE_DIR"] == str(state_dir.resolve())
    assert env["ZF_WORKSPACE_KIND"] == "commit_snapshot"
    assert env["ZF_TARGET_REF"] == "abc123"


def test_process_group_timeout_kills_descendants_and_never_succeeds_on_sigterm_zero(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    script = (
        "trap 'exit 0' TERM\n"
        f"sleep 30 & echo $! > {str(pid_file)!r}\n"
        "wait\n"
    )
    res = run_process_group_command(
        ["bash", "-c", script],
        cwd=tmp_path,
        env=dict(os.environ),
        timeout_s=0.3,
        grace_s=0.2,
    )
    assert res.ok is False
    assert res.timed_out is True
    assert "timed out" in res.output.lower()
    if pid_file.exists():
        child_pid = int(pid_file.read_text().strip())
        # Give OS a brief moment to reap the killed child process.
        time.sleep(0.1)
        with pytest.raises(ProcessLookupError):
            os.kill(child_pid, 0)


def test_process_group_live_cancel_terminates_running_command(tmp_path: Path) -> None:
    cancel = threading.Event()
    timer = threading.Timer(0.2, cancel.set)
    timer.start()
    try:
        res = run_process_group_command(
            ["bash", "-c", "sleep 30"],
            cwd=tmp_path,
            env=dict(os.environ),
            timeout_s=30.0,
            cancel_event=cancel,
            grace_s=0.2,
        )
    finally:
        timer.cancel()
    assert res.ok is False
    assert res.cancelled is True


def test_copy_worktree_path_isolates_mutations_and_enforces_budget(tmp_path: Path) -> None:
    src_root = tmp_path / "main"
    wt_root = tmp_path / "wt"
    src_root.mkdir()
    wt_root.mkdir()
    env_file = src_root / ".env.local"
    env_file.write_text("TOKEN=original\n", encoding="utf-8")

    copied = provision_worktree_env(wt_root, src_root, [], copy_paths=[".env.local"])
    assert copied == [".env.local"]
    dst = wt_root / ".env.local"
    assert dst.is_file() and not dst.is_symlink()
    dst.write_text("TOKEN=mutated-in-wt\n", encoding="utf-8")
    assert env_file.read_text(encoding="utf-8") == "TOKEN=original\n"

    # Oversized copy guard (use tiny budget with non-reflink fallback test via helper)
    big_dir = src_root / "big"
    big_dir.mkdir()
    (big_dir / "blob.bin").write_bytes(b"0" * 4096)
    # If filesystem supports reflink, copy_worktree_path succeeds without hitting byte cap;
    # if not, it raises RuntimeError cleanly. Verify both paths behave deterministically.
    try:
        ok = copy_worktree_path(big_dir, wt_root / "big", max_bytes=128)
        assert ok is True
    except RuntimeError as exc:
        assert "copy_max_bytes" in str(exc)


def test_multi_step_setup_receives_context_env_and_progress(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    events: list[dict[str, object]] = []
    res = run_project_setup(
        repo,
        "",
        marker_dir=tmp_path / "meta",
        project_root=repo,
        state_dir=state_dir,
        workspace_kind="commit_snapshot",
        target_ref="HEAD",
        setup_steps=[
            'test -n "$ZF_ROOT_PATH" && echo step1 > .step1.tmp',
            'test "$ZF_WORKSPACE_KIND" = "commit_snapshot" && echo step2 > .step2.tmp',
        ],
        on_progress=events.append,
    )
    assert res.ok is True
    assert len(res.steps) == 2
    assert any(ev.get("stage") == "setup_step_started" and ev.get("step_index") == 2 for ev in events)
    assert (repo / ".step1.tmp").exists() and (repo / ".step2.tmp").exists()


def test_bootstrap_uv_dev_env_configurable_extras_and_failure_diagnostics(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "pyproject.toml").write_text('[project]\nname = "demo"\nversion = "0.1.0"\n', encoding="utf-8")
    called: list[list[str]] = []

    def fake_fail_runner(argv, **kwargs):
        called.append(list(argv))
        return SimpleNamespace(returncode=1, stdout="start\n", stderr="boom: resolver failed\n")

    ok = _bootstrap_uv_dev_env(
        repo,
        runner=fake_fail_runner,
        python_extras=["dev", "web"],
    )
    assert ok is False
    assert called[0] == ["uv", "sync", "--extra", "dev", "--extra", "web"]
    assert called[1] == ["uv", "sync"]
    from zf.runtime.environment_preparation import environment_preparation_dir

    receipt = json.loads((environment_preparation_dir(repo) / "uv-bootstrap.json").read_text())
    assert receipt["status"] == "failed"
    assert "boom: resolver failed" in receipt["detail"]


def test_setup_trust_gate_blocks_untrusted_and_allows_approved_or_local_only(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    script = "echo hello"
    digest = script_content_sha256(script)

    blocked = evaluate_setup_trust(state_dir, script, untrusted_source=True, policy="trust")
    assert blocked.allowed is False
    assert blocked.approval_required is True
    assert blocked.digest == digest

    SetupTrustStore(state_dir).approve(digest, note="reviewed PR")
    allowed = evaluate_setup_trust(state_dir, script, untrusted_source=True, policy="trust")
    assert allowed.allowed is True
    assert allowed.effective_script == script

    local = evaluate_setup_trust(
        state_dir,
        "rm -rf /bad",
        untrusted_source=True,
        policy="local_only",
        local_setup_script="echo safe-local",
    )
    assert local.allowed is True
    assert local.used_local_override is True
    assert local.effective_script == "echo safe-local"


def test_heal_empty_worktree_shell_cleans_caches_and_rejects_unknown_files(tmp_path: Path) -> None:
    cache_only = tmp_path / "cache-shell"
    (cache_only / ".venv").mkdir(parents=True)
    (cache_only / ".pytest_cache").mkdir()
    assert heal_empty_worktree_shell(cache_only) is True
    assert not cache_only.exists()

    with_unknown = tmp_path / "unknown-shell"
    (with_unknown / ".venv").mkdir(parents=True)
    (with_unknown / "stray-report.md").write_text("keep me", encoding="utf-8")
    with pytest.raises(RuntimeError, match="unknown files"):
        heal_empty_worktree_shell(with_unknown)
    assert (with_unknown / "stray-report.md").exists()


def test_teardown_hook_executes_with_context_env(tmp_path: Path) -> None:
    marker = tmp_path / "teardown.ran"
    res = run_teardown_hook(
        tmp_path,
        f'echo "$ZF_WORKSPACE_KIND:$ZF_TARGET_REF" > {str(marker)!r}',
        project_root=tmp_path,
        workspace_kind="commit_snapshot",
        target_ref="deadbeef",
        timeout_s=10.0,
    )
    assert res.ok is True
    assert marker.read_text(encoding="utf-8").strip() == "commit_snapshot:deadbeef"


def test_config_loader_parses_new_setup_and_workdirs_fields(tmp_path: Path) -> None:
    cfg_path = tmp_path / "zf.yaml"
    cfg_path.write_text(
        """
version: "1.0"
project:
  name: demo
  scripts:
    setup_steps:
      - "echo step1"
      - "echo step2"
    teardown: "echo bye"
  setup_trust_policy: approve
  python_setup_extras: [dev, web]
roles:
  - name: research
    role_kind: reader
    reader_workspace_tier: source_only
runtime:
  workdirs:
    enabled: true
    mode: worktree
    reader_strategy: commit_snapshot
    copy_paths: [.env.local]
    snapshot_max_retained: 4
""",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    assert cfg.project.setup_steps == ["echo step1", "echo step2"]
    assert cfg.project.setup_script == "echo step1\necho step2"
    assert cfg.project.teardown_script == "echo bye"
    assert cfg.project.setup_trust_policy == "approve"
    assert cfg.project.python_setup_extras == ["dev", "web"]
    assert cfg.runtime.workdirs.reader_strategy == "commit_snapshot"
    assert cfg.runtime.workdirs.copy_paths == [".env.local"]
    assert cfg.runtime.workdirs.snapshot_max_retained == 4
    assert cfg.roles[0].reader_workspace_tier == "source_only"

    bad = tmp_path / "bad.yaml"
    bad.write_text(
        """
version: "1.0"
project:
  name: demo
runtime:
  workdirs:
    reader_strategy: bogus
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="reader_strategy"):
        load_config(bad)
