"""Ledger slimming helpers to keep events.jsonl compact without losing audit/recovery evidence."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID


DEFAULT_HOOK_TOOL_INPUT_MAX_BYTES = 600
DEFAULT_HOOK_TOOL_RESPONSE_THRESHOLD_BYTES = 600
DEFAULT_TAILER_INLINE_MAX_CHARS = 400


def head_tail_text(text: str, max_chars: int = DEFAULT_TAILER_INLINE_MAX_CHARS) -> str:
    """Keep both the head and tail of a string so pass/fail summary tails stay intact."""
    if not isinstance(text, str):
        text = str(text)
    limit = max(80, int(max_chars))
    if len(text) <= limit:
        return text
    marker = f"\n[... {len(text) - limit} chars omitted ...]\n"
    half = max(32, (limit - len(marker)) // 2)
    return text[:half] + marker + text[-half:]


def slim_hook_tool_input(
    raw_tool_input: Any,
    *,
    max_bytes: int = DEFAULT_HOOK_TOOL_INPUT_MAX_BYTES,
) -> Any:
    """Return a size-bounded copy of hook `tool_input` for events.jsonl.

    Small inputs (<= max_bytes when JSON-serialized) are returned untouched.
    Oversized dicts preserve short metadata keys (e.g. file_path/path/pattern)
    and apply head+tail previewing to bulky string values (e.g. file content or
    long bash heredocs) while recording original byte counts.
    """
    if raw_tool_input is None:
        return None
    try:
        serialized = json.dumps(raw_tool_input, ensure_ascii=False, default=str)
    except Exception:
        serialized = str(raw_tool_input)
    encoded_len = len(serialized.encode("utf-8"))
    if encoded_len <= max_bytes:
        return raw_tool_input
    if isinstance(raw_tool_input, str):
        return head_tail_text(raw_tool_input, max_chars=max(120, max_bytes))
    if isinstance(raw_tool_input, dict):
        slimmed: dict[str, Any] = {}
        per_field_chars = max(120, min(400, max_bytes // 2))
        for k, v in raw_tool_input.items():
            key = str(k)
            if isinstance(v, str):
                if len(v.encode("utf-8")) > per_field_chars:
                    slimmed[key] = head_tail_text(v, max_chars=per_field_chars)
                else:
                    slimmed[key] = v
            elif isinstance(v, (int, float, bool)) or v is None:
                slimmed[key] = v
            else:
                try:
                    sub = json.dumps(v, ensure_ascii=False, default=str)
                except Exception:
                    sub = str(v)
                if len(sub.encode("utf-8")) > per_field_chars:
                    slimmed[key] = head_tail_text(sub, max_chars=per_field_chars)
                else:
                    slimmed[key] = v
        slimmed["_tool_input_truncated"] = True
        slimmed["_tool_input_original_bytes"] = encoded_len
        return slimmed
    return {
        "preview": head_tail_text(serialized, max_chars=max(120, max_bytes)),
        "_tool_input_truncated": True,
        "_tool_input_original_bytes": encoded_len,
    }


def is_uuid_str(value: str) -> bool:
    try:
        UUID(str(value))
        return True
    except (TypeError, ValueError):
        return False


def extract_role_env_from_argv(argv: list[str]) -> dict[str, str]:
    """Extract leading `env KEY=VAL ...` ZaoFu role variables from SpawnCoordinator argv."""
    if not argv or argv[0] != "env":
        return {}
    out: dict[str, str] = {}
    browser: dict[str, str] = {}
    for token in argv[1:]:
        if "=" not in token:
            break
        key, value = token.split("=", 1)
        if key.startswith("ZF_") or key in {"AGENT_BROWSER_IDLE_TIMEOUT_MS", "AGENT_BROWSER_SOCKET_DIR"}:
            out[key] = value
        elif key in {"AGENT_BROWSER_BIN", "AGENT_BROWSER_OUT_DIR", "PATH"}:
            browser[key] = value
    if out.get("ZF_EVIDENCE_DIR") and browser.get("AGENT_BROWSER_BIN"):
        out.update(browser)
    return out


def compact_codex_token_usage(params: dict[str, Any]) -> dict[str, Any]:
    token_usage = params.get("tokenUsage")
    if isinstance(token_usage, dict):
        total = token_usage.get("total") if isinstance(token_usage.get("total"), dict) else {}
        return {
            "turn_id": str(params.get("turnId") or ""),
            "input_tokens": int(total.get("inputTokens") or 0),
            "cached_input_tokens": int(total.get("cachedInputTokens") or 0),
            "output_tokens": int(total.get("outputTokens") or 0),
            "reasoning_output_tokens": int(total.get("reasoningOutputTokens") or 0),
            "total_tokens": int(total.get("totalTokens") or 0),
        }
    return {k: v for k, v in params.items() if k != "threadId"}
