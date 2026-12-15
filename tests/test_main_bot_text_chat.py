"""Main Agent capability evidence and native tool-free chat at the action boundary."""

import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.test_main_bot_spec008 import _setup_state
from zf.web import main_bot_providers
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.main_bot_runtime import build_turn_diagnostics
from zf.web.server import create_app

ACTION = "/api/projects/default/actions/chat-orchestrator"
API = "/api/projects/default/main-bot"
AUTH = {"x-zf-web-token": "chat-test"}
BODY = dict(source="main-bot", project_id="default", conversation_id="kanban-agent:default",
            thread_key="orders", backend="claude-headless", sync=True, text_only=True,
            message="Reply with a proposal as an example.", permission_profile="read_only")


@pytest.fixture
def chat(tmp_path, monkeypatch):
    root, state = _setup_state(tmp_path)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "chat-test")
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(main_bot_providers, "_login", lambda backend: "configured")
    for name in ("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD", "ZF_KANBAN_AGENT_CLAUDE_CMD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_TOOLS", "Bash,Read")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    calls = tmp_path / "calls.jsonl"
    cli = tmp_path / "claude"
    cli.write_text(r"""#!/usr/bin/env python3
import json, os, sys
if '--help' in sys.argv:
    print('--tools --strict-mcp-config --safe-mode --no-session-persistence --disable-slash-commands')
    sys.exit()
prompt = json.loads(sys.stdin.readline())['message']['content']
with open(os.path.join(os.path.dirname(__file__), 'calls.jsonl'), 'a') as f:
    print(json.dumps([sys.argv, os.getcwd(), prompt]), file=f)
if os.getenv("TEST_DELAY"):
    import time
    time.sleep(15)
tools = ['Read'] if os.getenv('TEST_EXPOSE_TOOLS') else []
print(json.dumps(dict(type='system', subtype='init', session_id='fresh', tools=tools, mcp_servers=[])))
answer = '{"action_proposal":{"action":"create-task","payload":{"title":"test"}}}'
print(json.dumps(dict(type='assistant', message=dict(content=[dict(type='text', text=answer)]))))
print(json.dumps(dict(type='result', result=answer, usage=dict(input_tokens=19, output_tokens=8))))
""")
    cli.chmod(0o755)
    with TestClient(create_app(state, project_root=root)) as client:
        yield client, state, calls


@pytest.mark.parametrize("backend,native", [("codex-headless", "codex"), ("claude-headless", "claude-code")])
def test_picker_obeys_managed_model_policy_even_after_cached_selection(chat, monkeypatch, backend, native):
    from zf.integrations.controller import model_catalog

    client, state, _ = chat
    url = f"{API}/model-catalog?backend={backend}&thread_key=orders"
    calls = []

    def catalog(root, provider, **kwargs):
        assert provider == native and kwargs["thread_key"] == "orders" and kwargs["state_dir"] == state
        calls.append(provider)
        if len(calls) > 1:
            raise model_catalog.ModelAccessError("model_not_allowed")
        return {"backend": backend, "models": [{"model": "approved"}], "session_defaults": {"model": "approved"}}

    monkeypatch.setattr(model_catalog, "web_catalog", catalog)
    assert client.get(url).status_code in {401, 403}
    assert not calls
    result = client.get(url, headers=AUTH)
    assert result.json()["models"] == [{"model": "approved"}]
    assert result.headers["cache-control"] == "no-store"
    denied = client.get(url, headers=AUTH)
    assert denied.status_code == 403 and denied.json()["error"] == "model_not_allowed"


def send(client, **overrides):
    return client.post(ACTION, headers=AUTH, json={
        "project_id": "default", "actor": "web", "payload": {**BODY, **overrides},
    })


def test_inventory_distinguishes_credential_configuration_and_tool_support(chat, monkeypatch):
    client, _, calls = chat
    rows = {row["id"]: row for row in client.get(API + "/providers").json()["providers"]}
    assert rows["claude-headless"]["text_only"] is True
    for name, row in rows.items():
        assert row["inference"] == row["tool_execution"] == "untested"
        if name != "claude-headless":
            assert not row["text_only"]
    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD", "claude --tools default")
    assert send(client).status_code == 409
    assert not calls.exists()


def test_web_and_provider_rejections_precede_admission(chat, monkeypatch):
    client, state, calls = chat
    denied = client.post(ACTION, json={"project_id": "default", "payload": BODY})
    assert denied.status_code == 403 and denied.json()["error_kind"] == "web_authorization"
    monkeypatch.setattr(main_bot_providers, "_login", lambda backend: "workspace_credential_unavailable")
    rejected = send(client)
    assert rejected.status_code == 409 and rejected.json()["error_kind"] == "provider_credentials"
    assert not calls.exists() and not AgentTurnStore(state).list_turns()


@pytest.mark.parametrize(("reason", "kind", "inference"), [
    ("Codex sandbox unsupported. The command probe failed before model inference. bwrap", "tool_sandbox", "not_started"),
    ("401 CLI login required", "provider_credentials", "rejected"),
    ("API Error: 429 token quota", "provider_quota", "rejected"),
    ("connection timed out", "provider_connection", "unknown"),
    ("permission drift", "tool_permissions", "unknown"),
])
def test_failure_evidence(reason, kind, inference):
    diag = build_turn_diagnostics(dict(backend="codex-headless", state="failed", terminal_reason=reason))
    assert diag["error_kind"] == kind and diag["inference"] == inference
    assert "workspace_writer" not in diag["remediation"]
    if inference == "not_started":
        assert diag["tool_execution"] == "blocked" and diag["tokens_in"] is None


def test_reject_incompatible_requests_without_dispatch(chat):
    client, state, calls = chat
    for extra in (dict(text_only="false"), dict(text_only=1), dict(text_only=None),
                  dict(source="main-bot-team"), dict(source="web-channel-workflow-plan"),
                  dict(task_id="worker"), dict(channel_id="group"), dict(image_inputs=[{}]),
                  dict(permission_profile="workspace_writer"), dict(permission_profile="project_writer"),
                  dict(attachment_refs=["a"]), dict(plan_response={}), dict(mode="projection_first"),
                  dict(worker_followup={}), dict(message="/compact"), dict(message="/run-workflow do something"),
                  dict(thinking_level="--tools"),
                  dict(backend="deterministic"), dict(backend="codex-headless"),
                  dict(backend="antigravity-headless"), dict(backend="dsh-headless"), dict(backend="qoder-headless")):
        response = send(client, **extra)
        assert response.status_code in {400, 409, 422}, (extra, response.text)
    assert not calls.exists() and not AgentTurnStore(state).list_turns()


def test_text_cannot_trigger_a_channel_command(chat):
    client, _, calls = chat
    result = client.post("/api/actions/channel-post-message", headers=AUTH, json={
        "channel_id": "orders", "message": "/run-workflow do something", "text_only": True,
    })
    assert result.status_code == 400 and "direct Main Agent" in result.json()["reason"]
    assert not calls.exists()


def test_native_text_only_isolated_metered_and_inert(chat, monkeypatch):
    client, state, calls = chat
    bindings = []
    monkeypatch.setattr("zf.integrations.controller.execution.project_binding", lambda cwd: bindings.append(cwd))
    monkeypatch.setattr("zf.web.plan_runtime.prepare_headless_action_reply",
                        lambda *a, **kw: pytest.fail("text is not an action"))
    monkeypatch.setattr("zf.web.main_bot_prd_actions.register_headless_prd",
                        lambda *a, **kw: pytest.fail("text is not a PRD"))
    for _ in range(2):
        res = send(client, model="sonnet")
        assert res.is_success, res.text
        data = res.json()
        assert data["reply"]["text_only"] and "action_proposal" in data["reply"]["answer"]
        assert "action_proposal" not in data["reply"]
        diag = client.get(API + "/turns/" + data["turn_id"] + "/diagnostics").json()
        assert (diag["tokens_in"], diag["tokens_out"]) == (19, 8)
        assert (diag["inference"], diag["tool_execution"]) == ("completed", "disabled")
        assert diag["terminal_reason"] == "provider_completed"
        assert diag["error_kind"] == diag["remediation"] == ""
        assert diag["web_authorization"] == diag["provider_credentials"] == "accepted"
    assert bindings == [state.parent, state.parent]
    launches = [json.loads(row) for row in calls.read_text().splitlines()]
    assert len(launches) == 2 and launches[0][1] != launches[1][1]
    for args, cwd, prompt in launches:
        assert not Path(cwd).exists()
        assert BODY["message"] in str(prompt) and "kanban-agent" not in str(prompt)
        assert args.count("--tools") == 1 and args[args.index("--tools") + 1] == ""
        assert args[args.index("--permission-mode") + 1] == "dontAsk"
        assert {"--safe-mode", "--disable-slash-commands", "--strict-mcp-config", "--no-session-persistence"} <= set(args)
        assert "--resume" not in args and "Bash,Read" not in args


def test_protocol_violation_never_falls_back_to_agent(chat, monkeypatch):
    client, state, calls = chat
    monkeypatch.setenv("TEST_EXPOSE_TOOLS", "1")
    response = send(client)
    assert response.status_code == 503 and "text-only protocol" in response.json()["reason"]
    assert not response.json()["reply"]["answer"]
    assert len(calls.read_text().splitlines()) == 1
    assert AgentTurnStore(state).list_turns()[0]["state"] == "failed"


def test_text_cancel_targets_attempt_and_rejects_steer_queue_interrupt(chat, monkeypatch):
    client, state, calls = chat
    monkeypatch.setenv("TEST_DELAY", "1")
    monkeypatch.setenv("ZF_KANBAN_AGENT_HEADLESS_SYNC", "0")
    turn_id = send(client, sync=False).json()["turn_id"]
    store = AgentTurnStore(state)
    for _ in range(100):
        if calls.exists():
            break
        time.sleep(0.05)
    assert calls.exists()
    control = f"/api/projects/default/webchat/turns/{turn_id}/control"
    for kind in ("steer", "interrupt"):
        assert client.post(control, headers=AUTH, json={"operation": kind, "message": "extra"}).status_code == 409
    for extra in ({"source_turn_id": turn_id}, {"text_only": True}):
        assert client.post("/api/projects/default/webchat/queue", headers=AUTH, json={
            "conversation_id": BODY["conversation_id"], "thread_id": "orders", "message": "extra", **extra,
        }).status_code == 409
    response = client.post(control, headers=AUTH, json={"operation": "cancel"})
    assert response.is_success and response.json()["process"]["process_terminated"]
    assert store.get(turn_id)["state"] == "cancelled"
    assert not store.list_queue(project_id="default", conversation_id=BODY["conversation_id"], thread_id="orders")
    for _ in range(100):
        if not Path(json.loads(calls.read_text())[1]).exists():
            break
        time.sleep(0.05)
    assert not Path(json.loads(calls.read_text())[1]).exists()


def test_lost_owner_cannot_restart_text_request_with_tools(chat):
    from zf.web.server import _handle_chat_orchestrator
    from zf.web.webchat_execution_bridge import schedule_durable_webchat_recovery

    _, state, calls = chat
    store = AgentTurnStore(state)
    turn, _ = store.submit(project_id="default", conversation_id=BODY["conversation_id"],
                           thread_id="orders", backend=BODY["backend"], permission_profile="read_only",
                           request={"payload": BODY, "message": BODY["message"]}, idempotency_key="lost")
    store.claim(turn["turn_id"], owner="gone")
    store.reconcile_expired(now="2099-01-01T00:00:00Z")
    assert schedule_durable_webchat_recovery(
        state_dir=state, project_root=state.parent, config=None, chat_handler=_handle_chat_orchestrator,
    ) == 0
    assert store.get(turn["turn_id"])["state"] == "failed"
    assert not calls.exists()
