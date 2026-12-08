"""Batch 4 tests: startup no-ACK guard, long-tool stuck exemption, StopFailure hook, .zf hygiene & verify dedup."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.heartbeat_sweep import sweep_heartbeats
from zf.runtime.liveness_guards import (
    handle_startup_no_ack,
    has_unpaired_tool_call,
    pane_shows_active_execution,
    should_exempt_stuck_for_active_work,
)


def _seed_hb(registry: RoleSessionRegistry, instance_id: str, *, age_s: float, source: str, state: str = "busy") -> datetime:
    now = datetime.now(timezone.utc)
    past = (now - timedelta(seconds=age_s)).isoformat()
    registry.record_heartbeat(instance_id, {
        "instance_id": instance_id,
        "state": state,
        "source": source,
        "current_task_id": "T-1",
    })
    with registry._locked():
        registry._meta[instance_id]["last_heartbeat_at"] = past
        registry._save()
    return now


def test_sweep_heartbeats_separates_startup_no_ack_from_acknowledged_running_workers(tmp_path: Path) -> None:
    reg = RoleSessionRegistry(tmp_path / "role_sessions.yaml", tmp_path)
    now = _seed_hb(reg, "orchestrator", age_s=75.0, source="fanout.child.dispatched")
    _seed_hb(reg, "dev-lane-0", age_s=75.0, source="codex.hook.pre_tool_use")
    _seed_hb(reg, "verify-lane-0", age_s=20.0, source="task.dispatched")

    res = sweep_heartbeats(
        registry=reg,
        now=now,
        silent_threshold_s=90.0,
        stuck_threshold_s=300.0,
        startup_ack_timeout_s=60.0,
    )
    assert res.startup_no_ack_instances == ["orchestrator"]
    assert "dev-lane-0" not in res.startup_no_ack_instances
    assert "verify-lane-0" not in res.startup_no_ack_instances
    assert res.stuck_instances == []


def test_handle_startup_no_ack_respects_active_pane_nudges_once_then_respawns(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(
        type="fanout.child.dispatched",
        actor="zf-cli",
        task_id="PRD-1",
        payload={"role_instance": "orchestrator", "dispatch_id": "d-1"},
    ))
    reg = RoleSessionRegistry(tmp_path / "role_sessions.yaml", tmp_path)
    _seed_hb(reg, "orchestrator", age_s=70.0, source="fanout.child.dispatched")

    role = SimpleNamespace(instance_id="orchestrator", name="orchestrator", backend="codex")
    transport = MagicMock(spec=["capture_log", "send_keys"])
    orch = SimpleNamespace(
        event_log=log,
        state_dir=tmp_path,
        project_root=tmp_path,
        config=None,
        transport=transport,
        _find_role_by_instance=lambda inst: role if inst == "orchestrator" else None,
        _report_stuck_worker=MagicMock(),
    )

    # Case 1: pane visibly active -> NEVER nudge or respawn
    transport.capture_log.return_value = "Working (12s • esc to interrupt)\n"
    assert pane_shows_active_execution(transport.capture_log.return_value) is True
    assert handle_startup_no_ack(orch, reg, "orchestrator", age_s=70.0, now_mono=100.0) == "skip_pane_active"
    orch._report_stuck_worker.assert_not_called()

    # Case 2: empty prompt + 0 worker signals -> 1st pass gentle Enter nudge, 2nd pass early respawn
    transport.capture_log.return_value = "› \n"
    assert handle_startup_no_ack(orch, reg, "orchestrator", age_s=70.0, now_mono=100.0) == "nudged"
    transport.send_keys.assert_called_once_with("orchestrator", "Enter")
    orch._report_stuck_worker.assert_not_called()

    # Within recheck grace -> cooldown
    assert handle_startup_no_ack(orch, reg, "orchestrator", age_s=80.0, now_mono=110.0) == "cooldown"
    orch._report_stuck_worker.assert_not_called()

    # Past recheck grace with still 0 signals -> early respawn
    assert handle_startup_no_ack(orch, reg, "orchestrator", age_s=105.0, now_mono=135.0) == "respawned"
    orch._report_stuck_worker.assert_called_once()
    assert orch._report_stuck_worker.call_args.kwargs["source"] == "heartbeat_sweep_startup_no_ack"


def test_long_running_tool_and_active_workspace_process_exempt_worker_stuck(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    writer = EventWriter(log)
    now = datetime.now(timezone.utc)
    writer.append(ZfEvent(
        type="task.dispatched",
        actor="orchestrator",
        task_id="T-LONG",
        payload={"assignee": "dev-lane-0", "dispatch_id": "d-long"},
    ))
    pre_ts = (now - timedelta(seconds=480)).isoformat()
    writer.append(ZfEvent(
        type="codex.hook.pre_tool_use",
        actor="dev-lane-0",
        task_id="T-LONG",
        ts=pre_ts,
        payload={"tool_name": "Bash", "tool_input": {"command": "cargo test --workspace"}},
    ))
    reg = RoleSessionRegistry(tmp_path / "role_sessions.yaml", tmp_path)
    _seed_hb(reg, "dev-lane-0", age_s=480.0, source="codex.hook.pre_tool_use")
    role = SimpleNamespace(instance_id="dev-lane-0", name="dev-lane-0", backend="codex")
    orch = SimpleNamespace(event_log=log, state_dir=tmp_path, project_root=tmp_path, config=None)

    in_tool, meta = has_unpaired_tool_call(log.read_all(), "dev-lane-0", now=now)
    assert in_tool is True
    assert meta["tool_name"] == "Bash"

    exempt, basis = should_exempt_stuck_for_active_work(orch, reg, "dev-lane-0", role, now=now)
    assert exempt is True
    assert "unpaired_pre_tool_use:Bash" in basis

    # After PostToolUse arrives, tool exemption ends (unless a live workspace child process still runs)
    writer.append(ZfEvent(
        type="codex.hook.post_tool_use",
        actor="dev-lane-0",
        task_id="T-LONG",
        ts=now.isoformat(),
        payload={"tool_name": "Bash"},
    ))
    exempt_after, _ = should_exempt_stuck_for_active_work(orch, reg, "dev-lane-0", role, now=now)
    assert exempt_after is False

    # With active workspace child process -> still exempted!
    with patch("zf.runtime.liveness_guards.has_active_workspace_process", return_value=(True, "workspace_process_active: pytest")):
        exempt_proc, basis_proc = should_exempt_stuck_for_active_work(orch, reg, "dev-lane-0", role, now=now)
        assert exempt_proc is True
        assert "workspace_process_active" in basis_proc


def test_claude_stop_failure_hook_installed_and_emits_failed_provider_turn_closed(tmp_path: Path) -> None:
    from zf.cli.start import _write_claude_hook_settings

    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True)
    _write_claude_hook_settings(state_dir)
    settings = json.loads((state_dir / "hooks" / "settings.json").read_text(encoding="utf-8"))
    assert "StopFailure" in settings["hooks"]
    cmd = settings["hooks"]["StopFailure"][0]["hooks"][0]["command"]
    assert "claude.hook.stop_failure" in cmd

    # Run real hook-recv CLI for claude.hook.stop_failure
    env = {
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        "ZF_ROLE_INSTANCE": "dev-lane-0",
        "ZF_STATE_DIR": str(state_dir),
    }
    proc = subprocess.run(
        [
            sys.executable, "-c",
            "import sys; from zf.cli.main import main; sys.exit(main())",
            "hook-recv", "--event", "claude.hook.stop_failure",
            "--backend", "claude-code", "--state-dir", str(state_dir),
        ],
        cwd=tmp_path,
        env=env,
        input=json.dumps({
            "session_id": "claude-sess-42",
            "hook_event_name": "StopFailure",
            "error": "HTTP 429 rate limit exceeded",
        }),
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    events = EventLog(state_dir / "events.jsonl").read_all()
    stop_fail = [e for e in events if e.type == "claude.hook.stop_failure"]
    turn_closed = [e for e in events if e.type == "provider.turn.closed"]
    assert len(stop_fail) == 1
    assert stop_fail[0].payload["provider_stop_reason"] == "rate_limited"
    assert len(turn_closed) == 1
    assert turn_closed[0].payload["provider_status"] == "failed"
    assert turn_closed[0].payload["provider_stop_reason"] == "rate_limited"
