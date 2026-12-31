"""A standalone Web review dispatches the independent reviewers through runtime."""

from types import SimpleNamespace

import pytest

from tests.test_channel_templates import _execute
from tests.test_channel_web_revision import _draft
from zf.runtime.channel_contract_artifacts import persist_channel_prd, persist_channel_prd_readiness
from zf.runtime.channel_projection import project_channel
from zf.runtime.channel_synthesis_reactor import react_channel_consensus_proposed
from zf.runtime.channel_web_reviews import continue_question_reviews


@pytest.mark.parametrize("fault", ["", "event", "digest", "ref", "wrong_member", "unrelated"])
def test_runtime_review_after_web_owner_decision_is_current_and_idempotent(tmp_path, monkeypatch, fault):
    state, log, writer, service, common, emit, draft = _draft(tmp_path, monkeypatch)
    fields = dict(**common, created_by="synth", revision=2, source_event_id=draft.id)
    ready = persist_channel_prd_readiness(state, **fields, body={"verdict": "ready", "implementation_start": False})
    prd = persist_channel_prd(state, **fields, previous_ref="prd/r1.json", previous_digest="d1",
                              readiness_descriptor=ready, body={"summary": "Draft", "markdown": "Check exported data"})
    binding = dict(artifact_ref=prd["ref"], artifact_digest=prd["sha256"], prd_revision=2)
    emit("synthesis.requested", request_id="s2", target_member_id="synth")
    draft = emit("synthesis.proposed", request_id="s2", **binding)
    proposal = emit("consensus.proposed", draft.id, proposed_by="synth", required_signers=["synth", "qa"],
                    product_mode="multi_lens", readiness_verdict="ready", owner_actor_ref="web", **binding)
    emit("consensus.signed", member_id="synth", **binding)
    dispatched = []
    monkeypatch.setattr("zf.runtime.channel_message_ingress.dispatch_channel_replies_background",
                        lambda **kwargs: dispatched.append(kwargs))
    host = SimpleNamespace(state_dir=state, event_log=log, event_writer=writer,
                           project_root=tmp_path, config=service.config, openclaw_client=None)
    react_channel_consensus_proposed(host, proposal)
    [dispatch] = dispatched
    assert dispatch["source"] == "runtime"
    [request] = [e.payload for e in log.read_all() if e.type == "channel.agent.reply.requested"]
    assert _execute(service, writer, "channel-consensus-confirm", {**common, **binding})["ok"]
    message_id = request["message_id"]
    member = request["target_member_id"]
    if fault:
        refs = dict(next(e.payload["refs"] for e in log.read_all() if e.type == "channel.message.posted"
                         and e.payload["message_id"] == message_id))
        if fault == "wrong_member":
            member = "synth"
        elif fault == "unrelated":
            refs = {}
        else:
            refs[{"event": "consensus_event_id", "digest": "artifact_digest", "ref": "artifact_ref"}[fault]] = "old"
        message_id = "other"
        emit("message.posted", message_id=message_id, member_id="operator", role="user",
             source="runtime", text="Another review", mentions=["qa"], refs=refs)
    reply_id = "other" if fault else request["request_id"]
    completed = emit("agent.reply.completed", request_id=reply_id, message_id=message_id, target_member_id=member)
    emit("consensus.signed", completed.id, member_id="qa", **binding)
    for _ in range(2):
        continue_question_reviews(state_dir=state, writer=writer, channel_id=common["channel_id"],
                                  completed=[reply_id], source=dispatch["source"], project_root=tmp_path,
                                  config=service.config, openclaw_client=None)
    assert [e.type for e in log.read_all() if e.type in {
        "channel.consensus.reached", "channel.discussion.closed", "task.created", "workflow.invoke.requested",
    }] == ([] if fault else ["channel.consensus.reached", "channel.discussion.closed"])
    assert project_channel(state, common["channel_id"])["discussions"]["main"]["state"] == (
        "phase3_synthesis" if fault else "idle"
    )


@pytest.mark.parametrize("late_kind", ["revision_request", "owner_decision", "signed"])
def test_owner_first_does_not_hide_a_later_revision_request(tmp_path, monkeypatch, late_kind):
    state, log, writer, service, common, emit, draft = _draft(tmp_path, monkeypatch)
    emit("member.added", member_id="pm", member_type="provider_agent", provider="fake",
         backend="fake", permissions=["read", "message", "summarize"])
    binding = dict(artifact_ref="prd/r1.json", artifact_digest="d1", prd_revision=1)
    emit("consensus.proposed", draft.id, proposed_by="synth", required_signers=["synth", "qa", "pm"],
         product_mode="multi_lens", readiness_verdict="ready", owner_actor_ref="web", **binding)
    emit("consensus.signed", member_id="synth", **binding)
    assert _execute(service, writer, "channel-consensus-confirm", {**common, **binding})["ok"]
    if late_kind == "signed":
        emit("consensus.signed", member_id="qa", **binding)
    else:
        emit("consensus.blocked", member_id="qa", blocker_question_id="revise", blocker_kind=late_kind,
             blocker_question="Provide a reproducible validation plan?", **binding)

    def attention():
        return project_channel(state, common["channel_id"])["discussion_attention"]["main"]

    assert attention()["reason"] == "synthesis_review_active"
    assert not attention()["can_synthesize"]
    emit("consensus.signed", member_id="pm", **binding)
    assert attention()["can_synthesize"] is (late_kind == "revision_request")
    if late_kind == "revision_request":
        assert attention()["reason"] == "synthesis_revision_requested"
        emit("synthesis.requested", request_id="s2", target_member_id="synth")
        assert not attention()["can_synthesize"]
    assert attention()["reason"] != "synthesis_revision_requested"
    assert not any(e.type in {"channel.consensus.reached", "channel.discussion.closed"} for e in log.read_all())
