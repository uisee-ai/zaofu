from __future__ import annotations

import json
from pathlib import Path

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.runtime.channel_contract_artifacts import persist_channel_contract
from zf.runtime.channel_conversation_projection import (
    MAX_CONVERSATION_LIMIT,
    project_channel_conversation,
)
from zf.runtime.channel_projection import project_channel
from zf.runtime.channel_sidecar import channel_message_event_payload
from zf.web.projections import read_model


CHANNEL_ID = "ch-conversation"


def _append(log: EventLog, event_type: str, payload: dict) -> None:
    log.append(ZfEvent(
        type=event_type,
        actor="test",
        correlation_id=CHANNEL_ID,
        payload={"channel_id": CHANNEL_ID, **payload},
    ))


def test_channel_conversation_projects_human_text_and_structured_card(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    _append(log, "channel.created", {"name": "Architecture"})
    _append(log, "channel.message.posted", {
        "message_id": "msg-user",
        "thread_id": "main",
        "member_id": "operator",
        "role": "user",
        "text": "Review this design",
    })
    contribution = {
        "summary": "Use one controlled gateway.",
        "findings": [{"type": "finding", "text": "One authority owns state."}],
        "risks": [{"id": "dual-write", "risk": "Two writers diverge."}],
        "questions": [{"id": "scope", "question": "Which slice ships first?"}],
    }
    reply = (
        "## Recommendation\n\nUse one controlled gateway.\n\n"
        "```json\n"
        + json.dumps({"channel_contribution": contribution}, ensure_ascii=False)
        + "\n```\n"
        + "END_MARKER"
    )
    reply_payload = channel_message_event_payload(
        state_dir,
        {
            "channel_id": CHANNEL_ID,
            "thread_id": "main",
            "message_id": "msg-reply",
            "member_id": "arch",
            "role": "assistant",
            "source": "codex",
            "text": reply,
            "refs": {"request_id": "reply-1", "run_id": "run-1"},
        },
        created_by="test",
    )
    _append(log, "channel.message.posted", reply_payload)
    descriptor = persist_channel_contract(
        state_dir,
        channel_id=CHANNEL_ID,
        thread_id="main",
        identity="reply-1",
        kind="contribution",
        body=contribution,
        created_by="arch",
        source_event_id="evt-reply",
    )
    _append(log, "channel.finding.recorded", {
        "thread_id": "main",
        "member_id": "arch",
        "request_id": "reply-1",
        "message_id": "msg-user",
        "contract_status": "structured",
        "artifact_ref": descriptor["ref"],
        "artifact_digest": descriptor["sha256"],
    })

    page = project_channel_conversation(state_dir, CHANNEL_ID)

    assert page is not None
    assert page["schema_version"] == "channel.conversation.v1"
    message = page["messages"][-1]
    assert message["text"] == (
        "## Recommendation\n\nUse one controlled gateway.\n\nEND_MARKER"
    )
    assert "channel_contribution" not in message["text"]
    assert "sidecar body truncated" not in message["text"]
    assert "preview" not in message["refs"]["message_body"]
    card = message["structured_contribution"]
    assert card["summary"] == "Use one controlled gateway."
    assert card["findings"][0]["text"] == "One authority owns state."
    assert card["risks"][0]["text"] == "Two writers diverge."
    assert card["artifact_ref"] == descriptor["ref"]


def test_channel_conversation_carries_compact_discussion_attention(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    _append(log, "channel.created", {"name": "Attention"})
    _append(log, "channel.discussion.started", {
        "thread_id": "main",
        "discussion_id": "discussion-1",
        "roster": ["arch", "critic"],
        "synthesizer": "arch",
        "requirement_message_id": "msg-1",
    })
    _append(log, "channel.agent.reply.requested", {
        "thread_id": "main",
        "request_id": "reply-1",
        "message_id": "msg-1",
        "target_member_id": "arch",
        "status": "pending",
    })

    conversation = project_channel_conversation(state_dir, CHANNEL_ID)

    assert conversation is not None
    attention = conversation["discussion_attention"]["main"]
    assert attention["state"] == "running"
    assert attention["active_agent_count"] == 0
    assert attention["queued_reply_count"] == 1
    assert attention["participant_count"] == 2
    assert attention["is_derived_projection"] is True


def test_channel_conversation_compacts_internal_synthesis_repair_message(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    _append(log, "channel.created", {"name": "Repair"})
    repair = channel_message_event_payload(
        state_dir,
        {
            "channel_id": CHANNEL_ID,
            "message_id": "msg-repair",
            "thread_id": "main",
            "member_id": "operator",
            "role": "user",
            "source": "runtime",
            "text": (
                "@synthesizer Correct synthesis contract. Contract diagnostic: "
                "do-not-render-this-path/channels/private-invalid-reply.txt"
            ),
            "mentions": ["synthesizer"],
            "refs": {
                "synthesis_request_id": "synth-1",
                "synthesis_repair_id": "repair-1",
                "synthesis_repair_revision": 2,
            },
        },
        created_by="test",
    )
    _append(log, "channel.message.posted", repair)

    conversation = project_channel_conversation(state_dir, CHANNEL_ID)

    assert conversation is not None
    message = conversation["messages"][0]
    assert message["role"] == "system"
    assert message["member_id"] == "zf-kernel"
    assert message["text"] == (
        "ZaoFu retried synthesis after contract validation failed "
        "(revision 2)."
    )
    assert "do-not-render" not in message["text"]
    assert message["refs"]["synthesis_repair_id"] == "repair-1"
    assert message["refs"]["synthesis_repair_revision"] == 2


def test_conversation_retains_recovery_identity_without_the_repair_prompt(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    _append(log, "channel.created", {"name": "Recovery"})
    _append(log, "channel.synthesis.repair.requested", {
        "thread_id": "main", "request_id": "s1", "repair_id": "repair-2",
        "prompt": "private repair details", "invalid_reply_ref": {"path": "private-ref"},
    })
    _append(log, "channel.message.posted", {
        "message_id": "m1", "thread_id": "main", "role": "user", "member_id": "operator",
        "refs": {"synthesis_request_id": "s1", "synthesis_repair_id": "repair-2"},
    })
    reply = {"request_id": "r1", "message_id": "m1", "target_member_id": "pm", "run_generation": 1}
    _append(log, "channel.agent.reply.requested", reply)
    _append(log, "channel.agent.reply.failed", {**reply, "failure_status": "delivery_unknown"})
    _append(log, "channel.agent.reply.remediation.exhausted", reply)
    page = project_channel_conversation(tmp_path, CHANNEL_ID)
    request = page["synthesis_requests"][-1]
    assert request["status"] == "failed"
    assert request["request_id"] == page["messages"][0]["refs"]["synthesis_request_id"] == "s1"
    assert request["repair_id"] == page["messages"][0]["refs"]["synthesis_repair_id"] == "repair-2"
    assert request["recovery_reply_id"] == page["reply_requests"][0]["request_id"] == "r1"
    assert "prompt" not in request and "invalid_reply_ref" not in request


def test_channel_conversation_paginates_without_duplicates(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    _append(log, "channel.created", {"name": "History"})
    for index in range(120):
        _append(log, "channel.message.posted", {
            "message_id": f"msg-{index:03d}",
            "thread_id": "main",
            "member_id": "operator",
            "role": "user",
            "text": f"message {index}",
        })

    latest = project_channel_conversation(state_dir, CHANNEL_ID, limit=50)
    assert latest is not None
    assert [item["message_id"] for item in latest["messages"]] == [
        f"msg-{index:03d}" for index in range(70, 120)
    ]
    assert latest["has_more"] is True
    assert latest["next_before"] == "msg-070"

    earlier = project_channel_conversation(
        state_dir,
        CHANNEL_ID,
        limit=50,
        before=latest["next_before"],
    )
    assert earlier is not None
    assert [item["message_id"] for item in earlier["messages"]] == [
        f"msg-{index:03d}" for index in range(20, 70)
    ]
    assert not ({
        item["message_id"] for item in latest["messages"]
    } & {
        item["message_id"] for item in earlier["messages"]
    })
    assert earlier["next_before"] == "msg-020"

    bounded = project_channel_conversation(state_dir, CHANNEL_ID, limit=999)
    assert bounded is not None
    assert len(bounded["messages"]) == MAX_CONVERSATION_LIMIT


def test_channel_conversation_accepts_a_scoped_read_model_event_slice(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    _append(log, "channel.created", {"name": "Indexed"})
    _append(log, "channel.discussion.started", {
        "thread_id": "main",
        "discussion_id": "discussion-indexed",
        "roster": ["arch"],
        "synthesizer": "arch",
        "requirement_message_id": "msg-indexed",
    })
    _append(log, "channel.message.posted", {
        "message_id": "msg-indexed",
        "thread_id": "main",
        "member_id": "operator",
        "role": "user",
        "text": "Use the channel index.",
    })
    log.append(ZfEvent(
        type="task.created",
        actor="test",
        payload={"task_id": "unrelated"},
    ))
    read_model.rebuild(state_dir)

    indexed_events = read_model.hydrate_events_by_ref(
        state_dir,
        ref_kind="channel",
        ref_id=CHANNEL_ID,
        require_fresh=False,
    )
    full = project_channel_conversation(state_dir, CHANNEL_ID)
    indexed = project_channel_conversation(
        state_dir,
        CHANNEL_ID,
        events=indexed_events,
    )

    assert indexed_events is not None
    assert full is not None
    assert indexed is not None
    assert indexed["messages"] == full["messages"]
    assert indexed["discussion_attention"] == full["discussion_attention"]
    assert indexed["message_count"] == full["message_count"]


def test_channel_conversation_omits_diagnostics_and_duplicate_payloads(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    _append(log, "channel.created", {"name": "Slim"})
    for index in range(12):
        _append(log, "channel.message.posted", {
            "message_id": f"msg-{index}",
            "thread_id": "main",
            "member_id": "operator",
            "role": "user",
            "text": "hello " + ("x" * 120),
        })
    for index in range(10):
        _append(log, "channel.context_pack.built", {
            "context_pack_id": f"ctx-{index}",
            "thread_id": "main",
            "summary": "diagnostic " + ("y" * 5000),
            "message_refs": [{"message_id": f"msg-{value}"} for value in range(12)],
        })

    detail = project_channel(state_dir, CHANNEL_ID)
    conversation = project_channel_conversation(state_dir, CHANNEL_ID)

    assert detail is not None
    assert conversation is not None
    assert "recent_messages" not in conversation
    assert "linked_events" not in conversation
    assert "context_packs" not in conversation
    assert conversation["agent_session_runs"] == []
    full_bytes = len(json.dumps(detail, ensure_ascii=False).encode())
    slim_bytes = len(json.dumps(conversation, ensure_ascii=False).encode())
    assert slim_bytes < full_bytes * 0.3


def test_channel_conversation_skips_linked_event_materialization(
    tmp_path: Path,
    monkeypatch,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    for index in range(100):
        _append(log, "channel.message.posted", {
            "message_id": f"msg-{index}",
            "thread_id": "main",
            "member_id": "operator",
            "role": "user",
            "text": f"message {index}",
        })

    from zf.runtime import channel_projection

    materialized: list[int] = []
    original = channel_projection._event_record

    def record_event(seq, event):
        materialized.append(seq)
        return original(seq, event)

    monkeypatch.setattr(channel_projection, "_event_record", record_event)

    conversation = project_channel_conversation(state_dir, CHANNEL_ID)
    assert conversation is not None
    assert materialized == []
    assert conversation["diagnostics_summary"]["linked_event_count"] == 100

    detail = project_channel(state_dir, CHANNEL_ID)
    assert detail is not None
    assert len(detail["linked_events"]) == 80
    assert len(materialized) == 80


def test_conversation_keeps_formal_review_status_without_large_review_bodies(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")
    _append(log, "channel.created", {"name": "review"})
    _append(log, "channel.cross_review.requested", {"request_id": "x1", "thread_id": "main", "question_id": "q1", "target_member_id": "security"})
    _append(log, "channel.cross_review.rejected", {"request_id": "x1", "thread_id": "main", "target_member_id": "security", "reason": "cross_review_needs_owner_requires_question_and_recommendation", "answer": "large private semantic body"})
    channel = project_channel_conversation(tmp_path, CHANNEL_ID)
    row = channel["cross_reviews"][0]
    assert row["status"] == "rejected"
    assert row["reason"] == "cross_review_needs_owner_requires_question_and_recommendation"
    assert "answer" not in row


def test_restart_source_and_attachments_survive_public_conversation(tmp_path: Path) -> None:
    from zf.runtime.channel_attachments import capture_channel_attachment

    state = tmp_path / '.zf'
    state.mkdir()
    log = EventLog(state / 'events.jsonl')
    _append(log, 'channel.created', {'name': 'Restart sources'})
    attachment = capture_channel_attachment(state, channel_id=CHANNEL_ID, thread_id='main',
        name='PRD.md', mime='text/markdown', data=b'# Full requirement\nEND')
    text = 'Original requirement\n' + ('full source ' * 500) + 'END-OF-OWNER-DECISION'
    _append(log, 'channel.message.posted', channel_message_event_payload(state, {
        'channel_id': CHANNEL_ID, 'thread_id': 'main', 'message_id': 'original',
        'role': 'user', 'member_id': 'operator', 'text': text,
        'refs': {'evaluation_source_document': True, 'attachments': [attachment]},
    }, created_by='test'))
    _append(log, 'channel.message.posted', {
        'message_id': 'review', 'role': 'user', 'text': 'Review the draft',
        'refs': {'consensus_review_id': 'review-1', 'source_requirement_message_id': 'original'},
    })
    result = project_channel_conversation(state, CHANNEL_ID)
    original, review = result['messages']
    assert original['text'] == text
    assert original['refs']['evaluation_source_document'] is True
    assert original['refs']['attachments'][0]['uri'] == attachment['uri']
    assert original['refs']['attachments'][0]['hash'] == attachment['hash']
    assert 'data_base64' not in original['refs']['attachments'][0]
    assert review['refs']['consensus_review_id'] == 'review-1'
    assert review['refs']['source_requirement_message_id'] == 'original'


def test_open_fact_keeps_directed_reply_when_messages_leave_the_page(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    _append(log, "channel.created", {"name": "Review"})
    _append(log, "channel.member.added", {"member_id": "dev", "member_type": "provider_agent"})
    _append(log, "channel.question.opened", {
        "question_id": "q-sla", "thread_id": "main", "question": "What is the equality rule?",
        "kind": "fact", "category": "boundary", "asked_by": "critic", "target_member_id": "dev",
    })
    _append(log, "channel.message.posted", {
        "message_id": "ask", "thread_id": "main", "role": "user", "member_id": "operator",
        "text": "@dev check q-sla", "mentions": ["dev"],
    })
    request = {"message_id": "ask", "request_id": "req", "thread_id": "main", "target_member_id": "dev"}
    _append(log, "channel.agent.reply.requested", request)
    _append(log, "channel.message.posted", {
        "message_id": "answer", "thread_id": "main", "role": "assistant", "member_id": "dev",
        "text": "Missing a boundary test.", "refs": {"request_id": "req", "run_id": "run-1"},
    })
    _append(log, "channel.agent.reply.completed", {**request, "run_id": "run-1"})
    _append(log, "channel.message.posted", {
        "message_id": "later", "thread_id": "main", "role": "user", "member_id": "operator",
        "text": "Another subject",
    })

    page = project_channel_conversation(tmp_path, CHANNEL_ID, limit=1)
    assert [m["message_id"] for m in page["messages"]] == ["later"]
    assert page["open_questions"][0]["status"] == "open"
    assert page["fact_reply_refs"] == [{
        "thread_id": "main", "question_id": "q-sla", "member_id": "dev",
        "request_id": "req", "run_id": "run-1", "message_id": "answer",
    }]


def test_channel_page_only_serializes_visible_messages(tmp_path: Path, monkeypatch) -> None:
    from zf.runtime import channel_projection as projection

    events = [ZfEvent(type="channel.created", payload={"channel_id": CHANNEL_ID})]
    for i in range(200):
        events.append(ZfEvent(type="channel.message.posted", payload={
            "channel_id": CHANNEL_ID, "message_id": f"msg-{i}", "thread_id": "main",
            "role": "user", "member_id": "operator", "text": f"msg {i}",
            "refs": {"api_key": "private-value"}, "mentions": ["reviewer"],
        }))
    events.append(ZfEvent(type="channel.message.read", payload={
        "channel_id": CHANNEL_ID, "member_id": "reviewer", "message_id": "msg-189",
    }))
    events.append(events[50])
    full = projection.project_channel(tmp_path, CHANNEL_ID, events=events)
    assert full is not None
    serialized = []
    redact = projection.redact_obj

    def observe(value, **kwargs):
        if isinstance(value, dict) and "text" in value and "message_id" in value:
            serialized.append(value["message_id"])
        return redact(value, **kwargs)

    monkeypatch.setattr(projection, "redact_obj", observe)
    page = project_channel_conversation(tmp_path, CHANNEL_ID, limit=10, before="msg-180", events=events)
    assert page is not None
    assert page["message_count"] == 200
    assert [item["message_id"] for item in page["messages"]] == [f"msg-{i}" for i in range(170, 180)]
    assert page["next_before"] == "msg-170"
    assert page["read_state"] == full["read_state"]
    assert page["threads"] == full["threads"]
    assert "private-value" not in json.dumps(page)
    assert events[-1].payload["refs"]["api_key"] == "private-value"
    assert len(serialized) <= 10

    serialized.clear()
    summary = projection.project_channels(tmp_path, events=events)["channels"][0]
    assert summary["message_count"] == 200
    assert [m["message_id"] for m in summary["recent_messages"]] == [f"msg-{i}" for i in range(195, 200)]
    assert "private-value" not in json.dumps(summary)
    assert len(serialized) <= 5
