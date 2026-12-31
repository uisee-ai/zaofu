"""Regression tests for T04 verified audit fixes (Feishu auth/queue, MRO shadowing, tick reads)."""

from __future__ import annotations

import types
from pathlib import Path

from zf.cli.feishu import _verify_signed_action
from zf.core.config.loader import load_config
from zf.core.config.project_context import ProjectContext
from zf.core.config.schema import FeishuIdentityConfig, ZfConfig
from zf.core.events import EventWriter
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.task import Task, TaskContract, TaskStore
from zf.integrations.feishu.controls import ControlHandler
from zf.integrations.feishu.gateway import FeishuCommandEnvelope
from zf.integrations.feishu.transport import parse_webhook_payload
from zf.runtime.goal_terminal_settlement import select_candidate_terminal_tasks
from zf.runtime.orchestrator import WorkflowRuntimeCoordinator
from zf.runtime.run_manager import run_manager_tick


def test_feishu_verify_signed_action_rejects_present_forged_token_without_secret(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("ZF_UNSET_FEISHU_SIGN_SECRET", raising=False)
    cfg = ZfConfig()
    cfg.integrations.feishu_identity = FeishuIdentityConfig(
        enabled=True,
        action_token_secret_env="ZF_UNSET_FEISHU_SIGN_SECRET",
        require_signed_actions=False,
    )
    ctx = ProjectContext(
        project_root=tmp_path,
        config_path=tmp_path / "zf.yaml",
        state_dir=tmp_path / ".zf",
        config=cfg,
    )
    env = FeishuCommandEnvelope(command="approve", args=["T-1"], user_id="u1", chat_id="c1")

    forged = types.SimpleNamespace(payload={"action_token": "FORGED_GARBAGE_TOKEN"})
    ok, reason = _verify_signed_action(forged, env, ctx)
    assert ok is False
    assert reason == "missing_signing_secret"

    unsigned = types.SimpleNamespace(payload={})
    ok_compat, reason_compat = _verify_signed_action(unsigned, env, ctx)
    assert ok_compat is True
    assert reason_compat == "unsigned_compat"


def test_feishu_control_handler_recovers_after_write_error_and_normalizes_payload(
    tmp_path: Path,
) -> None:
    parsed = parse_webhook_payload({"type": "button_action", "user_id": "u1", "payload": "bad"})
    assert parsed is not None
    assert parsed.payload == {}

    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    handler = ControlHandler(state_dir)
    (state_dir / "events.jsonl").mkdir()
    try:
        handler.execute(FeishuCommandEnvelope(command="pause", args=[], user_id="u1", chat_id="c1"))
    except OSError:
        pass
    assert handler._processing is False
    (state_dir / "events.jsonl").rmdir()

    reply = handler.execute(FeishuCommandEnvelope(command="resume", args=[], user_id="u1", chat_id="c1"))
    assert "resume" in reply.lower()
    events = EventLog(state_dir / "events.jsonl").read_all()
    assert [e.type for e in events] == ["loop.resume_requested"]


def test_orchestrator_bootstrap_container_predicate_is_not_shadowed_by_mro() -> None:
    coordinator = WorkflowRuntimeCoordinator.__new__(WorkflowRuntimeCoordinator)
    boot_task = Task(
        id="pdd-1",
        title="Bootstrap container",
        status="backlog",
        contract=TaskContract(
            feature_id="F-1",
            evidence_contract={
                "source": "workflow_invoke_bootstrap",
                "workflow_fanout_anchor": True,
                "source_refs": {"task_map_ref": "artifacts/task_map.json"},
            },
        ),
    )
    assert coordinator._is_bootstrap_container_task(boot_task) is True
    assert coordinator._is_workflow_bootstrap_task(boot_task) is False

    terminal_ev = ZfEvent(
        type="candidate.shipped",
        actor="kernel",
        payload={"pdd_id": "pdd-1", "feature_id": "F-1"},
    )
    selected = select_candidate_terminal_tasks(
        [boot_task],
        terminal_ev,
        pdd_id="pdd-1",
        feature_id="F-1",
        is_bootstrap_task=coordinator._is_bootstrap_container_task,
        successful_task_ids=set(),
        retained_task_ids=set(),
    )
    assert [t.id for t in selected] == ["pdd-1"]


def test_idle_run_manager_tick_reuses_runtime_event_snapshot(
    tmp_path: Path, monkeypatch
) -> None:
    (tmp_path / "zf.yaml").write_text(
        'version: "1.0"\nproject:\n  name: demo\n  state_dir: .zf\n'
        "roles:\n  - name: dev\n    backend: claude\n",
        encoding="utf-8",
    )
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    TaskStore(state_dir / "kanban.json")
    elog = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(elog)
    writer.append(
        ZfEvent(
            type="run.goal.started",
            actor="kernel",
            payload={"workflow_run_id": "run-1"},
        )
    )

    orig = EventLog.read_all
    calls = 0

    def spy(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        return orig(self, *args, **kwargs)

    monkeypatch.setattr(EventLog, "read_all", spy)
    run_manager_tick(
        state_dir=state_dir,
        writer=writer,
        project_root=tmp_path,
        config=load_config(tmp_path / "zf.yaml"),
    )
    assert calls <= 3, f"expected <= 3 full read_all calls on idle tick, got {calls}"
