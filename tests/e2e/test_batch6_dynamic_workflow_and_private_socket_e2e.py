"""Real watcher + real private tmux socket E2E for Batch 6.

Proves end-to-end without manual `zf init` or `zf start`:
1. A clean repo with ONLY `zf.yaml` launches a non-PRD issue workflow in one
   `zf workflow run ... --apply` command.
2. Runtime auto-bootstraps `.zf/`, launches a private per-project tmux server
   (`-S <short_sock> -f /dev/null`) isolated from the default tmux server, and
   dispatches the workflow task.
3. Once the workflow reaches terminal (`run.goal.completed`), idle auto-exit
   (`ZF_RUNTIME_EXIT_ON_IDLE=1`) gracefully emits `loop.stopped` (`idle_exit`),
   shuts down the private tmux server, updates `session.yaml` to `stopped`, and
   releases `watcher.pid.json` / `loop.lock`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tests.e2e.test_light_dual_entry_mock_e2e import _setup
from zf.cli.main import main
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.state.session import SessionStore
from zf.runtime import workflow_runtime_start
from zf.runtime.tmux_socket import read_tmux_socket_metadata

pytestmark = [pytest.mark.host, pytest.mark.mock_e2e]


def test_zero_init_non_prd_workflow_run_private_socket_and_idle_exit(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    workflow_runtime_launcher,
) -> None:
    if not shutil.which("tmux"):
        pytest.skip("tmux is required for the real-process Batch 6 E2E")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    root = Path(tempfile.mkdtemp(prefix=f"zf-b6-e2e-{stamp}-"))
    state_dir = root / ".zf"
    try:
        # Build light-delivery mock project, then delete .zf completely so
        # this test proves zero-init, zero-manual-start auto-launch!
        service, _task, _ = _setup(root, "kanban")
        config_path = root / "zf.yaml"
        session_name = f"zf-b6-{root.name[-8:]}"
        text = config_path.read_text().replace(
            "  project: {name: demo, state_dir: .zf}",
            f"  project: {{name: demo, state_dir: .zf}}\n  session: {{tmux_session: {session_name}, tmux_socket_mode: private}}",
        )
        config_path.write_text(text)
        shutil.rmtree(service.state_dir)
        assert not state_dir.exists()

        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / ".gitignore").write_text(".zf/\nartifacts/\ndocs/intake/\n")
        subprocess.run(["git", "-C", str(root), "add", "zf.yaml", ".gitignore", "requirement.md"], check=True)
        subprocess.run(
            [
                "git", "-C", str(root),
                "-c", "user.name=Batch6 Test",
                "-c", "user.email=batch6@example.invalid",
                "commit", "-qm", "test: clean repo without .zf",
            ],
            check=True,
        )

        monkeypatch.chdir(root)
        monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[2] / "src"))
        monkeypatch.setattr(
            workflow_runtime_start,
            "ensure_project_runtime",
            lambda **kwargs: workflow_runtime_launcher.real(
                **kwargs,
                timeout_seconds=30.0,
                exit_on_idle=True,
                idle_exit_seconds=2.0,
            ),
        )
        monkeypatch.setenv("ZF_WORKFLOW_ACTION_TOKEN", "b6-e2e-token")
        for key in ("ZF_PROJECT_ROOT", "ZF_STATE_DIR", "ZF_TMUX_SESSION", "ZF_CLI_CMD", "TMUX_TMPDIR", "ZF_TMUX_SOCKET"):
            monkeypatch.delenv(key, raising=False)

        rc = main([
            "workflow", "run", "Fix empty-row crash in invoice export",
            "--kind", "auto",
            "--apply",
            "--authorization-token", "b6-e2e-token",
            "--format", "json",
        ])
        result = json.loads(capsys.readouterr().out)
        assert rc == 0, result
        assert result["ok"] is True
        assert result["kind"] == "issue"
        assert result["runtime_start"]["status"] == "running"
        assert result["runtime_start"]["launched"] is True
        assert (state_dir / "session.yaml").exists()
        assert (state_dir / "kanban.json").exists()

        # Verify private tmux socket isolation (not on host default tmux server!)
        sock_meta = read_tmux_socket_metadata(state_dir)
        assert sock_meta.get("mode") == "private"
        sock_path = Path(sock_meta["socket_path"])
        assert sock_path.exists()
        assert len(os.fsencode(str(sock_path))) <= 100
        priv_check = subprocess.run(
            ["tmux", "-S", str(sock_path), "has-session", "-t", f"={session_name}"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert priv_check.returncode == 0, priv_check.stderr
        default_check = subprocess.run(
            ["tmux", "has-session", "-t", f"={session_name}"],
            capture_output=True,
            text=True,
            check=False,
            env={k: v for k, v in os.environ.items() if k not in {"TMUX", "TMUX_PANE"}},
        )
        assert default_check.returncode != 0, "private session leaked onto host default tmux server"

        # Wait for live dispatch on the auto-launched watcher
        deadline = time.monotonic() + 20.0
        events = []
        while time.monotonic() < deadline:
            events = EventLog(state_dir / "events.jsonl").read_all()
            if any(e.type == "task.attempt.sent" for e in events):
                break
            time.sleep(0.2)
        assert any(e.type == "workflow.invoke.accepted" for e in events)
        assert any(e.type == "task.attempt.sent" for e in events), [e.type for e in events[-20:]]

        # Mark workflow run terminal and verify --exit-on-idle tears down cleanly
        run_id = str(result.get("workflow_run_id") or result.get("request_id") or "")
        assert run_id, result
        EventWriter(EventLog(state_dir / "events.jsonl")).append(ZfEvent(
            type="run.goal.completed",
            actor="kernel",
            correlation_id=run_id,
            payload={"workflow_run_id": run_id, "run_id": run_id},
        ))

        exit_deadline = time.monotonic() + 20.0
        while time.monotonic() < exit_deadline:
            if not workflow_runtime_start._runtime_owner(state_dir):
                break
            time.sleep(0.25)

        assert not workflow_runtime_start._runtime_owner(state_dir), "idle auto-exit did not stop watcher"
        final_events = EventLog(state_dir / "events.jsonl").read_all()
        assert any(
            e.type == "loop.stopped" and isinstance(e.payload, dict) and e.payload.get("reason") == "idle_exit"
            for e in final_events
        ), [e.type for e in final_events[-10:]]
        assert SessionStore(state_dir / "session.yaml").load().runtime_state == "stopped"
        assert not sock_path.exists(), "private tmux server socket leaked after idle exit"
    finally:
        if state_dir.exists() and workflow_runtime_start._runtime_owner(state_dir):
            subprocess.run(
                [sys.executable, "-m", "zf.cli.main", "stop", "--fast"],
                cwd=root,
                capture_output=True,
                timeout=30,
                check=False,
            )
        meta = read_tmux_socket_metadata(state_dir) if state_dir.exists() else {}
        if meta.get("socket_path"):
            subprocess.run(
                ["tmux", "-S", meta["socket_path"], "kill-server"],
                capture_output=True,
                check=False,
            )
        shutil.rmtree(root, ignore_errors=True)
