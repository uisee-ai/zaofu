import json

import pytest

from tests.test_web_workflow_proposals import _client
from zf.cli.main import main
from zf.core.events.log import EventLog
from zf.runtime.workflow_requests import load_workflow_request, hydrate_workflow_requirement
from zf.web.run_workflow_command import workflow_command


GOAL = "Compare release A with B.\n  Preserve   this criterion."
TOKEN = {"x-zf-web-token": "test-token"}


@pytest.mark.parametrize(("surface", "endpoint", "data"), [
    ("kanban_agent", "/api/actions/chat-orchestrator",
     {"message": "/run-workflow " + GOAL, "conversation_id": "board", "thread_key": "work", "turn_id": "turn1"}),
    ("channel", "/api/channels/ch-public/messages",
     {"text": "/run-workflow " + GOAL, "role": "user", "thread_id": "work", "client_message_id": "msg1"}),
])
def test_dashboard_command_prepares_once_and_keeps_origin(tmp_path, monkeypatch, surface, endpoint, data):
    client, state = _client(tmp_path, monkeypatch)
    assert client.post(endpoint, json=data).status_code in (401, 403)
    resp = client.post(endpoint, headers=TOKEN, json=data)
    first = resp.json()
    assert resp.status_code == 202 and first["status"] == "synthesis_queued", first
    second = client.post(endpoint, headers=TOKEN, json=data).json()
    assert second["request_id"] == first["request_id"]
    request = load_workflow_request(state, first["request_id"])
    assert request["kind"] == "workflow"
    assert request["revision"] == first["request_revision"]
    assert request["origin_binding"]["surface"] == surface
    assert "work" in request["origin_binding"].values()
    assert hydrate_workflow_requirement(state, request)["objective"] == GOAL
    assert not any(e.type == "workflow.invoke.requested" for e in EventLog(state / "events.jsonl").read_all())


def test_cli_command_uses_same_versioned_intake(tmp_path, monkeypatch, capsys):
    _, state = _client(tmp_path, monkeypatch)
    monkeypatch.chdir(tmp_path)
    assert main(["flow", "run-workflow", GOAL, "--enqueue-only", "--format", "json"]) == 0
    first = json.loads(capsys.readouterr().out)
    request = load_workflow_request(state, first["request_id"])
    assert request["kind"] == "workflow" and request["origin_binding"]["surface"] == "cli"
    assert hydrate_workflow_requirement(state, request)["objective"] == GOAL


@pytest.mark.parametrize("message", ["explain /run-workflow", "/run-workflow-example do it", "write a PRD", ""])
def test_regular_chat_remains_regular(message):
    assert workflow_command("chat-orchestrator", {"message": message}) is None


def test_only_an_explicit_human_goal_is_routed():
    with pytest.raises(ValueError, match="objective"):
        workflow_command("chat-orchestrator", {"message": "/run-workflow"})
    assert workflow_command("channel-post-message", {"role": "assistant", "text": "/run-workflow now"}) is None
