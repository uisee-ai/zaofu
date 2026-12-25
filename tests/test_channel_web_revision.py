"""Revision handoff from a standalone Web channel to the existing discussion driver."""

from copy import deepcopy

import pytest

from tests.test_channel_templates import _execute, _runtime
from zf.runtime.channel_contract_artifacts import normalize_synthesis_contract
from zf.runtime.channel_projection import project_channel
from zf.runtime.channel_synthesis_reactor import react_channel_synthesis_requested


def _draft(tmp_path, monkeypatch):
    state, log, writer, service = _runtime(tmp_path)
    monkeypatch.setattr("zf.runtime.channel_message_ingress.dispatch_channel_replies_background", lambda **kw: None)
    common = {"channel_id": "ch-revise", "thread_id": "main"}

    def emit(event_type, cause=None, **payload):
        return writer.emit("channel." + event_type, actor="test", causation_id=cause, payload={**common, **payload})

    emit("created", name="Bound PRD", owner_actor_ref="web")
    for member in ["synth", "qa"]:
        emit("member.added", member_id=member, member_type="provider_agent", provider="fake",
             backend="fake", permissions=["read", "message", "summarize"])
    emit("discussion.started", roster=["synth", "qa"], synthesizer="synth", requirement_message_id="m1")
    for member in ["synth", "qa"]:
        emit("questions.frozen", member_id=member)
    emit("discussion.phase.changed", phase="phase3_synthesis")
    emit("synthesis.requested", request_id="s1", target_member_id="synth")
    draft = emit("synthesis.proposed", request_id="s1", prd_revision=1, artifact_digest="d1",
                 artifact_ref="prd/r1.json", owner_gate="blocked")
    return state, log, writer, service, common, emit, draft


@pytest.mark.parametrize("old", [False, True])
def test_last_bound_answer_resumes_once_without_a_watcher(tmp_path, monkeypatch, old):
    from types import SimpleNamespace

    state, log, writer, service, common, emit, draft = _draft(tmp_path, monkeypatch)
    for qid in ["date", "window"]:
        emit("question.opened", draft.id, question_id=qid, question=f"Which {qid}?",
             kind="owner_decision", asked_by="synth", target_member_id="owner")

    def answer(qid):
        return _execute(service, writer, "channel-question-resolve", {
            **common, "question_id": qid, "resolution": "answered", "answer": "UTC 15 days",
        })

    def outgoing():
        return [e for e in log.read_all() if e.type == "channel.agent.reply.requested"]

    cursor = len(log.read_all())
    assert answer("date")["ok"] and not outgoing()
    if old:
        emit("synthesis.requested", request_id="s2", target_member_id="synth")
    assert answer("window")["ok"]
    assert not answer("window")["ok"]
    if old:
        assert not outgoing()
        return
    [sent] = outgoing()
    assert sent.payload["target_member_id"] == "synth"
    requests = [e for e in log.read_all() if e.type == "channel.synthesis.requested"]
    assert len(requests) == 2 and requests[1].payload["request_id"] != "s1"
    assert requests[1].causation_id == [e.id for e in log.read_all() if e.type == "channel.question.resolved"][-1]
    host = SimpleNamespace(state_dir=state, project_root=tmp_path, event_log=log, event_writer=writer)
    react_channel_synthesis_requested(host, requests[1])
    assert len(outgoing()) == 1
    assert not any(e.type in {"channel.consensus.reached", "channel.discussion.started",
                               "workflow.invoke.accepted"} for e in log.read_all()[cursor:])


def test_unrelated_resolution_cannot_resubmit_a_published_draft(tmp_path, monkeypatch):
    _, log, writer, service, common, emit, draft = _draft(tmp_path, monkeypatch)
    emit("question.opened", draft.id, question_id="date", question="Which date?",
         kind="owner_decision", asked_by="synth", target_member_id="owner")
    emit("consensus.proposed", draft.id, proposed_by="synth", required_signers=["synth", "qa"],
         artifact_digest="d1", artifact_ref="prd/r1.json", prd_revision=1)
    result = _execute(service, writer, "channel-question-resolve", {
        **common, "question_id": "date", "resolution": "answered", "answer": "UTC",
    })
    assert result["ok"]
    assert not any(e.type == "channel.agent.reply.requested" for e in log.read_all())


def test_reviewing_and_returned_are_not_unstarted_or_approved(tmp_path, monkeypatch):
    state, _, _, _, common, emit, draft = _draft(tmp_path, monkeypatch)

    def attention():
        return project_channel(state, common["channel_id"])["discussion_attention"]["main"]

    doc = dict(artifact_digest="d1", artifact_ref="prd/r1.json", prd_revision=1)
    assert attention()["reason"] == "synthesis_review_pending"
    emit("consensus.proposed", draft.id, proposed_by="synth", required_signers=["synth", "qa"], **doc)
    emit("consensus.signed", member_id="synth", **doc)
    assert attention()["reason"] == "synthesis_review_active"
    assert not attention()["can_synthesize"]
    emit("consensus.blocked", member_id="qa", blocker_question_id="same", blocker_kind="revision_request",
         blocker_question="Add a same-timestamp case?", **doc)
    assert attention()["reason"] == "synthesis_revision_requested"
    assert attention()["can_synthesize"]
    emit("synthesis.requested", request_id="s2", target_member_id="synth")
    assert attention()["reason"] == "synthesis_active" and not attention()["can_synthesize"]


def test_correct_only_unambiguous_prd_representations():
    source = {"spec_format": "prd-spec.v1", "document_control": {"revision": 1, "profile": "lite"},
              "key_entities": [{"id": "ENT-01", "constraints": "No PII"}, {"constraints": ["UTC"]}]}
    snapshot = deepcopy(source)
    normalized = normalize_synthesis_contract(source)
    assert normalized["document_control"] == {"revision": "1", "profile": "lite"}
    assert normalized["key_entities"] == [{"id": "ENT-01", "constraints": ["No PII"]}, {"constraints": ["UTC"]}]
    assert source == snapshot
    assert normalize_synthesis_contract(normalized) == normalized
    malformed = {"spec_format": "prd-spec.v1", "document_control": {"revision": False},
                 "key_entities": [{"constraints": " "}, {"constraints": None}, 1]}
    assert normalize_synthesis_contract(malformed) == malformed


@pytest.mark.parametrize("last", ["owner", "reviewer", "retry"])
def test_web_settles_only_the_complete_current_review(tmp_path, monkeypatch, last):
    from zf.runtime.channel_discussion import advance_discussion

    state, log, writer, service, common, emit, draft = _draft(tmp_path, monkeypatch)
    binding = dict(artifact_ref="prd/r1.json", artifact_digest="d1", prd_revision=1)
    emit("consensus.proposed", draft.id, proposed_by="synth", required_signers=["synth", "qa"],
         product_mode="multi_lens", readiness_verdict="ready", owner_actor_ref="web", **binding)
    emit("consensus.signed", member_id="synth", **binding)
    if last == "owner":
        emit("consensus.signed", member_id="qa", **binding)
    args = {**common, **binding}
    result = _execute(service, writer, "channel-consensus-confirm", args)
    assert result["ok"], result
    if last != "owner":
        assert not any(e.type == "channel.consensus.reached" for e in log.read_all())
        emit("consensus.signed", member_id="qa", **binding)
        if last == "retry":
            assert _execute(service, writer, "channel-consensus-confirm", args)["duplicate"]
        else:
            from zf.runtime.channel_web_reviews import continue_question_reviews
            emit("agent.reply.completed", request_id="review-qa", target_member_id="qa", message_id="review")
            for _ in range(2):
                continue_question_reviews(state_dir=state, writer=writer, channel_id=common["channel_id"],
                                          completed=["review-qa"], source="web", project_root=tmp_path,
                                          config=service.config, openclaw_client=None)
    assert [e.type for e in log.read_all() if e.type in {
        "channel.consensus.reached", "channel.discussion.closed", "workflow.invoke.requested", "task.created",
    }] == ["channel.consensus.reached", "channel.discussion.closed"]
    assert not advance_discussion(state, writer, **common)
    assert _execute(service, writer, "channel-consensus-confirm", args)["duplicate"]
    assert sum(e.type == "channel.consensus.signed" for e in log.read_all()) == 3
