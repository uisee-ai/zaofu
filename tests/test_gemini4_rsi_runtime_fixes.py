"""Focused regression tests for Gemini 4 runtime & RSI fixes (1-4)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from zf.core.config.schema import (
    ProjectConfig,
    RoleConfig,
    RuntimeConfig,
    RuntimeRunManagerConfig,
    RuntimeRunManagerResidentAgentConfig,
    SessionConfig,
    ZfConfig,
)
from zf.core.cost.catalog import PricingCatalogStore
from zf.core.cost.tracker import CostTracker
from zf.core.events import EventLog, EventWriter
from zf.core.events.model import ZfEvent
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.delivery_phase import has_pending_pre_delivery_approval
from zf.runtime.failure_to_eval import materialize_failure_candidates_from_events
from zf.runtime.goal_idle_driver import GOAL_RESCAN_EVENT, maybe_emit_goal_idle_rescan
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.provider_adapters_extra import (
    AntigravityAdapter,
    prepare_provider_launch_argv,
)
from zf.runtime.run_manager_resident import build_resident_run_manager_role
from zf.runtime.tmux import TmuxSession
from zf.runtime.tmux_foreground import descendant_processes, process_alive
from zf.runtime.transport import make_transport


# ── Fix 1: Clean tmux/provider descendant termination on kill_session ────────


def test_kill_session_terminates_sighup_ignoring_descendant(monkeypatch) -> None:
    """TmuxSession.kill_session terminates SIGHUP/SIGTERM-resistant child processes."""
    # Spawn a parent shell-like python process that spawns a child ignoring SIGHUP + SIGTERM.
    child_code = (
        "import signal, time; "
        "signal.signal(signal.SIGHUP, signal.SIG_IGN); "
        "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        "print('READY', flush=True); "
        "time.sleep(60)"
    )
    parent_code = (
        "import subprocess, sys, time; "
        f"p = subprocess.Popen([sys.executable, '-c', {child_code!r}], "
        "stdout=subprocess.PIPE, text=True, start_new_session=True); "
        "line = p.stdout.readline().strip(); "
        "print(f'{p.pid}:{line}', flush=True); "
        "time.sleep(60)"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    child_pid = 0
    try:
        assert parent.stdout is not None
        banner = parent.stdout.readline().strip()
        pid_text, status = banner.split(":", 1)
        assert status == "READY"
        child_pid = int(pid_text)

        descs = descendant_processes(str(parent.pid))
        assert any(proc.pid == child_pid for proc in descs)

        tmux = TmuxSession(session_name="zf-sighup-test", dry_run=False)
        commands: list[list[str]] = []

        def fake_run(args, *, check=True, capture=False):
            commands.append(list(args))
            if len(args) >= 2 and args[1] == "list-panes":
                return subprocess.CompletedProcess(args, 0, stdout=f"{parent.pid}\n", stderr="")
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        monkeypatch.setattr(tmux, "_run", fake_run)
        tmux.kill_session()

        assert any(cmd[:4] == ["tmux", "list-panes", "-s", "-t"] and cmd[4] == "=zf-sighup-test" for cmd in commands)
        assert any(cmd[:3] == ["tmux", "kill-session", "-t"] and cmd[3] == "=zf-sighup-test" for cmd in commands)

        # Wait briefly for kernel reap of the parent we spawned.
        parent.wait(timeout=5)
        # Child process MUST be gone (no PID-1 orphan).
        deadline = time.monotonic() + 3.0
        still_alive = True
        while time.monotonic() < deadline:
            try:
                os.kill(child_pid, 0)
                time.sleep(0.05)
            except ProcessLookupError:
                still_alive = False
                break
        assert still_alive is False, f"child {child_pid} survived kill_session"
        assert not any(process_alive(proc) for proc in descs)
    finally:
        for pid in (child_pid, parent.pid):
            if pid and pid > 1:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        try:
            parent.wait(timeout=2)
        except Exception:
            pass


# ── Fix 2: Silence pre_delivery_human_approval RSI noise ─────────────────────


def _pre_delivery_hold_events(run_id: str = "run-1", claim_id: str = "claim-1") -> list[ZfEvent]:
    return [
        ZfEvent(
            id="evt-start",
            type="run.goal.started",
            actor="zf-cli",
            correlation_id=run_id,
            origin="kernel",
            payload={"run_id": run_id, "workflow_run_id": run_id, "objective": "Deliver PRD"},
        ),
        ZfEvent(
            id="evt-judge",
            type="goal.closure.synthesized",
            actor="zf-cli",
            correlation_id=run_id,
            origin="kernel",
            payload={"run_id": run_id, "workflow_run_id": run_id, "status": "completed"},
        ),
        ZfEvent(
            id="evt-hold",
            type="run.goal.completion.blocked",
            actor="zf-cli",
            correlation_id=run_id,
            origin="kernel",
            payload={
                "run_id": run_id,
                "workflow_run_id": run_id,
                "claim_id": claim_id,
                "reason": "pre_delivery_human_approval",
                "blockers": ["pre_delivery_human_approval"],
                "owner_route": "human",
            },
        ),
    ]


def test_pre_delivery_approval_predicate_active_and_cleared() -> None:
    events = _pre_delivery_hold_events()
    assert has_pending_pre_delivery_approval(events, run_id="run-1") is True
    assert has_pending_pre_delivery_approval(events, run_id="other-run") is False

    approved = [
        *events,
        ZfEvent(
            id="evt-approve",
            type="run.delivery.approved",
            actor="web",
            correlation_id="run-1",
            origin="kernel",
            payload={"run_id": "run-1", "claim_id": "claim-1"},
        ),
    ]
    assert has_pending_pre_delivery_approval(approved, run_id="run-1") is False


def test_goal_idle_driver_skips_rescan_during_pre_delivery_human_approval(tmp_path: Path) -> None:
    events = _pre_delivery_hold_events()
    emitted: list[ZfEvent] = []
    writer = SimpleNamespace(append=emitted.append)
    config = SimpleNamespace(
        goal=SimpleNamespace(enabled=True, idle_progress_ticks=1, max_rescans=3),
        runtime=SimpleNamespace(run_manager=None),
    )
    state = SimpleNamespace(goal_idle_ticks=5, goal_last_progress_event_id="")

    outcome = maybe_emit_goal_idle_rescan(
        events,
        config=config,
        state=state,
        event_writer=writer,
    )

    assert outcome == ""
    assert state.goal_idle_ticks == 0
    assert not any(ev.type == GOAL_RESCAN_EVENT for ev in emitted)


def test_failure_to_eval_skips_expected_human_delivery_holds_but_keeps_real_blockers(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    expected_hold = ZfEvent(
        id="evt-hold-human",
        type="run.goal.completion.blocked",
        correlation_id="run-1",
        origin="kernel",
        payload={
            "reason": "pre_delivery_human_approval",
            "blockers": ["pre_delivery_human_approval"],
            "owner_route": "human",
        },
    )
    real_blocker = ZfEvent(
        id="evt-real-block",
        type="run.goal.completion.blocked",
        correlation_id="run-2",
        origin="kernel",
        payload={
            "reason": "verification_evidence_missing",
            "blockers": ["verification_evidence_missing"],
        },
    )

    written = materialize_failure_candidates_from_events(state_dir, [expected_hold, real_blocker])

    assert len(written) == 1
    doc = json.loads(written[0].read_text(encoding="utf-8"))
    assert doc["event"]["id"] == "evt-real-block"
    assert "verification_evidence_missing" in doc["summary"]


def test_drift_expected_roles_empty_on_pre_delivery_hold_and_completed_fanout(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True)
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    for ev in _pre_delivery_hold_events():
        writer.append(ev)

    store = TaskStore(state_dir / "kanban.json")
    store.add(Task(
        id="TASK-1",
        title="Deliver feature",
        status="in_progress",
        assigned_to="dev-lane-0",
        active_dispatch_id="disp-1",
    ))
    cfg = ZfConfig(
        version="1.0",
        project=ProjectConfig(name="demo", state_dir=".zf"),
        roles=[RoleConfig(name="dev-lane-0", instance_id="dev-lane-0", backend="antigravity")],
    )
    orch = Orchestrator(state_dir, cfg, make_transport(cfg, dry_run=True))
    assert orch._active_drift_expected_roles() == []

    # Without pre_delivery hold, a completed fanout child for dev-lane-0 is also excluded.
    state_dir2 = tmp_path / ".zf2"
    state_dir2.mkdir(parents=True)
    log2 = EventLog(state_dir2 / "events.jsonl")
    w2 = EventWriter(log2)
    w2.emit("fanout.child.dispatched", task_id="TASK-1", payload={
        "fanout_id": "f-1", "child_id": "c-1", "role_instance": "dev-lane-0", "task_id": "TASK-1",
    })
    w2.emit("fanout.child.completed", task_id="TASK-1", payload={
        "fanout_id": "f-1", "child_id": "c-1", "role_instance": "dev-lane-0", "task_id": "TASK-1",
    })
    store2 = TaskStore(state_dir2 / "kanban.json")
    store2.add(Task(
        id="TASK-1",
        title="Deliver feature",
        status="in_progress",
        assigned_to="dev-lane-0",
        active_dispatch_id="disp-1",
    ))
    orch2 = Orchestrator(state_dir2, cfg, make_transport(cfg, dry_run=True))
    assert orch2._active_drift_expected_roles() == []


# ── Fix 3: Expand ${ZF_PROJECT_ROOT} / ${ZF_STATE_DIR} for resident run-manager ─


def test_resident_run_manager_expands_allowed_paths_and_launch_argv(tmp_path: Path) -> None:
    proj = (tmp_path / "proj").resolve()
    state = (proj / ".zf").resolve()
    proj.mkdir(parents=True)
    state.mkdir(parents=True)

    cfg = ZfConfig(
        version="1.0",
        project=ProjectConfig(name="demo", state_dir=".zf"),
        session=SessionConfig(tmux_session="zf-demo"),
        roles=[RoleConfig(name="dev-lane-0", instance_id="dev-lane-0", backend="antigravity")],
        runtime=RuntimeConfig(
            run_manager=RuntimeRunManagerConfig(
                backend="antigravity",
                resident_agent=RuntimeRunManagerResidentAgentConfig(
                    enabled=True,
                    model="gemini-4-neon-high",
                    session_mode="dedicated",
                ),
            ),
        ),
    )

    role = build_resident_run_manager_role(cfg, project_root=proj, state_dir=state)
    assert role is not None
    assert role.constraints.allowed_paths == [str(proj), str(state)]

    adapter = AntigravityAdapter()
    raw_argv = adapter.build_command(role)
    assert "${ZF_PROJECT_ROOT}" not in " ".join(raw_argv)
    assert "${ZF_STATE_DIR}" not in " ".join(raw_argv)
    assert str(proj) in raw_argv
    assert str(state) in raw_argv

    # Even if a role still carries unexpanded placeholders, prepare_provider_launch_argv expands them.
    placeholder_argv = ["agy", "--add-dir", "${ZF_PROJECT_ROOT}", "--add-dir", "${ZF_STATE_DIR}"]
    expanded = prepare_provider_launch_argv(
        "antigravity",
        placeholder_argv,
        proj,
        project_root=proj,
        state_dir=state,
    )
    assert str(proj) in expanded
    assert str(state) in expanded
    assert "${ZF_PROJECT_ROOT}" not in expanded
    assert "${ZF_STATE_DIR}" not in expanded
    assert "--settings" in expanded


# ── Fix 4: Gemini 4 pricing catalog & antigravity -> google canonicalization ─


@pytest.mark.parametrize(
    "model_id,expected_rate_key",
    [
        ("gemini-4-neon-high", "google:gemini-4-neon:standard"),
        ("gemini-4-neon-xhigh", "google:gemini-4-neon:standard"),
        ("gemini-4-carbon-high", "google:gemini-4-carbon:standard"),
        ("gemini-4-hydrogen-high", "google:gemini-4-hydrogen:standard"),
        ("gemini-helium-medium", "google:gemini-helium:standard"),
        ("gemini-pro-orchestrator-neon", "google:gemini-4-neon:standard"),
        ("gemini-pro-orchestrator", "google:gemini-4-carbon:standard"),
    ],
)
def test_gemini4_models_resolve_exact_pricing_for_antigravity_provider(
    tmp_path: Path,
    model_id: str,
    expected_rate_key: str,
) -> None:
    store = PricingCatalogStore(tmp_path)
    resolved = store.resolve(provider="google", model=model_id, accounting_mode="unknown")
    assert resolved is not None
    assert resolved.rate.rate_key == expected_rate_key
    assert resolved.precision == "exact"

    tracker = CostTracker(tmp_path / f"{model_id}.jsonl")
    usd = tracker.record_usage(
        "dev-lane-0",
        input_tokens=100_000,
        output_tokens=20_000,
        cache_read_tokens=500_000,
        model=model_id,
        backend="antigravity",
        provider="antigravity",
        accounting_mode="unknown",
    )
    assert usd > 0.0
    totals = tracker.usage_totals()
    assert totals["unpriced_entries"] == 0
    assert totals["partial_entries"] == 0
    entry = json.loads((tmp_path / f"{model_id}.jsonl").read_text(encoding="utf-8"))
    assert entry["provider"] == "google"
    assert entry["cost_status"] == "exact"
    assert entry["cost_source"] == "catalog_estimate"
