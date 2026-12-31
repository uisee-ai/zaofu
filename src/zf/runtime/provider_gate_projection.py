"""Replay provider holds for one delivered task attempt without consulting a live pane."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from zf.core.events import ZfEvent
from zf.runtime.task_pipeline_attempt_recovery import task_attempt_identity


_KEYS = ("workflow_run_id", "task_id", "operation_id", "attempt_id", "lease_id", "dispatch_id")
_TERMINAL = {
    "workflow.operation.settled", "workflow.operation.failed", "workflow.operation.blocked",
    "workflow.operation.superseded", "workflow.operation.interrupted", "workflow.operation.cancelled",
    "workflow.call.result.admitted",
}
_STATES = {
    "provider.failure.recheck_requested": "requested",
    "provider.failure.retry_started": "checking",
    "provider.failure.retry_failed": "manual",
}


_ATTEMPT_ENDS = {
    "task.attempt.succeeded", "task.attempt.failed", "task.attempt.superseded",
    "task.attempt.expired", "task.attempt.deadlettered",
}
PROVIDER_GATE_EVENTS = _TERMINAL | _ATTEMPT_ENDS | set(_STATES) | {
    "task.attempt.sent", "provider.failure.detected", "provider.failure.resolved",
}


def matches(event: ZfEvent, expected: dict) -> bool:
    return (event.task_id == expected.get("task_id")
            and all(isinstance(expected.get(k), str) and expected[k]
                    and expected[k] == event.payload.get(k) for k in _KEYS))


@dataclass
class Hold:
    event: ZfEvent
    state: str = "waiting"


class ProviderGates:
    """Kernel receipts bind each transition to its original dispatch and failure."""

    def __init__(self, events: list[ZfEvent]):
        self.sent: dict[str, ZfEvent] = {}
        self.active: dict[str, Hold] = {}
        self.usage: dict[str, ZfEvent] = {}
        self.retried: set[str] = set()
        operations = {}
        for event in events:
            if event.origin != "kernel" or (event.type != "agent.usage" and event.type not in PROVIDER_GATE_EVENTS):
                continue
            p = event.payload
            key = p.get("attempt_id")
            op = p.get("operation_id")
            run = p.get("workflow_run_id") or p.get("run_id") or event.correlation_id
            if not isinstance(op, str) or not isinstance(run, str):
                continue
            if event.type in _TERMINAL:
                previous = operations.get((run, op))
                if event.type == "workflow.call.result.admitted" and (
                        event.actor != "zf-cli" or previous != key or p.get("admission_status") != "admitted"):
                    continue
                operations.pop((run, op), None)
                self.sent.pop(previous, None)
                self.active.pop(previous, None)
                continue
            if not isinstance(key, str) or not key:
                continue
            if event.type == "task.attempt.sent" and event.actor == "orchestrator" and matches(event, p):
                previous = operations.get((run, op))
                if previous != key:
                    self.sent.pop(previous, None)
                    self.active.pop(previous, None)
                operations[run, op] = key
                self.sent[key] = event
                continue
            sent = self.sent.get(key)
            if not sent or not matches(event, sent.payload):
                continue
            if event.type in _ATTEMPT_ENDS:
                self.sent.pop(key, None)
                self.active.pop(key, None)
            elif (event.type == "agent.usage" and event.actor == sent.payload.get("role_instance")
                  and p.get("source") == "disk_reader"):
                self.usage[key] = event
            elif event.type == "provider.failure.detected" and event.actor == "orchestrator":
                if event.causation_id == sent.id and p.get("instance_id") == sent.payload.get("role_instance"):
                    self.active[key] = Hold(event)
            elif key in self.active and self.active[key].event.id == event.causation_id:
                if event.actor != ("web" if event.type == "provider.failure.recheck_requested" else "orchestrator"):
                    continue
                if event.type == "provider.failure.resolved":
                    self.active.pop(key)
                elif event.type in _STATES:
                    if event.type == "provider.failure.retry_started":
                        self.retried.add(key)
                    self.active[key].state = _STATES[event.type]

    def bound(self, row: dict) -> bool:
        sent = self.sent.get(row.get("attempt_id"))
        return bool(sent and row.get("status") == "sent" and row.get("instance_id")
                    and sent.payload.get("role_instance") == row["instance_id"]
                    and matches(sent, task_attempt_identity(row)))


def provider_waits(events: list[ZfEvent], run_id: str, admission: Any) -> list[dict]:
    """Aggregate known accounts for display only. Each action still targets a single receipt."""
    groups: dict[tuple, dict] = {}
    for hold in ProviderGates(events).active.values():
        event = hold.event
        p = event.payload
        run = p["workflow_run_id"]
        entry = admission.runs.get(run)
        if (run_id and run_id != run) or not entry or entry.status not in {"running", "paused"}:
            continue
        group = (run, p["backend"], p["code"], p.get("account_scope") or event.id,
                 p.get("reset_at", ""), p.get("auto_retry", False))
        item = groups.setdefault(group, {
            "event_id": event.id, "task_id": event.task_id, "run_id": run,
            "request_id": entry.request_id or run, "owner": "provider", "scope": "provider",
            "created_at": event.ts, "next_step": "provider_recheck", "reason": p["code"],
            "provider": {"backend": p["backend"], "kind": p["kind"], "code": p["code"],
                         "reset_at": p["reset_at"], "auto_retry": p["auto_retry"], "members": []},
        })
        item["provider"]["members"].append({
            "instance_id": p["instance_id"], "task_id": event.task_id, "operation_id": p["operation_id"],
            "state": hold.state, "event_id": event.id, "can_verify": p["can_verify"],
            "can_recheck": hold.state == "waiting" and p["can_recheck"] and entry.status == "running",
        })
    return list(groups.values())


def waiting_workers(events: list[ZfEvent]) -> dict[str, str]:
    if not any(e.type == "provider.failure.detected" for e in events):
        return {}
    from zf.runtime.run_admission import build_run_admission_projection

    runs = build_run_admission_projection(events).runs
    return {h.event.payload["instance_id"]: h.event.payload["dispatch_id"]
            for h in ProviderGates(events).active.values()
            if (entry := runs.get(h.event.correlation_id)) and entry.status in {"running", "paused"}}
