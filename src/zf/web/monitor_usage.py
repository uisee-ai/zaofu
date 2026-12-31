"""Usage and heartbeat observations from the monitor's existing event window."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from zf.core.cost.tracker import CostTracker, _entry_datetime
from zf.core.events.model import ZfEvent
from zf.runtime.execution_usage_facts import group_execution_usage


_STARTS = {"task.attempt.started", "workflow.operation.started", "workflow.operation.retry_started"}
_ENDS = {
    "task.attempt.succeeded", "task.attempt.failed", "task.attempt.superseded",
    "task.attempt.deadlettered", "workflow.operation.settled", "workflow.operation.failed",
    "workflow.operation.blocked", "workflow.operation.superseded", "workflow.operation.interrupted",
    "workflow.operation.cancelled",
}


def _active_attempts(events: list[ZfEvent], agents: list[dict], now: datetime) -> list[dict]:
    """Project only current task/worker bindings, never infer attempts from heartbeats."""
    assigned = {
        (a.get("instance_id"), a.get("task_id") or a.get("active_task"))
        for a in agents if not a.get("stale") and a.get("instance_id")
    }
    active: dict[tuple[str, str], dict] = {}
    for event in events:
        kind = event.type
        if kind not in _STARTS and kind not in _ENDS and kind != "worker.state.changed":
            continue
        if event.origin in {"worker", "external"}:
            continue
        p = event.payload
        task = str(event.task_id or p.get("task_id") or "")
        worker = str(p.get("instance_id") or p.get("role_instance") or event.actor or "")
        run = str(p.get("workflow_run_id") or p.get("run_id") or "")
        operation = str(p.get("operation_id") or "")
        attempt = str(p.get("active_attempt_id") or p.get("attempt_id") or "")
        key = run, operation
        try:
            stamp = datetime.fromisoformat(str(event.ts).replace("Z", "+00:00"))
        except ValueError:
            continue
        if not stamp.tzinfo:
            stamp = stamp.replace(tzinfo=timezone.utc)
        if stamp > now:
            continue
        if kind in _ENDS:
            row = active.get(key)
            if row and (attempt == row["attempt_id"] or (not attempt and kind.startswith("workflow."))):
                del active[key]
            continue
        if not task or (worker, task) not in assigned:
            # A retry can move the same operation to another worker.
            if kind in _STARTS and attempt and key in active and active[key]["attempt_id"] != attempt:
                del active[key]
            continue
        if kind == "worker.state.changed":
            for (r, op), row in active.items():
                if (worker, task) != (row["instance_id"], row["task_id"]):
                    continue
                if (run and run != r) or (operation and operation != op) or (attempt and attempt != row["attempt_id"]):
                    continue
                state = p.get("to") or p.get("state") or p.get("status")
                if state in ("waiting", "needs_input", "input_required", "blocked", "needs_approval"):
                    row["waiting_since"] = row["waiting_since"] or stamp.isoformat()
                elif state in ("running", "running_task", "busy", "working", "in_progress"):
                    row["waiting_since"] = ""
            continue
        if not run or not operation:
            continue
        if key in active and attempt and active[key]["attempt_id"] == attempt:
            continue
        active[key] = {
            "instance_id": worker, "task_id": task, "workflow_run_id": run,
            "operation_id": operation, "attempt_id": attempt, "started_at": stamp.isoformat(),
            "waiting_since": "",
        }
    return list(active.values())


def project_monitor_usage(state_dir: Path, events: list[ZfEvent], now: datetime, *,
                          agents: list[dict] | None = None) -> dict:
    """Never turn an absence of telemetry into zero usage or confirmed uptime."""
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=6)
    receipts = CostTracker(state_dir / "cost.jsonl").usage_records(last_days=7)
    window = (row for row in receipts if (stamp := _entry_datetime(row)) and start <= stamp <= now)
    index = {event.id: event for event in events}
    facts = group_execution_usage(index, window)
    rows = []
    for record in facts["groups"]:
        ids = record.pop("source_event_ids")
        record["latest"] = max((index[i].ts for i in ids if i in index), default="")
        rows.append(record)
    rows.sort(key=lambda row: row["latest"], reverse=True)

    # Count distinct workers seen in each UTC minute. A gap is not evidence of inactivity.
    end = now.replace(second=0, microsecond=0)
    first = end - timedelta(minutes=59)
    buckets: list[set[str]] = [set() for _ in range(60)]
    for event in events:
        if event.type != "worker.heartbeat":
            continue
        name = event.payload.get("instance_id") or event.payload.get("role_instance") or event.actor
        if not name:
            continue
        try:
            ts = datetime.fromisoformat(str(event.ts).replace("Z", "+00:00"))
        except ValueError:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if first <= ts <= now:
            buckets[int((ts - first).total_seconds() // 60)].add(str(name))
    return {
        "active_attempts": _active_attempts(events, agents or [], now),
        "since": start.isoformat(), "heartbeat_start": first.isoformat(),
        "heartbeat_counts": [len(bucket) or None for bucket in buckets],
        "groups": rows, "unattributed_samples": facts["unattributed_project_samples"],
    }
