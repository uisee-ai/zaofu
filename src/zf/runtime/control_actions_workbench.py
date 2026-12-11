"""Controlled actions for Design 219 continuous delivery workbench & handoff.

Registered via ``control_actions_extension_router.py`` and
``operator_contract.PROJECT_OPERATOR_CONTROLLED_ACTIONS`` so every mutation
goes through token auth, idempotency, EventWriter audit, and canonical stores.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from zf.core.events import EventLog, ZfEvent
from zf.core.task.store import TaskStore
from zf.web.projections.workbench_cache import WorkbenchProjectionCache

WORKBENCH_ACTIONS = frozenset({
    "board-archive-verified",
    "inbox-mark-resolved",
    "task-checkpoint-update",
})


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _latest_checkpoint_hash(state_dir: Path, task_id: str) -> str:
    latest_hash = ""
    for ev in EventLog(state_dir / "events.jsonl").read_all():
        if ev.type != "task.checkpoint.updated":
            continue
        p = ev.payload if isinstance(ev.payload, dict) else {}
        if str(p.get("task_id") or ev.task_id or "") == task_id:
            latest_hash = str(p.get("note_hash") or _sha256_text(str(p.get("checkpoint_note") or "")))
    return latest_hash


def _board_archive_verified(
    service: Any,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    task_ids = [
        str(tid).strip()
        for tid in (payload.get("task_ids") or [])
        if str(tid).strip()
    ]
    scope_key = str(payload.get("scope_key") or payload.get("iteration") or "").strip()
    workflow_run_id = str(payload.get("workflow_run_id") or "").strip()
    reason = str(payload.get("reason") or "archive_verified").strip()
    month = str(payload.get("month") or "").strip()

    store = TaskStore(service.state_dir / "kanban.json")
    archived_ids = store.archive_to_monthly_shard(
        task_ids=task_ids or None,
        scope_key=scope_key or workflow_run_id,
        include_verified_done=True,
        month=month,
    )
    event = service.writer.append(
        ZfEvent(
            type="board.iteration.archived",
            origin="kernel",
            actor=service.actor,
            causation_id=requested.id,
            correlation_id=requested.correlation_id or workflow_run_id or None,
            payload={
                "scope_key": scope_key or workflow_run_id or "verified",
                "archived_task_ids": archived_ids,
                "workflow_run_id": workflow_run_id,
                "reason": reason,
                "count": len(archived_ids),
            },
        )
    )
    WorkbenchProjectionCache(service.state_dir).ensure_fresh(force_rebuild=True)
    service._completed(
        requested=requested,
        event=event,
        action=action,
        requested_action=requested_action,
        task_id=archived_ids[0] if len(archived_ids) == 1 else None,
        status="archived",
        extra={"archived_task_ids": archived_ids, "count": len(archived_ids)},
    )
    return {
        "ok": True,
        "action": action,
        "status": "archived",
        "archived_task_ids": archived_ids,
        "count": len(archived_ids),
        "event_id": event.id,
    }


def _inbox_mark_resolved(
    service: Any,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    item_id = str(payload.get("item_id") or "").strip()
    if not item_id:
        return service._failed(
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=None,
            reason="item_id is required",
            status_code=400,
            status="invalid_payload",
        )
    undo = bool(payload.get("undo", False))
    task_id = str(payload.get("task_id") or (item_id.split(":", 1)[0] if ":" in item_id else "")).strip()
    reason = str(payload.get("reason") or ("operator_undo" if undo else "operator_resolved")).strip()
    event_type = "inbox.item.restored" if undo else "inbox.item.resolved"
    event = service.writer.append(
        ZfEvent(
            type=event_type,
            origin="kernel",
            actor=service.actor,
            task_id=task_id or None,
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload={
                "item_id": item_id,
                "task_id": task_id,
                "undo": undo,
                "reason": reason,
            },
        )
    )
    WorkbenchProjectionCache(service.state_dir).ensure_fresh(force_rebuild=True)
    status = "restored" if undo else "resolved"
    service._completed(
        requested=requested,
        event=event,
        action=action,
        requested_action=requested_action,
        task_id=task_id or None,
        status=status,
        extra={"item_id": item_id, "undo": undo},
    )
    return {
        "ok": True,
        "action": action,
        "status": status,
        "item_id": item_id,
        "task_id": task_id,
        "undo": undo,
        "event_id": event.id,
    }


def _task_checkpoint_update(
    service: Any,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    task_id = str(payload.get("task_id") or "").strip()
    note = str(payload.get("checkpoint_note") or "").strip()
    phase = str(payload.get("phase") or "").strip()
    base_note_hash = str(payload.get("base_note_hash") or "").strip()
    if not task_id or not note:
        return service._failed(
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=task_id or None,
            reason="task_id and checkpoint_note are required",
            status_code=400,
            status="invalid_payload",
        )
    current_hash = _latest_checkpoint_hash(service.state_dir, task_id)
    if base_note_hash and current_hash and base_note_hash != current_hash:
        return service._failed(
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=task_id,
            reason=f"checkpoint note conflict: expected {base_note_hash}, got {current_hash}",
            status_code=409,
            status="checkpoint_conflict",
        )
    note_hash = _sha256_text(note)
    event = service.writer.append(
        ZfEvent(
            type="task.checkpoint.updated",
            origin="kernel",
            actor=service.actor,
            task_id=task_id,
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload={
                "task_id": task_id,
                "checkpoint_note": note,
                "phase": phase,
                "base_note_hash": base_note_hash,
                "note_hash": note_hash,
            },
        )
    )
    WorkbenchProjectionCache(service.state_dir).ensure_fresh(force_rebuild=True)
    service._completed(
        requested=requested,
        event=event,
        action=action,
        requested_action=requested_action,
        task_id=task_id,
        status="updated",
        extra={"note_hash": note_hash},
    )
    return {
        "ok": True,
        "action": action,
        "status": "updated",
        "task_id": task_id,
        "checkpoint_note": note,
        "note_hash": note_hash,
        "event_id": event.id,
    }


def execute_action(
    service: Any,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    if action == "board-archive-verified":
        return _board_archive_verified(
            service,
            requested=requested,
            action=action,
            requested_action=requested_action,
            payload=payload,
        )
    if action == "inbox-mark-resolved":
        return _inbox_mark_resolved(
            service,
            requested=requested,
            action=action,
            requested_action=requested_action,
            payload=payload,
        )
    if action == "task-checkpoint-update":
        return _task_checkpoint_update(
            service,
            requested=requested,
            action=action,
            requested_action=requested_action,
            payload=payload,
        )
    return service._failed(
        requested=requested,
        action=action,
        requested_action=requested_action,
        task_id=None,
        reason=f"unsupported workbench action: {action}",
        status_code=400,
        status="unsupported_action",
    )


__all__ = ["WORKBENCH_ACTIONS", "execute_action"]
