from __future__ import annotations

from zf.runtime.transport import TmuxTransport


def test_tmux_agent_env_prefix_carries_runtime_state(monkeypatch):
    monkeypatch.setenv("ZF_PROJECT_ROOT", "/tmp/project")
    monkeypatch.setenv("ZF_STATE_DIR", "/tmp/project/.zf-custom")
    monkeypatch.setenv("ZF_CLI_CMD", "uv --project /repo run zf")
    monkeypatch.setenv("PATH", "/usr/bin")

    prefix = TmuxTransport._agent_env_prefix()

    assert "ZF_PROJECT_ROOT=/tmp/project" in prefix
    assert "ZF_STATE_DIR=/tmp/project/.zf-custom" in prefix
    assert "ZF_CLI_CMD=uv --project /repo run zf" in prefix


def test_agent_env_prefix_unsets_foreign_virtualenv(monkeypatch, tmp_path):
    foreign_venv = "/home/user/source-checkout/.venv"
    monkeypatch.setenv("VIRTUAL_ENV", foreign_venv)
    monkeypatch.setenv("PATH", "/usr/bin")
    worktree = tmp_path / "worktree"
    worktree.mkdir()

    prefix = TmuxTransport._agent_env_prefix(worktree)

    assert "-u VIRTUAL_ENV" in prefix
    assert f"VIRTUAL_ENV={foreign_venv}" not in prefix


def test_agent_env_prefix_keeps_matching_virtualenv(monkeypatch, tmp_path):
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    matching_venv = str((worktree / ".venv").resolve())
    monkeypatch.setenv("VIRTUAL_ENV", matching_venv)
    monkeypatch.setenv("PATH", "/usr/bin")

    prefix = TmuxTransport._agent_env_prefix(worktree)

    assert "-u VIRTUAL_ENV" not in prefix
    assert f"VIRTUAL_ENV={matching_venv}" in prefix


def test_private_tmux_refreshes_only_target_codex_panes(tmp_path, monkeypatch):
    import hashlib
    import shutil
    import sys
    import time
    import pytest
    from zf.core.config.schema import RoleConfig
    from zf.runtime.tmux import TmuxSession

    if not shutil.which("tmux"):
        pytest.skip("tmux is required for the real pane environment check")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.delenv("ZF_CPA_CODEX_URL", raising=False)
    (home / "config.toml").write_text('model_provider="test"\n[model_providers.test]\nenv_key="CUSTOM_KEY"')
    sock = tmp_path / "tmux" / "s"
    session = TmuxSession("test", socket_path=sock)
    transport = TmuxTransport(session)
    monkeypatch.setenv("CUSTOM_KEY", "before")
    try:
        session.create_session()
        for number, backend in enumerate(("codex", "codex", "claude-code")):
            value = f"synthetic-{number} '$a \\ #{{session_name}}"
            monkeypatch.setenv("CUSTOM_KEY", value)
            output = tmp_path / f"observed-{number}"
            role = RoleConfig(name=f"worker{number}", instance_id=f"worker{number}", backend=backend)
            # Observe the value inside the launched process without adding it to argv.
            script = "import os,sys,hashlib,pathlib; pathlib.Path(sys.argv[1]).write_text(hashlib.sha256(os.getenv('CUSTOM_KEY','').encode()).hexdigest())"
            transport.spawn(role, [sys.executable, "-c", script, str(output)])
            for _ in range(100):
                if output.is_file() and output.stat().st_size:
                    break
                time.sleep(.05)
            expected = value if backend == "codex" else ""
            assert output.read_text() == hashlib.sha256(expected.encode()).hexdigest()
            assert value not in str(session.command_log)
    finally:
        session.kill_server()
