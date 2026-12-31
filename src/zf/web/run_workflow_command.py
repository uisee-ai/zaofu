"""Translate an explicit human chat command to the existing proposal action."""

from __future__ import annotations

import hashlib
import json


def workflow_command(action: str, payload: dict) -> tuple[dict, str] | None:
    if action not in {"channel-post-message", "chat-orchestrator"}:
        return None
    if payload.get("role") not in (None, "", "user", "operator") or payload.get("plan_response"):
        return None
    raw = payload.get("text") if action == "channel-post-message" else payload.get("message")
    if not isinstance(raw, str):
        return None
    parts = raw.strip().split(None, 1)
    if not parts or parts[0] != "/run-workflow":
        return None
    if len(parts) == 1:
        raise ValueError("usage: /run-workflow <objective>")
    target = {"kind": "workflow", "objective": parts[1], "author_program": True}
    if action == "channel-post-message":
        if not payload.get("channel_id"):
            raise ValueError("channel_id is required")
        target.update(channel_id=payload["channel_id"], thread_id=payload.get("thread_id") or "main")
    else:
        target.update(conversation_id=payload.get("conversation_id") or "kanban-agent:project",
                      thread_key=payload.get("thread_key") or "main")
    if payload.get("task_id"):
        target.update(task_id=payload["task_id"], prepare_workflow=True)
    if payload.get("project_id"):
        target["project_id"] = payload["project_id"]
    refs = payload.get("refs") or {}
    if not isinstance(refs, dict):
        raise ValueError("refs must be an object")
    attachments = payload.get("attachment_refs") or refs.get("attachments") or []
    if not isinstance(attachments, list):
        raise ValueError("attachment refs must be a list")
    if attachments:
        target["artifact_refs"] = attachments
    message_id = payload.get("client_message_id") or payload.get("turn_id") or payload.get("message_id")
    replay_key = ""
    if message_id:
        target["source_refs"] = {"origin_message_id": str(message_id)}
        identity = [target.get(k) for k in ("project_id", "channel_id", "thread_id", "conversation_id", "thread_key")]
        replay_key = "workflow-chat-" + hashlib.sha256(json.dumps([*identity, message_id]).encode()).hexdigest()
    return target, replay_key
