"""Regression tests for Gemini 4 Batch 1 + Batch 2 release fixes."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from zf.core.config.lkg import infer_state_dir
from zf.core.config.schema import (
    EventSigningConfig,
    FanoutAggregateConfig,
    FanoutChildConfig,
    GitIsolationConfig,
    ProjectConfig,
    RoleConfig,
    RuntimeConfig,
    SecurityConfig,
    WorkdirConfig,
    WorkflowConfig,
    WorkflowStageConfig,
    ZfConfig,
)
from zf.core.events.factory import event_log_for_state_dir
from zf.core.events.log import EventLedgerAdvanced, EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.security.signing import EventSigner
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.core.verification.event_schema import EventSchemaRegistry, EventSchemaRule
from zf.runtime.channel_adapter import HEADLESS_BACKENDS, dispatch_pending_replies
from zf.runtime.channel_contracts import normalize_provider
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.provider_dispatch_wait import (
    MAX_SYNTH_INTERACTIVE_DEFERRALS,
    should_defer_synth_interactive_prompt,
)
from zf.runtime.ship import ShipService
from zf.runtime.ship_worktree import _run_final_gate_in_worktree
from zf.runtime.task_workspace_handoff import ensure_stage_workspace_idle
from zf.runtime.tick_services import (
    TickServiceIntervals,
    TickServiceState,
    _emit_cost_blackout_if_needed,
)
from zf.runtime.tmux import TmuxSession
from zf.runtime.tmux_socket import (
    OWNER_PID_FILENAME,
    reap_orphaned_tmux_server,
    write_owner_claim,
)
from zf.runtime.transport import TmuxTransport
from zf.web.channel_setup_plan import normalize_channel_setup_submit_payload
from zf.web.main_bot_file_preview import _check as preview_check


def _ts(seconds_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).isoformat()


# ── Batch 1 #1: Task Pipeline v4 waiting_for_worker_exit deadlock on antigravity ──


def test_task_workspace_handoff_retires_settled_antigravity_without_turn_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Providers with supports_hooks=False (antigravity) never emit provider.turn.closed;
    settled + idle predecessors must be suspended instead of deadlocking verify."""
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    workspace = tmp_path / "ws"
    workspace.mkdir()

    op_id = "wop-impl-1"
    run_id = "wf-1"
    map_id = "map-1"
    task = SimpleNamespace(id="TASK-1")
    old_role = RoleConfig(name="dev-lane", instance_id="dev-lane-0", backend="antigravity")
    new_role = RoleConfig(name="verify-lane", instance_id="verify-lane-0", backend="antigravity")

    log.append(ZfEvent(
        type="workflow.operation.requested",
        actor="zf-cli",
        task_id="TASK-1",
        payload={
            "operation_id": op_id,
            "workflow_run_id": run_id,
            "task_id": "TASK-1",
            "task_map_generation": map_id,
            "task_pipeline_stage": "impl",
            "role_instance": "dev-lane-0",
            "task_stage_session_binding": "bind-1",
            "request_hash": "rh-1",
        },
    ))
    admitted = ZfEvent(
        type="workflow.call.result.admitted",
        actor="zf-cli",
        task_id="TASK-1",
        payload={"operation_id": op_id, "workflow_run_id": run_id},
    )
    log.append(admitted)
    log.append(ZfEvent(
        type="workflow.operation.settled",
        actor="zf-cli",
        task_id="TASK-1",
        payload={
            "operation_id": op_id,
            "workflow_run_id": run_id,
            "task_id": "TASK-1",
            "status": "settled",
            "call_result_admitted_event_id": admitted.id,
        },
    ))

    alive = {"dev-lane-0": True}
    suspended: list[str] = []

    class _Transport:
        def is_alive(self, role_id: str) -> bool:
            return alive.get(role_id, False)

    class _Registry:
        def task_stage_bindings(self):
            return {"bind-1": {"workflow_run_id": run_id, "task_id": "TASK-1"}}

        def instance_meta(self):
            return {
                "dev-lane-0": {
                    "active_task_stage_binding_key": "bind-1",
                    "active_task_workspace": str(workspace),
                }
            }

    class _Runtime:
        event_log = log
        transport = _Transport()
        _last_worker_state = {"dev-lane-0": "idle"}

        def all_roles(self):
            return [old_role, new_role]

        def _now(self) -> float:
            return 100.0

        def _suspend_role(self, role, *, now: float) -> bool:
            suspended.append(role.instance_id)
            alive[role.instance_id] = False
            return True

    monkeypatch.setattr(
        "zf.runtime.task_workspace_handoff.active_task_attempt_identities_for_role",
        lambda *_args, **_kwargs: [],
    )
    monkeypatch.setattr(
        "zf.runtime.task_workspace_handoff.environment_usage.assert_workspace_idle",
        lambda _p: None,
    )

    ensure_stage_workspace_idle(
        _Runtime(), _Registry(), new_role, task, run_id, map_id, workspace, "",
    )
    assert suspended == ["dev-lane-0"]


def test_task_workspace_handoff_still_waits_for_codex_turn_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hook-capable providers (codex) must still wait for provider.turn.closed."""
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    workspace = tmp_path / "ws"
    workspace.mkdir()

    op_id = "wop-impl-codex"
    old_role = RoleConfig(name="dev-lane", instance_id="dev-lane-0", backend="codex")
    new_role = RoleConfig(name="verify-lane", instance_id="verify-lane-0", backend="codex")
    log.append(ZfEvent(
        type="workflow.operation.requested",
        actor="zf-cli",
        task_id="TASK-1",
        payload={
            "operation_id": op_id,
            "workflow_run_id": "wf-1",
            "task_id": "TASK-1",
            "task_map_generation": "map-1",
            "task_pipeline_stage": "impl",
            "role_instance": "dev-lane-0",
            "task_stage_session_binding": "bind-1",
            "request_hash": "rh-1",
        },
    ))
    admitted = ZfEvent(
        type="workflow.call.result.admitted",
        actor="zf-cli",
        task_id="TASK-1",
        payload={"operation_id": op_id, "workflow_run_id": "wf-1"},
    )
    log.append(admitted)
    log.append(ZfEvent(
        type="workflow.operation.settled",
        actor="zf-cli",
        task_id="TASK-1",
        payload={
            "operation_id": op_id,
            "workflow_run_id": "wf-1",
            "task_id": "TASK-1",
            "status": "settled",
            "call_result_admitted_event_id": admitted.id,
        },
    ))

    suspended: list[str] = []

    class _Runtime:
        event_log = log
        transport = SimpleNamespace(is_alive=lambda _r: True)
        _last_worker_state = {"dev-lane-0": "idle"}

        def all_roles(self):
            return [old_role, new_role]

        def _now(self) -> float:
            return 100.0

        def _suspend_role(self, role, *, now: float) -> bool:
            suspended.append(role.instance_id)
            return True

    class _Registry:
        def task_stage_bindings(self):
            return {"bind-1": {"workflow_run_id": "wf-1", "task_id": "TASK-1"}}

        def instance_meta(self):
            return {
                "dev-lane-0": {
                    "active_task_stage_binding_key": "bind-1",
                    "active_task_workspace": str(workspace),
                }
            }

    monkeypatch.setattr(
        "zf.runtime.task_workspace_handoff.active_task_attempt_identities_for_role",
        lambda *_args, **_kwargs: [],
    )
    monkeypatch.setattr(
        "zf.runtime.task_workspace_handoff.environment_usage.assert_workspace_idle",
        lambda _p: None,
    )

    ensure_stage_workspace_idle(
        _Runtime(), _Registry(), new_role, SimpleNamespace(id="TASK-1"),
        "wf-1", "map-1", workspace, "",
    )
    assert suspended == []


# ── Batch 1 #2: tests/e2e/prd_ui/run.py strips TMUX/TMUX_PANE ──────────────────


def test_prd_ui_prepare_strips_host_tmux_vars(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.e2e.prd_ui.run import prepare

    monkeypatch.setenv("TMUX", "/tmp/tmux-1001/default,1234,0")
    monkeypatch.setenv("TMUX_PANE", "%9")
    _, env = prepare(tmp_path / "ui-run", "fake", "kanban")
    assert "TMUX" not in env
    assert "TMUX_PANE" not in env
    assert env["TMUX_TMPDIR"] == str(tmp_path / "ui-run" / "tmux")


# ── Batch 1 #3: reap_orphaned_tmux_server preserves TMUX_TMPDIR ────────────────


def test_reap_orphaned_tmux_server_preserves_tmux_tmpdir(tmp_path: Path) -> None:
    tmux_tmpdir = tmp_path / "tmux-isolated"
    write_owner_claim(tmux_tmpdir, pid=999999)
    reaped = reap_orphaned_tmux_server(
        tmux_tmpdir / "zf-dead.sock",
        env={"TMUX_TMPDIR": str(tmux_tmpdir)},
        process_alive=lambda _pid: False,
    )
    assert reaped is True
    assert not (tmux_tmpdir / OWNER_PID_FILENAME).exists()
    assert tmux_tmpdir.is_dir(), "TMUX_TMPDIR directory must not be removed by reaper"


# ── Batch 1 #4: TmuxTransport injects trustedWorkspaces even when cwd is None ──


def test_tmux_transport_injects_trusted_workspaces_when_cwd_is_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tmux = TmuxSession(session_name="zf-test", dry_run=False)
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(tmux.layout, "create_slot", lambda *_a, **_kw: None)
    monkeypatch.setattr(tmux, "send_keys", lambda role_id, cmd: sent.append((role_id, cmd)))
    transport = TmuxTransport(tmux, project_root=tmp_path)
    monkeypatch.setattr(transport, "_wait_for_shell_handshake", lambda _role: None)
    monkeypatch.setattr(transport, "_agent_env_prefix", lambda _cwd: "")
    role = RoleConfig(name="auditor", instance_id="auditor", backend="antigravity", model="gemini-4-neon-high")
    transport.spawn(role, ["agy", "--model", "gemini-4-neon-high"], cwd=None)
    assert len(sent) == 1
    assert "--settings" in sent[0][1]
    assert str(tmp_path.resolve()) in sent[0][1]


# ── Batch 1 #5 & #6: Research needs_rework + all-failed short-circuit + synth cap ─


class _RecordingTransport:
    def __init__(self) -> None:
        self.sent: list[tuple[str, Path, str, object]] = []

    def send_task(self, role_name, briefing_path, prompt, *, context=None):  # noqa: ANN001
        self.sent.append((role_name, briefing_path, prompt, context))

    def is_alive(self, role_name):  # noqa: ANN001
        return True

    def capture_log(self, role_name, lines=200):  # noqa: ANN001
        return ""

    def poll_events(self):
        return []


def _research_orchestrator(tmp_path: Path):
    config = ZfConfig(
        project=ProjectConfig(name="res-test"),
        roles=[
            RoleConfig(name="r1", backend="mock", role_kind="reader"),
            RoleConfig(name="r2", backend="mock", role_kind="reader"),
            RoleConfig(name="synthesizer", backend="mock", role_kind="reader"),
        ],
        workflow=WorkflowConfig(stages=[
            WorkflowStageConfig(
                id="research-fanout",
                trigger="workflow.invoke.requested",
                topology="fanout_reader",
                roles=["r1", "r2", "synthesizer"],
                children=[
                    FanoutChildConfig(role_instance="r1", payload={"child_id": "r1"}),
                    FanoutChildConfig(role_instance="r2", payload={"child_id": "r2"}),
                ],
                aggregate=FanoutAggregateConfig(
                    mode="wait_for_all",
                    child_success_event="research.child.completed",
                    child_failure_event="research.child.failed",
                    synth_role="synthesizer",
                    success_event="research.fanout.completed",
                    failure_event="research.fanout.failed",
                ),
            ),
        ]),
    )
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    (state_dir / "kanban.json").write_text("[]\n", encoding="utf-8")
    TaskStore(state_dir / "kanban.json").add(
        Task(id="TASK-R", title="Research", status="in_progress", active_dispatch_id="disp-r")
    )
    log = EventLog(state_dir / "events.jsonl")
    transport = _RecordingTransport()
    orch = Orchestrator(state_dir, config, transport)  # type: ignore[arg-type]
    return state_dir, log, transport, orch


def test_research_fanout_needs_rework_completes_and_publishes_report(tmp_path: Path) -> None:
    state_dir, log, _transport, orch = _research_orchestrator(tmp_path)
    orch.run_once(events=[ZfEvent(
        type="workflow.invoke.requested",
        actor="web",
        task_id="TASK-R",
        correlation_id="wf-r1",
        payload={"task_id": "TASK-R", "pattern_id": "research-fanout", "dispatch_id": "disp-r", "workflow_run_id": "wf-r1"},
    )])
    dispatches = [e for e in log.read_all() if e.type == "fanout.child.dispatched"]
    fanout_id = dispatches[0].payload["fanout_id"]
    orch.run_once(events=[
        ZfEvent(
            type="research.child.completed",
            actor=ev.payload["role_instance"],
            task_id="TASK-R",
            correlation_id="wf-r1",
            payload={
                "fanout_id": fanout_id,
                "stage_id": "research-fanout",
                "child_id": ev.payload["child_id"],
                "run_id": ev.payload["run_id"],
                "role_instance": ev.payload["role_instance"],
                "status": "completed",
                "report": {"summary": "found race condition", "evidence_refs": ["src/queue_worker.py:12"]},
            },
        )
        for ev in dispatches
    ])
    orch.run_once(events=[ZfEvent(
        type="fanout.synth.completed",
        actor="synthesizer",
        task_id="TASK-R",
        correlation_id="wf-r1",
        payload={
            "fanout_id": fanout_id,
            "stage_id": "research-fanout",
            "run_id": f"run-{fanout_id}-synth",
            "role_instance": "synthesizer",
            "status": "completed",
            "summary": "Queue worker has thread-safety bugs and needs rework.",
            "research_summary": "Audit confirmed race condition in queue_worker.py.",
            "evidence_refs": ["src/queue_worker.py:12"],
            "report": {
                "summary": "Queue worker has thread-safety bugs and needs rework.",
                "recommendation": "needs_rework",
                "findings": [{"severity": "high", "path": "src/queue_worker.py", "message": "unsynchronized pop"}],
            },
        },
    )])
    events = log.read_all()
    agg = next(e for e in events if e.type == "fanout.aggregate.completed" and e.payload.get("fanout_id") == fanout_id)
    assert agg.payload["status"] == "completed"
    assert agg.payload["recommendation"] == "needs_rework"
    assert agg.payload.get("research_artifact_ref")
    assert (state_dir / agg.payload["research_artifact_ref"]).is_file()
    assert any(e.type == "research.fanout.completed" for e in events)
    assert not any(e.type == "research.fanout.failed" for e in events)


def test_research_fanout_all_children_failed_skips_synth(tmp_path: Path) -> None:
    _state_dir, log, transport, orch = _research_orchestrator(tmp_path)
    orch.run_once(events=[ZfEvent(
        type="workflow.invoke.requested",
        actor="web",
        task_id="TASK-R",
        correlation_id="wf-r2",
        payload={"task_id": "TASK-R", "pattern_id": "research-fanout", "dispatch_id": "disp-r", "workflow_run_id": "wf-r2"},
    )])
    dispatches = [e for e in log.read_all() if e.type == "fanout.child.dispatched"]
    fanout_id = dispatches[0].payload["fanout_id"]
    sent_before = len(transport.sent)
    orch.run_once(events=[
        ZfEvent(
            type="research.child.failed",
            actor=ev.payload["role_instance"],
            task_id="TASK-R",
            correlation_id="wf-r2",
            payload={
                "fanout_id": fanout_id,
                "stage_id": "research-fanout",
                "child_id": ev.payload["child_id"],
                "run_id": ev.payload["run_id"],
                "role_instance": ev.payload["role_instance"],
                "status": "failed",
                "reason": "provider_trust_interactive",
            },
        )
        for ev in dispatches
    ])
    events = log.read_all()
    assert len(transport.sent) == sent_before
    assert not any(e.type == "fanout.synth.dispatched" for e in events)
    assert any(e.type == "research.fanout.failed" for e in events)


def test_synth_interactive_prompt_deferral_is_bounded() -> None:
    runtime = SimpleNamespace()
    results = [
        should_defer_synth_interactive_prompt(
            runtime, fanout_id="f-1", run_id="run-1", blocker="trust_prompt",
        )
        for _ in range(MAX_SYNTH_INTERACTIVE_DEFERRALS + 2)
    ]
    assert results[:MAX_SYNTH_INTERACTIVE_DEFERRALS] == [True] * MAX_SYNTH_INTERACTIVE_DEFERRALS
    assert results[MAX_SYNTH_INTERACTIVE_DEFERRALS:] == [False, False]


# ── Batch 1 #10: cost.usage.blackout exempts antigravity ───────────────────────


def test_cost_blackout_skips_antigravity_and_keeps_codex(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    log.append(ZfEvent(type="task.dispatched", ts=_ts(300), task_id="T-1", payload={"role_instance": "fix-lane-0"}))

    agy_cfg = ZfConfig(
        project=ProjectConfig(name="agy"),
        roles=[RoleConfig(name="fix-lane", instance_id="fix-lane-0", backend="antigravity")],
    )
    assert _emit_cost_blackout_if_needed(
        event_log=log, event_writer=writer, state_dir=state_dir,
        state=TickServiceState(), intervals=TickServiceIntervals(), config=agy_cfg,
    ) is False

    codex_cfg = ZfConfig(
        project=ProjectConfig(name="cdx"),
        roles=[RoleConfig(name="fix-lane", instance_id="fix-lane-0", backend="codex")],
    )
    assert _emit_cost_blackout_if_needed(
        event_log=log, event_writer=writer, state_dir=state_dir,
        state=TickServiceState(), intervals=TickServiceIntervals(), config=codex_cfg,
    ) is True


# ── Batch 2 #7: Channel antigravity inheritance & dispatch ─────────────────────


def test_channel_supports_antigravity_inheritance_and_dispatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert normalize_provider("antigravity-headless") == "antigravity"
    assert normalize_provider("agy") == "antigravity"
    assert HEADLESS_BACKENDS["antigravity"] == "antigravity-headless"

    cfg = ZfConfig(project=ProjectConfig(name="ch-agy"))
    payload, _preview, err = normalize_channel_setup_submit_payload(
        {"template_id": "prd-clarification", "mode": "clarification", "name": "Test"},
        config=cfg,
        main_backend="antigravity-headless",
        main_model="gemini-4-neon-high",
    )
    assert err == ""
    assert payload["overrides"]["backend"] == "antigravity"
    assert any(
        slot.get("model") == "gemini-4-neon-high"
        for slot in (payload["overrides"].get("role_overrides") or {}).values()
    )

    # Dispatch pending reply through real ControlledActionService + stubbed antigravity-headless backend
    from zf.runtime.control_actions import ControlledActionService
    from zf.web.headless_agent import HeadlessTurnResult

    monkeypatch.setattr(
        "zf.runtime.channel_message_ingress.dispatch_channel_replies_background",
        lambda *_args, **_kwargs: None,
    )

    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    (state_dir / "kanban.json").write_text("[]\n", encoding="utf-8")
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    svc = ControlledActionService(state_dir, writer, project_root=tmp_path, config=cfg)
    created = svc.execute(
        action="channel-create",
        requested_action="channel-create",
        payload={
            "channel_id": "ch-agy",
            "name": "Agy Channel",
        },
        requested=ZfEvent(type="control.action.requested", actor="operator", payload={}),
    )
    assert created["ok"] is True
    added = svc.execute(
        action="channel-invite-member",
        requested_action="channel-invite-member",
        payload={
            "channel_id": "ch-agy",
            "member_id": "arch",
            "channel_role": "arch",
            "member_type": "provider_agent",
            "provider": "antigravity",
            "backend": "antigravity",
            "model": "gemini-4-neon-high",
            "permission_profile": "read_only",
        },
        requested=ZfEvent(type="control.action.requested", actor="operator", payload={}),
    )
    assert added["ok"] is True
    posted = svc.execute(
        action="channel-post-message",
        requested_action="channel-post-message",
        payload={
            "channel_id": "ch-agy",
            "thread_id": "main",
            "text": "@arch check status",
            "dispatch_policy": "trigger_only",
            "source_refs": {"dispatch_policy": "trigger_only"},
        },
        requested=ZfEvent(type="control.action.requested", actor="operator", payload={}),
    )
    assert posted["ok"] is True

    called_models: list[str] = []

    class _StubAgy:
        def available(self) -> bool:
            return True

        def run_turn(self, **kwargs):
            called_models.append(str(kwargs.get("model") or ""))
            return HeadlessTurnResult(
                ok=True,
                status="completed",
                backend="antigravity-headless",
                thread_id=kwargs["thread_id"],
                provider_session_id="sess-agy-1",
                reply="Gemini 4 channel reply ok.",
                messages=[],
                usage={},
                resumed=False,
            )

    res = dispatch_pending_replies(
        state_dir=state_dir,
        project_root=tmp_path,
        writer=writer,
        channel_id="ch-agy",
        actor="zf-cli",
        source="test",
        allow_queued=True,
        headless_backends={"antigravity-headless": _StubAgy()},
    )
    assert len(res.completed) == 1
    assert called_models == ["gemini-4-neon-high"]


# ── Batch 2 #8: Ship rollback preserves untracked files & final gate timeout ───


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def test_ship_failed_gate_preserves_preexisting_untracked_files(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "T")
    (tmp_path / "README.md").write_text("seed\n", encoding="utf-8")
    _git(tmp_path, "add", "README.md")
    _git(tmp_path, "commit", "-q", "-m", "init")
    _git(tmp_path, "branch", "-M", "main")
    _git(tmp_path, "checkout", "-q", "-B", "candidate/F-1", "main")
    (tmp_path / "feat.py").write_text("x = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "feat.py")
    _git(tmp_path, "commit", "-q", "-m", "feat")
    _git(tmp_path, "checkout", "-q", "main")

    # Pre-existing user untracked files MUST survive rollback.
    (tmp_path / ".env.local").write_text("SECRET=keep\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("keep me\n", encoding="utf-8")

    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    (state_dir / "kanban.json").write_text("[]\n", encoding="utf-8")
    cfg = ZfConfig(
        project=ProjectConfig(name="ship-safe", state_dir=".zf"),
        runtime=RuntimeConfig(
            workdirs=WorkdirConfig(enabled=True, mode="worktree"),
            git=GitIsolationConfig(
                ship_target_branch="main",
                landing_use_isolated_worktree=False,
                ship_final_command="python3 -c \"from pathlib import Path; Path('gate_junk.tmp').write_text('x'); raise SystemExit(1)\"",
            ),
        ),
    )
    log = EventLog(state_dir / "events.jsonl")
    log.append(ZfEvent(type="candidate.ready", actor="zf-cli", payload={"pdd_id": "F-1", "branch": "candidate/F-1"}))
    svc = ShipService(state_dir=state_dir, project_root=tmp_path, config=cfg, event_log=log)
    res = svc.ship(pdd_id="F-1", event_writer=EventWriter(log))
    assert res.status == "blocked"
    assert (tmp_path / ".env.local").read_text(encoding="utf-8") == "SECRET=keep\n"
    assert (tmp_path / "notes.md").read_text(encoding="utf-8") == "keep me\n"
    assert not (tmp_path / "gate_junk.tmp").exists()


def test_ship_worktree_final_gate_timeout(tmp_path: Path) -> None:
    err = _run_final_gate_in_worktree(tmp_path, "python3 -c 'import time; time.sleep(5)'", timeout_s=1)
    assert "timed out" in err


# ── Batch 2 #9: EventIndex cross-process stale read ────────────────────────────


def test_event_log_detects_cross_process_append_for_task_queries(tmp_path: Path) -> None:
    log_path = tmp_path / "events.jsonl"
    orch_log = EventLog(log_path)
    orch_writer = EventWriter(orch_log)
    orch_writer.append(ZfEvent(type="task.dispatched", actor="orchestrator", task_id="T-CROSS", payload={}))
    assert [e.type for e in orch_log.events_for_task("T-CROSS")] == ["task.dispatched"]

    # Simulate external process (`zf emit`) appending to the same events.jsonl.
    worker_log = EventLog(log_path)
    worker_log.append(ZfEvent(type="dev.build.done", actor="dev-lane-0", task_id="T-CROSS", payload={}))

    assert [e.type for e in orch_log.events_for_task("T-CROSS")] == ["task.dispatched", "dev.build.done"]
    assert [e.type for e in orch_log.query(task_id="T-CROSS")] == ["task.dispatched", "dev.build.done"]
    latest = orch_writer._latest_task_event("T-CROSS")
    assert latest is not None and latest.type == "dev.build.done"


# ── Batch 2 #11: Security, CAS, LKG, Preview, Schema, Feishu signing ───────────


def test_event_writer_preserves_cas_check_in_blocking_schema_mode(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    log.append(ZfEvent(type="task.created", actor="web", task_id="T-1", payload={}))
    stale_offset = log.current_offset()
    log.append(ZfEvent(type="task.dispatched", actor="orchestrator", task_id="T-1", payload={}))

    registry = EventSchemaRegistry(
        rules={"dev.build.done": EventSchemaRule(event_type="dev.build.done", required=["summary"], non_empty=["summary"])},
    )
    writer = EventWriter(log, schema_registry=registry, schema_mode="blocking")
    with pytest.raises(EventLedgerAdvanced):
        writer.append(
            ZfEvent(type="dev.build.done", actor="dev", task_id="T-1", payload={}),
            expected_offset=stale_offset,
        )


def test_infer_state_dir_supports_v1_and_multidoc_zf_yaml(tmp_path: Path) -> None:
    cfg_path = tmp_path / "zf.yaml"
    cfg_path.write_text(
        "apiVersion: zaofu.dev/v1\nkind: Workflow\nmetadata:\n  name: wf\n---\n"
        "apiVersion: zaofu.dev/v1\nkind: Controller\nspec:\n  project:\n    name: demo\n    state_dir: .zf-custom\n",
        encoding="utf-8",
    )
    assert infer_state_dir(cfg_path) == tmp_path / ".zf-custom"


def test_event_schema_non_empty_rejects_whitespace_and_empty_dict() -> None:
    registry = EventSchemaRegistry(
        rules={"test.ev": EventSchemaRule(event_type="test.ev", required=["summary", "meta"], non_empty=["summary", "meta"])},
    )
    violations = registry.validate(
        ZfEvent(type="test.ev", actor="dev", payload={"summary": "   \t\n", "meta": {}})
    )
    paths = {v.field_path for v in violations}
    assert "payload.summary" in paths
    assert "payload.meta" in paths


def test_file_preview_check_blocks_state_dir_through_symlinked_root(tmp_path: Path) -> None:
    real_root = tmp_path / "real"
    real_root.mkdir()
    state = real_root / "state"
    state.mkdir()
    link_root = tmp_path / "link"
    link_root.symlink_to(real_root)
    with pytest.raises(ValueError, match="unsafe path"):
        preview_check(link_root, state.resolve(), "state/events.jsonl")


def test_web_read_only_without_local_account_blocks_create_task(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from zf.web.server import create_app

    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    (state_dir / "kanban.json").write_text("[]\n", encoding="utf-8")
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "tok-secret")
    app = create_app(state_dir, read_only=True, local_account=None)
    client = TestClient(app)
    resp = client.post(
        "/api/actions/create-task",
        json={"title": "blocked"},
        headers={"X-ZF-Web-Token": "tok-secret"},
    )
    assert resp.status_code == 403


def test_feishu_event_log_helper_enforces_project_signing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZF_TEST_FEISHU_SIGNING_SECRET", "s3cr3t-key")
    (tmp_path / "zf.yaml").write_text(
        'version: "2.0"\n'
        "project:\n  name: signed-feishu\n  state_dir: .zf\n"
        "security:\n  event_signing:\n    enabled: true\n    secret_env: ZF_TEST_FEISHU_SIGNING_SECRET\n"
        "roles:\n  - name: dev\n    backend: mock\n",
        encoding="utf-8",
    )
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    signed_log = EventLog(state_dir / "events.jsonl", signer=EventSigner(b"s3cr3t-key"))
    signed_log.append(ZfEvent(type="task.created", actor="web", task_id="T-1", payload={}))
    # Forge an unsigned judge.passed line directly on disk.
    EventLog(state_dir / "events.jsonl").append(
        ZfEvent(type="judge.passed", actor="forger", task_id="T-1", payload={})
    )

    loaded = event_log_for_state_dir(state_dir).read_all()
    assert [e.type for e in loaded] == ["task.created", "event.malformed"]
