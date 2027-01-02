"""Turn typed Channel review blockers into durable revision or owner work."""

from __future__ import annotations

from typing import Any

from zf.core.events import EventWriter, ZfEvent


def discussion_tick_is_self_loop(event: ZfEvent) -> bool:
    if event.actor == "orchestrator-reactor":
        return True
    if event.actor != "channel-discussion":
        return False
    payload = event.payload if isinstance(event.payload, dict) else {}
    return not (
        event.type == "channel.question.resolved"
        and payload.get("resolution") == "revision_requested"
    )


def automatic_revision_request_count(
    channel: dict[str, Any], *, thread_id: str, started_at: str,
) -> int:
    """Count syntheses after the first runtime-acknowledged review revision."""
    revision_times = [
        str(item.get("ts") or "")
        for item in channel.get("open_questions") or []
        if isinstance(item, dict)
        and str(item.get("thread_id") or "main") == thread_id
        and item.get("kind") == "revision_request"
        and item.get("resolution") == "revision_requested"
        and str(item.get("ts") or "") >= started_at
    ]
    if not revision_times:
        return 0
    first_revision_at = min(revision_times)
    return sum(
        str(item.get("thread_id") or "main") == thread_id
        and str(item.get("ts") or "") > first_revision_at
        for item in channel.get("synthesis_requests") or []
        if isinstance(item, dict)
    )


def open_unseen_consensus_blockers(
    writer: EventWriter,
    channel: dict[str, Any],
    consensus: dict[str, Any],
    *,
    actor: str,
    source: str,
    channel_id: str,
    thread_id: str,
    synthesizer: str,
) -> list[str]:
    emitted: list[str] = []
    existing = {
        str(item.get("question_id") or "")
        for item in channel.get("open_questions") or []
        if isinstance(item, dict)
        and str(item.get("thread_id") or "main") == thread_id
    }
    for item in consensus.get("blocked") or []:
        question_id = str(item.get("blocker_question_id") or "")
        if not question_id or question_id in existing:
            continue
        revision_request = (
            str(item.get("blocker_kind") or "owner_decision")
            == "revision_request"
        )
        blocker = str(item.get("blocker_question") or "")
        opened = writer.emit(
            "channel.question.opened",
            actor=actor,
            causation_id=str(item.get("event_id") or "") or None,
            correlation_id=channel_id,
            payload={
                "channel_id": channel_id,
                "thread_id": thread_id,
                "question_id": question_id,
                "question": blocker,
                "category": "blocker",
                "kind": "revision_request" if revision_request else "owner_decision",
                "target_member_id": synthesizer if revision_request else "owner",
                "asked_by": str(item.get("member_id") or ""),
                "source": source,
            },
        )
        emitted.append("channel.question.opened")
        existing.add(question_id)
        if revision_request:
            writer.emit(
                "channel.question.resolved",
                actor="channel-discussion",
                causation_id=opened.id,
                correlation_id=channel_id,
                payload={
                    "channel_id": channel_id,
                    "thread_id": thread_id,
                    "question_id": question_id,
                    "resolution": "revision_requested",
                    "resolved_by": "channel-discussion",
                    "answer": blocker,
                    "source": source,
                },
            )
            emitted.append("channel.question.resolved")
    return emitted


__all__ = [
    "automatic_revision_request_count",
    "discussion_tick_is_self_loop",
    "open_unseen_consensus_blockers",
]


def answered_draft(channel: dict, thread_id: str, *, answer_id: str = "", allow_manual: bool = False) -> bool:
    """Bind re-synthesis to the latest draft and its own complete set of answers."""
    from zf.runtime.channel_synthesis_currentness import current_synthesis_consensus

    session = (channel.get("discussions") or {}).get(thread_id) or {}
    # Active discussions may offer a manual revision, never an automatic dispatch.
    phase = session.get("state")
    if phase not in {"phase2_relay", "phase3_synthesis"} and not (allow_manual and phase == "active"):
        return False
    if current_synthesis_consensus(channel, thread_id):
        return False
    latest = next((row for row in reversed(channel.get("synthesis_requests") or [])
                   if row.get("thread_id") == thread_id), {})
    event_id = latest.get("synthesis_event_id")
    boundary = session.get("continued_at") or session.get("started_at") or ""
    if (not event_id or latest.get("status") != "proposed" or not latest.get("artifact_digest")
            or latest.get("ts", "") < boundary):
        return False
    questions = channel.get("open_questions") or []
    if isinstance(questions, dict):
        questions = questions.values()
    bound = [q for q in questions if q.get("thread_id") == thread_id and q.get("opening_cause") == event_id]
    return (bool(bound) and all(q.get("status") == "resolved" and q.get("resolution") == "answered" for q in bound)
            and (not answer_id or any(q.get("resolved_event_id") == answer_id for q in bound)))


def review_attention(consensus: dict, *, active: bool) -> tuple[str, str] | None:
    """A returned review is distinct from an unpublished or still pending review."""
    blocked = consensus.get("blocked") or []
    reviewers = set(consensus.get("required_signers") or [])
    responded = set(consensus.get("signed") or {}) | {row.get("member_id") for row in blocked}
    if active or reviewers - responded:
        return "running", "synthesis_review_active"
    if blocked and not consensus.get("reopened"):
        if all(row.get("blocker_kind") == "revision_request" for row in blocked):
            return "ready", "synthesis_revision_requested"
        return "blocked", "synthesis_revision_requested"
    return None
