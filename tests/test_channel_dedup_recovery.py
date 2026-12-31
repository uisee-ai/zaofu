"""Kernel housekeeping recovers lost dedup dispatch without another generation."""

from datetime import datetime, timedelta, timezone

import pytest

from zf.core.config.schema import ProjectConfig, ZfConfig
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.runtime.channel_dedup_recovery import resume_unstarted_question_dedup
from zf.runtime.channel_projection import project_channel
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.tmux import TmuxSession
from zf.runtime.transport import TmuxTransport


def _runtime(tmp_path, monkeypatch, *, message_exists=False, age=120):
    state = tmp_path / "runtime-state"
    state.mkdir()
    log = EventLog(state / "events.jsonl")
    writer = EventWriter(log)
    old = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    common = {"channel_id": "ch-recovery", "thread_id": "main", "source": "test"}
    for kind, payload in [
        ("channel.created", {"name": "Recovery"}),
        ("channel.member.added", {"member_id": "synth", "member_type": "provider_agent",
            "provider": "fake", "backend": "fake", "permissions": ["read", "message", "summarize"]}),
        ("channel.discussion.started", {"roster": ["synth"], "synthesizer": "synth", "requirement_message_id": "requirement"}),
        ("channel.question.opened", {"question_id": "q1", "question": "Which scope?", "category": "scope", "asked_by": "synth"}),
        ("channel.discussion.phase.changed", {"phase": "phase2_relay", "reason": "blind_round_complete"}),
    ]:
        writer.append(ZfEvent(type=kind, ts=old, actor="test", payload={**common, **payload}))
    writer.append(ZfEvent(type="channel.question.dedup.requested", actor="test",
        ts=(datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat(), payload={**common,
            "request_id": "dedup-lost", "target_member_id": "synth", "generation": 1,
            "question_count": 1, "ledger_digest": "test-ledger"}))
    if message_exists:
        writer.emit("channel.message.posted", actor="test", payload={**common,
            "message_id": "msg-dedup-lost", "member_id": "operator", "role": "user",
            "text": "@synth consolidate", "mentions": ["synth"],
            "refs": {"question_dedup_request_id": "dedup-lost"}})
    monkeypatch.setattr("zf.runtime.channel_message_ingress.dispatch_channel_replies_background", lambda **kwargs: None)
    config = ZfConfig(project=ProjectConfig(name="recovery", state_dir=str(state)))
    return Orchestrator(state, config, TmuxTransport(TmuxSession(session_name="test", dry_run=True)))


@pytest.mark.parametrize("message_exists", [False, True])
def test_housekeeping_replays_unconsumed_request_once(tmp_path, monkeypatch, message_exists):
    runtime = _runtime(tmp_path, monkeypatch, message_exists=message_exists)
    runtime.run_once(events=[])
    runtime.run_once(events=[])
    events = runtime.event_log.read_all()
    messages = [event for event in events if event.type == "channel.message.posted"
                and event.payload.get("refs", {}).get("question_dedup_request_id") == "dedup-lost"]
    replies = [event for event in events if event.type == "channel.agent.reply.requested"
               and event.payload.get("message_id") == "msg-dedup-lost"]
    assert len(messages) == len(replies) == 1
    assert len([event for event in events if event.type == "channel.question.dedup.requested"]) == 1


@pytest.mark.parametrize("terminal", ["fresh", "closed", "resolved", "superseded"])
def test_recovery_does_not_restart_ineligible_consolidation(tmp_path, monkeypatch, terminal):
    runtime = _runtime(tmp_path, monkeypatch, age=0 if terminal == "fresh" else 120)
    common = {"channel_id": "ch-recovery", "thread_id": "main", "source": "test"}
    if terminal == "closed":
        runtime.event_writer.emit("channel.discussion.closed", actor="test", payload={**common, "outcome": "consensus"})
    elif terminal == "resolved":
        runtime.event_writer.emit("channel.question.resolved", actor="test", payload={**common,
            "question_id": "q1", "resolution": "answered", "answer": "confirmed"})
    elif terminal == "superseded":
        runtime.event_writer.emit("channel.question.dedup.requested", actor="test", payload={**common,
            "request_id": "new-request", "target_member_id": "synth", "generation": 2})
    assert resume_unstarted_question_dedup(runtime, runtime.event_log.read_all()) == 0
    assert not project_channel(runtime.state_dir, "ch-recovery")["reply_requests"]


def test_web_reply_drains_only_the_current_consolidation_once(tmp_path, monkeypatch):
    from zf.runtime import channel_message_ingress as ingress
    from zf.runtime.channel_dispatch_claim import ChannelDispatchResult

    dispatch = ingress.dispatch_channel_replies_background
    runtime = _runtime(tmp_path, monkeypatch, age=0)
    common = {"channel_id": "ch-recovery", "thread_id": "main", "source": "web",
              "target_member_id": "synth", "message_id": "msg-fact", "request_id": "reply-fact"}
    for kind in ("requested", "completed"):
        runtime.event_writer.emit("channel.agent.reply." + kind, actor="web", payload=common)
    monkeypatch.setattr(ingress, "dispatch_pending_replies",
                        lambda **kwargs: ChannelDispatchResult(completed=["reply-fact"]))
    monkeypatch.setattr(ingress.threading.Thread, "start", lambda thread: thread.run())
    for _ in range(2):
        dispatch(state_dir=runtime.state_dir, channel_id="ch-recovery", actor="web", source="web",
                 project_root=tmp_path, config=runtime.config, openclaw_client=None, max_dispatch=1)
    events = runtime.event_log.read_all()
    assert len([e for e in events if e.type == "channel.agent.reply.requested"
                and e.payload.get("message_id") == "msg-dedup-lost"]) == 1
    assert not any(e.type == "channel.question.resolved" for e in events)


def test_directed_reply_link_needs_exact_turn_question_thread_and_member():
    from zf.runtime.channel_fact_replies import fact_reply_refs

    question = dict(thread_id="one", question_id="q-123", status="open", kind="fact",
                    target_member_id="dev", ts="01")
    prompt = dict(role="user", thread_id="one", message_id="m", mentions=["dev"], text="@dev q-123", ts="02")
    answer = dict(role="assistant", thread_id="one", member_id="dev", message_id="a",
                  refs={"request_id": "r", "run_id": "run"})
    reply = dict(thread_id="one", request_id="r", message_id="m", target_member_id="dev",
                 run_id="run", status="completed")
    assert fact_reply_refs([question], [prompt, answer], [reply])[0]["message_id"] == "a"
    for obj, key, value in [(question, "kind", "owner_decision"), (question, "ts", "03"),
                            (prompt, "text", "@dev q-1234"), (prompt, "mentions", []),
                            (answer, "member_id", "qa"), (answer, "thread_id", "two"),
                            (reply, "status", "started"), (reply, "run_id", "old")]:
        old = obj[key]
        obj[key] = value
        assert not fact_reply_refs([question], [prompt, answer], [reply])
        obj[key] = old


def test_web_applied_consolidation_dispatches_only_its_cross_reviews(tmp_path, monkeypatch):
    from zf.runtime.channel_web_reviews import continue_question_reviews

    runtime = _runtime(tmp_path, monkeypatch)
    assert resume_unstarted_question_dedup(runtime, runtime.event_log.read_all()) == 1
    channel = project_channel(runtime.state_dir, "ch-recovery")
    request, = channel["reply_requests"]
    common = {"channel_id": "ch-recovery", "thread_id": "main"}
    writer = runtime.event_writer
    writer.emit("channel.agent.reply.completed", actor="web", payload={
        **common, "request_id": request["request_id"], "message_id": request["message_id"],
        "target_member_id": "synth",
    })
    for dedup in ("older", "dedup-lost"):
        writer.emit("channel.cross_review.requested", actor="synth", payload={
            **common, "request_id": "review-" + dedup, "question_id": "q1",
            "dedup_request_id": dedup, "target_member_id": "synth", "prompt": "Check the boundary",
        })

    def resume():
        continue_question_reviews(
            state_dir=runtime.state_dir, writer=writer, channel_id="ch-recovery",
            completed=[request["request_id"]], source="runtime", project_root=tmp_path,
            config=runtime.config, openclaw_client=None,
        )

    resume()
    assert len(project_channel(runtime.state_dir, "ch-recovery")["reply_requests"]) == 1
    writer.emit("channel.question.dedup.applied", actor="synth", payload={**common, "request_id": "dedup-lost"})
    resume()
    resume()
    projected = project_channel(runtime.state_dir, "ch-recovery")
    assert [item["message_id"] for item in projected["reply_requests"]] == [
        "msg-dedup-lost", "msg-review-dedup-lost",
    ]
    assert projected["open_questions"][0]["status"] == "open"


@pytest.mark.parametrize("with_question", [True, False])
def test_last_frozen_web_turn_starts_consolidation_without_a_nudge(tmp_path, monkeypatch, with_question):
    from zf.runtime.channel_web_reviews import continue_question_reviews

    monkeypatch.setattr("zf.runtime.channel_message_ingress.dispatch_channel_replies_background", lambda **kw: None)
    state = tmp_path / "state"
    state.mkdir()
    writer = EventWriter(EventLog(state / "events.jsonl"))
    common = {"channel_id": "ch-question", "thread_id": "main", "source": "web"}
    turn = {**common, "request_id": "reply-1", "message_id": "brief", "target_member_id": "synth"}
    for kind, payload in [
        ("channel.created", {"name": "Review"}),
        ("channel.member.added", {"member_id": "synth", "member_type": "provider_agent",
            "provider": "fake", "backend": "fake", "permissions": ["read", "message", "summarize"]}),
        ("channel.discussion.started", {"roster": ["synth"], "synthesizer": "synth",
                                       "requirement_message_id": "brief"}),
        ("channel.agent.reply.requested", turn),
        ("channel.question.opened", {"question_id": "q-1", "question": "Which scope?", "category": "scope",
                                    "asked_by": "synth"}),
    ]:
        if kind == "channel.question.opened" and not with_question:
            continue
        writer.emit(kind, actor="web", payload={**common, **payload})
    finished = writer.emit("channel.agent.reply.completed", actor="web", payload=turn)

    def resume():
        continue_question_reviews(state_dir=state, writer=writer, channel_id="ch-question",
            completed=["reply-1"], source="web", project_root=tmp_path, config=None, openclaw_client=None)

    resume()
    assert not project_channel(state, "ch-question")["question_dedup_requests"]
    writer.emit("channel.finding.recorded", actor="synth", payload={
        **turn, "member_id": "synth", "contract_status": "structured", "artifact_ref": "ref",
        "artifact_digest": "digest", "source_reply_event_id": finished.id, "questions_frozen": True,
    })
    resume()
    resume()
    channel = project_channel(state, "ch-question")
    assert channel["discussions"]["main"]["state"] == "phase2_relay"
    assert len(channel["question_dedup_requests"]) == int(with_question)
    assert len(channel["reply_requests"]) == 1 + int(with_question)


@pytest.mark.parametrize("stale", [True, False])
def test_web_synthesis_repair_and_review_are_scoped_and_idempotent(tmp_path, monkeypatch, stale):
    from zf.runtime.channel_synthesis_reactor import react_channel_synthesis_repair_requested
    from zf.runtime.channel_web_reviews import continue_question_reviews

    monkeypatch.setattr("zf.runtime.channel_message_ingress.dispatch_channel_replies_background", lambda **kw: None)
    config = ZfConfig(project=ProjectConfig(name="review", state_dir=str(tmp_path)))
    runtime = Orchestrator(tmp_path, config, TmuxTransport(TmuxSession(session_name="test", dry_run=True)))
    writer = runtime.event_writer
    common = {"channel_id": "ch-recovery", "thread_id": "main", "source": "web"}

    def emit(kind, **body):
        return writer.emit(kind, actor="test", payload={**common, **body})

    emit("channel.created", name="Review")
    emit("channel.member.added", member_id="synth", member_type="provider_agent",
         provider="fake", backend="fake", permissions=["read", "message", "summarize"])
    emit("channel.discussion.started", roster=["synth", "arch"], synthesizer="synth",
         requirement_message_id="brief")
    emit("channel.discussion.phase.changed", phase="phase3_synthesis")
    emit("channel.member.added", member_id="arch", member_type="provider_agent",
         provider="fake", backend="fake", permissions=["read", "message"])
    emit("channel.synthesis.requested", request_id="s-1", target_member_id="synth")
    turn = dict(request_id="reply-1", message_id="start", target_member_id="synth")
    emit("channel.agent.reply.requested", **turn)
    result = emit("channel.agent.reply.completed", **turn)
    repair = writer.emit("channel.synthesis.repair.requested", actor="test", causation_id=result.id,
        payload={**common, "request_id": "s-1", "repair_id": "repair-1", "repair_revision": 1,
                 "target_member_id": "synth", "contract_error": "invalid revision",
                 "source_reply_event_id": result.id})

    def resume(request_id, source="web"):
        continue_question_reviews(
            state_dir=runtime.state_dir, writer=writer, channel_id="ch-recovery",
            completed=[request_id], source=source, project_root=tmp_path,
            config=runtime.config, openclaw_client=None,
        )

    def outgoing():
        return [e.payload for e in runtime.event_log.read_all()
                if e.type == "channel.agent.reply.requested" and e.payload["request_id"] != "reply-1"]

    if stale:
        emit("channel.synthesis.requested", request_id="s-2", target_member_id="synth")
        resume("reply-1")
        assert not outgoing()
        return
    resume("foreign")
    assert not outgoing()
    resume("reply-1")
    assert len(outgoing()) == 1
    react_channel_synthesis_repair_requested(runtime, repair)
    resume("reply-1")
    [request] = outgoing()
    fixed = emit("channel.agent.reply.completed", request_id=request["request_id"],
                 message_id=request["message_id"], target_member_id="synth")
    from zf.runtime.channel_contract_artifacts import persist_channel_contract

    doc = persist_channel_contract(tmp_path, channel_id="ch-recovery", thread_id="main",
        identity="s-1", kind="synthesis", body={"markdown": "# Latest revision"},
        created_by="synth", source_event_id=fixed.id)
    artifact = {"artifact_ref": doc["ref"], "artifact_digest": doc["sha256"]}
    proposal = writer.emit("channel.synthesis.proposed", actor="test", causation_id=fixed.id,
        payload={**common, "request_id": "s-1", **artifact})
    writer.emit("channel.consensus.proposed", actor="synth", causation_id=proposal.id,
        payload={**common, "proposed_by": "synth", "required_signers": ["synth", "arch"],
                 **artifact})
    for _ in range(2):
        resume(request["request_id"], "runtime")
    assert [r["target_member_id"] for r in outgoing()] == ["synth", "arch"]
