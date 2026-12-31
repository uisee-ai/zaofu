"""Regression & caller-level tests for scoped recovery_signal_gate and bounded parallel reader fanout."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

from zf.core.config.schema import (
    GoalConfig,
    ProjectConfig,
    RoleConfig,
    RoleLifecycleConfig,
    FanoutAggregateConfig,
    WorkflowConfig,
    WorkflowStageConfig,
    ZfConfig,
)
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime import fanout_parallel_dispatch
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.recovery_signal_gate import (
    RECOVERY_SIGNAL_RECORDED,
    outer_recovery_mutation_blocked,
)
from zf.runtime.tick_services import (
    TickServiceIntervals,
    TickServiceState,
    run_standard_tick_services,
)


# ---------------------------------------------------------------------------
# Part A: Scoped recovery_signal_gate + dual concurrent fault replay
# ---------------------------------------------------------------------------


def test_operation_scope_prevents_stale_operation_case_from_blocking_new_attempt(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")

    writer.emit("run.admission.admitted", payload={"workflow_run_id": "run-1"})
    writer.emit(
        "run.manager.action.planned",
        actor="run-manager",
        task_id="TASK-05",
        payload={
            "recovery_case_id": "rc-t5-old",
            "workflow_run_id": "run-1",
            "task_id": "TASK-05",
            "operation_id": "op-old",
            "stage_id": "verify-t5",
        },
    )
    events = log.read_all()

    # Exact overlapping scope stays blocked.
    blocked_same, reason_same, detail_same = outer_recovery_mutation_blocked(
        state_dir,
        events,
        source="stall_detector",
        workflow_run_id="run-1",
        task_id="TASK-05",
        operation_id="op-old",
    )
    assert blocked_same is True
    assert reason_same == "active_recovery_case"
    assert detail_same["recovery_case_ids"] == ["rc-t5-old"]

    # Newer operation attempt on the same task is NOT blocked by stale operation_id case.
    blocked_new_op, _, _ = outer_recovery_mutation_blocked(
        state_dir,
        events,
        source="stall_detector",
        workflow_run_id="run-1",
        task_id="TASK-05",
        operation_id="op-new",
    )
    assert blocked_new_op is False

    # Unrelated task in the same run is NOT blocked.
    blocked_other_task, _, _ = outer_recovery_mutation_blocked(
        state_dir,
        events,
        source="stall_detector",
        workflow_run_id="run-1",
        task_id="TASK-08",
    )
    assert blocked_other_task is False

    # Legacy unscoped call still conservatively blocks project-wide.
    blocked_legacy, reason_legacy, _ = outer_recovery_mutation_blocked(
        state_dir,
        events,
        source="stall_detector",
    )
    assert blocked_legacy is True
    assert reason_legacy == "active_recovery_case"


def test_dual_concurrent_faults_stall_detector_isolates_unrelated_task_via_tick_services(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")

    cfg = ZfConfig(
        project=ProjectConfig(name="dual-fault", state_dir=".zf"),
        workflow=WorkflowConfig(
            stages=[
                WorkflowStageConfig(
                    id="verify-t5",
                    trigger="t5.ready",
                    topology="fanout_reader",
                    aggregate=FanoutAggregateConfig(success_event="t5.passed"),
                ),
                WorkflowStageConfig(
                    id="verify-t8",
                    trigger="t8.ready",
                    topology="fanout_reader",
                    aggregate=FanoutAggregateConfig(success_event="t8.passed"),
                ),
            ]
        ),
    )
    writer.emit("run.admission.admitted", payload={"workflow_run_id": "run-1"})
    # Active RecoveryCase specifically scoped to TASK-05 / verify-t5.
    writer.emit(
        "run.manager.autoresearch.requested",
        actor="run-manager",
        task_id="TASK-05",
        payload={
            "recovery_case_id": "rc-t5",
            "workflow_run_id": "run-1",
            "task_id": "TASK-05",
            "stage_id": "verify-t5",
        },
    )
    # Two concurrent structural stalls in the same run.
    writer.append(ZfEvent(
        id="trig-t5",
        type="t5.ready",
        actor="dev-lane-0",
        task_id="TASK-05",
        payload={"workflow_run_id": "run-1", "task_id": "TASK-05", "feature_id": "TASK-05"},
    ))
    writer.append(ZfEvent(
        id="trig-t8",
        type="t8.ready",
        actor="dev-lane-1",
        task_id="TASK-08",
        payload={"workflow_run_id": "run-1", "task_id": "TASK-08", "feature_id": "TASK-08"},
    ))
    # Advance past DEFAULT_MIN_EVENTS_AFTER=5 kernel events.
    for idx in range(6):
        writer.emit("dev.progress", actor="zf-cli", payload={"workflow_run_id": "run-1", "seq": idx})

    orch = SimpleNamespace(
        state_dir=state_dir,
        project_root=tmp_path,
        config=cfg,
        event_log=log,
        event_writer=writer,
    )
    res = run_standard_tick_services(
        orch,
        state=TickServiceState(),
        now=100.0,
        intervals=TickServiceIntervals(
            heartbeat_sweep_s=9999,
            bug_scan_s=9999,
            spine_projection_s=9999,
            cost_blackout_check_s=9999,
            supervisor_inspection_s=0,
            stillness_audit_s=9999,
        ),
    )
    assert res.stall_recovery is True
    events = log.read_all()

    # TASK-05 is suppressed into a recovery signal, NOT redispatched.
    suppressed = [
        e for e in events
        if e.type == RECOVERY_SIGNAL_RECORDED
        and (e.payload or {}).get("source") == "stall_detector"
        and (e.payload or {}).get("blocked_by") == "active_recovery_case"
    ]
    assert len(suppressed) == 1
    assert suppressed[0].payload["detail"]["task_id"] == "TASK-05"
    assert not any(e.type == "t5.ready" and e.actor == "zf-stall-redispatch" for e in events)

    # TASK-08 independently self-recovers via stall redispatch!
    t8_redispatches = [
        e for e in events
        if e.type == "t8.ready" and e.actor == "zf-stall-redispatch"
    ]
    assert len(t8_redispatches) == 1
    assert t8_redispatches[0].task_id == "TASK-08"


def test_stillness_auditor_isolates_dual_dead_window_breakpoints_via_tick_services(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")
    now = datetime.now(timezone.utc)

    writer.append(ZfEvent(
        id="adm-1",
        type="run.admission.admitted",
        actor="zf-cli",
        origin="kernel",
        ts=(now - timedelta(minutes=30)).isoformat(),
        payload={"workflow_run_id": "run-1"},
    ))
    writer.append(ZfEvent(
        id="bp-t5",
        type="lane.stage.completed",
        actor="dev-lane-0",
        origin="kernel",
        task_id="TASK-05",
        causation_id="adm-1",
        ts=(now - timedelta(minutes=25)).isoformat(),
        payload={
            "workflow_run_id": "run-1",
            "task_id": "TASK-05",
            "next_stage_slot": "verify",
        },
    ))
    writer.append(ZfEvent(
        id="bp-t8",
        type="lane.stage.completed",
        actor="dev-lane-1",
        origin="kernel",
        task_id="TASK-08",
        causation_id="adm-1",
        ts=(now - timedelta(minutes=24)).isoformat(),
        payload={
            "workflow_run_id": "run-1",
            "task_id": "TASK-08",
            "next_stage_slot": "verify",
        },
    ))
    writer.append(ZfEvent(
        id="boot-1",
        type="loop.started",
        actor="zf-cli",
        origin="kernel",
        causation_id="adm-1",
        ts=(now - timedelta(minutes=10)).isoformat(),
        payload={},
    ))
    # Only TASK-05 has an active RecoveryCase.
    writer.append(ZfEvent(
        id="rc-t5",
        type="run.manager.action.planned",
        actor="run-manager",
        origin="kernel",
        task_id="TASK-05",
        causation_id="adm-1",
        ts=(now - timedelta(minutes=2)).isoformat(),
        payload={
            "recovery_case_id": "rc-t5",
            "workflow_run_id": "run-1",
            "task_id": "TASK-05",
        },
    ))

    orch = SimpleNamespace(
        state_dir=state_dir,
        project_root=tmp_path,
        config=ZfConfig(project=ProjectConfig(name="stillness-dual", state_dir=".zf")),
        event_log=log,
        event_writer=writer,
    )
    res = run_standard_tick_services(
        orch,
        state=TickServiceState(),
        now=100.0,
        intervals=TickServiceIntervals(
            heartbeat_sweep_s=9999,
            bug_scan_s=9999,
            spine_projection_s=9999,
            cost_blackout_check_s=9999,
            supervisor_inspection_s=9999,
            stillness_audit_s=0,
        ),
    )
    assert res.stillness_redriven == 1
    events = log.read_all()

    redrives = [
        e for e in events
        if e.type == "lane.stage.completed" and (e.payload or {}).get("redrive_of")
    ]
    assert [e.payload["redrive_of"] for e in redrives] == ["bp-t8"]

    signals = [
        e for e in events
        if e.type == RECOVERY_SIGNAL_RECORDED
        and (e.payload or {}).get("source") == "stillness_auditor"
    ]
    assert len(signals) == 1
    assert signals[0].payload["detail"]["task_id"] == "TASK-05"
    assert signals[0].payload["detail"]["breakpoint_event_id"] == "bp-t5"


def test_goal_idle_driver_scoped_to_active_run_and_global_pause_fails_closed(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")

    cfg = ZfConfig(
        project=ProjectConfig(name="goal-scope", state_dir=".zf"),
        goal=GoalConfig(enabled=True, idle_progress_ticks=1, max_rescans=2),
    )
    # Older run-A still has an active RecoveryCase, while active goal is on run-B.
    writer.emit("run.admission.admitted", payload={"workflow_run_id": "run-A"})
    writer.emit("run.admission.admitted", payload={"workflow_run_id": "run-B"})
    writer.emit(
        "run.manager.action.planned",
        actor="run-manager",
        payload={"recovery_case_id": "rc-runA", "workflow_run_id": "run-A"},
    )
    writer.emit(
        "run.goal.started",
        actor="zf-cli",
        correlation_id="run-B",
        payload={"workflow_run_id": "run-B", "run_id": "run-B", "objective": "ship B"},
    )
    orch = SimpleNamespace(
        state_dir=state_dir,
        project_root=tmp_path,
        config=cfg,
        event_log=log,
        event_writer=writer,
    )
    state = TickServiceState()
    intervals = TickServiceIntervals(
        heartbeat_sweep_s=0,
        bug_scan_s=9999,
        spine_projection_s=9999,
        cost_blackout_check_s=9999,
        supervisor_inspection_s=9999,
        stillness_audit_s=9999,
    )
    run_standard_tick_services(orch, state=state, now=1.0, intervals=intervals)
    rescans = [e for e in log.read_all() if e.type == "goal.rescan.requested"]
    assert len(rescans) == 1
    assert rescans[0].payload["workflow_run_id"] == "run-B"

    # Negative guard: global dispatch.paused MUST fail closed across every scope.
    writer.emit("dispatch.paused", actor="operator", payload={"reason": "maintenance"})
    blocked, reason, _ = outer_recovery_mutation_blocked(
        state_dir,
        log.read_all(),
        source="goal_idle_driver",
        workflow_run_id="run-B",
        task_id="TASK-99",
    )
    assert blocked is True
    assert reason == "dispatch_paused"


# ---------------------------------------------------------------------------
# Part B: Bounded parallel 8-lane reader fanout prewarm & dispatch
# ---------------------------------------------------------------------------


class _ParallelProbeTransport:
    """Thread-safe mock transport measuring concurrent wait_ready overlap."""

    def __init__(
        self, *, wait_sleep_s: float = 0.25, fail_ready_roles: set[str] | None = None,
        ready_barrier: threading.Barrier | None = None,
    ):
        self.wait_sleep_s = wait_sleep_s
        self.ready_barrier = ready_barrier
        self.fail_ready_roles = set(fail_ready_roles or ())
        self._lock = threading.Lock()
        self.alive: set[str] = set()
        self.spawned: list[str] = []
        self.terminated: list[str] = []
        self.sent: list[str] = []
        self._inflight_ready = 0
        self.max_concurrent_ready = 0
        self.wait_ready_calls: list[str] = []

    def spawn(self, role: RoleConfig, argv: list[str], *, cwd: Path | None = None) -> None:
        with self._lock:
            self.alive.add(role.instance_id)
            self.spawned.append(role.instance_id)

    def is_alive(self, role_name: str) -> bool:
        with self._lock:
            return role_name in self.alive

    def wait_ready(self, role_name: str, pattern: str, timeout: float) -> bool:
        with self._lock:
            self.wait_ready_calls.append(role_name)
            self._inflight_ready += 1
            if self._inflight_ready > self.max_concurrent_ready:
                self.max_concurrent_ready = self._inflight_ready
        try:
            if self.ready_barrier is not None:
                self.ready_barrier.wait()
            else:
                time.sleep(self.wait_sleep_s)
            return role_name not in self.fail_ready_roles
        finally:
            with self._lock:
                self._inflight_ready -= 1

    def send_task(self, role_name: str, briefing_path: Path, prompt: str, *, context=None):
        with self._lock:
            self.sent.append(role_name)
        return None

    def terminate(self, role_name: str) -> None:
        with self._lock:
            self.alive.discard(role_name)
            self.terminated.append(role_name)


def _build_reader_fanout_orchestrator(
    tmp_path: Path,
    *,
    lane_count: int = 8,
    transport: _ParallelProbeTransport,
) -> tuple[Orchestrator, EventLog, EventWriter, Path]:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    roles = [
        RoleConfig(
            name="verify",
            instance_id=f"verify-lane-{idx}",
            backend="antigravity",
            role_kind="reader",
            lifecycle=RoleLifecycleConfig(mode="on_demand"),
        )
        for idx in range(lane_count)
    ]
    cfg = ZfConfig(
        project=ProjectConfig(name="parallel-fanout-test", state_dir=".zf"),
        roles=roles,
        workflow=WorkflowConfig(
            stages=[
                WorkflowStageConfig(
                    id="candidate-verify",
                    trigger="candidate.ready",
                    topology="fanout_reader",
                    roles=[r.instance_id for r in roles],
                    aggregate=FanoutAggregateConfig(
                        mode="all_must_pass",
                        success_event="test.passed",
                        failure_event="test.failed",
                    ),
                )
            ]
        ),
    )
    orch = Orchestrator(
        state_dir,
        cfg,
        transport,
        project_root=tmp_path,
    )
    log = orch.event_log
    writer = orch.event_writer
    # Bypass git worktree checkout in unit harness; isolate spawn + readiness + dispatch.
    orch._pin_reader_target_or_reject = lambda **kwargs: True  # type: ignore[method-assign]
    return orch, log, writer, state_dir


def _candidate_ready(writer: EventWriter) -> ZfEvent:
    return writer.append(ZfEvent(
        type="candidate.ready",
        actor="zf-cli",
        origin="kernel",
        payload={"workflow_run_id": "run-p8", "task_id": "TASK-CAND"},
    ))


@pytest.mark.perf
def test_parallel_8lane_reader_fanout_cold_start_budget(tmp_path: Path) -> None:
    """Include launch artifacts, persistence and ordered dispatch in the end-to-end budget."""
    transport = _ParallelProbeTransport(wait_sleep_s=0.25)
    orch, _, writer, _ = _build_reader_fanout_orchestrator(tmp_path, transport=transport)
    ev = _candidate_ready(writer)
    started = time.monotonic()
    orch.run_once(events=[ev])
    elapsed = time.monotonic() - started
    assert transport.sent == [f"verify-lane-{i}" for i in range(8)]
    assert elapsed < 2.5, (elapsed, orch._last_fanout_dispatch_timing)


def test_reader_prewarm_respects_single_worker_limit(tmp_path: Path, monkeypatch) -> None:
    dispatch = fanout_parallel_dispatch.dispatch_reader_fanout_batch
    monkeypatch.setattr(
        fanout_parallel_dispatch, "dispatch_reader_fanout_batch", partial(dispatch, max_parallel_ready=1),
    )
    transport = _ParallelProbeTransport(wait_sleep_s=0.1)
    orch, _, writer, _ = _build_reader_fanout_orchestrator(tmp_path, lane_count=2, transport=transport)
    orch.run_once(events=[_candidate_ready(writer)])
    assert transport.max_concurrent_ready == 1
    assert transport.wait_ready_calls == transport.sent == ["verify-lane-0", "verify-lane-1"]


def test_parallel_8lane_reader_fanout_prewarm_overlaps_readiness_and_preserves_order(
    tmp_path: Path,
) -> None:
    # Each readiness poll must start before any can finish. A missing worker breaks
    # the barrier for the entire batch instead of leaving the remaining lanes blocked.
    ready = threading.Barrier(8, timeout=5)
    transport = _ParallelProbeTransport(ready_barrier=ready)
    orch, log, writer, state_dir = _build_reader_fanout_orchestrator(tmp_path, transport=transport)
    orch.run_once(events=[_candidate_ready(writer)])
    assert not ready.broken
    assert transport.max_concurrent_ready == 8

    expected = [f"verify-lane-{i}" for i in range(8)]
    assert transport.spawned == expected
    assert sorted(transport.wait_ready_calls) == expected
    assert transport.sent == expected

    events = log.read_all()
    dispatched = [e for e in events if e.type == "fanout.child.dispatched"]
    assert [e.payload["role_instance"] for e in dispatched] == [f"verify-lane-{i}" for i in range(8)]
    ready_events = [e for e in events if e.type == "role.lifecycle.ready"]
    assert len(ready_events) == 8

    # Structured phase timing projection recorded cleanly.
    timing = getattr(orch, "_last_fanout_dispatch_timing", {})
    assert timing["children_total"] == 8
    assert timing["roles_prewarmed"] == 8
    assert timing["roles_failed"] == 0
    # The real provider settling delays still run after the barrier. Serializing
    # those eight 500 ms waits would violate the original readiness budget.
    assert 0 < timing["prewarm_ready_wait_ms"] < 2500, timing
    assert timing["first_child_latency_ms"] <= timing["last_child_latency_ms"]
    timing_file = state_dir / "projections" / "fanout-dispatch-timing.json"
    assert timing_file.is_file()
    saved = json.loads(timing_file.read_text(encoding="utf-8"))
    assert saved["schema"] == "fanout-dispatch-timing.v1"
    assert saved["batches"][-1]["roles_prewarmed"] == 8


def test_parallel_reader_fanout_fault_isolation_preserves_healthy_siblings(
    tmp_path: Path,
) -> None:
    transport = _ParallelProbeTransport(
        wait_sleep_s=0.15,
        fail_ready_roles={"verify-lane-3"},
    )
    orch, log, writer, _state_dir = _build_reader_fanout_orchestrator(
        tmp_path,
        lane_count=8,
        transport=transport,
    )
    ev = writer.append(ZfEvent(
        type="candidate.ready",
        actor="zf-cli",
        origin="kernel",
        payload={"workflow_run_id": "run-iso", "task_id": "TASK-ISO"},
    ))

    orch.run_once(events=[ev])

    # Only verify-lane-3 is terminated and fails activation; the other 7 lanes dispatch cleanly.
    assert transport.terminated == ["verify-lane-3"]
    assert transport.sent == [f"verify-lane-{i}" for i in range(8) if i != 3]
    # Failed lane must NOT be re-spawned a second time in the same tick.
    assert transport.spawned.count("verify-lane-3") == 1

    events = log.read_all()
    dispatched_roles = [e.payload["role_instance"] for e in events if e.type == "fanout.child.dispatched"]
    assert dispatched_roles == [f"verify-lane-{i}" for i in range(8) if i != 3]

    failed_act = [e for e in events if e.type == "role.lifecycle.activation.failed"]
    assert [e.payload["instance_id"] for e in failed_act] == ["verify-lane-3"]

    deferred = [
        e for e in events
        if e.type == "fanout.child.dispatch_deferred"
        and e.payload.get("role_instance") == "verify-lane-3"
    ]
    assert len(deferred) == 1
    assert str(deferred[0].payload.get("reason") or "").startswith("role_activation_failed:")

    timing = getattr(orch, "_last_fanout_dispatch_timing", {})
    assert timing["roles_prewarmed"] == 8
    assert timing["roles_failed"] == 1


def test_parallel_reader_fanout_context_rotation_emits_recycled_once_before_dispatch(
    tmp_path: Path,
) -> None:
    transport = _ParallelProbeTransport(wait_sleep_s=0.1)
    orch, log, writer, _state_dir = _build_reader_fanout_orchestrator(
        tmp_path,
        lane_count=3,
        transport=transport,
    )
    registry = orch._role_lifecycle_registry()
    for idx in range(3):
        inst = f"verify-lane-{idx}"
        transport.alive.add(inst)
        registry.get_or_create(inst, backend="antigravity")
        registry.update_instance_meta(
            inst,
            lifecycle_state="active",
            fanout_context_task_id="OLD-TASK",
            fanout_context_trace_id="old-trace",
            fanout_context_dispatch_id="old-dispatch",
        )

    ev = writer.append(ZfEvent(
        type="candidate.ready",
        actor="zf-cli",
        origin="kernel",
        payload={"workflow_run_id": "run-rot", "task_id": "NEW-TASK"},
    ))
    orch.run_once(events=[ev])

    events = log.read_all()
    recycling = [e for e in events if e.type == "worker.recycling"]
    recycled = [e for e in events if e.type == "worker.recycled"]
    dispatched = [e for e in events if e.type == "fanout.child.dispatched"]

    assert len(recycling) == 3
    assert len(recycled) == 3
    assert len(dispatched) == 3
    assert len(transport.spawned) == 3
    timing = getattr(orch, "_last_fanout_dispatch_timing", {})
    assert timing["context_rotations"] == 3
