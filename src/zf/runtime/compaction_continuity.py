"""PreCompact / PostCompact (SessionStart compact) continuity hook helper.

Adapted from RELAI's ``relai_hook.py`` dual-hook pattern and bound to ZaoFu's
authoritative runtime projections (StatePacket, TaskStore, EventLog):

1. On ``PreCompact`` (``worker.context.precompact``): persists a deterministic
   compaction checkpoint projection for the actor and emits non-blocking
   guidance listing the exact anchors (Active task ID, contract scope, required
   verification gates, and projection file paths) that compaction must preserve.
2. On ``SessionStart(source="compact")`` (``codex.hook.session_start`` with
   ``source == "compact"`` or Claude ``worker.context.postcompact``): reloads
   the actor's checkpoint + live task state and prints standard hook JSON
   ``hookSpecificOutput.additionalContext`` so the freshly compacted model
   immediately recovers task discipline without relying on truncated chat memory.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

COMPACTION_CHECKPOINT_SCHEMA = "zf-compaction-checkpoint.v1"


def _checkpoint_path(state_dir: Path, actor: str) -> Path:
    safe_actor = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in (actor or "unknown"))
    return Path(state_dir) / "projections" / "compaction_checkpoints" / f"{safe_actor}.json"


def _collect_live_task_anchors(state_dir: Path, actor: str, task_id: str = "") -> dict[str, Any]:
    """Read live task contract anchors from TaskStore + optional StatePacket projection."""
    anchors: dict[str, Any] = {
        "schema_version": COMPACTION_CHECKPOINT_SCHEMA,
        "actor": actor,
        "task_id": task_id,
        "status": "",
        "title": "",
        "allowed_paths": [],
        "verification_tiers": [],
        "state_packet_path": "",
        "projection_refs": [],
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        from zf.core.task.store import TaskStore

        kanban_path = Path(state_dir) / "kanban.json"
        if kanban_path.is_file():
            store = TaskStore(kanban_path)
            task = store.get(task_id) if task_id else None
            if task is None:
                for cand in store.list_all():
                    if cand.assigned_to == actor and cand.status == "in_progress":
                        task = cand
                        break
            if task is not None:
                anchors["task_id"] = task.id
                anchors["status"] = str(task.status or "")
                anchors["title"] = str(task.title or "")
                contract = getattr(task, "contract", None)
                if contract is not None:
                    anchors["allowed_paths"] = [
                        str(p).strip() for p in (getattr(contract, "scope", None) or []) if str(p).strip()
                    ]
                    anchors["verification_tiers"] = [
                        str(t).strip()
                        for t in (getattr(contract, "verification_tiers", None) or [])
                        if str(t).strip()
                    ]
    except Exception:
        pass

    sp_candidates = [
        Path(state_dir) / "projections" / "state-packet.json",
        Path(state_dir) / "state-packet.json",
    ]
    for sp in sp_candidates:
        if sp.is_file():
            anchors["state_packet_path"] = str(sp)
            break

    for rel in ("projections/plan.md", "projections/findings.md", "projections/progress.md", "projections/attempt-ledger.md"):
        candidate = Path(state_dir) / rel
        if candidate.is_file():
            anchors["projection_refs"].append(str(candidate))
    return anchors


def save_compaction_checkpoint(
    state_dir: Path,
    *,
    actor: str,
    task_id: str = "",
) -> dict[str, Any]:
    """Persist an atomic compaction checkpoint projection for ``actor``."""
    anchors = _collect_live_task_anchors(state_dir, actor, task_id=task_id)
    path = _checkpoint_path(state_dir, actor)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(anchors, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    anchors["checkpoint_path"] = str(path)
    return anchors


def load_compaction_checkpoint(state_dir: Path, actor: str) -> dict[str, Any]:
    path = _checkpoint_path(state_dir, actor)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def build_precompact_hook_output(
    state_dir: Path,
    *,
    actor: str,
    task_id: str = "",
) -> dict[str, Any]:
    """Build non-blocking PreCompact JSON instructing summary preservation of ZaoFu anchors."""
    anchors = save_compaction_checkpoint(state_dir, actor=actor, task_id=task_id)
    tid = anchors.get("task_id") or "(none)"
    scope_txt = ", ".join(anchors.get("allowed_paths") or []) or "(check task contract)"
    tiers_txt = ", ".join(anchors.get("verification_tiers") or []) or "(follow stage gates)"
    msg = (
        f"[ZaoFu PreCompact Anchor] Preserve in summary: Active task={tid}; "
        f"actor={actor}; allowed_paths=[{scope_txt}]; required_gates=[{tiers_txt}]; "
        f"checkpoint={anchors.get('checkpoint_path', '')}. "
        "Do NOT self-declare terminal completion without fresh verification evidence."
    )
    return {
        "systemMessage": msg,
        "checkpoint": anchors,
    }


def build_postcompact_resume_output(
    state_dir: Path,
    *,
    actor: str,
    task_id: str = "",
) -> dict[str, Any] | None:
    """Build ``SessionStart(compact)`` ``additionalContext`` re-injection payload."""
    saved = load_compaction_checkpoint(state_dir, actor)
    live = _collect_live_task_anchors(
        state_dir,
        actor,
        task_id=task_id or str(saved.get("task_id") or ""),
    )
    tid = live.get("task_id") or saved.get("task_id") or ""
    allowed = live.get("allowed_paths") or saved.get("allowed_paths") or []
    tiers = live.get("verification_tiers") or saved.get("verification_tiers") or []
    refs = live.get("projection_refs") or saved.get("projection_refs") or []
    sp_path = live.get("state_packet_path") or saved.get("state_packet_path") or ""

    if not tid and not saved:
        return None

    lines = [
        f"Active task: {tid or '(none)'}",
        "## Post-Compaction Continuity Anchor (ZaoFu)",
        "Context was compacted. Re-ground on runtime artifacts rather than conversation memory:",
    ]
    if live.get("title") or saved.get("title"):
        lines.append(f"- Task title: {live.get('title') or saved.get('title')}")
    if allowed:
        lines.append(f"- Allowed write scope: {', '.join(allowed[:15])}")
    if tiers:
        lines.append(f"- Required verification gates before stop: {', '.join(tiers)}")
    if sp_path:
        lines.append(f"- State Packet: {sp_path}")
    for ref in refs[:6]:
        lines.append(f"- Projection ref: {ref}")
    lines.append(
        "- Discipline: never edit kanban.json/events.jsonl directly; verify tests and "
        "scope cleanly before emitting completion events."
    )
    context_text = "\n".join(lines)
    return {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": context_text,
        },
        "additionalContext": context_text,
    }


def emit_compaction_continuity_output(
    *,
    state_dir: Path,
    event_type: str,
    actor: str,
    raw_payload: Mapping[str, Any],
    task_id: str = "",
    stream: Any = None,
) -> dict[str, Any] | None:
    """Hook-recv entrypoint: emit PreCompact or PostCompact JSON on stdout (never raises)."""
    out_stream = sys.stdout if stream is None else stream
    try:
        if event_type == "worker.context.precompact":
            payload = build_precompact_hook_output(state_dir, actor=actor, task_id=task_id)
            out_stream.write(json.dumps({"systemMessage": payload["systemMessage"]}, ensure_ascii=False) + "\n")
            out_stream.flush()
            return payload

        is_compact_session_start = (
            event_type == "worker.context.postcompact"
            or (
                event_type in {"codex.hook.session_start", "claude.hook.session_start"}
                and str(raw_payload.get("source") or "").strip().lower() == "compact"
            )
        )
        if is_compact_session_start:
            payload = build_postcompact_resume_output(state_dir, actor=actor, task_id=task_id)
            if payload is not None:
                out_stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
                out_stream.flush()
                return payload
    except Exception:
        return None
    return None


__all__ = [
    "COMPACTION_CHECKPOINT_SCHEMA",
    "build_postcompact_resume_output",
    "build_precompact_hook_output",
    "emit_compaction_continuity_output",
    "load_compaction_checkpoint",
    "save_compaction_checkpoint",
]
