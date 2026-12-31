"""Exercise setup-only Channel confirmation through the actual Web and kernel boundary."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.test_kanban_plan_requests import _channel_setup_answer
from tests.test_webchat_runtime_integration import _state
from zf.core.events import EventLog
from zf.runtime.channel_projection import project_channel
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.headless_agent import HeadlessTurnResult
from zf.web.plan_extraction import normalize_plan_request


def _plan():
    return json.loads(_channel_setup_answer().split("```json")[1].split("```")[0])


@pytest.mark.mock_e2e
@pytest.mark.parametrize("action", ["channel-create-from-template", "channel-create-and-start"])
@pytest.mark.parametrize("skip", [False, True])
def test_confirm_or_skip_deferred_setup_once(tmp_path, monkeypatch, action, skip):
    from zf.web.server import create_app

    state = _state(tmp_path)
    draft = _plan()
    draft["plan_request"].update(subject_type="channel_setup", submit_action=action,
                                 discussion_seed="", submit_label="Create group")
    reply = HeadlessTurnResult(
        ok=True, status="completed", backend="codex-headless", thread_id="main",
        provider_session_id="later-session", reply=json.dumps(draft), messages=[], usage={},
    )
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")
    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent",
                        lambda **kwargs: SimpleNamespace(run_turn=lambda **kw: reply))
    client = TestClient(create_app(state, project_root=tmp_path))
    headers = {"x-zf-web-token": "test-token"}
    origin = {"project_id": "default", "conversation_id": "kanban:default"}
    initial = client.post("/api/actions/chat-orchestrator", headers=headers, json={
        **origin, "message": "先建讨论群，稍后再给需求。", "backend": "codex-headless", "sync": True,
        "thread_key": "main", "turn_id": "later-turn",
    })
    assert initial.status_code == 200, initial.text
    interaction, = AgentTurnStore(state).list_interactions(turn_id="later-turn", status="pending")
    plan = interaction["request"]
    assert plan["submit_action"] == "channel-create-from-template"
    assert all(o["submit_action"] == plan["submit_action"] for o in plan["options"])
    assert not any(e.type == "channel.created" for e in EventLog(state / "events.jsonl").read_all())
    selection = {**origin, "thread_id": "main", "plan_response": {
        "request_event_id": plan["request_event_id"], "request_id": plan["request_id"],
        "revision": plan["revision"], "question_id": plan["question_id"], "option_id": "quick", "answer": "",
    }}
    if skip:
        skip_request = {**selection, "plan_response": {**selection["plan_response"], "skipped": True}}
        endpoint = "/api/actions/kanban-plan-apply"
        assert client.post(endpoint, headers=headers, json=skip_request).status_code >= 400
        skip_request["plan_response"]["option_id"] = ""
        for _ in range(2):
            result = client.post(endpoint, headers=headers, json=skip_request)
            assert result.json().get("status") == "skipped", result.text
        assert client.post(endpoint, headers=headers, json=selection).status_code == 409
        types = [e.type for e in EventLog(state / "events.jsonl").read_all()]
        assert types.count("kanban.agent.plan.answered") == 1
        assert "channel.created" not in types
        return
    for status in ("applied", "already_applied"):
        response = client.post("/api/actions/kanban-plan-apply", headers=headers, json=selection)
        assert response.json()["status"] == status, response.text
        if status == "applied":
            assert response.json()["applied_action"] == plan["submit_action"]
            channel = project_channel(state, response.json()["channel_id"])
            assert channel["discussion"]["mode"] == "multi_lens"
            assert len(channel["members"]) == 3
    types = [e.type for e in EventLog(state / "events.jsonl").read_all()]
    assert types.count("channel.created") == types.count("kanban.agent.plan.answered") == 1
    assert not {"channel.discussion.started", "channel.message.posted",
                "channel.agent.reply.requested", "task.created"}.intersection(types)


@pytest.mark.parametrize("seed", [42, {"business_requirement": []}, ["not a requirement"]])
def test_malformed_seed_cannot_downgrade_to_creation(seed):
    draft = _plan()
    draft["plan_request"]["discussion_seed"] = seed
    assert not normalize_plan_request(draft)["valid"]


def test_create_only_rejects_a_nonempty_requirement():
    draft = _plan()
    draft["plan_request"]["submit_action"] = "channel-create-from-template"
    assert not normalize_plan_request(draft)["valid"]


@pytest.mark.parametrize("seed", [None, "   "])
def test_setup_without_a_seed_binds_only_the_previewed_roster(seed):
    draft = _plan()
    plan = draft["plan_request"]
    if seed is None:
        del plan["discussion_seed"]
    else:
        plan["discussion_seed"] = seed
    plan["options"][0]["submit_action"] = "channel-create-and-start"
    plan["options"][0]["submit_payload"] = {
        "template_id": "prd-clarification", "mode": "conversation", "channel_id": "ui-prd-group",
        "overrides": {"role_overrides": {"security_reviewer": {"enabled": False},
                                         "dev_reviewer": {"enabled": False}}},
    }
    request = normalize_plan_request(draft, plan_context={"backend": "codex-headless", "main_model": "gpt-6.2-sol"})
    assert request["valid"] and not request["discussion_seed"]
    option = request["options"][0]
    assert option["submit_action"] == request["submit_action"] == "channel-create-from-template"
    assert option["submit_payload"]["channel_id"] == "ui-prd-group"
    assert option["submit_details"]["member_count"] == 4


def _deferred_selection(writer, *, mode="conversation"):
    origin = writer.emit("user.message", actor="web", payload={"message": "Create a group to discuss later."})
    draft = _plan()
    draft["plan_request"].update(submit_action="channel-create-from-template", discussion_seed="")
    draft["plan_request"]["options"][0]["submit_payload"].update(channel_id="same-group", mode=mode)
    plan = normalize_plan_request(draft, plan_context={"originating_message_event_id": origin.id})
    assert plan["valid"], plan["validation_error"]
    event = writer.emit("kanban.agent.plan.requested", actor="web", payload={"request": plan})
    return {"plan_response": {
        "request_event_id": event.id, "request_id": plan["request_id"], "revision": plan["revision"],
        "question_id": plan["question_id"], "option_id": "quick",
    }}


@pytest.mark.parametrize("mode", ["conversation", "multi_lens"])
def test_deferred_selection_rejects_channel_created_by_another_plan(tmp_path, mode):
    from tests.test_channel_templates import _execute, _runtime

    state, log, writer, service = _runtime(tmp_path)
    first = _deferred_selection(writer)
    assert _execute(service, writer, "kanban-plan-apply", first)["status"] == "applied"
    other = _deferred_selection(writer, mode=mode)
    conflict = _execute(service, writer, "kanban-plan-apply", other)
    assert not conflict["ok"] and conflict["_status_code"] == 409
    assert project_channel(state, "ch-same-group")["discussion"]["mode"] == "conversation"
    assert _execute(service, writer, "kanban-plan-apply", first)["status"] == "already_applied"
    types = [e.type for e in log.read_all()]
    assert types.count("channel.created") == types.count("kanban.agent.plan.answered") == 1


@pytest.mark.parametrize("cut", ["channel.member.invited", "channel.discussion.mode.set", "kanban.agent.plan.answered"])
def test_deferred_retry_only_accepts_complete_setup_from_the_same_selection(tmp_path, monkeypatch, cut):
    from tests.test_channel_templates import _execute, _runtime

    _, log, writer, service = _runtime(tmp_path)
    selection = _deferred_selection(writer)
    emit = writer.emit

    def interrupt(event_type, *args, **kwargs):
        if event_type == cut:
            raise InterruptedError(cut)
        return emit(event_type, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(writer, "emit", interrupt)
        with pytest.raises(InterruptedError, match=cut):
            _execute(service, writer, "kanban-plan-apply", selection)
    skip = {"plan_response": {**selection["plan_response"], "option_id": "", "skipped": True}}
    rejected = _execute(service, writer, "kanban-plan-apply", skip)
    assert rejected["_status_code"] == 409 and rejected["status"] == "plan_channel_already_created"
    alternate = {"plan_response": {**selection["plan_response"], "option_id": "architecture"}}
    assert _execute(service, writer, "kanban-plan-apply", alternate)["_status_code"] == 409
    retry = _execute(service, writer, "kanban-plan-apply", selection)
    types = [e.type for e in log.read_all()]
    assert types.count("channel.created") == 1
    if cut == "kanban.agent.plan.answered":
        assert retry["status"] == "applied" and retry["mode"] == "conversation"
        assert types.count("channel.member.invited") == 3
        assert types.count("channel.discussion.mode.set") == types.count(cut) == 1
    else:
        assert retry["_status_code"] == 409
        assert "kanban.agent.plan.answered" not in types


def test_direct_template_creation_keeps_its_existing_channel_behavior(tmp_path):
    from tests.test_channel_templates import _execute, _runtime

    _, log, writer, service = _runtime(tmp_path)
    payload = _plan()["plan_request"]["options"][0]["submit_payload"]
    payload["channel_id"] = "same-group"
    action = "channel-create-from-template"
    assert _execute(service, writer, action, payload)["status"] == "created"
    assert _execute(service, writer, action, payload)["status"] == "existing"
    assert sum(e.type == "channel.created" for e in log.read_all()) == 1


@pytest.mark.parametrize("field, value", [("question_id", "another-question"), ("option_id", "architecture")])
def test_channel_confirmation_requires_matching_flat_and_nested_choices(tmp_path, field, value):
    from tests.test_channel_templates import _execute, _runtime

    _, log, writer, service = _runtime(tmp_path)
    selection = _deferred_selection(writer)
    response = selection["plan_response"]
    response["answers"] = [{"question_id": response["question_id"], "option_id": "quick"}]
    conflicting = {"plan_response": {**response, field: value}}
    result = _execute(service, writer, "kanban-plan-apply", conflicting)
    assert result["_status_code"] == 409 and result["status"] == "plan_channel_selection_mismatch"
    assert not any(e.type in {"channel.created", "kanban.agent.plan.answered"} for e in log.read_all())
    assert _execute(service, writer, "kanban-plan-apply", selection)["status"] == "applied"
    assert _execute(service, writer, "kanban-plan-apply", conflicting)["_status_code"] == 409
