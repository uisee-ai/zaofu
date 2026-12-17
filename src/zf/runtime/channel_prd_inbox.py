"""Link current Channel PRD decisions to their source, without granting actions."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from zf.core.events import ZfEvent

PRD_EVENT_TYPES = ("channel.created", "channel.archived", "channel.history.cleared")
PRD_EVENT_PREFIXES = ("channel.member.", "channel.consensus.", "channel.synthesis.")


def pending_prd_reviews(state_dir: Path, events: list[ZfEvent]) -> dict[str, dict[str, Any]]:
    if not any(event.type == "channel.consensus.proposed" for event in events):
        return {}
    from zf.runtime.channel_projection import project_channels
    from zf.runtime.channel_synthesis_currentness import current_synthesis_consensus

    relevant = [event for event in events if event.type in PRD_EVENT_TYPES
                or event.type.startswith(PRD_EVENT_PREFIXES)]
    reviews = {}
    for channel in project_channels(state_dir, events=relevant)["channels"]:
        channel_id = channel["channel_id"]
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
