"""Tests for G-RESUME-4: active watchdog in _capture_logs.

On each _capture_logs cycle, the orchestrator polls transport.is_alive
for every worker instance. Consecutive failures past a threshold trigger
a respawn via SpawnCoordinator, which emits worker.respawned.

The threshold defense prevents false positives during startup when the
pane might not be fully ready yet.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from zf.core.config.schema import (
    ProjectConfig,
    RoleConfig,
    SessionConfig,
    ZfConfig,
)
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.state.session import SessionStore
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.transport import (
    AttachHandle,
    TransportAdapter,
    WorkerLifecycleSnapshot,
)


class _AliveControllableTransport(TransportAdapter):
    """Transport where is_alive is controllable per role."""

    def __init__(self):
        self.alive_flags: dict[str, bool] = {}
        self.spawn_calls: list[str] = []
        self.terminate_calls: list[str] = []

    def init(self): pass
    def is_session_running(self): return True

    def spawn(self, role, argv, *, cwd=None):
        self.spawn_calls.append(role.instance_id)
        self.alive_flags[role.instance_id] = True

    def is_alive(self, role_name):
        return self.alive_flags.get(role_name, True)

    def lifecycle_snapshot(self, role_name):
        return WorkerLifecycleSnapshot(
            role_name=role_name,
            alive=self.is_alive(role_name),
            pane_pid=f"pid-{role_name}",
            current_command="codex",
            current_path="/tmp/project",
        )

    def wait_ready(self, role_name, pattern, timeout): return True

    def send_task(self, role_name, briefing_path, prompt): pass

    def capture_log(self, role_name, lines=200):
        return "some output"

    def poll_events(self): return []
    def attach_handle(self, role_name): return AttachHandle()

    def terminate(self, role_name):
        self.terminate_calls.append(role_name)
        self.alive_flags[role_name] = False

    def shutdown(self): pass


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    sd = tmp_path / ".zf"
    sd.mkdir()
    (sd / "memory").mkdir()
    EventLog(sd / "events.jsonl").append(
        ZfEvent(type="loop.started", actor="zf-cli")
    )
    SessionStore(sd / "session.yaml").create(project_root=str(tmp_path))
    (sd / "kanban.json").write_text("[]\n")
    # 2026-06-11-0325 (I41 gate): the dead-pane watchdog only recovers
    # workers with pending obligations; an idle dead pane is evidence-only
    # (the R18 completed-worker falsepos fix). These tests exercise the
    # recovery MACHINERY, so seed an active task per worker.
    store = TaskStore(sd / "kanban.json")
    store.add(Task(
        id="TASK-LIVENESS-DEV", title="busy dev",
        status="in_progress", assigned_to="dev",
        active_dispatch_id="disp-dev",
    ))
    store.add(Task(
        id="TASK-LIVENESS-REVIEW", title="busy review",
        status="in_progress", assigned_to="review",
        active_dispatch_id="disp-review",
    ))
    return sd


@pytest.fixture
def config():
    return ZfConfig(
        project=ProjectConfig(name="t"),
        session=SessionConfig(tmux_session="t"),
        roles=[
            RoleConfig(name="dev", backend="mock"),
            RoleConfig(name="review", backend="mock"),
        ],
    )


class TestWatchdogThreshold:
    @pytest.mark.parametrize("active_child", [False, True])
    def test_parent_progress_does_not_idle_a_new_fanout_reader(self, state_dir, config, active_child):
        transport = _AliveControllableTransport()
        orch = Orchestrator(state_dir, config, transport)
        task_id = "TASK-LIVENESS-REVIEW"
        orch.event_writer.append(ZfEvent(type="task.dispatched", task_id=task_id,
            payload={"role_instance": "review", "dispatch_id": "disp-review"}))
        orch.event_writer.append(ZfEvent(type="discriminator.failed", task_id=task_id,
            payload={"dispatch_id": "disp-review"}))
        if active_child:
            orch.event_writer.append(ZfEvent(type="fanout.child.dispatched", task_id=task_id,
                payload={"fanout_id": "new-review", "child_id": "review", "run_id": "new-reader-dispatch",
                         "role_instance": "review", "task_id": task_id}))
        orch._set_worker_state("review", "busy", reason="current work", task_id=task_id)
        orch._capture_logs()
        changes = [e for e in orch.event_log.read_all() if e.type == "worker.state.changed"
                   and e.payload.get("instance_id") == "review"]
        assert changes[-1].payload["to"] == ("busy" if active_child else "idle")

    def test_single_is_alive_false_does_not_respawn(self, state_dir, config):
        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="dev"), argv=[])  # seed the alive state
        transport.spawn(RoleConfig(name="review"), argv=[])
        orch = Orchestrator(state_dir, config, transport)
        transport.alive_flags["dev"] = False
        orch.run_once()  # one failure
        assert "dev" not in transport.spawn_calls[1:]  # initial seed doesn't count

    def test_three_consecutive_failures_trigger_respawn(
        self, state_dir, config
    ):
        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="dev"), argv=[])
        transport.spawn(RoleConfig(name="review"), argv=[])
        orch = Orchestrator(state_dir, config, transport)
        transport.alive_flags["dev"] = False

        orch.run_once()  # strike 1
        orch.run_once()  # strike 2
        orch.run_once()  # strike 3 → respawn

        # After respawn, dev should be spawned again
        assert transport.spawn_calls.count("dev") >= 2  # initial + respawn

    def test_alive_recovers_resets_counter(self, state_dir, config):
        """If is_alive flips back to True mid-counting, the counter
        resets and no respawn fires."""
        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="dev"), argv=[])
        transport.spawn(RoleConfig(name="review"), argv=[])
        orch = Orchestrator(state_dir, config, transport)
        transport.alive_flags["dev"] = False

        orch.run_once()  # strike 1
        orch.run_once()  # strike 2
        transport.alive_flags["dev"] = True
        orch.run_once()  # alive again; counter reset
        transport.alive_flags["dev"] = False
        orch.run_once()  # strike 1 (after reset)
        orch.run_once()  # strike 2 — still no respawn

        # Only the initial spawn counts for dev
        assert transport.spawn_calls.count("dev") == 1


class TestWatchdogEvents:
    def test_fanout_cold_start_skips_idle_recovery_prompt(
        self,
        state_dir,
        config,
        monkeypatch,
    ):
        store = TaskStore(state_dir / "kanban.json")
        store.update("TASK-LIVENESS-DEV", status="done")
        store.update("TASK-LIVENESS-REVIEW", status="done")
        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="dev"), argv=[])
        transport.alive_flags["dev"] = False
        orch = Orchestrator(state_dir, config, transport)
        injected: list[bool] = []

        def _inject(_role, *, inject_idle_prompt=True):
            injected.append(inject_idle_prompt)
            return True

        monkeypatch.setattr(orch, "_inject_recovery_briefing", _inject)

        dispatchable = orch._ensure_fanout_role_dispatchable(
            role=config.roles[0],
            fanout_id="fanout-cold-start",
            stage_id="discovery",
            child_id="discovery",
            run_id="run-fanout-cold-start-discovery",
            trace_id="trace-cold-start",
            causation_id="evt-trigger",
            prompt_kind="fanout_child",
        )

        assert dispatchable is False
        assert injected == [False]
        deferred = [
            event
            for event in EventLog(state_dir / "events.jsonl").read_all()
            if event.type == "fanout.child.dispatch_deferred"
        ]
        assert deferred[-1].payload["respawn_action"] == "respawn"

    def test_dead_watchdog_emits_runner_failed_with_lifecycle(
        self,
        state_dir,
        config,
    ):
        store = TaskStore(state_dir / "kanban.json")
        store.update("TASK-LIVENESS-DEV", status="done")  # fixture seed out of the way
        store.add(Task(
            id="TASK-RUNNER",
            title="runner crash",
            status="in_progress",
            assigned_to="dev",
            active_dispatch_id="disp-runner",
        ))
        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="dev"), argv=[])
        transport.spawn(RoleConfig(name="review"), argv=[])
        orch = Orchestrator(state_dir, config, transport)
        orch._dead_threshold = 1
        transport.alive_flags["dev"] = False

        orch.run_once()

        events = EventLog(state_dir / "events.jsonl").read_all()
        runner_failed = [
            e for e in events
            if e.type == "worker.runner.failed" and e.actor == "dev"
        ]
        assert runner_failed
        event = runner_failed[-1]
        assert event.task_id == "TASK-RUNNER"
        assert event.payload["role"] == "dev"
        assert event.payload["instance_id"] == "dev"
        assert event.payload["backend"] == "mock"
        assert event.payload["dispatch_id"] == "disp-runner"
        assert event.payload["source"] == "dead_watchdog"
        assert event.payload["dead_threshold"] == 1
        assert event.payload["lifecycle"] == {
            "role_name": "dev",
            "alive": False,
            "pane_pid": "pid-dev",
            "current_command": "codex",
            "current_path": "/tmp/project",
            "process_probe": {},
        }
        assert any(e.type == "worker.respawned" for e in events)

    def test_respawn_emits_worker_respawned_event(self, state_dir, config):
        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="dev"), argv=[])
        transport.spawn(RoleConfig(name="review"), argv=[])
        orch = Orchestrator(state_dir, config, transport)
        transport.alive_flags["dev"] = False

        for _ in range(3):
            orch.run_once()

        events = EventLog(state_dir / "events.jsonl").read_all()
        types = [e.type for e in events]
        assert "worker.respawned" in types
        actors = [e.actor for e in events if e.type == "worker.respawned"]
        assert "dev" in actors

    def test_repeated_successful_respawns_open_circuit(
        self,
        state_dir,
        config,
    ):
        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="dev"), argv=[])
        transport.spawn(RoleConfig(name="review"), argv=[])
        orch = Orchestrator(state_dir, config, transport)

        for _ in range(3):
            transport.alive_flags["dev"] = False
            for _ in range(3):
                orch.run_once()

        events = EventLog(state_dir / "events.jsonl").read_all()
        circuit = [
            e for e in events
            if e.type == "worker.respawn.circuit_opened"
            and e.actor == "dev"
        ]
        assert len(circuit) == 1
        assert circuit[0].payload["successes_in_window"] == 3
        assert [
            e.type for e in events
            if e.type == "autoresearch.invocation.requested"
        ]
        assert any(
            e.type == "worker.state.changed"
            and e.actor == "dev"
            and e.payload.get("to") == "blocked_human"
            for e in events
        )

        before = transport.spawn_calls.count("dev")
        transport.alive_flags["dev"] = False
        for _ in range(3):
            orch.run_once()
        assert transport.spawn_calls.count("dev") == before

    def test_operator_restart_starts_a_new_respawn_success_window(
        self,
        state_dir,
        config,
    ):
        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="dev"), argv=[])
        transport.spawn(RoleConfig(name="review"), argv=[])
        orch = Orchestrator(state_dir, config, transport)
        for _ in range(3):
            EventLog(state_dir / "events.jsonl").append(ZfEvent(
                type="worker.respawned",
                actor="dev",
                payload={"instance_id": "dev", "reason": "watchdog"},
            ))
        orch._respawn_success_circuit_opened.add("dev")
        orch._set_worker_state(
            "dev",
            "blocked_human",
            reason="respawn success circuit opened; recovery required",
            force=True,
        )

        decision = orch.restart_role_instance(config.roles[0])

        assert decision.action == "respawn"
        assert not orch._respawn_success_circuit_active("dev")
        assert len(orch._recent_respawn_success_events("dev")) == 1
        events = EventLog(state_dir / "events.jsonl").read_all()
        reset = [
            event
            for event in events
            if event.type == "worker.state.changed"
            and event.actor == "dev"
            and event.payload.get("respawn_success_circuit_reset") is True
        ]
        assert len(reset) == 1
        assert reset[0].payload["operator_authorized"] is True
        assert not [
            event
            for event in events
            if event.type == "worker.respawn.circuit_opened"
        ]

    def test_external_operator_reset_clears_resident_circuit(
        self,
        state_dir,
        config,
    ):
        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="dev"), argv=[])
        transport.spawn(RoleConfig(name="review"), argv=[])
        orch = Orchestrator(state_dir, config, transport)
        orch._respawn_success_circuit_opened.add("dev")
        orch._dead_counter["dev"] = 3

        orch._on_worker_state_changed_event(ZfEvent(
            type="worker.state.changed",
            origin="kernel",
            actor="dev",
            payload={
                "instance_id": "dev",
                "from": "blocked_human",
                "to": "idle",
                "operator_authorized": True,
                "respawn_success_circuit_reset": True,
            },
        ))

        assert not orch._respawn_success_circuit_active("dev")
        assert "dev" not in orch._dead_counter

    def test_manifest_pending_terminal_blocks_dead_respawn_loop(
        self,
        state_dir,
    ):
        config = ZfConfig(
            project=ProjectConfig(name="t"),
            session=SessionConfig(tmux_session="t"),
            roles=[
                RoleConfig(
                    name="arch",
                    backend="mock",
                    instance_id="arch",
                    stuck_threshold_seconds=0.0,
                    publishes=[
                        "artifact.manifest.published",
                        "arch.proposal.done",
                    ],
                ),
            ],
        )
        store = TaskStore(state_dir / "kanban.json")
        store.add(Task(
            id="TASK-PLAN",
            title="plan",
            status="in_progress",
            assigned_to="arch",
            active_dispatch_id="disp-plan",
        ))
        log = EventLog(state_dir / "events.jsonl")
        log.append(ZfEvent(
            type="task.dispatched",
            actor="orchestrator",
            task_id="TASK-PLAN",
            payload={
                "role": "arch",
                "assignee": "arch",
                "dispatch_id": "disp-plan",
            },
        ))
        log.append(ZfEvent(
            type="artifact.manifest.published",
            actor="arch",
            task_id="TASK-PLAN",
            payload={
                "manifest": {
                    "task_id": "TASK-PLAN",
                    "role": "arch",
                    "artifact_refs": [
                        {
                            "kind": "spec",
                            "path": "docs/specs/demo.md",
                            "sha256": "a" * 64,
                            "summary": "demo spec",
                        }
                    ],
                }
            },
        ))
        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="arch", instance_id="arch"), argv=[])
        orch = Orchestrator(state_dir, config, transport)
        transport.alive_flags["arch"] = False

        for _ in range(3):
            orch.run_once()

        assert transport.spawn_calls.count("arch") == 1
        events = EventLog(state_dir / "events.jsonl").read_all()
        assert not any(e.type == "worker.respawned" for e in events)
        recovered = [e for e in events if e.type == "worker.stuck.recovered"]
        assert recovered
        assert recovered[-1].payload["recovery_action"] == "terminal_completion_requested"
        assert recovered[-1].payload["prompt_injected"] is False


class TestI41LivenessGate:
    """2026-06-11-0325: probe 只预筛,决策条件是 kernel 态新鲜度。"""

    @pytest.mark.parametrize("dispatch_type", ["task.dispatched", "fanout.child.dispatched"])
    @pytest.mark.parametrize("age, expected_respawns", [(239, 0), (241, 1)])
    def test_dead_worker_dispatch_seed_has_startup_grace(
        self, state_dir, config, monkeypatch, dispatch_type, age, expected_respawns,
    ):
        """A kernel dispatch seed must not hide a dead worker for 900 seconds."""
        from datetime import datetime
        from zf.core.state.role_sessions import RoleSessionRegistry
        from zf.runtime.housekeeping import apply_task_dispatched_heartbeat_seed

        role = config.roles[0]
        role.stuck_threshold_seconds = 900
        role.spawn_ready_timeout_seconds = 240
        registry = RoleSessionRegistry(
            state_dir / "role_sessions.yaml", project_root=str(state_dir.parent),
        )
        registry.get_or_create("dev")
        task_id = "TASK-LIVENESS-DEV"
        payload = {"role_instance": "dev", "dispatch_id": "disp-dev"}
        if dispatch_type == "fanout.child.dispatched":
            TaskStore(state_dir / "kanban.json").update(task_id, status="done")
            task_id = "PRD-ROOT"
            briefing = state_dir / "briefings" / "reader.md"
            briefing.parent.mkdir(parents=True, exist_ok=True)
            briefing.write_text("Read the PRD and report scan findings.\n")
            payload.update(
                fanout_id="scan", child_id="reader", run_id="scan-reader-retry-1",
                task_id=task_id, briefing_path=str(briefing),
            )
        dispatched = ZfEvent(
            type=dispatch_type, actor="orchestrator", task_id=task_id, payload=payload,
        )
        EventLog(state_dir / "events.jsonl").append(dispatched)
        apply_task_dispatched_heartbeat_seed(registry, dispatched)
        timestamp, _ = registry.get_last_heartbeat("dev")
        now = datetime.fromisoformat(timestamp).timestamp() + age
        monkeypatch.setattr("time.time", lambda: now)
        transport = _AliveControllableTransport()
        transport.spawn(role, argv=[])
        transport.spawn(config.roles[1], argv=[])
        orch = Orchestrator(state_dir, config, transport)
        orch._dead_threshold = 1
        transport.alive_flags["dev"] = False

        orch._capture_logs()

        assert transport.spawn_calls.count("dev") == 1 + expected_respawns

    @pytest.mark.parametrize("fault", ["", "live", "stale", "ack", "busy", "early", "restarted"])
    def test_dead_pipeline_startup_requires_timeout_and_idle_workspace(
        self, state_dir, config, monkeypatch, fault,
    ):
        from datetime import datetime, timedelta, timezone

        role = config.roles[0]
        role.backend = "codex"
        task_id = "TASK-LIVENESS-DEV"
        store = TaskStore(state_dir / "kanban.json")
        store.update(task_id, active_dispatch_id="dispatch")
        transport = _AliveControllableTransport()
        orch = Orchestrator(state_dir, config, transport)
        orch._dead_threshold = 1
        transport.alive_flags["dev"] = fault == "live"
        now = datetime.now(timezone.utc)
        log = orch.event_log
        log.append(ZfEvent(type="task.dispatched", actor="zf-cli", origin="kernel", task_id=task_id,
            ts=(now - timedelta(seconds=1 if fault == "early" else 32)).isoformat(),
            payload={"task_pipeline_stage": "verify", "assignee": "dev",
                     "dispatch_id": "old" if fault == "stale" else "dispatch"}))
        log.append(ZfEvent(type="worker.spawn_warning", actor="zf-cli", ts=now.isoformat(),
            payload={"instance_id": "dev", "code": "codex_observe_timeout", "backend": "codex"}))
        if fault == "ack":
            log.append(ZfEvent(type="worker.heartbeat", actor="dev"))
        if fault == "restarted":
            log.append(ZfEvent(type="worker.respawned", actor="zf-cli", payload={"instance_id": "dev"}))
        monkeypatch.setattr(orch, "_worker_liveness_stale", lambda _: (False, "dispatch_seed_age=32s"))
        monkeypatch.setattr(orch, "_active_task_pipeline_spawn_cwd", lambda _: state_dir)
        def idle(_):
            if fault == "busy":
                raise RuntimeError("workspace busy")
        monkeypatch.setattr("zf.runtime.environment_usage.assert_workspace_idle", idle)
        calls = []
        monkeypatch.setattr(orch, "_respawn_instance", lambda r: calls.append(r.instance_id))
        orch._capture_logs()
        assert calls == ([] if fault else ["dev"])

    def test_worker_heartbeat_keeps_long_running_turn_grace(
        self, state_dir, config, monkeypatch,
    ):
        from datetime import datetime
        from zf.core.state.role_sessions import RoleSessionRegistry

        role = config.roles[0]
        role.stuck_threshold_seconds = 900
        role.spawn_ready_timeout_seconds = 240
        registry = RoleSessionRegistry(
            state_dir / "role_sessions.yaml", project_root=str(state_dir.parent),
        )
        registry.get_or_create("dev")
        registry.record_heartbeat("dev", {
            "instance_id": "dev", "current_task_id": "TASK-LIVENESS-DEV",
            "state": "busy", "source": "worker.heartbeat",
        })
        timestamp, _ = registry.get_last_heartbeat("dev")
        now = datetime.fromisoformat(timestamp).timestamp() + 241
        monkeypatch.setattr("time.time", lambda: now)
        transport = _AliveControllableTransport()
        transport.spawn(role, argv=[])
        orch = Orchestrator(state_dir, config, transport)
        orch._dead_threshold = 1
        transport.alive_flags["dev"] = False

        orch._capture_logs()

        assert transport.spawn_calls.count("dev") == 1

    def test_dead_probe_with_fresh_worker_heartbeat_does_not_respawn(
        self, state_dir, config,
    ):
        """验收(1):is_alive=False 但 worker 心跳新鲜 → 只留 evidence,
        不 respawn(busy worker 的 probe 抖动不再触发 R18 类围殴)。"""
        from zf.core.state.role_sessions import RoleSessionRegistry

        registry = RoleSessionRegistry(
            state_dir / "role_sessions.yaml",
            project_root=str(state_dir.parent),
        )
        registry.get_or_create("dev")
        registry.record_heartbeat("dev", {
            "instance_id": "dev",
            "state": "busy",
            "current_task_id": "TASK-LIVENESS-DEV",
            "last_action_ts": "now",
        })  # worker 自报心跳(无 source 字段)= 活性证明,刚刚发生

        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="dev"), argv=[])
        transport.spawn(RoleConfig(name="review"), argv=[])
        orch = Orchestrator(state_dir, config, transport)
        orch._dead_threshold = 1
        transport.alive_flags["dev"] = False

        for _ in range(3):
            orch.run_once()

        assert transport.spawn_calls.count("dev") == 1  # 仅初始 spawn
        events = EventLog(state_dir / "events.jsonl").read_all()
        assert not [e for e in events if e.type == "worker.respawned"]
        observed = [
            e for e in events if e.type == "worker.pane.dead_observed"
        ]
        assert len(observed) == 1  # evidence 仍有,且 per 死亡期去重

    def test_dead_pending_recycle_with_active_fanout_respawns_immediately(
        self,
        state_dir,
        config,
        monkeypatch,
    ):
        """A dead pane cannot keep a live child lease until timeout merely
        because its last provider heartbeat is still fresh."""
        from zf.core.state.role_sessions import RoleSessionRegistry

        store = TaskStore(state_dir / "kanban.json")
        store.update("TASK-LIVENESS-DEV", status="done")
        store.update("TASK-LIVENESS-REVIEW", status="done")
        EventLog(state_dir / "events.jsonl").append(ZfEvent(
            type="fanout.child.dispatched",
            actor="zf-cli",
            task_id="TASK-FANOUT",
            payload={
                "fanout_id": "fanout-pending-recycle",
                "child_id": "verify-1",
                "run_id": "run-pending-recycle",
                "role_instance": "dev",
                "task_id": "TASK-FANOUT",
                "stage_id": "verify",
                "briefing_path": "briefings/verify-1.md",
            },
        ))
        registry = RoleSessionRegistry(
            state_dir / "role_sessions.yaml",
            project_root=str(state_dir.parent),
        )
        registry.get_or_create("dev")
        registry.record_heartbeat("dev", {
            "instance_id": "dev",
            "state": "busy",
            "current_task_id": "TASK-FANOUT",
            "last_action_ts": "now",
        })

        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="dev"), argv=[])
        transport.spawn(RoleConfig(name="review"), argv=[])
        orch = Orchestrator(state_dir, config, transport)
        orch._dead_threshold = 1
        orch._set_worker_state(
            "dev",
            "pending_recycle",
            reason="context ratio exceeded while busy",
        )
        monkeypatch.setattr(
            orch,
            "_inject_fanout_recovery_briefing",
            lambda *_args, **_kwargs: True,
        )
        transport.alive_flags["dev"] = False

        orch.run_once()

        assert transport.spawn_calls.count("dev") == 2
        events = EventLog(state_dir / "events.jsonl").read_all()
        failed = [
            event
            for event in events
            if event.type == "worker.runner.failed" and event.actor == "dev"
        ]
        assert failed
        assert (
            failed[-1].payload["reason"]
            == "pane dead and no recent liveness evidence "
            "(pane_dead_during_pending_recycle_with_active_obligation)"
        )
        assert any(
            event.type == "worker.respawned" and event.actor == "dev"
            for event in events
        )

    def test_kernel_state_mirror_does_not_mask_dead_pane(
        self, state_dir, config,
    ):
        """worker.state.changed 镜像戳是簿记不是活性证明:有任务、无 worker
        自证活性 → 视为 stale → 恢复照常。"""
        from zf.core.state.role_sessions import RoleSessionRegistry
        from zf.runtime.housekeeping import apply_worker_state_changed_event

        registry = RoleSessionRegistry(
            state_dir / "role_sessions.yaml",
            project_root=str(state_dir.parent),
        )
        registry.get_or_create("dev")
        apply_worker_state_changed_event(registry, ZfEvent(
            type="worker.state.changed",
            actor="dev",
            payload={"instance_id": "dev", "to": "idle"},
        ))

        transport = _AliveControllableTransport()
        transport.spawn(RoleConfig(name="dev"), argv=[])
        transport.spawn(RoleConfig(name="review"), argv=[])
        orch = Orchestrator(state_dir, config, transport)
        orch._dead_threshold = 1
        transport.alive_flags["dev"] = False

        orch.run_once()

        events = EventLog(state_dir / "events.jsonl").read_all()
        assert any(e.type == "worker.respawned" for e in events)


@pytest.mark.parametrize("signal", ["timeout", "silent"])
@pytest.mark.parametrize("fault", ["", "live", "early", "busy", "ack", "new", "completed", "restarted", "no_signal"])
def test_watchdog_recovers_only_unacknowledged_fanout_startup(state_dir, config, monkeypatch, signal, fault):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    role = config.roles[0]
    role.backend = "codex"
    config.runtime.workdirs.enabled = True
    TaskStore(state_dir / "kanban.json").update("TASK-LIVENESS-DEV", status="done")
    transport = _AliveControllableTransport()
    transport.alive_flags["dev"] = fault == "live"
    orch = Orchestrator(state_dir, config, transport)
    orch._dead_threshold = 1
    now = datetime.now(timezone.utc)
    payload = dict(role_instance="dev", fanout_id="scan", child_id="reader",
                   run_id="scan-reader", dispatch_id="scan-reader", task_id="ROOT")

    def dispatch(data):
        orch.event_log.append(ZfEvent(type="fanout.child.dispatched", actor="zf-cli", origin="kernel",
            task_id="ROOT", ts=(now - timedelta(seconds=3 if fault == "early" else 92)).isoformat(),
            payload=data))

    dispatch(payload)
    # A cumulative usage poll from the previous session is not an ACK.
    orch.event_log.append(ZfEvent(type="agent.usage", actor="dev", origin="kernel",
        payload={"source": "disk_reader", "capture_phase": "lifecycle_poll"}))
    if fault != "no_signal":
        if signal == "timeout":
            orch.event_log.append(ZfEvent(type="worker.spawn_warning", actor="zf-cli",
                payload={"instance_id": "dev", "code": "codex_observe_timeout", "backend": "codex"}))
        else:
            orch.event_log.append(ZfEvent(type="worker.probe.silent", actor="dev", origin="kernel",
                payload={"instance_id": "dev", "source": "heartbeat_sweep", "heartbeat_age_s": 90}))
    if fault == "ack":
        orch.event_log.append(ZfEvent(type="worker.heartbeat", actor="dev"))
    if fault == "new":
        dispatch({**payload, "run_id": "new", "dispatch_id": "new"})
    if fault == "completed":
        orch.event_log.append(ZfEvent(type="fanout.child.completed", actor="dev", payload=payload))
    if fault == "restarted":
        orch.event_log.append(ZfEvent(type="worker.respawned", actor="dev", payload={"instance_id": "dev"}))

    def idle(path):
        assert path == state_dir
        if fault == "busy":
            raise RuntimeError("still in use")

    monkeypatch.setattr("zf.runtime.workdirs.WorkdirManager.plan",
                        lambda *_: SimpleNamespace(enabled=True, project_path=state_dir))
    monkeypatch.setattr("zf.runtime.environment_usage.assert_workspace_idle", idle)
    monkeypatch.setattr(orch, "_worker_liveness_stale", lambda _: (False, "dispatch_seed_age=90s"))
    calls = []
    monkeypatch.setattr(orch, "_respawn_instance", lambda r: calls.append(r.instance_id))
    orch._capture_logs()
    assert calls == ([] if fault else ["dev"])
