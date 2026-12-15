"""Operator-defined waits use the existing workflow schedule claim and reply protocol."""

from __future__ import annotations

from types import SimpleNamespace

from zf.core.events import ZfEvent
from zf.core.state.locks import FileLock, locked_path
from zf.runtime.call_result_envelope import canonical_json_sha256 as digest
from zf.runtime.schedule_calendar import text
from zf.runtime.schedule_ledger import ACTOR, read_body, record, write_body
from zf.runtime.workflow_operation import reduce_workflow_operations
from zf.runtime.workflow_schedule import ACTOR as WRC, instant


def _closed_runs(events):
    from zf.runtime.workflow_run_wait import (
        _SUCCESS_TERMINAL_EVENTS,
        _FAILURE_TERMINAL_EVENTS,
    )

    terminal = (_SUCCESS_TERMINAL_EVENTS | _FAILURE_TERMINAL_EVENTS) - {
        "human.escalate"
    }
    return {
        e.payload.get("workflow_run_id") or e.payload.get("run_id")
        for e in events
        if e.origin == "kernel" and e.type in terminal
    }


def _operations(events):
    return reduce_workflow_operations(e for e in events if e.origin == "kernel")


def _binding(op):
    return digest(
        [
            op.get(k)
            for k in (
                "task_id",
                "workflow_run_id",
                "operation_id",
                "request_hash",
                "role_instance",
                "active_attempt_id",
                "dispatch_id",
                "lease_id",
            )
        ]
    )


def _live(op):
    return (
        op
        and op["status"] == "running"
        and not (
            op.get("admitted_call_result_ref")
            or op.get("call_result_admitted_event_id")
        )
        and all(
            op.get(k)
            for k in (
                "task_id",
                "workflow_run_id",
                "active_attempt_id",
                "request_hash",
                "role_instance",
            )
        )
    )


def _target(op):
    return {
        **{
            k: op[k]
            for k in ("task_id", "operation_id", "workflow_run_id", "role_instance")
        },
        "binding": _binding(op),
    }


def choices(service, task_id):
    """The browser chooses from live bindings and cannot supply a role, event or prompt."""
    events = service.log.read_all()
    closed = _closed_runs(events)
    active = [
        op
        for op in _operations(events).values()
        if _live(op) and op["workflow_run_id"] not in closed
    ]
    return [
        {
            **_target(op),
            "sources": [
                _target(peer)
                for peer in active
                if peer["workflow_run_id"] == op["workflow_run_id"]
            ],
        }
        for op in active
        if op["task_id"] == task_id
    ]


def _policy(config):
    policy = config.workflow.flow_metadata.get("schedule_policy", {})
    return (
        digest([config.project.name, policy])
        if policy.get("enabled", True) is True
        else ""
    )


def definitions(state, config, events, *, pending_only=False):
    rows = {}
    finished = (
        {
            e.payload.get("definition_id")
            for e in events
            if e.origin == "kernel"
            and e.actor == WRC
            and e.type == "workflow.schedule.finished"
        }
        if pending_only
        else set()
    )
    for event in events:
        if event.origin != "kernel" or event.actor != ACTOR:
            continue
        p = event.payload
        if p.get("id") in finished:
            continue
        if event.type == "schedule.follow.registered":
            try:
                d = read_body(state, p["definition_ref"])
                if (
                    d["id"] == p["id"]
                    and d["binding"] == p["binding"]
                    and d["follow_mode"] in ("notify", "resume")
                ):
                    rows[d["id"]] = {**d, "registered_id": event.id}
            except (KeyError, ValueError, TypeError, OSError):
                continue  # Missing immutable evidence cannot authorize a wake.
        elif event.type == "schedule.follow.cancelled":
            d = rows.get(p.get("id"))
            if d and p["binding"] == d["binding"]:
                d["enabled"] = False
    for d in rows.values():
        if d["policy"] != _policy(config):
            d["revoked"] = True
    return rows


def projection(service):
    events = service.log.read_all()
    rows = definitions(service.state, service.config, events)
    receipts = {
        e.causation_id: e
        for e in events
        if e.actor == "zf-cli"
        and e.type in {"worker.reply.sent", "worker.reply.failed"}
    }
    for d in rows.values():
        d["status"] = "waiting" if d["enabled"] else "cancelled"
    for e in events:
        if (
            e.type != "workflow.schedule.finished"
            or e.origin != "kernel"
            or e.actor != WRC
        ):
            continue
        d = rows.get(e.payload.get("definition_id"))
        if not d or not d["enabled"]:
            continue
        d["status"] = e.payload["status"]
        d["evidence_event_id"] = e.payload.get("evidence_event_id", "")
        reply = receipts.get(e.payload.get("notification_event_id"))
        if reply:
            d["status"] = "sent" if reply.type == "worker.reply.sent" else "needs_owner"
    keys = (
        "id",
        "binding",
        "workflow_run_id",
        "task_id",
        "operation_id",
        "source_operation_id",
        "source_task_id",
        "deadline",
        "follow_mode",
        "status",
        "evidence_event_id",
        "owner",
    )
    return [{k: d.get(k) for k in keys} for d in reversed(list(rows.values()))]


def change(service, operation, data, now):
    from zf.runtime.project_schedules import ScheduleConflict

    if operation == "unfollow":
        key = text(data, "id")
        with locked_path(service.state / "locks" / "schedule" / digest(key)):
            row = next((x for x in projection(service) if x["id"] == key), None)
            if (
                not row
                or row["binding"] != text(data, "binding")
                or row["status"] not in ("waiting", "requested")
            ):
                raise ScheduleConflict("wait is no longer current")
            record(service, "follow.cancelled", {"id": key, "binding": row["binding"]})
            return {"cancelled": True}
    deadline = instant(text(data, "deadline"))
    req = text(data, "request_id")
    mode = text(data, "mode")
    policy = _policy(service.config)
    if not req or not policy or mode not in {"resume", "notify"} or deadline <= now:
        raise ValueError(
            "valid future deadline, enabled policy, mode and stable request required"
        )
    with FileLock(service.locks / "follows", timeout_seconds=2):
        events = service.log.read_all()
        ops = _operations(events)
        target = ops.get(text(data, "operation_id"))
        source = ops.get(text(data, "source_operation_id"))
        if not (
            _live(target)
            and _live(source)
            and target["task_id"] == text(data, "task_id")
            and target["workflow_run_id"] == source["workflow_run_id"]
            and target["workflow_run_id"] not in _closed_runs(events)
            and _binding(target) == text(data, "binding")
            and _binding(source) == text(data, "source_binding")
            and (mode == "notify" or source is not target)
        ):
            raise ScheduleConflict("select current operations from the same run")
        binding = digest(
            [_binding(target), _binding(source), mode, deadline.isoformat(), policy]
        )
        key = "follow-" + digest([service.config.project.name, req])
        for row in projection(service):
            if row["id"] == key or (
                row["operation_id"] == target["operation_id"]
                and row["status"] in ("waiting", "requested")
            ):
                if row["binding"] == binding:
                    return {"follow": row}
                raise ScheduleConflict(
                    "wait already registered; refresh or cancel it first"
                )
        d = {
            "id": key,
            "revision": "1",
            "owner": service.config.project.name,
            "enabled": True,
            "action": "notify",
            "goal": "Follow a bound workflow result",
            "policy": policy,
            "follow_mode": mode,
            "effective_at": now.isoformat(),
            "deadline": deadline.isoformat(),
            "binding": binding,
            "actor": target["role_instance"],
            "attempt_id": target["active_attempt_id"],
            "request_hash": target["request_hash"],
            "operation_id": target["operation_id"],
            "workflow_run_id": target["workflow_run_id"],
            "task_id": target["task_id"],
            "target_binding": _binding(target),
            "source_binding": _binding(source),
            "source_task_id": source["task_id"],
            "source_operation_id": source["operation_id"],
            "source_hash": source["request_hash"],
        }
        record(
            service,
            "follow.registered",
            {
                "id": key,
                "binding": binding,
                "definition_ref": write_body(service.state, d, "schedule_follow"),
            },
        )
        return {"follow": projection(service)[0]}


def due(d, events, now):
    deadline = instant(d["deadline"])
    ops = _operations(events)
    source = ops.get(d["source_operation_id"])
    target = ops.get(d["operation_id"])
    stale = [("wait", now, "stale", "")]
    if (
        d.get("revoked")
        or d["workflow_run_id"] in _closed_runs(events)
        or not target
        or not source
        or _binding(target) != d["target_binding"]
        or _binding(source) != d["source_binding"]
        or (source is not target and not _live(target))
    ):
        return stale
    active = False
    for event in events:
        if event.id == d["registered_id"]:
            active = True
            continue
        if not active or event.origin != "kernel":
            continue
        p = event.payload
        if (p.get("workflow_run_id") or p.get("run_id")) != d["workflow_run_id"]:
            continue
        result = source.get("admitted_call_result_ref") or {}
        if (
            event.actor == "zf-cli"
            and event.type == "workflow.operation.settled"
            and p.get("operation_id") == d["source_operation_id"]
            and p.get("request_hash") == d["source_hash"]
            and source["status"] == "settled"
            and result.get("ref")
            and result.get("sha256")
            and p.get("admitted_call_result_ref") == result
            and instant(d["effective_at"]) <= instant(event.ts) <= min(deadline, now)
        ):
            return [("wait", instant(event.ts), "event", event.id)]
    if now >= deadline:
        return [("wait", deadline, "deadline", "")]
    return [] if _live(source) else stale


def valid_trigger(d, claim, events):
    # Replay at the recorded claim time. A later event cannot turn a timeout into a wake.
    if not d or not d.get("enabled") or d.get("revoked"):
        return False
    matches = due(d, events, instant(claim.payload["at"]))
    return bool(
        matches
        and matches[0][2:] == (claim.payload["reason"], claim.payload["trigger_ref"])
    )


def outcome(runtime, d, claim, events):
    """Only a trusted settlement may request continuation. Deadlines go to the owner."""
    reason = claim.payload["reason"]
    if reason == "stale" or not valid_trigger(d, claim, events):
        return {"status": "stale"}
    if reason == "event" and d["follow_mode"] == "resume":
        return None
    prior = next(
        (
            e
            for e in events
            if e.type == "owner.visible_message.requested"
            and e.actor == WRC
            and e.causation_id == claim.id
        ),
        None,
    )
    expired = reason == "deadline"
    if not prior:
        key = "follow-" + digest([d["target_binding"], d["source_binding"]])
        prior = runtime.event_writer.append(
            ZfEvent(
                type="owner.visible_message.requested",
                actor=WRC,
                origin="kernel",
                causation_id=claim.id,
                correlation_id=d["workflow_run_id"],
                task_id=d["task_id"],
                payload={
                    "message_id": key,
                    "source": ACTOR,
                    "source_operation_id": d["source_operation_id"],
                    "source_hash": d["source_hash"],
                    "title": "ZaoFu · 任务跟进",
                    "summary": d["task_id"]
                    + (" · 等待已到期" if expired else " · 已收到结果"),
                    "fingerprint": key,
                    "notification_policy": "inbox",
                    "delivery_targets": ["inbox"],
                    "human_action_required": expired,
                },
            )
        )
    return {
        "status": "expired" if expired else "notified",
        "notification_event_id": prior.id,
        "evidence_event_id": claim.payload["trigger_ref"],
    }


def sweep(service, now):
    from zf.runtime.workflow_schedule import reconcile_schedules

    runtime = SimpleNamespace(
        state_dir=service.state,
        config=service.config,
        event_log=service.log,
        event_writer=service.writer,
    )
    return reconcile_schedules(runtime, now=now, follows_only=True)
