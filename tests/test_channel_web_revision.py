"""Revision handoff from a standalone Web channel to the existing discussion driver."""

from copy import deepcopy

import pytest

from tests.test_channel_templates import _execute, _runtime
from zf.runtime.channel_contract_artifacts import normalize_synthesis_contract
from zf.runtime.channel_projection import project_channel
from zf.runtime.channel_synthesis_reactor import react_channel_synthesis_requested


def _draft(tmp_path, monkeypatch, *, web_synthesize=False, rejected=False, manual=False):
    state, log, writer, service = _runtime(tmp_path)
    monkeypatch.setattr("zf.runtime.channel_message_ingress.dispatch_channel_replies_background", lambda **kw: None)
    common = {"channel_id": "ch-revise", "thread_id": "main"}

    def emit(event_type, cause=None, **payload):
        return writer.emit("channel." + event_type, actor="test", causation_id=cause, payload={**common, **payload})

    emit("created", name="Bound PRD", owner_actor_ref="web")
    for member in ["synth", "qa"]:
        emit("member.added", member_id=member, member_type="provider_agent", provider="fake",
             backend="fake", permissions=["read", "message", "summarize"])
    mode = {"state": "active", "product_mode": "clarification"} if manual else {}
    emit("discussion.started", roster=["synth", "qa"], synthesizer="synth", requirement_message_id="m1", **mode)
    for member in ["synth", "qa"]:
        emit("questions.frozen", member_id=member)
    if web_synthesize:
        monkeypatch.setattr("zf.runtime.control_actions_channel_msg.dispatch_channel_replies_background", lambda **kw: None)
        emit("discussion.phase.changed", phase="phase2_relay")
        emit("question.opened", question_id="q1", question="Check pagination?", kind="fact", asked_by="synth", target_member_id="qa")
        emit("question.dedup.requested", request_id="d1")
        emit("question.dedup.applied", request_id="d1")
        emit("cross_review.requested", request_id="x1", question_id="q1", target_member_id="qa")
        if rejected:
            emit("cross_review.rejected", request_id="x1", reason="semantic_source_coverage_missing:a,b")
        else:
            emit("cross_review.completed", request_id="x1", outcome="resolved")
        assert _execute(service, writer, "channel-question-resolve", {
            **common, "question_id": "q1", "resolution": "out_of_scope", "answer": "Local list only",
        })["ok"]
        args = {**common, "request_id": "s1", "target_member_id": "synth"}
        if rejected:
            return state, log, writer, service, common, emit, args
        assert _execute(service, writer, "channel-synthesis-request", args)["ok"]
        assert _execute(service, writer, "channel-synthesis-request", args)["status"] == "already_requested"
    else:
        if manual:
            emit("agent.reply.requested", request_id="reply", target_member_id="synth")
            emit("agent.reply.completed", request_id="reply", target_member_id="synth")
        else:
            emit("discussion.phase.changed", phase="phase3_synthesis")
        emit("synthesis.requested", request_id="s1", target_member_id="synth")
    draft = emit("synthesis.proposed", request_id="s1", prd_revision=1, artifact_digest="d1",
                 artifact_ref="prd/r1.json", owner_gate="blocked")
    return state, log, writer, service, common, emit, draft


@pytest.mark.parametrize("last", ["answered", "superseded", "excluded", "unrelated"])
def test_active_clarification_offers_manual_revision_only_after_the_last_bound_answer(tmp_path, monkeypatch, last):
    state, log, writer, service, common, emit, draft = _draft(tmp_path, monkeypatch, manual=True)
    monkeypatch.setattr("zf.runtime.control_actions_channel_msg.dispatch_channel_replies_background", lambda **kw: None)

    def attention():
        return project_channel(state, common["channel_id"])["discussion_attention"]["main"]

    for qid in ["title", "format"]:
        emit("question.opened", "other" if last == "unrelated" else draft.id, question_id=qid,
             question=f"Which {qid}?", kind="owner_decision", asked_by="synth", target_member_id="owner")
    cursor = len(log.read_all())
    for qid in ["title", "format"]:
        assert not attention()["can_synthesize"]
        if qid == "format" and last == "superseded":
            emit("synthesis.requested", request_id="s2", target_member_id="synth")
        resolution = "out_of_scope" if qid == "format" and last == "excluded" else "answered"
        assert _execute(service, writer, "channel-question-resolve", {
            **common, "question_id": qid, "answer": "Keep current", "resolution": resolution,
        })["ok"]
    current = attention()
    assert current["can_synthesize"] is (last == "answered")
    if last == "answered":
        assert (current["reason"], current["next_action"]) == ("synthesis_answers_ready", "synthesize")
        assert not any(e.type == "channel.synthesis.requested" for e in log.read_all()[cursor:])
        args = {**common, "target_member_id": "synth", "request_id": "manual"}
        assert _execute(service, writer, "channel-synthesis-request", args)["status"] == "requested"
        assert not attention()["can_synthesize"]
        assert _execute(service, writer, "channel-synthesis-request", args)["status"] == "already_requested"
    events = log.read_all()[cursor:]
    assert sum(e.type == "channel.agent.reply.requested" for e in events) == (last == "answered")
    assert not any(e.type.startswith(("channel.consensus.", "task.", "workflow.")) for e in events)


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
@pytest.mark.parametrize("web_synthesize", [True, False])
def test_web_settles_only_the_complete_current_review(tmp_path, monkeypatch, last, web_synthesize):
    from zf.runtime.channel_discussion import advance_discussion

    state, log, writer, service, common, emit, draft = _draft(tmp_path, monkeypatch, web_synthesize=web_synthesize)
    binding = dict(artifact_ref="prd/r1.json", artifact_digest="d1", prd_revision=1)
    emit("consensus.proposed", draft.id, proposed_by="synth", required_signers=["synth", "qa"],
         product_mode="multi_lens", readiness_verdict="ready", owner_actor_ref="web", **binding)
    emit("consensus.signed", member_id="synth", **binding)
    if last == "owner":
        emit("consensus.signed", member_id="qa", **binding)
    args = {**common, **binding}
    for invalid in [{"artifact_digest": "wrong"}, {"prd_revision": 0}]:
        rejected = _execute(service, writer, "channel-consensus-confirm", {**args, **invalid})
        assert rejected["status"] == "consensus_stale"
    assert not project_channel(state, common["channel_id"])["consensus"]["main"].get("human_confirmed")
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
    assert sum(e.type == "channel.discussion.phase.changed" and e.payload["phase"] == "phase3_synthesis"
               for e in log.read_all()) == 1
    assert project_channel(state, common["channel_id"])["discussions"]["main"]["state"] == "idle"
    assert not advance_discussion(state, writer, **common)
    assert _execute(service, writer, "channel-consensus-confirm", args)["duplicate"]
    assert sum(e.type == "channel.consensus.signed" for e in log.read_all()) == 3


def test_web_rejected_cross_review_requires_fresh_discussion_even_after_owner_exclusion(tmp_path, monkeypatch):
    state, log, writer, service, common, emit, args = _draft(
        tmp_path, monkeypatch, web_synthesize=True, rejected=True,
    )

    def blocked():
        attention = project_channel(state, common["channel_id"])["discussion_attention"]["main"]
        assert attention["reason"] == "cross_review_rejected"
        assert not attention["can_synthesize"] and attention["can_restart"]
        denied = _execute(service, writer, "channel-synthesis-request", args)
        assert denied["status"] == "cross_review_rejected" and denied["_status_code"] == 409

    blocked()
    assert not any(e.type == "channel.synthesis.requested" for e in log.read_all())
    # Older Web clients allowed a proposal and signatures while the ledger was still blocked.
    emit("synthesis.requested", request_id="old", target_member_id="synth")
    binding = dict(artifact_ref="prd/r1.json", artifact_digest="d1", prd_revision=1)
    draft = emit("synthesis.proposed", request_id="old", **binding)
    emit("consensus.proposed", draft.id, proposed_by="synth", required_signers=["synth", "qa"],
         product_mode="multi_lens", owner_actor_ref="web", **binding)
    refused = _execute(service, writer, "channel-consensus-confirm", {**common, **binding})
    assert refused["status"] == "cross_review_rejected"
    for member in ["synth", "qa", "web"]:
        emit("consensus.signed", member_id=member, human_confirmed=member == "web", **binding)
    blocked()
    assert _execute(service, writer, "channel-discussion-mode", {
        **common, "mode": "multi_lens", "participants": ["synth", "qa"],
        "synthesizer": "synth", "default_responder_id": "synth",
    })["ok"]
    restarted = _execute(service, writer, "channel-discussion-start", {
        **common, "mode": "multi_lens", "message": "Recheck sources before synthesis",
        "restart": True, "dispatch_policy": "trigger_only",
    })
    assert restarted["ok"], restarted
    assert set(restarted["route"]["targets"]) == {"synth", "qa"}
    assert not _execute(service, writer, "channel-consensus-confirm", {**common, **binding})["ok"]
    from zf.runtime.channel_discussion import advance_discussion
    for reply in project_channel(state, common["channel_id"])["reply_requests"]:
        member = reply["target_member_id"]
        data = dict(request_id=reply["request_id"], target_member_id=member, message_id=restarted["message_id"])
        event = emit("agent.reply.completed", **data)
        emit("finding.recorded", **data, member_id=member, contract_status="structured", artifact_ref="source",
             artifact_digest="digest", source_reply_event_id=event.id, questions_frozen=True)
        emit("questions.frozen", member_id=member)
    advance_discussion(state, writer, **common)
    assert _execute(service, writer, "channel-synthesis-request", args)["ok"]
    channel = project_channel(state, common["channel_id"])
    assert channel["cross_reviews"][0]["status"] == "rejected"
    assert channel["discussions"]["main"]["state"] == "phase3_synthesis"
    assert not any(e.type == "channel.consensus.reached" for e in log.read_all())


def test_cancelled_restart_cannot_retire_rejected_cross_review(tmp_path, monkeypatch):
    state, _, writer, service, _, emit, args = _draft(tmp_path, monkeypatch, web_synthesize=True, rejected=True)
    emit("discussion.closed", outcome="cancelled", reason="explicit_restart")
    assert _execute(service, writer, "channel-synthesis-request", args)["status"] == "cross_review_rejected"
    emit("discussion.started", thread_id="different", roster=["qa"])
    assert not project_channel(state, "ch-revise")["cross_reviews"][0].get("retired_by_restart")
