"""Channel Profile decisions must resolve to the original, authenticated Main card."""

from dataclasses import replace
import json

import pytest

from tests.test_channel_profile_registration import ACTION, payload, setup
from tests.test_main_bot_recovery import AUTH, app
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.main_bot_decision_receipts import decision_receipts
from zf.web.proposal_extraction import extract_action_proposal

LINKS = "/api/projects/default/main-bot/decision-links"
HISTORY = "/api/projects/default/main-bot/threads/ops/decision-receipts"


def _registration(tmp_path, monkeypatch, *, approved=True):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "test-home"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", AUTH["x-zf-web-token"])
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")
    path, writer, service = setup(tmp_path, monkeypatch)
    state = service.state_dir
    state.mkdir(exist_ok=True)
    (state / "kanban.json").write_text("[]")
    store = AgentTurnStore(state)
    turn = store.submit(project_id="default", conversation_id="kanban-agent:default", thread_id="ops",
                        permission_profile="ask", backend="codex-headless", idempotency_key="register")[0]
    body = payload(path)
    proposal = extract_action_proposal(json.dumps({
        "action_proposal": {"action": ACTION, "payload": body, "reason": body["reason"]},
    }))
    context = dict(project_id="default", conversation_id="kanban-agent:default", thread_key="ops",
                   turn_id=turn["turn_id"])
    event = writer.emit("operator.action.proposed", actor="web", payload={**context, "proposal": proposal})
    card_id = f"{proposal['proposal_id']}:{turn['turn_id']}"
    item, _ = store.request_interaction(
        turn_id=turn["turn_id"], kind="action_approval", interaction_id=card_id,
        request={**proposal, "proposal_event_id": event.id}, currentness={"thread_id": "ops"},
    )
    web = app(state)
    pending = web.get(LINKS, headers=AUTH).json()
    assert "recent" in pending, pending
    assert not pending["recent"] and len(pending["pending"]) == 1
    action = ACTION if approved else "kanban-proposal-dismiss"
    request = writer.emit("web.action.requested", actor="web", payload={
        "project_id": "default", "action": action, "request": {"proposal_event_id": event.id},
    })
    result = service.execute(action=action, requested_action=action,
                             payload={**(body if approved else {}), "proposal_event_id": event.id}, requested=request)
    assert result["ok"], result
    answer = {"decision": "approved" if approved else "rejected", "action": ACTION, "applied_action": action,
              "proposal_id": proposal["proposal_id"], "proposal_event_id": event.id}
    response = web.post(f"/api/projects/default/webchat/interactions/{card_id}/answer", headers=AUTH, json={
        "request_digest": item["request_digest"], "revision": item["revision"], "currentness": item["currentness"],
        "response": answer, "resume": False,
    })
    assert response.status_code == 200, response.text
    return service, pending["pending"][0]["deep_link"], item


@pytest.mark.parametrize("approved", [True, False])
def test_profile_decision_survives_restart_as_a_read_only_receipt(tmp_path, monkeypatch, approved):
    service, link, item = _registration(tmp_path, monkeypatch, approved=approved)
    web = app(service.state_dir)
    before = service.writer.event_log.read_all()
    assert web.get(LINKS).status_code == 403 and web.get(HISTORY).status_code == 403
    assert web.get(LINKS, headers={**AUTH, "x-zf-view": "count"}).json() == {"pending": []}
    decisions = web.get(LINKS, headers=AUTH).json()
    assert not decisions["pending"]
    receipt, = decisions["recent"]
    assert receipt["kind"] == "decision_receipt" and receipt["status"] == "answered"
    assert receipt["subject_type"] == ACTION and receipt["deep_link"] == link
    assert receipt["actions"] == [] and receipt["category"] == "resolved"
    assert "ui-ux" not in str(receipt)
    binding = dict(decision=item["interaction_id"], rev=item["revision"], proof=item["request_digest"])
    def read(url=HISTORY, **overrides):
        return web.get(url, params={**binding, **overrides}, headers=AUTH).json()["receipts"]
    row, = read()
    assert row["id"] == item["interaction_id"] and row["subject_type"] == ACTION
    assert "ui-ux" in row["question"] and ("已登记" if approved else "已拒绝") in row["answer"]
    assert "role_markdown" not in str(row) and "base_config_digest" not in str(row)
    assert not read(proof="other") and not read(rev=2) and not read(HISTORY.replace("/ops/", "/foreign/"))
    assert service.writer.event_log.read_all() == before


def test_answer_alone_or_a_foreign_resolution_never_proves_registration(tmp_path, monkeypatch):
    service, _, item = _registration(tmp_path, monkeypatch)
    events = service.writer.event_log.read_all()
    def receipts(rows):
        return decision_receipts(service, rows, "default", thread="ops", decision=item["interaction_id"],
                                 revision=item["revision"], digest=item["request_digest"])
    assert len(receipts(events)) == 1
    for kind in ("operator.action.proposed", "operator.action.resolved", "channel.profile.registered"):
        assert not receipts([e for e in events if e.type != kind])
    for field in ("proposal_event_id", "turn_id", "thread_key", "proposal_digest", "proposal_id",
                  "project_id", "conversation_id", "action", "revision", "resolution"):
        assert not receipts([replace(e, payload={**e.payload, field: "foreign"})
                             if e.type == "operator.action.resolved" else e for e in events]), field
    for field in ("approval_event_id", "profile_id"):
        assert not receipts([replace(e, payload={**e.payload, field: "foreign"})
                             if e.type == "channel.profile.registered" else e for e in events])
    for kind in ("operator.action.proposed", "operator.action.resolved", "channel.profile.registered"):
        assert not receipts([replace(e, origin="worker") if e.type == kind else e for e in events])
        assert not receipts([replace(e, payload={}) if e.type == kind else e for e in events])
    assert len(receipts([replace(e, origin="kernel") for e in events])) == 1
    assert not receipts([replace(e, ts=None) if e.type == "operator.action.resolved" else e for e in events])
    bad_events = [replace(e, payload={"approval_event_id": [], "proposal_event_id": {}})
                  for e in events if e.type in ("operator.action.resolved", "channel.profile.registered")]
    assert len(receipts(bad_events + events)) == 1
    malformed = {**item, "request": {**item["request"], "proposal_event_id": []}, "status": "answered"}
    store = AgentTurnStore(service.state_dir)
    actual = store.list_interactions(status="answered")
    monkeypatch.setattr(AgentTurnStore, "list_interactions", lambda *a, **kw: [
        malformed, {**malformed, "request": None}, {**actual[0], "response": None}, *actual,
    ])
    assert len(decision_receipts(service, events, "default")) == 1
