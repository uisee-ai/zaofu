"""T05: 6-step DATAL multi-lane fanout breakpoint, late/cancel fencing, OA restart, and Watchdog/lock fencing drill."""

from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from zf.core.config.schema import RoleConfig
from zf.core.events.model import ZfEvent
from zf.runtime.host_supervision import render_user_unit
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.resident_request_obligations import resident_request_obligations
from tests.test_reader_fanout_runtime import _start_fanout, _state


def _child_ok_event(dispatched: ZfEvent, *, lane: str, summary: str) -> ZfEvent:
    return ZfEvent(
        type="flow.discovery.child.completed",
        actor=lane,
        correlation_id="trace-1",
        payload={
            "fanout_id": dispatched.payload["fanout_id"],
            "stage_id": dispatched.payload["stage_id"],
            "child_id": dispatched.payload["child_id"],
            "run_id": dispatched.payload["run_id"],
            "role_instance": lane,
            "status": "completed",
            "report": {
                "status": "passed",
                "summary": summary,
                "recommendation": "approve",
                "findings": [],
                "open_p0_p1_gap_count": 0,
                "evidence_refs": [f"git:{lane}"],
                "test_refs": [f"pytest:{lane}"],
            },
        },
    )


def test_t05_steps_1_to_3_multilane_fanout_interrupt_before_downstream_and_zero_redispatch(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Steps 1-3: 4 Verify lanes admitted -> crash before downstream aggregate -> restart resumes with 0 redispatch."""
    state, log, transport, orch = _state(tmp_path)
    orch.session_store.create(project_root=str(orch.project_root))
    lanes = ["verify-1", "verify-2", "verify-3", "verify-4"]
    orch.config.roles = [
        RoleConfig(name=lane, backend="mock", role_kind="reader")
        for lane in lanes
    ]
    stage = orch.config.workflow.stages[0]
    stage.roles = list(lanes)
    stage.aggregate.child_success_event = "flow.discovery.child.completed"
    stage.aggregate.child_failure_event = "flow.discovery.child.failed"
    stage.aggregate.success_event = "flow.discovery.completed"
    stage.aggregate.failure_event = "flow.discovery.failed"

    _start_fanout(orch)
    dispatched = [e for e in log.read_all() if e.type == "fanout.child.dispatched"]
    assert len(dispatched) == 4
    sends_after_initial_dispatch = len(transport.sent)

    # First 3 lanes return normally
    for idx in range(3):
        orch.run_once(events=[_child_ok_event(dispatched[idx], lane=lanes[idx], summary=f"ok-{idx}")])

    # Step 2: Last lane's child result is admitted, then coordinator crashes right before
    # downstream aggregate completes (simulated via reversible Run block + rebuild request + restart)
    orch.run_once(events=[_child_ok_event(dispatched[3], lane=lanes[3], summary="ok-3")])
    initial_completed = [e for e in log.read_all() if e.type == "flow.discovery.completed"]
    assert len(initial_completed) == 1

    blocked = orch.event_writer.append(
        ZfEvent(type="run.goal.blocked", origin="kernel", correlation_id="trace-1", payload={"run_id": "trace-1"})
    )
    rebuild = orch.event_writer.append(
        ZfEvent(
            type="fanout.aggregate.rebuild.requested",
            origin="kernel",
            actor="operator",
            correlation_id="trace-1",
            payload={
                "fanout_id": dispatched[0].payload["fanout_id"],
                "source_event_id": initial_completed[0].id,
                "reason": "t05 breakpoint drill",
            },
        )
    )
    orch.run_once(events=[blocked, rebuild])
    orch.run_once()

    # Step 3: Fresh Orchestrator restarts from the exact same state_dir and unblocks Run
    restored = Orchestrator(state, orch.config, transport, project_root=orch.project_root)
    active = orch.event_writer.append(
        ZfEvent(type="run.goal.updated", origin="kernel", correlation_id="trace-1", payload={"run_id": "trace-1", "status": "active"})
    )
    restored.run_once(events=[active])
    restored.run_once()
    restored.run_once()

    # Zero Verify lanes re-dispatched, exactly one recovered downstream completion
    assert len(transport.sent) == sends_after_initial_dispatch
    rebuilt_events = [
        e for e in log.read_all()
        if e.type == "flow.discovery.completed" and e.payload.get("rebuild_request_event_id") == rebuild.id
    ]
    assert len(rebuilt_events) == 1


def test_t05_step_4_late_superseded_and_cancelled_parent_cannot_advance(tmp_path: Path) -> None:
    """Step 4: Late child completion for a cancelled fanout cannot reactivate downstream."""
    state, log, transport, orch = _state(tmp_path)
    orch.session_store.create(project_root=str(orch.project_root))
    orch.config.roles = [RoleConfig(name="verify-1", backend="mock", role_kind="reader")]
    stage = orch.config.workflow.stages[0]
    stage.roles = ["verify-1"]
    stage.aggregate.child_success_event = "flow.discovery.child.completed"
    stage.aggregate.child_failure_event = "flow.discovery.child.failed"
    stage.aggregate.success_event = "flow.discovery.completed"
    stage.aggregate.failure_event = "flow.discovery.failed"

    _start_fanout(orch)
    dispatched = next(e for e in log.read_all() if e.type == "fanout.child.dispatched")
    orch.event_writer.append(
        ZfEvent(
            type="fanout.cancelled",
            origin="kernel",
            correlation_id="trace-1",
            payload={"fanout_id": dispatched.payload["fanout_id"], "reason": "parent cancelled"},
        )
    )
    restored = Orchestrator(state, orch.config, transport, project_root=orch.project_root)
    restored.run_once(events=[_child_ok_event(dispatched, lane="verify-1", summary="late-after-cancel")])
    restored.run_once()

    assert [e for e in log.read_all() if e.type == "flow.discovery.completed"] == []


def test_t05_step_5_resident_oa_offline_preserves_deadline_and_single_adoption() -> None:
    """Step 5: Resident OA restart keeps original request deadline across resend and adopts reply once."""
    t0 = datetime(2026, 12, 7, 1, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=20)
    t2 = t0 + timedelta(seconds=35)
    prompt_1 = ZfEvent(
        id="evt-oa-p1",
        ts=t0.isoformat(),
        type="run.manager.resident.prompted",
        actor="zf-cli",
        payload={"request_id": "req-oa-1", "instance_id": "orchestrator", "prompted": True},
    )
    # Resend after OA crash must NOT reset created_ts deadline
    prompt_2 = ZfEvent(
        id="evt-oa-p2",
        ts=t1.isoformat(),
        type="run.manager.resident.prompted",
        actor="zf-cli",
        payload={"request_id": "req-oa-1", "instance_id": "orchestrator", "prompted": True},
    )
    pending = resident_request_obligations([prompt_1, prompt_2], now=t2, timeout_seconds=30)
    assert len(pending) == 1
    assert pending[0]["created_ts"] == t0.isoformat()
    assert pending[0]["status"] == "overdue"

    # Reply closes the obligation cleanly
    reply = ZfEvent(
        id="evt-oa-reply",
        ts=(t2 + timedelta(seconds=2)).isoformat(),
        type="run.manager.agent.recommendation",
        actor="orchestrator",
        payload={"request_id": "req-oa-1", "action": "resume"},
    )
    after_reply = resident_request_obligations([prompt_1, prompt_2, reply], now=t2 + timedelta(seconds=5), timeout_seconds=30)
    assert after_reply == []


def test_t05_step_6_watchdog_unit_and_sigstop_lock_fencing(tmp_path: Path) -> None:
    """Step 6: Watchdog unit enables SIGKILL on hang; SIGSTOP holder keeps loop.lock fenced until SIGKILL."""
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    unit = render_user_unit(
        project_root=tmp_path,
        state_dir=state_dir,
        python=Path(sys.executable),
        source_root=Path(__file__).resolve().parents[1],
        unit_name="zf-datal-drill",
        watchdog_seconds=15,
    )
    assert "Type=notify" in unit
    assert "WatchdogSec=15s" in unit
    assert "WatchdogSignal=SIGKILL" in unit

    # Spawn a real child holding loop.lock, freeze it with SIGSTOP (simulating event-loop hang),
    # prove a second coordinator cannot acquire the lock (split-brain fenced), then SIGKILL and acquire.
    lock_path = state_dir / "loop.lock"
    ready_file = state_dir / "holder.ready"
    holder_code = (
        "import fcntl, time, sys; from pathlib import Path; "
        "f = open(sys.argv[1], 'w'); "
        "fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB); "
        "Path(sys.argv[2]).write_text('locked'); "
        "time.sleep(30)"
    )
    holder = subprocess.Popen([sys.executable, "-c", holder_code, str(lock_path), str(ready_file)])
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not ready_file.exists():
            time.sleep(0.02)
        assert ready_file.exists()

        # Freeze holder with SIGSTOP (hung event loop)
        os.kill(holder.pid, signal.SIGSTOP)
        with lock_path.open("a+") as contender:
            try:
                fcntl.flock(contender.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired_while_frozen = True
            except BlockingIOError:
                acquired_while_frozen = False
        assert acquired_while_frozen is False, "second coordinator MUST fail-closed while frozen holder owns loop.lock"
    finally:
        # Watchdog kills frozen holder with SIGKILL
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait(timeout=5)

    # New coordinator cleanly acquires loop.lock after SIGKILL
    with lock_path.open("a+") as recovered:
        fcntl.flock(recovered.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(recovered.fileno(), fcntl.LOCK_UN)
