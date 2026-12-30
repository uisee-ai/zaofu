"""Project tool receipts. Keep commands, document text and stderr out of chat metadata."""
from __future__ import annotations

import json
import re
from typing import Any

from zf.web.agent_runtime_db import digest_json


def outcome(payload: dict) -> str:
    status = str(payload.get("status") or "").lower()
    exit_code = payload.get("exitCode")
    result = payload.get("result")
    error = payload.get("isError")
    if isinstance(result, dict) and error is None:
        error = result.get("isError")
    success = payload.get("success") if payload.get("type") == "dynamicToolCall" else None
    if status in {"cancelled", "canceled"}:
        return "cancelled"
    if status in {"failed", "error", "declined"} or error is True or success is False:
        return "failed"
    if type(exit_code) is int:
        return "completed" if exit_code == 0 else "failed"
    if status == "completed" and (error is False or success is True):
        return "completed"
    return "unknown"


def _summary(tool: str, payload: dict, status: str) -> dict[str, Any]:
    items = payload.get("contentItems")
    text = items[0].get("text") if isinstance(items, list) and items and isinstance(items[0], dict) else ""
    if not isinstance(text, str):
        text = ""
    if tool == "read_skill":
        if text.startswith("{") and len(text) <= 128 * 1024:
            try:
                rows = json.loads(text).get("items")
            except (ValueError, RecursionError):
                rows = None
            if (isinstance(rows, list) and 1 <= len(rows) <= 12
                    and all(isinstance(row, dict) and type(row.get("ok")) is bool for row in rows)):
                return {"read_count": sum(row["ok"] for row in rows), "requested_count": len(rows)}
        if status == "failed" and text.startswith(("Method unavailable,", "Invalid method", "Expected 1-12")):
            return {"reason": "skill_unavailable"}
    if tool == "project_shell":
        match = re.match(r"Exit (-?[0-9]{1,5})(?:\n|$)", text)
        if match:
            return {"exit_code": int(match[1])}
        for prefix, reason in (
            ("Cloud sandbox timeout.", "timeout"), ("Cloud sandbox rejected.", "rejected"),
            ("Cloud project shell unavailable at authorization", "authorization"),
            ("Cloud project shell unavailable at snapshot", "snapshot"),
            ("Cloud project shell unavailable at sandbox admission", "admission"),
            ("Cloud project shell unavailable at writeback", "writeback"),
            ("Read-only project.", "read_only"), ("Search stopped before", "boundary"),
        ):
            if text.startswith(prefix):
                return {"reason": reason}
    return {}


class ProjectToolResults:
    """A retry must start after a failure with identical inputs in this provider turn."""

    def __init__(self) -> None:
        self.failed: dict[str, str] = {}
        self.started: dict[str, tuple[str, str]] = {}

    def observe(self, params: dict, message: Any) -> None:
        item = params.get("item")
        if not isinstance(item, dict) or item.get("type") != "dynamicToolCall" or item.get("namespace"):
            return
        tool = item.get("tool")
        if tool not in ("read_skill", "project_shell"):
            return
        if message.type == "tool_result":
            message.raw["tool_feedback"] = _summary(tool, item, message.raw["tool_outcome"])
        call = item.get("id")
        turn = params.get("turnId")
        args = item.get("arguments")
        if not (isinstance(call, str) and 0 < len(call) <= 256 and isinstance(turn, str) and turn
                and isinstance(args, dict) and args):
            return
        # Only the existing call id crosses the projection boundary. No argument hash is persisted.
        key = digest_json([params.get("threadId"), turn, tool, args])
        if message.type == "tool_use":
            self.started.setdefault(call, (key, self.failed.get(key, "")))
            return
        started = self.started.pop(call, None)
        if not started or started[0] != key:
            return
        if message.raw["tool_outcome"] == "failed":
            self.failed[key] = call
        elif (message.raw["tool_outcome"] == "completed" and started[1] and started[1] != call
              and self.failed.get(key) == started[1]):
            message.raw["tool_feedback"]["retry_of"] = self.failed.pop(key)


def feedback_fields(message: Any) -> dict:
    if (message.type == "tool_result" and message.raw.get("item_type") == "dynamicToolCall"
            and message.raw.get("tool_feedback")):
        return {"tool_feedback": message.raw["tool_feedback"]}
    return {}
