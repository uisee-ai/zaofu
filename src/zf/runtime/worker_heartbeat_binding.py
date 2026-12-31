"""Fence worker liveness claims against current scheduler-owned attempts."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from zf.core.events.model import ZfEvent
from zf.core.state.task_attempts import TaskAttemptStore


def heartbeat_binding_error(
    store: TaskAttemptStore, *, actor: str, task_id: str, payload: dict[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    """Validate bound workers without imposing TaskAttempts on legacy roles."""
    actor = str(actor or payload.get("instance_id") or "").strip()
    task_id = str(task_id or "").strip()
    rows = store.current_rows()
    owned = [row for row in rows if actor and actor in {
        str(row.get("instance_id") or ""), str(row.get("role") or ""),
    }]
    active = [row for row in owned if row.get("status") in {
        "prepared", "delivering", "sent",
    }]
    matching = [row for row in active if row.get("task_id") == task_id]
    if active and not matching:
        return "task_id does not match the worker's active TaskAttempt", active[0]
    if not active:
        matching = [row for row in rows if task_id and row.get("task_id") == task_id]
        if not matching:
            return "", None
    for key in ("attempt_id", "dispatch_id", "operation_id"):
        value = str(payload.get(key) or "").strip()
        if value:
            narrowed = [row for row in matching if row.get(key) == value]
            if not narrowed:
                return f"{key} does not match the current TaskAttempt", matching[0]
            matching = narrowed
    if len(matching) != 1:
        return "heartbeat has an ambiguous current TaskAttempt", None
    current = matching[0]
    if current.get("status") not in {"prepared", "delivering", "sent"}:
        return "heartbeat refers to a terminal TaskAttempt", current
    owners = {str(current.get(key) or "") for key in ("instance_id", "role")}
    if not actor or actor not in owners:
        return "heartbeat actor does not own the current TaskAttempt", current
    instance = str(payload.get("instance_id") or "").strip()
    if instance and instance not in owners:
        return "heartbeat instance_id does not own the current TaskAttempt", current
    claimed_task = str(payload.get("current_task_id") or "").strip()
    if claimed_task and claimed_task != task_id:
        return "heartbeat current_task_id differs from the event task_id", current
    for key in ("workflow_run_id", "run_id", "lease_id"):
        value = str(payload.get(key) or "").strip()
        expected = current.get("run_id" if key == "workflow_run_id" else key)
        if value and value != expected:
            return f"{key} does not match the current TaskAttempt", current
    return "", current


def observed_cli_attempt(store: TaskAttemptStore, event: ZfEvent) -> dict | None:
    """Resolve a workflow CLI dispatch to its current scheduler lease.

    Fanout manifests use the dispatch ID as their workflow attempt ID.
    Never apply that alias to a worker-supplied heartbeat.
    """
    from zf.runtime.worker_load_receipt import matches_worker_load

    dispatch = event.payload.get("dispatch_id")
    if not dispatch or event.origin != "kernel":
        return None
    row = store.current_for_task(str(event.task_id or ""), dispatch_id=dispatch)
    if not row or row.get("status") != "sent":
        return None
    attempt = event.payload.get("attempt_id")
    if attempt not in (row["attempt_id"], row["dispatch_id"]) or not matches_worker_load(
        event, run=row["run_id"], task=row["task_id"], operation=row["operation_id"],
        dispatch=row["dispatch_id"], actor=row["instance_id"], attempt=attempt, lease=row["lease_id"],
    ):
        return None
    # Delayed or replayed telemetry cannot reclaim a lease or move its clock.
    try:
        seen = datetime.fromisoformat(event.ts)
        now = datetime.now(timezone.utc)
        if (not datetime.fromisoformat(row["updated_at"]) < seen <= now
                or now >= datetime.fromisoformat(row["lease_expires_at"])):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return row


def admit_worker_heartbeat(runtime: Any, event: ZfEvent) -> bool:
    """Guard the real housekeeping caller before lease or liveness writes."""
    if event.type != "worker.heartbeat":
        return True
    from zf.runtime.task_attempt_runtime import _emit_once
    from zf.runtime.task_pipeline_attempt_recovery import task_attempt_identity

    error, current = heartbeat_binding_error(
        TaskAttemptStore(runtime.state_dir / "task_attempts.json"),
        actor=str(event.actor or ""), task_id=str(event.task_id or ""),
        payload=event.payload,
    )
    if not error:
        return True
    _emit_once(
        runtime, "task.attempt.result_rejected",
        attempt_id=str((current or {}).get("attempt_id") or ""),
        task_id=str(event.task_id or ""),
        payload={
            **task_attempt_identity(current or {}),
            "source_event_id": event.id, "source_event_type": event.type,
            "reason": "heartbeat_binding: " + error,
            "mode": "enforce", "actionability": "safety_verdict",
        },
        causation_id=event.id,
        correlation_id=str((current or {}).get("run_id") or event.correlation_id or ""),
        dedupe_source=event.id,
    )
    return False
