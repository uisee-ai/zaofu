"""Controlled actions for Design 219 continuous delivery workbench & handoff.

Registered via ``control_actions_extension_router.py`` and
``operator_contract.PROJECT_OPERATOR_CONTROLLED_ACTIONS`` so every mutation
goes through token auth, idempotency, EventWriter audit, and canonical stores.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from zf.core.events import EventLog, ZfEvent
from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import locked_path
from zf.core.task.schema import Task, TaskContract, TaskExecutionBinding
from zf.core.task.store import TERMINAL_STATES, TaskStore
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.l1_handoff_snapshot import capture_l1_snapshot
from zf.runtime.ship_conflict_classifier import classify_conflict
from zf.runtime.takeover_lease import (
    TakeoverLeaseConflict,
    acquire_takeover_lease,
    handback_takeover_lease,
)
from zf.runtime.workflow_run_store import pin_workflow_run_recipe, verified_recipe_pin
from zf.web.projections.workbench_cache import WorkbenchProjectionCache

WORKBENCH_ACTIONS = frozenset({
    "board-archive-verified",
    "inbox-mark-resolved",
    "task-checkpoint-update",
    "task-escalate-from-l1",
    "task-spawn-followup",
    "review-dispatch-batch-notes",
    "task-takeover-local",
    "task-handback-local",
    "ship-resolve-conflict",
})


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _l1_lock_path(state_dir: Path, thread_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in thread_id)
    return Path(state_dir) / "handoffs" / "l1-locks" / f"{safe}.json"


def has_l1_handoffs(state_dir: Path) -> bool:
    """Allow callers to skip thread resolution until the first local escalation."""
    return _l1_lock_path(state_dir, "").parent.is_dir()


def get_l1_thread_lock(state_dir: Path, thread_id: str) -> dict[str, Any] | None:
    """Return read-only observer lock info if L1 thread was escalated to L3."""
    path = _l1_lock_path(state_dir, thread_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) and data.get("read_only") else None


def l1_checkout_owner(state_dir: Path, checkout: Path) -> str:
    """Older handoffs also carry a worktree path. Terminal tasks release that path."""
    target = checkout.resolve()
    store = TaskStore(state_dir / "kanban.json")
    for path in _l1_lock_path(state_dir, "").parent.glob("*.json"):
        record = get_l1_thread_lock(state_dir, path.stem)
        if not record or not record.get("worktree_path") or Path(record["worktree_path"]).resolve() != target:
            continue
        task = store.get(record["task_id"])
        if task is None or task.status not in TERMINAL_STATES:
            return record["task_id"]
    return ""


def _fresh_binding(store: TaskStore, state: Path, task_id: str, run_id: str) -> bool:
    """Do not reuse an archived identity or bind to someone else's recipe."""
    if not task_id or not run_id or run_id in {".", ".."} or any(
        not (c.isalnum() or c in "-_.") for c in run_id
    ):
        return False
    if any(t.id == task_id or t.execution_binding.workflow_run_id == run_id for t in store.list_all_with_archive()):
        return False
    try:
        return verified_recipe_pin(state, run_id) is None
    except ValueError:
        return False


def _latest_checkpoint_hash(state_dir: Path, task_id: str) -> str:
    latest_hash = ""
    for ev in EventLog(state_dir / "events.jsonl").read_all():
        if ev.type != "task.checkpoint.updated":
            continue
        p = ev.payload if isinstance(ev.payload, dict) else {}
        if str(p.get("task_id") or ev.task_id or "") == task_id:
            latest_hash = str(p.get("note_hash") or _sha256_text(str(p.get("checkpoint_note") or "")))
    return latest_hash


def _find_by_source_key(store: TaskStore, source_key: str) -> Task | None:
    """Tier 1 identity match: dedupe active tasks by structured ``contract.source_key``."""
    key = source_key.strip()
    if not key:
        return None
    for task in store.list_all():
        if str(task.contract.source_key or "").strip() == key:
            return task
    return None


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


def _task_escalate_from_l1(
    service: Any,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Design 219 §4.6B: L1 -> L3 in-place worktree escalation handoff."""
    thread_id = str(payload.get("thread_id") or "").strip()
    title = str(payload.get("title") or "").strip()
    if not thread_id or not title:
        return service._failed(
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=None,
            reason="thread_id and title are required",
            status_code=400,
            status="invalid_payload",
        )
    workflow_name = str(payload.get("workflow_name") or "IssueFlow").strip()
    work_kind = str(payload.get("work_type") or "feat").strip().lower()
    # The receiver can prepare only an IssueFlow feature or bug fix.
    if (
        workflow_name != "IssueFlow"
        or work_kind not in {"feat", "bugfix"}
        or str(payload.get("kind") or "").strip().lower() == "prd"
    ):
        return service._failed(
            requested=requested, action=action, requested_action=requested_action, task_id=None,
            reason="Handoff requires an IssueFlow feat or bugfix. Use PrdFlow for a PRD.",
            status_code=400, status="invalid_handoff_route",
        )
    existing_lock = get_l1_thread_lock(service.state_dir, thread_id)
    if existing_lock is not None:
        return service._failed(
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=str(existing_lock.get("task_id") or ""),
            reason=f"L1 thread {thread_id} already escalated and locked read-only",
            status_code=409,
            status="already_escalated",
        )

    store = TaskStore(service.state_dir / "kanban.json")
    source_ref = f"webchat:{thread_id}"
    source_key = str(payload.get("source_key") or source_ref).strip()
    dup = _find_by_source_key(store, source_key)
    if dup is not None:
        return {
            "ok": True,
            "action": action,
            "status": "deduplicated",
            "task_id": dup.id,
            "source_key": source_key,
            "source_ref": dup.contract.source_ref,
            "read_only_locked": bool(get_l1_thread_lock(service.state_dir, thread_id)),
        }

    raw_wt = str(payload.get("worktree_path") or "").strip()
    wt_path = Path(raw_wt) if raw_wt else service.project_root
    try:
        if service.project_root is None or wt_path is None:
            raise ValueError("A project checkout is required")
        wt_path = wt_path.resolve(strict=True)
        owner = l1_checkout_owner(service.state_dir, wt_path)
        if owner:
            return service._failed(
                requested=requested, action=action, requested_action=requested_action, task_id=owner,
                reason=f"Worktree already handed off to {owner}", status_code=409, status="checkout_busy",
            )
        snap = capture_l1_snapshot(
            service.state_dir, service.project_root, wt_path, thread_id=thread_id,
            include_untracked=payload.get("include_untracked", []),
        )
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
        return service._failed(
            requested=requested, action=action, requested_action=requested_action, task_id=None,
            reason="Cannot capture handoff. Check the project worktree, HEAD and selected untracked files.",
            status_code=400, status="invalid_handoff",
        )

    task_id = str(payload.get("task_id") or f"{'BUG' if work_kind == 'bugfix' else 'FEAT'}-{uuid.uuid4().hex[:8].upper()}").strip()
    run_id = str(payload.get("workflow_run_id") or f"workflow-{uuid.uuid4().hex[:12]}").strip()
    if not _fresh_binding(store, service.state_dir, task_id, run_id):
        return service._failed(
            requested=requested, action=action, requested_action=requested_action, task_id=None,
            reason="Provide a new task and workflow run", status_code=409, status="binding_conflict",
        )
    affected = sorted(set(snap["dirty_files"]) - set(snap["unpatched_files"]))
    context = write_immutable_json_sidecar(
        service.state_dir,
        {"task_id": task_id, "workflow_run_id": run_id, "source_ref": source_ref, "source_key": source_key,
         "affected_files": affected, "base_commit": snap["base_commit"], "patch_ref": snap["patch_ref"],
         "patch_sha256": snap["patch_sha256"], "handoff_snapshot_ref": snap["handoff_snapshot_ref"]},
        root="l1-handoff", kind="handoff", schema_version="l1-handoff.v1", created_by="kernel",
    )
    snap["handoff_context_digest"] = context["sha256"]
    snap["handoff_context_ref"] = context["ref"]
    task = Task(
        id=task_id,
        title=title,
        status="ready",
        priority=int(payload.get("priority", 1)),
        contract=TaskContract(
            source_key=source_key,
            source_ref=source_ref,
            source_mode=work_kind,
            behavior=title,
            acceptance_criteria=[title],
            campaign=str(payload.get("campaign") or ""),
            feature_id=str(payload.get("feature_id") or ""),
            affected_files=affected,
            handoff_artifacts=[context["ref"]],
            handoff_context_digest=context["sha256"],
            handoff_snapshot_ref=snap["handoff_snapshot_ref"],
        ),
        execution_binding=TaskExecutionBinding(
            owner=workflow_name,
            workflow_run_id=run_id,
        ),
    )

    recipe_payload = payload.get("recipe") if isinstance(payload.get("recipe"), dict) else {
        "name": workflow_name,
        "version": str(payload.get("recipe_version") or "1.0.0"),
        "stages": [{"id": "implement"}, {"id": "verify"}, {"id": "land"}],
    }
    pin = pin_workflow_run_recipe(
        service.state_dir,
        workflow_run_id=run_id,
        workflow_name=workflow_name,
        recipe_version=str(recipe_payload.get("version") or "1.0.0"),
        recipe_payload=recipe_payload,
    )

    lock_record = {
        "thread_id": thread_id,
        "read_only": True,
        "task_id": task_id,
        "workflow_run_id": run_id,
        "workflow_name": workflow_name,
        "worktree_path": str(wt_path) if wt_path else "",
        **snap,
        "locked_at": datetime.now(timezone.utc).isoformat(),
    }
    lock_path = _l1_lock_path(service.state_dir, thread_id)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(lock_path, json.dumps(lock_record, ensure_ascii=False, indent=2) + "\n")

    # Publish the reservation before the runnable task becomes visible.
    try:
        store.add(task)
    except Exception:
        if store.get(task_id) is None:
            lock_path.unlink(missing_ok=True)
        raise

    event = service.writer.append(
        ZfEvent(
            type="task.escalated_from_l1",
            origin="kernel",
            actor=service.actor,
            task_id=task_id,
            causation_id=requested.id,
            correlation_id=run_id,
            payload={
                "task_id": task_id,
                "thread_id": thread_id,
                "source_key": source_key,
                "source_ref": source_ref,
                "workflow_run_id": run_id,
                "workflow_name": workflow_name,
                "worktree_path": str(wt_path) if wt_path else "",
                **snap,
                "recipe_digest": pin["recipe_digest"],
                "l1_read_only": True,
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
        status="escalated",
        extra={"workflow_run_id": run_id, "l1_read_only": True},
    )
    return {
        "ok": True,
        "action": action,
        "status": "escalated",
        "task_id": task_id,
        "thread_id": thread_id,
        "source_ref": source_ref,
        "source_key": source_key,
        "workflow_run_id": run_id,
        "workflow_name": workflow_name,
        **snap,
        "l1_read_only": True,
        "recipe_pin": pin,
        "event_id": event.id,
    }


def _task_spawn_followup(
    service: Any,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Design 219 §3.2 Track 2: spawn immutable ``fix_of`` regression/followup card."""
    origin_task_id = str(payload.get("origin_task_id") or payload.get("fix_of") or "").strip()
    title = str(payload.get("title") or "").strip()
    if not origin_task_id:
        return service._failed(
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=None,
            reason="origin_task_id is required",
            status_code=400,
            status="invalid_payload",
        )
    store = TaskStore(service.state_dir / "kanban.json")
    origin = store.get(origin_task_id)
    if origin is None:
        return service._failed(
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=origin_task_id,
            reason=f"origin task not found: {origin_task_id}",
            status_code=404,
            status="not_found",
        )
    if origin.status != "done":
        return service._failed(
            requested=requested, action=action, requested_action=requested_action, task_id=origin.id,
            reason="Continue unfinished work on the original task", status_code=409, status="origin_not_done",
        )
    prev_run_id = origin.execution_binding.workflow_run_id
    if str(payload.get("context_from_run_id") or prev_run_id).strip() != prev_run_id:
        return service._failed(
            requested=requested, action=action, requested_action=requested_action, task_id=origin.id,
            reason="History must belong to the original task", status_code=409, status="context_conflict",
        )
    source_key = str(payload.get("source_key") or "").strip()
    if source_key:
        existing = next(
            (task for task in store.list_all_with_archive() if (task.contract.source_key or "").strip() == source_key),
            None,
        )
        if existing is not None:
            if existing.contract.fix_of != origin.id:
                return service._failed(
                    requested=requested, action=action, requested_action=requested_action, task_id=origin.id,
                    reason="Source already belongs to another task", status_code=409, status="source_conflict",
                )
            return {
                "ok": True, "action": action, "status": "deduplicated", "task_id": existing.id,
                "fix_of": origin.id, "workflow_run_id": existing.execution_binding.workflow_run_id,
            }
    new_id = str(payload.get("task_id") or f"FIX-{uuid.uuid4().hex[:8].upper()}").strip()
    new_run_id = str(payload.get("workflow_run_id") or f"workflow-{uuid.uuid4().hex[:12]}").strip()
    if not _fresh_binding(store, service.state_dir, new_id, new_run_id):
        return service._failed(
            requested=requested, action=action, requested_action=requested_action, task_id=origin.id,
            reason="Provide a new task and workflow run", status_code=409, status="binding_conflict",
        )
    try:
        origin_pin = verified_recipe_pin(service.state_dir, prev_run_id)
    except ValueError:
        return service._failed(
            requested=requested, action=action, requested_action=requested_action, task_id=origin.id,
            reason="Original recipe cannot be verified", status_code=409, status="invalid_recipe_pin",
        )
    followup = Task(
        id=new_id,
        title=title or f"Follow-up fix for {origin.title or origin.id}",
        status="ready",
        priority=int(payload.get("priority", 1)),
        contract=TaskContract(
            fix_of=origin.id,
            behavior=title or f"Follow-up fix for {origin.title or origin.id}",
            acceptance_criteria=[title or f"Follow-up fix for {origin.title or origin.id}"],
            evidence_contract={"fix_of_run_id": prev_run_id, "fix_of_commit": origin.evidence.commit if origin.evidence else ""},
            source_key=source_key or f"fix_of:{origin.id}:{new_id}",
            source_ref=f"task:{origin.id}",
            source_task_id=origin.id,
            source_mode="bugfix",
            campaign=origin.contract.campaign,
            feature_id=origin.contract.feature_id,
        ),
        execution_binding=TaskExecutionBinding(
            owner="IssueFlow",
            workflow_run_id=new_run_id,
        ),
    )

    # Inherit pinned recipe if origin run was pinned (Design 219 §3.2 Version Pinning)
    pin = pin_workflow_run_recipe(
        service.state_dir,
        workflow_run_id=new_run_id,
        workflow_name="IssueFlow",
        recipe_version=str((origin_pin or {}).get("recipe_version") or "1.0.0"),
        recipe_payload=dict((origin_pin or {}).get("recipe") or {
            "name": "IssueFlow",
            "version": "1.0.0",
            "stages": [{"id": "reproduce"}, {"id": "verify"}, {"id": "land"}],
        }),
    )

    store.add(followup)
    event = service.writer.append(
        ZfEvent(
            type="task.created",
            origin="kernel",
            actor=service.actor,
            task_id=new_id,
            causation_id=requested.id,
            correlation_id=new_run_id,
            payload={
                "source": "task-spawn-followup",
                "task_id": new_id,
                "fix_of": origin.id,
                "context_from_events_run_id": prev_run_id,
                "workflow_run_id": new_run_id,
                "recipe_digest": pin["recipe_digest"],
            },
        )
    )
    WorkbenchProjectionCache(service.state_dir).ensure_fresh(force_rebuild=True)
    service._completed(
        requested=requested,
        event=event,
        action=action,
        requested_action=requested_action,
        task_id=new_id,
        status="created",
        extra={"fix_of": origin.id, "workflow_run_id": new_run_id},
    )
    return {
        "ok": True,
        "action": action,
        "status": "created",
        "task_id": new_id,
        "fix_of": origin.id,
        "context_from_events_run_id": prev_run_id,
        "workflow_run_id": new_run_id,
        "recipe_pin": pin,
        "event_id": event.id,
    }


def _review_dispatch_batch_notes(
    service: Any,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Design 219 §3.3B: dispatch batched line-level diff review notes in one shot."""
    task_id = str(payload.get("task_id") or "").strip()
    candidate_ref = str(payload.get("candidate_ref") or "").strip()
    head_sha = str(payload.get("head_sha") or "").strip()
    notes = payload.get("notes")
    if not task_id or not isinstance(notes, list) or not notes:
        return service._failed(
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=task_id or None,
            reason="task_id and non-empty notes list are required",
            status_code=400,
            status="invalid_payload",
        )
    normalized_notes = [
        {
            "note_id": str(n.get("note_id") or f"rn-{idx+1}"),
            "file": str(n.get("file") or ""),
            "start_line": int(n.get("start_line") or 0),
            "end_line": int(n.get("end_line") or n.get("start_line") or 0),
            "comment": str(n.get("comment") or "").strip(),
            "pinned": True,
            "resolved": False,
        }
        for idx, n in enumerate(notes)
        if isinstance(n, dict) and str(n.get("comment") or "").strip()
    ]
    if not normalized_notes:
        return service._failed(
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=task_id,
            reason="notes must contain at least one non-empty comment",
            status_code=400,
            status="invalid_payload",
        )
    artifact_body = {
        "schema_version": "review-batch-notes.v1",
        "task_id": task_id,
        "candidate_ref": candidate_ref,
        "head_sha": head_sha,
        "dispatched_at": datetime.now(timezone.utc).isoformat(),
        "notes": normalized_notes,
    }
    raw_json = json.dumps(artifact_body, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    artifact_uid = f"rn-{hashlib.sha256(raw_json.encode('utf-8')).hexdigest()[:12]}"
    artifact_path = service.state_dir / "artifacts" / "review-notes" / task_id / f"{artifact_uid}.json"
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(artifact_path, raw_json)

    event = service.writer.append(
        ZfEvent(
            type="review.notes.dispatched",
            origin="kernel",
            actor=service.actor,
            task_id=task_id,
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload={
                "task_id": task_id,
                "candidate_ref": candidate_ref,
                "head_sha": head_sha,
                "notes_count": len(normalized_notes),
                "notes_artifact_uid": artifact_uid,
                "notes_artifact_ref": str(artifact_path.relative_to(service.state_dir)),
                "keep_pinned": True,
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
        status="dispatched",
        extra={"notes_count": len(normalized_notes), "notes_artifact_uid": artifact_uid},
    )
    return {
        "ok": True,
        "action": action,
        "status": "dispatched",
        "task_id": task_id,
        "notes_count": len(normalized_notes),
        "notes_artifact_uid": artifact_uid,
        "notes": normalized_notes,
        "event_id": event.id,
    }


def _task_takeover_local(
    service: Any,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    task_id = str(payload.get("task_id") or "").strip()
    holder = str(payload.get("holder") or service.actor or "operator").strip()
    mode = str(payload.get("mode") or "local").strip()
    base_commit = str(payload.get("base_commit") or "").strip()
    branch = str(payload.get("branch") or "").strip()
    ttl = int(
        payload.get("ttl_seconds")
        or getattr(getattr(getattr(service.config, "runtime", None), "git", None), "takeover_lease_ttl_seconds", 7200)
    )
    if not task_id:
        return service._failed(
            requested=requested, action=action, requested_action=requested_action,
            task_id=None, reason="task_id is required", status_code=400, status="invalid_payload",
        )
    try:
        lease = acquire_takeover_lease(
            service.state_dir,
            task_id=task_id,
            holder=holder,
            mode=mode,
            base_commit=base_commit,
            branch=branch,
            ttl_seconds=ttl,
            writer=service.writer,
            causation_id=requested.id,
        )
    except TakeoverLeaseConflict as exc:
        return service._failed(
            requested=requested, action=action, requested_action=requested_action,
            task_id=task_id, reason=str(exc), status_code=409, status="takeover_conflict",
        )
    except ValueError as exc:
        return service._failed(
            requested=requested, action=action, requested_action=requested_action,
            task_id=task_id, reason=str(exc), status_code=400, status="invalid_payload",
        )
    WorkbenchProjectionCache(service.state_dir).ensure_fresh(force_rebuild=True)
    service._completed(
        requested=requested, event=requested, action=action, requested_action=requested_action,
        task_id=task_id, status="acquired", extra={"lease_id": lease["lease_id"], "mode": mode},
    )
    return {"ok": True, "action": action, "status": "acquired", "lease": lease}


def _task_handback_local(
    service: Any,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    task_id = str(payload.get("task_id") or "").strip()
    lease_id = str(payload.get("lease_id") or "").strip()
    holder = str(payload.get("holder") or service.actor or "").strip()
    base_commit = str(payload.get("base_commit") or "").strip()
    head_commit = str(payload.get("head_commit") or "").strip()
    pr_url = str(payload.get("pr_url") or "").strip()
    verification_note = str(payload.get("verification_note") or "").strip()
    if not task_id or not lease_id:
        return service._failed(
            requested=requested, action=action, requested_action=requested_action,
            task_id=task_id or None, reason="task_id and lease_id are required", status_code=400, status="invalid_payload",
        )
    try:
        released = handback_takeover_lease(
            service.state_dir,
            task_id=task_id,
            lease_id=lease_id,
            holder=holder,
            base_commit=base_commit,
            head_commit=head_commit,
            pr_url=pr_url,
            verification_note=verification_note,
            project_root=service.project_root,
            writer=service.writer,
            causation_id=requested.id,
        )
    except TakeoverLeaseConflict as exc:
        return service._failed(
            requested=requested, action=action, requested_action=requested_action,
            task_id=task_id, reason=str(exc), status_code=409, status="handback_conflict",
        )
    WorkbenchProjectionCache(service.state_dir).ensure_fresh(force_rebuild=True)
    service._completed(
        requested=requested, event=requested, action=action, requested_action=requested_action,
        task_id=task_id, status="handed_back", extra={"lease_id": lease_id, "head_commit": head_commit},
    )
    return {"ok": True, "action": action, "status": "handed_back", "lease": released}


def _ship_resolve_conflict(
    service: Any,
    *,
    requested: ZfEvent,
    action: str,
    requested_action: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    target_ref = str(payload.get("target_ref") or "").strip()
    target_branch = str(payload.get("target_branch") or "main").strip()
    conflict_files = list(payload.get("conflict_files") or [])
    globs = getattr(getattr(getattr(service.config, "runtime", None), "git", None), "conflict_high_risk_path_globs", None)
    cls = classify_conflict(conflict_files, high_risk_globs=globs)
    event = service.writer.append(
        ZfEvent(
            type="ship.conflict.classified",
            origin="kernel",
            actor=service.actor,
            task_id=str(payload.get("task_id") or "") or None,
            causation_id=requested.id,
            payload={
                "task_id": str(payload.get("task_id") or ""),
                "target_ref": target_ref,
                "target_branch": target_branch,
                "risk_level": cls.risk_level,
                "conflict_files": cls.conflict_files,
                "high_risk_reasons": cls.high_risk_reasons,
            },
        )
    )
    if cls.risk_level == "high":
        service.writer.append(
            ZfEvent(
                type="human.escalate",
                origin="kernel",
                actor=service.actor,
                task_id=str(payload.get("task_id") or "") or None,
                causation_id=event.id,
                payload={
                    "task_id": str(payload.get("task_id") or ""),
                    "reason": "high-risk semantic merge conflict: " + "; ".join(cls.high_risk_reasons),
                    "conflict_files": cls.conflict_files,
                },
            )
        )
    WorkbenchProjectionCache(service.state_dir).ensure_fresh(force_rebuild=True)
    status = "escalated_high_risk" if cls.risk_level == "high" else "dispatched_low_risk"
    service._completed(
        requested=requested, event=event, action=action, requested_action=requested_action,
        task_id=str(payload.get("task_id") or "") or None, status=status,
        extra={"risk_level": cls.risk_level},
    )
    return {
        "ok": True,
        "action": action,
        "status": status,
        "risk_level": cls.risk_level,
        "conflict_files": cls.conflict_files,
        "high_risk_reasons": cls.high_risk_reasons,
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
    handlers = {
        "board-archive-verified": _board_archive_verified,
        "inbox-mark-resolved": _inbox_mark_resolved,
        "task-checkpoint-update": _task_checkpoint_update,
        "task-escalate-from-l1": _task_escalate_from_l1,
        "task-spawn-followup": _task_spawn_followup,
        "review-dispatch-batch-notes": _review_dispatch_batch_notes,
        "task-takeover-local": _task_takeover_local,
        "task-handback-local": _task_handback_local,
        "ship-resolve-conflict": _ship_resolve_conflict,
    }
    fn = handlers.get(action)
    if fn is None:
        return service._failed(
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=None,
            reason=f"unsupported workbench action: {action}",
            status_code=400,
            status="unsupported_action",
        )
    # Different request IDs can describe the same business source.
    if action in {"task-escalate-from-l1", "task-spawn-followup"}:
        with locked_path(service.state_dir / "handoffs" / "task-source"):
            return fn(service, requested=requested, action=action, requested_action=requested_action, payload=payload)
    return fn(
        service,
        requested=requested,
        action=action,
        requested_action=requested_action,
        payload=payload,
    )


__all__ = ["WORKBENCH_ACTIONS", "execute_action", "get_l1_thread_lock", "has_l1_handoffs", "l1_checkout_owner"]
