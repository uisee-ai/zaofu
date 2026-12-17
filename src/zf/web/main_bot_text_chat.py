"""Single-message Main Agent text inference with native tools and session reuse disabled."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from zf.web.headless_agent import (
    ClaudeHeadlessBackend, HeadlessMessage, HeadlessTurnResult, KanbanHeadlessAgent,
    MessageCallback,
)

_FIELDS = {
    "text_only", "source", "scope", "project_id", "thread_key", "conversation_id", "checkout_id", "actor",
    "permission_profile", "backend", "message", "model", "thinking_level", "reasoning_effort",
    "allow_profile_override", "switch_provider", "sync",
}
_FLAGS = ("--strict-mcp-config", "--disable-slash-commands", "--safe-mode", "--no-session-persistence")


@lru_cache(maxsize=16)
def _native_flags(path: str, mtime: int) -> bool:
    """Check local CLI syntax only. Recheck on binary replacement."""
    result = subprocess.run([path, "--help"], stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, timeout=3, check=False)
    return result.returncode == 0 and all(
        flag in result.stdout.split() for flag in ("--tools", *_FLAGS)
    )


def text_only_reason(backend: str) -> str:
    from zf.web.webchat_runtime import durable_webchat_enabled

    if backend != "claude-headless" or not durable_webchat_enabled():
        return "unsupported_text_only"
    path = shutil.which("claude")
    command = os.getenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD", os.getenv("ZF_KANBAN_AGENT_CLAUDE_CMD", "claude"))
    if not path or command not in ("claude", path):
        return "unsupported_text_only"
    try:
        if _native_flags(path, Path(path).stat().st_mtime_ns):
            return ""
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        pass
    return "unsupported_text_only"


def validate_text_chat(payload: dict[str, Any], requested_action: str) -> str:
    """Reject indirect callers and unknown inputs before plan or message handling."""
    if payload.get("text_only", False) is False:
        return ""
    if payload.get("text_only") is not True:
        return "text_only must be a boolean"
    if (requested_action != "chat-orchestrator" or payload.get("source") != "main-bot"
            or payload.get("actor", "web") != "web" or payload.get("scope", "project") != "project"
            or payload.keys() - _FIELDS
            or payload.get("permission_profile") != "read_only"):
        return "Text only requires a direct, read-only Main Agent message without attachments or actions."
    if payload.get("backend") != "claude-headless":
        return "unsupported_text_only"
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip() or message.lstrip().startswith("/"):
        return "Text only requires a plain message."
    for key in ("thinking_level", "reasoning_effort"):
        if key in payload and not re.fullmatch("[a-z]{1,16}", str(payload[key])):
            return "Invalid reasoning effort."
    return ""


class _TextClaude(ClaudeHeadlessBackend):
    """Keep managed_turn bound to the project while running the CLI in an empty directory."""

    def build_args(self, **kwargs: Any) -> list[str]:
        if kwargs["provider_session_id"] or kwargs["permission_profile"] != "read_only":
            raise ValueError("Text only cannot resume a session or request write access.")
        args = [self.command, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                "--verbose", "--include-partial-messages", "--permission-mode", "dontAsk",
                "--max-turns", "1", "--tools", "", *_FLAGS,
                "--system-prompt", "Answer the user's message in plain text. No tools or project context are available."]
        model = kwargs["model"] or os.getenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_MODEL", "").strip()
        if model:
            args.extend(["--model", model])
        if kwargs["thinking_level"]:
            args.extend(["--effort", kwargs["thinking_level"]])
        return args


def run_text_chat(
    agent: KanbanHeadlessAgent, *, backend: str, message: str, thread_id: str, turn_id: str,
    project_id: str, conversation_id: str, model: str, thinking_level: str,
    on_message: MessageCallback, trace_id: str, process_run_id: str,
) -> HeadlessTurnResult:
    """Use the managed CLI call boundary without the agent prompt, thread store or SDK fallback."""
    if reason := text_only_reason(backend):
        raise ValueError(reason)
    context = dict(project_id=project_id, conversation_id=conversation_id, turn_id=turn_id, trace_id=trace_id)
    started = time.monotonic()
    adapter = _TextClaude()
    launch = agent._prepare_telemetry(adapter=adapter, backend=backend, thread_id=thread_id,
                                      provider_session_id="", task_id="", context=context)
    initialized = violation = False

    def stream(item: HeadlessMessage) -> None:
        nonlocal initialized, violation
        if item.type == "status" and item.raw.get("subtype") == "init":
            initialized = item.raw.get("tools") == [] and item.raw.get("mcp_servers") == []
            violation |= not initialized
        if item.type in {"tool_use", "tool_result", "question"}:
            violation = True
        if initialized and not violation and item.type == "text":
            on_message(item)

    with TemporaryDirectory(prefix="zf-text-") as isolated:
        adapter.process_cwd = Path(isolated)
        result = adapter.run_turn(
            prompt=message, cwd=agent.project_root, system_prompt="", thread_id=thread_id,
            provider_session_id="", on_session_id=lambda _: None, on_message=stream,
            timeout_s=agent.timeout_s, model=model, thinking_level=thinking_level,
            run_id=process_run_id, run_thread_id=thread_id, project_id=project_id,
            conversation_id=conversation_id, permission_profile="read_only",
        )
    if violation or (result.ok and (not initialized or not result.reply.strip())):
        result = replace(result, ok=False, status="failed", reply="", messages=[],
                         error="Provider violated the text-only protocol.")
    if launch:
        result = replace(result, telemetry=agent._telemetry_result_payload(launch))
    agent._record_telemetry_result(launch, result=result, duration_s=time.monotonic() - started)
    return result
