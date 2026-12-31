"""Hook-level repeated tool-call and readonly-streak detector (CD-03).

Because ZaoFu drives external ``codex`` and ``claude`` CLIs rather than an
in-process chat-completions client, empty-loop detection attaches to the
existing ``zf hook-recv`` PreToolUse / tool-use boundary. Signatures are
computed from ``(tool_name, canonical_json_args)`` ignoring volatile IDs and
JSON key ordering, and state is stored strictly as a derived projection under
``state_dir/projections/hook_loops.json``.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from zf.core.events.model import ZfEvent

WORKER_LOOP_REPEATED_TOOL = "worker.loop.repeated_tool"
WORKER_LOOP_READONLY_STREAK = "worker.loop.readonly_streak"

DEFAULT_REPEAT_THRESHOLD = 3
DEFAULT_READONLY_THRESHOLD = 12

_TRACKED_HOOK_EVENTS = frozenset({
    "claude.hook.pre_tool_use",
    "codex.hook.pre_tool_use",
    "agent.tool.use",
})

_VOLATILE_ARG_KEYS = frozenset({
    "call_id",
    "tool_use_id",
    "request_id",
    "timestamp",
    "ts",
    "id",
})

_MUTATING_TOOL_NAMES = frozenset({
    "write",
    "write_file",
    "edit",
    "edit_file",
    "multiedit",
    "replace_file_content",
    "multi_replace_file_content",
    "apply_patch",
    "notebookedit",
    "notebook_edit",
    "delete_file",
    "create_file",
})

_READONLY_TOOL_NAMES = frozenset({
    "read",
    "read_file",
    "view_file",
    "view_file_outline",
    "view_code_item",
    "grep",
    "grep_search",
    "glob",
    "find",
    "find_by_name",
    "ls",
    "list_dir",
    "search",
    "webfetch",
    "websearch",
})

_SHELL_TOOL_NAMES = frozenset({
    "bash",
    "shell",
    "exec_command",
    "run_command",
    "terminal",
})

_MUTATING_SHELL_RE = re.compile(
    r"(?:>>?|\btee\b|\bmv\b|\brm\b|\bcp\b|\bmkdir\b|\btouch\b|\bchmod\b|"
    r"\bchown\b|\bsed\s+-i\b|\bgit\s+(?:add|commit|checkout|switch|reset|"
    r"cherry-pick|merge|rebase|apply|am|push|pull)\b|\bapply_patch\b|"
    r"\bpytest\b|\buv\s+run\b|\bnpm\b|\bpip\b|\bmake\b)",
    re.IGNORECASE,
)


_READONLY_ROLE_PREFIXES = (
    "verify",
    "judge",
    "review",
    "research",
    "flow-discovery",
    "orchestrator",
    "run-manager",
    "critic",
)


def _is_readonly_role_actor(actor: str) -> bool:
    lowered = str(actor or "").strip().lower()
    return any(lowered == prefix or lowered.startswith(prefix + "-") or lowered.startswith(prefix + "_") for prefix in _READONLY_ROLE_PREFIXES)


def _strip_volatile(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(k): _strip_volatile(v)
            for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
            if str(k) not in _VOLATILE_ARG_KEYS
        }
    if isinstance(value, list):
        return [_strip_volatile(item) for item in value]
    return value


def canonical_tool_signature(tool_name: str, tool_input: Any) -> tuple[str, str]:
    """Return ``(normalized_tool_name, sha256_prefix)`` independent of key order/call_id."""
    normalized_name = str(tool_name or "").strip().lower()
    cleaned_input = _strip_volatile(tool_input)
    try:
        canonical = json.dumps(cleaned_input, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        canonical = str(cleaned_input)
    digest = hashlib.sha256(f"{normalized_name}:{canonical}".encode("utf-8")).hexdigest()[:20]
    return normalized_name, digest


def is_readonly_tool_call(tool_name: str, tool_input: Any) -> bool:
    """Classify whether a tool call is strictly read-only inspection."""
    normalized = str(tool_name or "").strip().lower()
    if normalized in _MUTATING_TOOL_NAMES:
        return False
    if normalized in _READONLY_TOOL_NAMES:
        return True
    if normalized in _SHELL_TOOL_NAMES:
        cmd = ""
        if isinstance(tool_input, Mapping):
            cmd = str(tool_input.get("command") or tool_input.get("cmd") or "")
        elif isinstance(tool_input, str):
            cmd = tool_input
        if not cmd.strip():
            return True
        return not bool(_MUTATING_SHELL_RE.search(cmd))
    return False


def _projection_path(state_dir: Path) -> Path:
    return Path(state_dir) / "projections" / "hook_loops.json"


def _load_projection(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("actors"), dict):
            return data
    except Exception:
        pass
    return {"schema_version": "hook-loops-projection.v1", "actors": {}}


def _save_projection(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def observe_hook_tool_call(
    *,
    state_dir: Path,
    event_writer: Any,
    event_type: str,
    actor: str,
    event_payload: Mapping[str, Any],
    causation_id: str = "",
    task_id: str | None = None,
    repeat_threshold: int = DEFAULT_REPEAT_THRESHOLD,
    readonly_threshold: int = DEFAULT_READONLY_THRESHOLD,
) -> dict[str, Any]:
    """Track consecutive identical tool calls and readonly inspection streaks."""
    if event_type not in _TRACKED_HOOK_EVENTS or not actor:
        return {"tracked": False, "signals": []}

    tool_name = str(
        event_payload.get("tool_name")
        or event_payload.get("tool")
        or event_payload.get("name")
        or ""
    ).strip()
    if not tool_name:
        return {"tracked": False, "signals": []}
    tool_input = event_payload.get("tool_input")
    if tool_input is None:
        tool_input = event_payload.get("arguments")

    norm_name, signature = canonical_tool_signature(tool_name, tool_input)
    readonly = is_readonly_tool_call(norm_name, tool_input)

    proj_path = _projection_path(state_dir)
    proj = _load_projection(proj_path)
    actors = proj.setdefault("actors", {})
    entry = actors.get(actor)
    if not isinstance(entry, dict):
        entry = {
            "last_signature": "",
            "last_tool": "",
            "consecutive_repeats": 0,
            "readonly_streak": 0,
            "total_calls": 0,
            "repeated_alerts": 0,
            "readonly_alerts": 0,
        }

    if entry.get("last_signature") == signature:
        entry["consecutive_repeats"] = int(entry.get("consecutive_repeats") or 0) + 1
    else:
        entry["last_signature"] = signature
        entry["last_tool"] = norm_name
        entry["consecutive_repeats"] = 1

    if readonly:
        entry["readonly_streak"] = int(entry.get("readonly_streak") or 0) + 1
    else:
        entry["readonly_streak"] = 0

    entry["total_calls"] = int(entry.get("total_calls") or 0) + 1
    signals: list[str] = []

    rep_thresh = max(2, int(repeat_threshold))
    ro_thresh = max(3, int(readonly_threshold))

    if entry["consecutive_repeats"] >= rep_thresh and entry["consecutive_repeats"] % rep_thresh == 0:
        entry["repeated_alerts"] = int(entry.get("repeated_alerts") or 0) + 1
        signals.append(WORKER_LOOP_REPEATED_TOOL)
        try:
            event_writer.append(ZfEvent(
                type=WORKER_LOOP_REPEATED_TOOL,
                actor=actor,
                origin="kernel",
                task_id=task_id,
                causation_id=causation_id or None,
                payload={
                    "schema_version": "worker-loop-signal.v1",
                    "tool_name": norm_name,
                    "signature": signature,
                    "consecutive_count": entry["consecutive_repeats"],
                    "threshold": rep_thresh,
                    "recommended_route": "run_manager",
                },
            ))
        except Exception:
            pass

    if (
        not _is_readonly_role_actor(actor)
        and entry["readonly_streak"] >= ro_thresh
        and entry["readonly_streak"] % ro_thresh == 0
    ):
        entry["readonly_alerts"] = int(entry.get("readonly_alerts") or 0) + 1
        signals.append(WORKER_LOOP_READONLY_STREAK)
        try:
            event_writer.append(ZfEvent(
                type=WORKER_LOOP_READONLY_STREAK,
                actor=actor,
                origin="kernel",
                task_id=task_id,
                causation_id=causation_id or None,
                payload={
                    "schema_version": "worker-loop-signal.v1",
                    "tool_name": norm_name,
                    "readonly_streak": entry["readonly_streak"],
                    "threshold": ro_thresh,
                    "recommended_route": "run_manager",
                },
            ))
        except Exception:
            pass

    actors[actor] = entry
    try:
        _save_projection(proj_path, proj)
    except Exception:
        pass
    return {
        "tracked": True,
        "signature": signature,
        "consecutive_repeats": entry["consecutive_repeats"],
        "readonly_streak": entry["readonly_streak"],
        "signals": signals,
    }


__all__ = [
    "DEFAULT_READONLY_THRESHOLD",
    "DEFAULT_REPEAT_THRESHOLD",
    "WORKER_LOOP_READONLY_STREAK",
    "WORKER_LOOP_REPEATED_TOOL",
    "canonical_tool_signature",
    "is_readonly_tool_call",
    "observe_hook_tool_call",
]
