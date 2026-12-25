"""Continue existing Channel question reviews after a background Web reply."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from zf.core.events import EventWriter
from zf.runtime.channel_dedup_recovery import resume_unstarted_question_dedup
from zf.runtime.channel_discussion import advance_discussion
from zf.runtime.channel_projection import project_channel
from zf.runtime.channel_synthesis_reactor import react_channel_cross_review_requested


def continue_question_reviews(
    *, state_dir: Path, writer: EventWriter, channel_id: str, completed: list[str],
    source: str, project_root: Path, config: Any, openclaw_client: Any,
) -> None:
    """A standalone Dashboard may have no watcher. Never infer a verdict from prose."""
    channel = project_channel(state_dir, channel_id) or {}
    if channel.get("status") != "open" or not channel.get("discussions"):
        return
    messages = {m["message_id"]: m for m in channel["messages"]}
    host = SimpleNamespace(state_dir=state_dir, event_log=writer.event_log, event_writer=writer,
                           project_root=project_root, config=config, openclaw_client=openclaw_client)
    turns = [r for r in channel["reply_requests"]
             if r.get("status") == "completed" and r.get("request_id") in completed]
    if source == "web":
        for thread in {r.get("thread_id") or "main" for r in turns}:
            session = channel["discussions"].get(thread) or {}
            if not any(q.get("thread_id") == thread and q.get("status") == "open"
                       for q in channel.get("open_questions") or []):
                continue
            if session.get("state") == "phase1_blind":
                trigger = session.get("adaptive_next_round_message_id") or session.get("requirement_message_id")
                if not trigger or not any(r.get("message_id") == trigger for r in turns):
                    continue
                advance_discussion(state_dir, writer, channel_id=channel_id, thread_id=thread,
                                   source=source, config=config, project_root=project_root)
            elif session.get("state") != "phase2_relay" or not any(
                r.get("thread_id") == thread and r.get("created_at", "") >= session.get("started_at", "")
                for r in turns
            ):
                continue
            resume_unstarted_question_dedup(host, writer.event_log.read_all(), completed_thread=(channel_id, thread))
    for reply in turns:
        thread = reply.get("thread_id") or "main"
        session = channel["discussions"].get(thread) or {}
        if session.get("state") != "phase2_relay" or reply.get("created_at", "") < session.get("started_at", ""):
            continue
        message = messages.get(reply.get("message_id")) or {}
        dedup = (message.get("refs") or {}).get("question_dedup_request_id")
        if not dedup:
            continue
        latest = next((r for r in reversed(channel["question_dedup_requests"])
                       if r.get("thread_id") == thread), {})
        if (latest.get("request_id") != dedup or latest.get("status") != "applied"
                or latest.get("target_member_id") != reply.get("target_member_id")):
            continue
        by_id = {e.id: e for e in writer.event_log.read_all() if e.type == "channel.cross_review.requested"}
        for review in channel.get("cross_reviews") or []:
            event = by_id.get(review.get("requested_event_id"))
            if (event and review.get("thread_id") == thread and review.get("status") == "pending"
                    and review.get("dedup_request_id") == dedup):
                react_channel_cross_review_requested(host, event)
