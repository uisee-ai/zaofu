"""Real-process Host E2E for Batch 7 P0: saved workflow package + --wait + auto-launch."""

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
from zf.runtime.workflow_run_wait import wait_for_workflow_run

pytestmark = [pytest.mark.host, pytest.mark.mock_e2e]


def test_saved_workflow_package_apply_wait_private_socket_and_idle_exit(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    workflow_runtime_launcher,
) -> None:
    if not shutil.which("tmux"):
        pytest.skip("tmux is required for Batch 7 real-process E2E")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    root = Path(tempfile.mkdtemp(prefix=f"zf-b7-e2e-{stamp}-"))
    state_dir = root / ".zf"
    try:
        service, _task, _ = _setup(root, "kanban")
        config_path = root / "zf.yaml"
        session_name = f"zf-b7-{root.name[-8:]}"
        config_path.write_text(
            config_path.read_text().replace(
                "  project: {name: demo, state_dir: .zf}",
                f"  project: {{name: demo, state_dir: .zf}}\n  session: {{tmux_session: {session_name}, tmux_socket_mode: private}}",
            ),
            encoding="utf-8",
        )
        shutil.rmtree(service.state_dir)

        pkg_dir = root / ".zf-workflows" / "bugfix-fast"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "workflow.json").write_text(
            json.dumps({
                "schema_version": "workflow-package.v1",
                "name": "bugfix-fast",
                "description": "Fast single-command bugfix workflow package",
                "kind": "issue",
                "objective": "Fix {symptom} in {module}",
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "symptom": {"type": "string"},
                        "module": {"type": "string"},
                    },
                    "required": ["symptom", "module"],
                },
                "verification": "python -m pytest -q",
                "scope": ["src/**", "tests/**"],
            }, indent=2),
            encoding="utf-8",
        )

        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / ".gitignore").write_text(".zf/\nartifacts/\ndocs/intake/\n")
        subprocess.run(
            ["git", "-C", str(root), "add", "zf.yaml", ".gitignore", "requirement.md", ".zf-workflows"],
            check=True,
        )
        subprocess.run(
            [
                "git", "-C", str(root),
                "-c", "user.name=Batch7 Test",
                "-c", "user.email=batch7@example.invalid",
                "commit", "-qm", "test: repo with saved workflow package",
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
        monkeypatch.setenv("ZF_WORKFLOW_ACTION_TOKEN", "b7-e2e-token")
        for key in ("ZF_PROJECT_ROOT", "ZF_STATE_DIR", "ZF_TMUX_SESSION", "ZF_CLI_CMD", "TMUX_TMPDIR", "ZF_TMUX_SOCKET"):
            monkeypatch.delenv(key, raising=False)

        rc = main([
            "workflow", "run",
            "--workflow", "bugfix-fast",
            "--args", '{"symptom": "empty-row crash", "module": "invoice"}',
            "--apply",
            "--wait", "1",
            "--authorization-token", "b7-e2e-token",
            "--format", "json",
        ])
        result = json.loads(capsys.readouterr().out)
        assert rc == 0, result
        assert result["ok"] is True
        assert result["workflow_package"]["name"] == "bugfix-fast"
        assert result["runtime_start"]["status"] == "running"
        assert result["wait_result"]["status"] == "running"
        assert result["wait_result"]["timed_out"] is True

        # Wait for live dispatch on the real auto-launched watcher
        deadline = time.monotonic() + 20.0
        events = []
        while time.monotonic() < deadline:
            events = EventLog(state_dir / "events.jsonl").read_all()
            if any(e.type == "task.attempt.sent" for e in events):
                break
            time.sleep(0.2)
        assert any(e.type == "task.attempt.sent" for e in events), [e.type for e in events[-20:]]

        # Emit terminal completion and confirm wait_for_workflow_run returns synchronously + idle exit stops runtime
        run_id = str(result.get("workflow_run_id") or result.get("request_id") or "")
        assert run_id
        EventWriter(EventLog(state_dir / "events.jsonl")).append(ZfEvent(
            type="run.goal.completed",
            actor="kernel",
            correlation_id=run_id,
            payload={"workflow_run_id": run_id, "run_id": run_id},
        ))
        sync_wait = wait_for_workflow_run(
            state_dir=state_dir,
            workflow_run_id=run_id,
            timeout_seconds=3.0,
        )
        assert sync_wait["status"] == "completed"
        assert sync_wait["timed_out"] is False

        exit_deadline = time.monotonic() + 20.0
        while time.monotonic() < exit_deadline:
            if not workflow_runtime_start._runtime_owner(state_dir):
                break
            time.sleep(0.25)
        assert not workflow_runtime_start._runtime_owner(state_dir)
        assert SessionStore(state_dir / "session.yaml").load().runtime_state == "stopped"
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
