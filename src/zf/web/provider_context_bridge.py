"""Cross-provider seamless context bridge for ZaoFu Agent / Kanban threads.

Combines Orca's cross-agent context flattening with T3 Code's budgeted
ProviderSwitchService and per-provider sync watermarks (`synced_up_to_seq`):
- Same provider consecutive turns (`synced_up_to_seq == current_seq`): 0 tokens injected.
- First switch (e.g. Codex -> Claude Code / DSH / Qoder / Antigravity): injects a
  budgeted [Cross-Provider Context Handoff] covering prior user questions, answers,
  and compact tool/file trails.
- Round-trip switch (e.g. Codex -> Claude -> Codex): injects ONLY the unseen delta
  turns from the intervening provider(s), avoiding duplicate context or amnesia.
- Native resume failure fresh retry: forces `force_full=True` so the new session
  inherits the budgeted thread history seamlessly.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


DEFAULT_BRIDGE_MAX_CHARS = 16_000
_MAX_STORED_TURNS = 100
_PER_USER_CAP = 2000
_PER_ASSISTANT_CAP = 3200
_COMPACT_CAP = 360


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _truncate(text: str, limit: int) -> str:
    clean = str(text or "").strip()
    if len(clean) <= limit:
        return clean
    if limit <= 20:
        return clean[:limit]
    return clean[: limit - 15].rstrip() + " ...[truncated]"


def _extract_tool_summaries(messages: list[Any] | None) -> list[str]:
    if not messages:
        return []
    out: list[str] = []
    for msg in messages:
        if isinstance(msg, dict):
            kind = str(msg.get("type") or msg.get("kind") or "")
            tool = str(msg.get("tool") or msg.get("tool_name") or msg.get("title") or "")
            text = str(msg.get("content") or msg.get("output") or msg.get("text") or "")
        else:
            kind = str(getattr(msg, "type", "") or getattr(msg, "kind", "") or "")
            tool = str(getattr(msg, "tool", "") or getattr(msg, "tool_name", "") or "")
            text = str(getattr(msg, "content", "") or getattr(msg, "output", "") or getattr(msg, "text", "") or "")
        if kind in {"tool_use", "tool_result", "tool"} or tool:
            label = tool or kind
            snippet = _truncate(text.replace("\n", " "), 120) if text else ""
            item = f"{label}: {snippet}" if snippet else label
            if item and item not in out:
                out.append(item)
        if len(out) >= 8:
            break
    return out


def record_bridged_turn(
    thread: dict[str, Any],
    *,
    user_message: str,
    backend: str,
    reply: str,
    messages: list[Any] | None = None,
    ok: bool = True,
) -> int:
    """Append a normalized turn with monotonic seq and advance provider's sync cursor."""
    turns = thread.setdefault("turns", [])
    if not isinstance(turns, list):
        turns = []
        thread["turns"] = turns
    prev_seq = int(thread.get("turn_seq") or 0)
    if turns:
        max_existing = max(int(t.get("seq") or 0) for t in turns if isinstance(t, dict))
        prev_seq = max(prev_seq, max_existing)
    next_seq = prev_seq + 1
    thread["turn_seq"] = next_seq

    entry = {
        "seq": next_seq,
        "backend": str(backend or ""),
        "user": _truncate(user_message, _PER_USER_CAP * 2),
        "assistant": _truncate(reply, _PER_ASSISTANT_CAP * 2),
        "tools": _extract_tool_summaries(messages),
        "ok": bool(ok),
        "ts": _now_iso(),
    }
    turns.append(entry)
    if len(turns) > _MAX_STORED_TURNS:
        thread["turns"] = turns[-_MAX_STORED_TURNS:]

    if ok and backend:
        providers = thread.setdefault("providers", {})
        if isinstance(providers, dict):
            prov = providers.setdefault(backend, {})
            if isinstance(prov, dict):
                prov["synced_up_to_seq"] = next_seq
    return next_seq


def _legacy_turns_from_messages(thread: dict[str, Any]) -> list[dict[str, Any]]:
    raw_messages = thread.get("messages") or []
    if not isinstance(raw_messages, list):
        return []
    out: list[dict[str, Any]] = []
    seq = 0
    for msg in raw_messages:
        if not isinstance(msg, dict):
            continue
        text = str(msg.get("content") or msg.get("text") or "").strip()
        if not text:
            continue
        kind = str(msg.get("type") or msg.get("kind") or "assistant")
        if kind not in {"assistant", "text", "reply", "final"}:
            continue
        seq += 1
        out.append({
            "seq": seq,
            "backend": str(msg.get("backend") or thread.get("last_backend") or "previous"),
            "user": "",
            "assistant": text,
            "tools": [],
            "ok": True,
            "ts": str(msg.get("ts") or ""),
        })
    return out


def _format_turn_block(turn: dict[str, Any], *, compact: bool = False) -> str:
    seq = int(turn.get("seq") or 0)
    backend = str(turn.get("backend") or "provider")
    user_cap = _COMPACT_CAP if compact else _PER_USER_CAP
    asst_cap = _COMPACT_CAP if compact else _PER_ASSISTANT_CAP
    lines = [f"### Turn #{seq} (answered by {backend})"]
    user_text = _truncate(str(turn.get("user") or ""), user_cap)
    if user_text:
        lines.append(f"User: {user_text}")
    asst_text = _truncate(str(turn.get("assistant") or ""), asst_cap)
    if asst_text:
        lines.append(f"Assistant ({backend}): {asst_text}")
    tools = [str(t) for t in (turn.get("tools") or []) if str(t).strip()]
    if tools:
        tool_limit = 3 if compact else 6
        lines.append("Tools/Files: " + "; ".join(tools[:tool_limit]))
    return "\n".join(lines)


def build_cross_provider_context_prelude(
    thread: dict[str, Any],
    *,
    target_backend: str,
    force_full: bool = False,
    max_chars: int = DEFAULT_BRIDGE_MAX_CHARS,
    active_workdir: str = "",
) -> tuple[str, dict[str, Any]]:
    """Build a budgeted cross-provider handoff/delta prelude for ``target_backend``.

    Returns ``("", meta)`` when ``target_backend`` is already synced up to the
    latest turn (zero overhead on consecutive same-provider turns).
    """
    raw_turns = thread.get("turns")
    if isinstance(raw_turns, list) and raw_turns:
        turns = [t for t in raw_turns if isinstance(t, dict) and t.get("ok", True)]
    else:
        turns = _legacy_turns_from_messages(thread)

    if not turns:
        return "", {
            "injected": False,
            "mode": "none",
            "synced_up_to_seq": 0,
            "turn_count": 0,
            "source_backends": [],
        }

    providers = thread.get("providers") if isinstance(thread.get("providers"), dict) else {}
    target_state = providers.get(target_backend) if isinstance(providers.get(target_backend), dict) else {}
    synced_seq = 0 if force_full else int(target_state.get("synced_up_to_seq") or 0)
    missing = [t for t in turns if int(t.get("seq") or 0) > synced_seq]

    if not missing:
        return "", {
            "injected": False,
            "mode": "none",
            "synced_up_to_seq": synced_seq,
            "turn_count": 0,
            "source_backends": [],
        }

    source_backends = sorted({str(t.get("backend") or "unknown") for t in missing})
    first_seq = int(missing[0].get("seq") or 0)
    last_seq = int(missing[-1].get("seq") or 0)
    bridge_mode = "handoff" if (synced_seq == 0 or force_full) else "delta"

    workdir_note = f" | workdir={active_workdir}" if str(active_workdir or "").strip() else ""
    header = (
        f"[Cross-Provider Context {'Handoff' if bridge_mode == 'handoff' else 'Delta'} | "
        f"target={target_backend} | from={','.join(source_backends)} | "
        f"turns={first_seq}..{last_seq}{workdir_note}]"
    )
    footer = (
        "[End Cross-Provider Context] Continue seamlessly from the conversation context "
        "above without asking the user to repeat earlier answers or decisions."
    )
    budget = max(800, int(max_chars)) - len(header) - len(footer) - 64

    # Try full fidelity first; if over budget, keep earliest anchor + verbatim recent turns, compacting middle
    full_blocks = [_format_turn_block(t, compact=False) for t in missing]
    body = "\n\n".join(full_blocks)
    compacted_count = 0
    if len(body) > budget:
        selected: list[str] = []
        used = 0
        # Reserve the most recent turns verbatim (newest first), then anchor turn #0 compact
        recent_blocks: list[str] = []
        anchor_block = _format_turn_block(missing[0], compact=True) if len(missing) > 1 else ""
        reserve_anchor = len(anchor_block) + 48 if anchor_block else 0
        for idx in range(len(missing) - 1, -1, -1):
            if idx == 0 and anchor_block:
                continue
            blk = _format_turn_block(missing[idx], compact=False)
            if used + len(blk) + 2 <= budget - reserve_anchor:
                recent_blocks.append(blk)
                used += len(blk) + 2
            else:
                compact_blk = _format_turn_block(missing[idx], compact=True)
                if used + len(compact_blk) + 2 <= budget - reserve_anchor:
                    recent_blocks.append(compact_blk)
                    used += len(compact_blk) + 2
                else:
                    compacted_count += 1
        recent_blocks.reverse()
        if anchor_block:
            selected.append(anchor_block)
        if compacted_count > 0:
            selected.append(f"... ({compacted_count} intermediate turns omitted to stay within context budget)")
        selected.extend(recent_blocks)
        body = "\n\n".join(selected)
        if len(body) > budget:
            body = _truncate(body, budget)

    prelude = f"{header}\n{body}\n{footer}"
    return prelude, {
        "injected": True,
        "mode": bridge_mode,
        "synced_up_to_seq": synced_seq,
        "first_seq": first_seq,
        "last_seq": last_seq,
        "turn_count": len(missing),
        "omitted_turns": compacted_count,
        "source_backends": source_backends,
        "chars": len(prelude),
    }


__all__ = [
    "DEFAULT_BRIDGE_MAX_CHARS",
    "build_cross_provider_context_prelude",
    "record_bridged_turn",
]
