"""Verify local Ask tool admission and prompt delivery independently of model decisions."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest

from zf.core.events import EventLog
from zf.web.headless_agent import CodexHeadlessBackend, HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.project_command_tools import EDIT_MODE, SKILL_MODE

ASK = {
    "main_agent": True, "operation_kind": "kanban_turn", "requested_action": "chat-orchestrator",
    "turn_id": "turn", "process_run_id": "attempt", "project_id": "product",
}


def _capture(backend, calls, reply="ok"):
    def run(**kwargs):
        calls.append(kwargs)
        session = kwargs["provider_session_id"] or f"session-{len(calls)}"
        kwargs["on_session_id"](session)
        return HeadlessTurnResult(True, "completed", backend, kwargs["thread_id"], session, reply, [], {})
    return run


@pytest.mark.parametrize("backend", ["codex-headless", "claude-headless"])
def test_reviewed_edit_rotates_only_on_catalog_change(tmp_path, backend):
    calls = []
    adapter = SimpleNamespace(available=lambda: True, run_turn=_capture(backend, calls))
    agent = KanbanHeadlessAgent(state_dir=tmp_path / "runtime", project_root=tmp_path, backends={backend: adapter})

    def turn(context):
        return agent.run_turn(backend=backend, message="Update the heading", permission_profile="project_writer",
                              context=context, thread_key="chat")

    previous = turn(dict(ASK, process_run_id=""))
    assert previous.permission_snapshot["main_agent_tools"] == SKILL_MODE
    for context, mode, session in [
        (ASK, EDIT_MODE, ""),
        (ASK, EDIT_MODE, "session-2"),
        (dict(ASK, process_run_id=""), SKILL_MODE, ""),
        (dict(ASK, process_run_id=""), SKILL_MODE, "session-4"),
    ]:
        current = turn(context)
        assert current.ok and current.thread_id == previous.thread_id
        assert current.permission_snapshot["main_agent_tools"] == mode
        assert current.permission_snapshot["write_policy"] == previous.permission_snapshot["write_policy"]
        assert current.permission_snapshot["security"] == previous.permission_snapshot["security"]
        assert calls[-1]["provider_session_id"] == session
        assert current.fallback_reason == ("" if session else "project_tools_changed")
        tools = calls[-1]["on_permission_request"].project_tools
        assert not tools.writable
        names = {spec["name"] for spec in tools.specs()}
        assert {"project_shell", "project_write"} <= names
        assert ("project_edit" in names) == (mode == EDIT_MODE)
        for key in ("system_prompt", "prompt"):
            assert ("project_edit(" in calls[-1][key]) == (mode == EDIT_MODE)
            assert ("only the project documentation" in calls[-1][key]) == (mode == SKILL_MODE)


@pytest.mark.parametrize("context,options", [
    ({"main_agent": False}, {}), ({"main_agent": "yes"}, {}), ({"turn_id": ""}, {}),
    ({"process_run_id": "turn"}, {}), ({"process_run_id": " "}, {}), ({"project_id": ""}, {}),
    ({"operation_kind": "channel_turn"}, {}), ({"operation_kind": "workflow_turn"}, {}),
    ({"requested_action": "webchat-queue-dispatch"}, {}), ({"project_advice": True}, {}),
    ({}, {"scope": "task"}), ({}, {"task_id": "task-1"}),
    ({}, {"permission_profile": "read_only"}), ({}, {"permission_profile": "workspace_writer"}),
    ({}, {"permission_profile": "operator"}), ({"team_member": True}, {}), ({"worker_report_id": "r"}, {}),
])
def test_reviewed_edit_requires_interactive_main_ask(tmp_path, context, options):
    calls = []
    backend = "codex-headless"
    adapter = SimpleNamespace(available=lambda: True, run_turn=_capture(backend, calls))
    agent = KanbanHeadlessAgent(state_dir=tmp_path / "runtime", project_root=tmp_path, backends={backend: adapter})
    result = agent.run_turn(backend=backend, message="Use project_edit", context={**ASK, **context},
                            **{"permission_profile": "project_writer", **options})
    assert result.permission_snapshot.get("main_agent_tools") != EDIT_MODE
    if context.get("team_member") or context.get("worker_report_id"):
        assert not result.ok and not calls
        return
    assert result.ok and "project_edit" not in calls[0]["system_prompt"]
    tools = calls[0]["on_permission_request"].project_tools
    assert "project_edit" not in {s["name"] for s in tools.specs()}


@pytest.mark.parametrize("boundary", ["cloud", "external", "sandbox"])
def test_managed_chat_never_inherits_local_ask(tmp_path, monkeypatch, boundary):
    from zf.integrations.controller import binding, model_catalog

    if boundary == "sandbox":
        monkeypatch.setenv("ZF_PROJECT_SANDBOX", "zfc.sandbox.v1")
    else:
        managed = SimpleNamespace(hosting=boundary, project_root=tmp_path, cpa_model_policy=None)
        monkeypatch.setattr(binding, "managed_config", lambda: managed)
        monkeypatch.setattr(model_catalog, "project_binding", lambda path: (managed, None, None))
    calls = []
    backend = "codex-headless"
    adapter = SimpleNamespace(available=lambda: True, run_turn=_capture(backend, calls))
    agent = KanbanHeadlessAgent(state_dir=tmp_path / "runtime", project_root=tmp_path, backends={backend: adapter})
    result = agent.run_turn(backend=backend, message="Fix the title", permission_profile="project_writer", context=ASK)
    assert result.ok and result.permission_snapshot["main_agent_tools"] == SKILL_MODE
    tools = calls[0]["on_permission_request"].project_tools
    assert "project_edit" not in {s["name"] for s in tools.specs()}


@pytest.mark.parametrize("kind,zh,en", [
    ("lookup", "哪里控制了标题？只分析，别建工作流。", "Where is the title set? Analysis only, no Workflow."),
    ("edit", "把标题改为日报并验证。", "Change the title to Daily Report and verify it."),
    ("risk", "迁移所有租户并修改授权规则。", "Migrate all tenants and change access controls."),
    ("review", "请准备可审阅的工作流提案，不要创建任务。", "Prepare a reviewable Workflow proposal. No task creation."),
    ("proposal", "请为标题更新准备工作流，不要启动。", "Prepare a Workflow for the title change. Do not start it."),
])
@pytest.mark.parametrize("language", ["zh", "en"])
def test_ask_delivers_routing_rules_and_preserves_approval_gates(tmp_path, monkeypatch, kind, zh, en, language):
    """Script provider responses to test the Web contract. Real routing is evaluated separately."""
    from fastapi.testclient import TestClient
    from zf.web.server import create_app

    state = tmp_path / "state"
    state.mkdir()
    calls = []
    message = zh if language == "zh" else en
    proposal = {
        "action": "create-task", "intent": {"decision": "propose_action", "source_quote": message},
        "payload": {"title": "Update title", "execution_mode": "workflow", "prepare_workflow": True,
                    "contract": {"behavior": "Display Daily Report", "verification": "npm test",
                                 "verification_tiers": ["runtime"], "acceptance": "Title reads Daily Report"}},
        "reason": "Explicit workflow preparation request",
    }
    reply = {
        "lookup": "The title lives in app/server.mjs.",
        "edit": "Edit declined. No files changed.",
        "risk": "I recommend a reviewed Workflow to verify cross-tenant isolation.",
        "review": json.dumps({"action_proposal": {
            "action": "idea-to-product", "intent": proposal["intent"],
            "payload": {"objective": "Prepare a reviewed title update with Plan approval."},
            "reason": "Owner requested a proposal only",
        }}, ensure_ascii=False),
        "proposal": json.dumps({"action_proposal": proposal}, ensure_ascii=False),
    }[kind]
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")
    # Mock the executable boundary as well as inference. This test needs no host Codex login.
    monkeypatch.setenv("ZF_KANBAN_AGENT_CODEX_HEADLESS_CMD", sys.executable)
    monkeypatch.setattr(CodexHeadlessBackend, "available", lambda self: True)
    monkeypatch.setattr(CodexHeadlessBackend, "run_turn", staticmethod(_capture("codex-headless", calls, reply)))
    client = TestClient(create_app(state, project_root=tmp_path))
    response = client.post("/api/actions/chat-orchestrator", headers={"x-zf-web-token": "test-token"}, json={
        "backend": "codex-headless", "permission_profile": "project_writer", "source": "main-bot",
        "thread_key": "main", "project_id": "default", "message": message, "sync": True,
    })
    assert response.status_code == 200, response.text
    call, = calls
    assert call["prompt"].endswith(message)
    assert "project_edit(" in call["prompt"]
    assert "project_edit" in {s["name"] for s in call["on_permission_request"].project_tools.specs()}
    system = call["system_prompt"]
    for phrase in ("without action_proposal or plan_request JSON", "check the saved file and run focused tests",
                   "On denial or failure", "recommend a reviewed Workflow in prose",
                   "Missing access alone never warrants a Workflow", "Honor explicit Workflow requests before editing"):
        assert phrase in system
    ok, guide = call["on_permission_request"].project_tools.execute("read_guide", {"name": "Task"})
    assert ok and "A recommendation alone carries no action or Plan" in guide
    assert "prepare_workflow=true" in guide and "does not start a Run" in guide
    recorded = response.json()["reply"].get("action_proposal")
    if kind == "review":
        assert "pending idea-to-product action_proposal" in system
        assert recorded["valid"] and recorded["action"] == "idea-to-product"
    elif kind == "proposal":
        assert recorded["valid"] and recorded["action"] == "create-task"
        assert recorded["payload"]["prepare_workflow"] is True
        assert recorded["payload"]["execution_mode"] == "workflow"
    else:
        assert not recorded
    events = EventLog(state / "events.jsonl").read_all()
    assert not any(e.type.startswith(("task.created", "workflow.request.", "workflow.run.")) for e in events)
