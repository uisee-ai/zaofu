"""Bounded, read-only workflow observations. Never infer usage from budgets."""
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from zf.core.cost.tracker import CostTracker
from zf.core.events.model import ZfEvent
from zf.runtime.execution_usage_facts import group_execution_usage

_STARTS = {"run.admission.admitted", "workflow.invoke.accepted", "run.started"}
_ENDS = {"run.goal.completed", "run.completed", "run.failed", "run.abandoned", "run.cancelled"}
_WORK = {"task.attempt.started", "workflow.operation.started", "workflow.operation.retry_started"}


def _run(event: ZfEvent) -> str:
    return str(event.payload.get("workflow_run_id") or event.payload.get("run_id") or "")


def workflow_observations(state_dir: Path, events: list[ZfEvent], runs: set[str]) -> dict[str, dict]:
    """One pass per project, even when several Requests share a Run."""
    if not runs:
        return {}
    result: dict[str, dict] = {}
    agents: dict[str, set[str]] = defaultdict(set)
    stages: dict[str, dict[str, None]] = defaultdict(dict)
    index: dict[str, ZfEvent] = {}
    for event in events:
        run = _run(event)
        # A later dispatch on the same role can invalidate an otherwise valid
        # tail, even when the new run is outside the requested page.
        if (run in runs or event.type == "task.attempt.sent"
                or event.type in _WORK and not event.payload.get("task_id")
                or event.type == "agent.usage" and event.payload.get("accounting_turn_sha256")):
            index[event.id] = event
        if run not in runs:
            continue
        if event.origin in {"worker", "external"}:
            continue
        row = result.setdefault(run, {})
        if event.type in _STARTS:
            row.setdefault("started_at", event.ts)
        if event.type in _ENDS:
            row["ended_at"] = event.ts
        if event.type in _WORK:
            payload = event.payload
            worker = payload.get("instance_id") or payload.get("role_instance")
            stage = payload.get("parent_stage_id") or payload.get("stage_id")
            if worker:
                agents[run].add(str(worker))
            if stage:
                stages[run][str(stage)] = None
                row["last_stage"] = str(stage)
        if event.type.startswith(("run.", "workflow.", "task.attempt.")):
            row["last_event_at"] = event.ts

    if not result:
        return result
    receipts = (r for r in CostTracker(state_dir / "cost.jsonl").usage_records()
                if r.get("source_event_id") in index)
    usage = group_execution_usage(index, receipts)
    for group in usage["groups"]:
        run = group["workflow_run_id"]
        if run not in runs:
            continue
        row = result.setdefault(run, {})
        tokens = group["total_tokens"]
        row["tokens"] = row.get("tokens", 0) + tokens
        if group["role_instance"]:
            agents[run].add(group["role_instance"])
        for field, key in (("stage_id", "stage_tokens"), ("operation_id", "operation_tokens")):
            if identity := group[field]:
                totals = row.setdefault(key, {})
                totals[identity] = totals.get(identity, 0) + tokens
    for run, row in result.items():
        row["agents"] = len(agents[run]) or None
        row["stages"] = list(stages[run])[-8:]
    return result


def workflow_activity(events: list[ZfEvent], request: str, run: str) -> list[dict[str, Any]]:
    """Expose only navigation metadata for this request and its pinned run."""
    rows: deque[dict[str, Any]] = deque(maxlen=100)
    for event in events:
        if event.origin in {"worker", "external"}:
            continue
        if not event.type.startswith(("run.", "workflow.", "task.attempt.", "task.done", "task.failed")):
            continue
        payload = event.payload
        event_run = _run(event)
        if event_run:
            if run != event_run:
                continue
        elif request not in (payload.get("request_id"), event.correlation_id):
            continue
        rows.append({
            "id": event.id, "type": event.type, "ts": event.ts,
            "stage": str(payload.get("parent_stage_id") or payload.get("stage_id") or ""),
            "operation": str(payload.get("operation_id") or ""),
            "task": str(event.task_id or payload.get("task_id") or ""),
        })
    return list(reversed(rows))
