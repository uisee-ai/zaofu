"""Kernel-owned scheduled requests. Only the filtered read index is disposable."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

from zf.core.events import ZfEvent
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.sidecar_refs import hydrate_sidecar_ref

ACTOR = "project-scheduler"


@dataclass
class History:
    definitions: dict = field(default_factory=dict)
    runs: dict = field(default_factory=dict)
    receipts: dict = field(default_factory=dict)
    errors: dict = field(default_factory=dict)
    outcomes: dict = field(default_factory=dict)
    follows: set = field(default_factory=set)
    has_follows: bool = False

    def snapshot(self):
        # Per-request delivery projection and redaction mutate the run rows.
        return History(
            self.definitions.copy(),
            {key: row.copy() for key, row in self.runs.items()},
            self.receipts.copy(),
            self.errors.copy(),
            self.outcomes.copy(),
            self.follows.copy(),
            self.has_follows,
        )

    def accept(self, event, state):
        p = event.payload
        if event.origin == "kernel" and event.actor == ACTOR:
            if event.type == "schedule.follow.registered":
                self.has_follows = True
                self.follows.add(p["id"])
            elif event.type == "schedule.follow.cancelled":
                self.follows.discard(p["id"])
        if event.origin == "kernel" and event.actor == "workflow-scheduler" and event.type == "workflow.schedule.finished":
            self.follows.discard(p["definition_id"])
        if event.origin == "kernel" and event.type in {
            "workflow.invoke.accepted", "workflow.invoke.rejected", "workflow.run.completed",
            "workflow.run.failed", "workflow.run.cancelled", "run.completed", "run.failed",
            "run.goal.completed", "run.goal.blocked", "workflow.program.returned", "workflow.program.blocked",
        }:
            from zf.runtime.workflow_run_wait import _terminal_status_for

            run_id = p.get("workflow_run_id") or p.get("run_id")
            if isinstance(run_id, str) and run_id:
                status = "running" if event.type == "workflow.invoke.accepted" else _terminal_status_for(event.type)
                self.outcomes[run_id] = (status, event.id)
        if event.type in {"automation.run.completed", "automation.run.failed"} and event.actor == ACTOR:
            self.receipts[p.get("run_id")] = event
        if event.type.startswith("owner.visible_message.") and str(p.get("message_id", "")).startswith(
            "schedule-"
        ):
            row = self.runs.get(p["message_id"].removeprefix("schedule-").split("-")[0])
            delivery = {
                "delivered": "delivered",
                "failed": "failed",
                "suppressed": "suppressed",
                "expired": "expired",
                "delivery_attempted": "sending",
            }.get(event.type.rsplit(".", 1)[-1])
            if (
                row
                and delivery
                and row.get("message_id") == p["message_id"]
                and row.get("channel") == "feishu"
                and p.get("target") == "feishu"
            ):
                row.update(
                    delivery=delivery, delivery_error=p.get("error_class", ""), delivery_event_id=event.id
                )
        if event.origin != "kernel" or event.actor != ACTOR or not event.type.startswith("schedule."):
            return
        if event.type == "schedule.definition.changed":
            key = p["id"]
            try:
                body = read_body(state, p["definition_ref"])
                if (body["id"], body["revision"]) != (key, p["revision"]):
                    raise ValueError("definition binding")
                self.definitions[key] = body
                self.errors.pop(key, None)
            except (KeyError, TypeError, ValueError, OSError):
                self.definitions.pop(key, None)
                self.errors[key] = "definition_evidence_unavailable"
        elif p.get("occurrence"):
            if event.type != "schedule.execution.claimed" and p["occurrence"] not in self.runs:
                self.errors[p["occurrence"]] = "missing_claim"
                return
            row = self.runs.setdefault(p["occurrence"], {})
            row.update(p)
            if event.type == "schedule.execution.claimed":
                row["trace_id"] = event.id


def write_body(state, body, kind):
    return write_immutable_json_sidecar(
        state, body, root="project-schedules", kind=kind, schema_version=kind + ".v1", created_by=ACTOR
    )


def read_body(state, ref):
    return hydrate_sidecar_ref(state, ref, max_bytes=512 * 1024).payload


class ScheduleViewIndex:
    """Fold only new events for repeated GETs. Never use this index for dispatch."""

    def __init__(self, state: Path):
        self.state = state
        self.lock = Lock()
        self.count = 0
        self.last: ZfEvent | None = None
        self.history = History()
        self.definitions: dict[str, ZfEvent] = {}

    def read(self, log) -> History:
        with self.lock:
            # EventLog reuses prefix objects only on an unchanged or appended log.
            # A rebuild, rotation or signed re-read produces new event objects.
            events = log.read_all_readonly()
            if self.count and (len(events) < self.count or events[self.count - 1] is not self.last):
                self.count = 0
                self.history = History()
                self.definitions.clear()
            for event in events[self.count:]:
                if event.type == "schedule.definition.changed" and event.origin == "kernel" and event.actor == ACTOR:
                    self.definitions[event.payload["id"]] = event
                else:
                    self.history.accept(event, self.state)
            self.count = len(events)
            self.last = events[-1] if events else None
            result = self.history.snapshot()
            # Revalidate the current sidecars even if no new events arrived.
            for event in self.definitions.values():
                result.accept(event, self.state)
            return result


class ScheduleLog:
    """Replay once, then read only changes, including rotated segments."""

    def __init__(self, state: Path, log):
        self.state, self.log = state, log
        self.index = History()
        self.offset = None
        self.lock = Lock()

    def read(self):
        with self.lock:
            if self.offset is None:
                offset = self.log.current_offset()
                events = self.log.read_all()
            else:
                events, offset = self.log.read_from_offset(self.offset)
            for e in events:
                self.index.accept(e, self.state)
            self.offset = offset
            return self.index.snapshot()


def record(service, kind, body, parent=None):
    event = ZfEvent(
        type="schedule." + kind,
        actor=ACTOR,
        origin="kernel",
        causation_id=parent,
        correlation_id=body.get("occurrence") or body["id"],
        payload={**body, "project": service.config.project.name},
    )
    result = service.writer.append(event)
    if result.type != event.type:
        raise ValueError("schedule event rejected")
    return result
