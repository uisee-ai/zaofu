"""Continue existing Channel review and repair intents after a background Web reply."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from zf.core.events import EventWriter
from zf.runtime.channel_dedup_recovery import resume_unstarted_question_dedup
from zf.runtime.channel_discussion import advance_discussion, settle_signed_discussion
from zf.runtime.channel_projection import project_channel
from zf.runtime.channel_synthesis_currentness import current_synthesis_consensus
from zf.runtime.channel_synthesis_reactor import (
    react_channel_consensus_proposed,
    react_channel_cross_review_requested,
    react_channel_synthesis_repair_requested,
)


def _continue_synthesis(host, channel, thread, replies):
    latest = next((row for row in reversed(channel["synthesis_requests"])
                   if row["thread_id"] == thread), {})
    if latest.get("status") not in {"repair_requested", "proposed"}:
        return
    events = {e.id: e for e in host.event_log.read_all()}
    if latest["status"] == "repair_requested":
        repair = events.get(latest["event_id"])
        if (repair and repair.type == "channel.synthesis.repair.requested"
                and repair.causation_id in replies
                and repair.payload.get("source_reply_event_id") == repair.causation_id
                and replies[repair.causation_id] == latest["target_member_id"]):
            react_channel_synthesis_repair_requested(host, repair)
        return
    synthesis = events.get(latest.get("synthesis_event_id"))
    consensus = current_synthesis_consensus(channel, thread)
    proposal = events.get(consensus.get("proposed_event_id"))
    if (synthesis and synthesis.causation_id in replies and proposal
            and proposal.causation_id == synthesis.id and consensus.get("status") == "proposed"
            and latest.get("artifact_digest") and latest["artifact_digest"] == consensus.get("artifact_digest")):
        react_channel_consensus_proposed(host, proposal)


def _runtime_review_matches(reply, messages, thread, consensus):
    message = messages.get(reply.get("message_id")) or {}
    refs = message.get("refs") or {}
    reviewer = reply.get("target_member_id")
    return (
        reply.get("thread_id") == thread and message.get("thread_id") == thread
        and message.get("source") == "runtime" and message.get("mentions") == [reviewer]
        and reviewer in (consensus.get("required_signers") or [])
        and refs.get("consensus_review_id") and refs.get("consensus_event_id") == consensus.get("proposed_event_id")
        and refs.get("artifact_ref") == consensus.get("artifact_ref")
        and refs.get("artifact_digest") == consensus.get("artifact_digest")
    )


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
    threads = {r.get("thread_id") or "main" for r in turns}
    for thread in threads:
        _continue_synthesis(host, channel, thread, {
            r["event_id"]: r["target_member_id"] for r in turns if r["thread_id"] == thread
        })
        # Independent reviews of a Web proposal are dispatched by the runtime reactor.
        consensus = current_synthesis_consensus(channel, thread)
        if (consensus.get("human_confirmed") and consensus.get("product_mode") == "multi_lens"
                and (source == "web" or (source == "runtime" and consensus.get("human_confirmed_by") == "web"
                     and any(_runtime_review_matches(r, messages, thread, consensus) for r in turns)))):
            settle_signed_discussion(state_dir, writer, channel_id, thread, consensus, source=source)
    if source == "web":
        for thread in threads:
            session = channel["discussions"].get(thread) or {}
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
            if not any(q.get("thread_id") == thread and q.get("status") == "open"
                       for q in channel.get("open_questions") or []):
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


def continue_answered_draft(service: Any, event: Any) -> None:
    """Deliver a revision only after the last answer to this specific PRD."""
    from zf.runtime.channel_review_rework import answered_draft
    from zf.runtime.channel_synthesis_reactor import react_channel_synthesis_requested

    channel_id, thread = event.payload["channel_id"], event.payload["thread_id"]
    channel = project_channel(service.state_dir, channel_id) or {}
    if channel.get("status") != "open" or not answered_draft(channel, thread, answer_id=event.id):
        return
    attention = channel["discussion_attention"][thread]
    if attention["reason"] != "synthesis_answers_ready" or not attention["can_synthesize"]:
        return
    changes = advance_discussion(
        service.state_dir, service.writer, channel_id=channel_id, thread_id=thread,
        config=service.config, project_root=service.project_root, source=service.surface, answer_event_id=event.id,
    )
    if "channel.synthesis.requested" not in changes:
        return
    host = SimpleNamespace(state_dir=service.state_dir, event_log=service.writer.event_log,
                           event_writer=service.writer, project_root=service.project_root,
                           config=service.config, openclaw_client=service.openclaw_client)
    request = next(e for e in reversed(host.event_log.read_all())
                   if e.type == "channel.synthesis.requested" and e.causation_id == event.id
                   and e.payload.get("channel_id") == channel_id
                   and e.payload.get("thread_id") == thread)
    react_channel_synthesis_requested(host, request)
