"""Link current Channel PRD decisions to their source, without granting actions."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from zf.core.events import ZfEvent

PRD_EVENT_TYPES = ("channel.created", "channel.archived", "channel.history.cleared")
PRD_EVENT_PREFIXES = ("channel.member.", "channel.consensus.", "channel.synthesis.",
                      "channel.question.", "channel.questions.", "channel.agent.reply.")


def pending_prd_reviews(state_dir: Path, events: list[ZfEvent]) -> dict[str, dict[str, Any]]:
    if not any(event.type in {"channel.consensus.proposed", "channel.question.opened",
                              "channel.agent.reply.failed"} for event in events):
        return {}
    from zf.runtime.channel_projection import project_channels
    from zf.runtime.channel_synthesis_currentness import current_synthesis_consensus

    relevant = [event for event in events if event.type in PRD_EVENT_TYPES
                or event.type.startswith(PRD_EVENT_PREFIXES)]
    reviews = {}
    for channel in project_channels(state_dir, events=relevant)["channels"]:
        channel_id = channel["channel_id"]
        if channel.get("status") == "archived":
            continue
        for thread, questions in channel.get("owner_questionnaires", {}).items():
            for row in questions:
                event_id = row.get("opened_event_id")
                if event_id and row.get("status") == "open":
                    reviews[event_id] = _source_link(
                        channel, row, event_id, thread, "需要你确认", "在对话中回答",
                        {"question": row["question_id"]},
                    )
        for reply in channel.get("reply_requests", []):
            if reply.get("status") not in {"failed", "escalated"} or not reply.get("event_id"):
                continue
            if reply.get("terminal_disposition") in {"superseded", "cancelled"} or reply.get("failure_category") in {"superseded", "cancelled"}:
                continue
            if reply.get("status") == "escalated" or reply.get("terminal_disposition") in {"needs_human", "human_required"}:
                reviews[reply["event_id"]] = _source_link(
                    channel, reply, reply["event_id"], reply.get("thread_id") or "main",
                    "需要人工恢复", "查看失败与恢复操作", {"preview": "attention"},
                )
        latest = {row["thread_id"]: row for row in channel["syntheses"]}
        for thread, prd in latest.items():
            decision = current_synthesis_consensus(channel, thread)
            if (decision.get("status") != "proposed" or decision.get("human_confirmed")
                    or decision.get("blocked") or decision.get("revision_pending")
                    or not prd.get("prd_revision") or not prd.get("artifact_ref")
                    or not prd.get("artifact_digest")):
                continue
            event_id = decision["proposed_event_id"]
            revision = prd["prd_revision"]
            params = urlencode({"page": "channels", "channel": channel_id, "thread": thread,
                                "preview": "prd", "review": event_id})
            reviews[event_id] = {
                "id": f"channel-prd:{event_id}", "kind": "approval", "reviewable": True,
                "source_role": "channel", "status": "pending", "channel_id": channel_id,
                "thread_id": thread, "revision": revision,
                "title": f"{channel['name'] or channel_id} · PRD v{revision}",
                "summary": "请查看当前版本并确认或提出修改意见。",
                "created_event_id": event_id, "created_ts": decision["ts"],
                "deep_link": f"/?{params}", "deep_link_label": "在对话中评审 PRD",
                "actions": [],
            }
    return reviews


def _source_link(channel, row, event_id, thread, title, action, target):
    params = urlencode({"page": "channels", "channel": channel["channel_id"], "thread": thread, **target})
    return {
        "id": f"channel-action:{event_id}", "kind": "approval", "reviewable": True,
        "source_role": "channel", "status": "pending", "channel_id": channel["channel_id"],
        "thread_id": thread, "title": f"{channel['name'] or channel['channel_id']} · {title}",
        "summary": row.get("question") or row.get("target_member_id", ""),
        "created_event_id": event_id, "created_ts": row.get("ts") or row.get("updated_at", ""),
        "deep_link": f"/?{params}", "deep_link_label": action, "actions": [],
    }
