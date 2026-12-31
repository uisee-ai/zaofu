"""Observed intervals and DAG longest path, explicitly incomplete without timings."""

from datetime import datetime

from zf.core.events import ZfEvent
from zf.runtime.task_attempt_terminal import admitted_result_status


def _time(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp() * 1000
    except (ValueError, TypeError):
        return None


def build_timeline(operations, nodes, edges):
    intervals, weights = [], {}
    for op in operations:
        start, end = _time(op.get("started_at")), _time(op.get("finished_at"))
        requested = _time(op.get("requested_at"))
        intervals.append({"operation_id": op["operation_id"], "task_id": op.get("task_id", ""),
                          "role": op.get("role_instance", ""), "status": op["status"],
                          "start_ms": start, "end_ms": end,
                          "queue_wait_ms": start - requested if start is not None and requested is not None and start >= requested else None,
                          "duration_ms": end - start if start is not None and end is not None and end >= start else None})
        if start is not None and end is not None and end >= start:
            weights.setdefault("task:" + op.get("task_id", ""), []).append((start, end))
    durations = {}
    for task, spans in weights.items():
        merged = []
        for start, end in sorted(spans):
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(end, merged[-1][1])
            else:
                merged.append([start, end])
        durations[task] = sum(end - start for start, end in merged)
    task_ids = {n["id"] for n in nodes if n["kind"] == "task"}
    incoming = {key: [] for key in task_ids}
    for edge in edges:
        if edge["relation"] == "depends_on" and edge["source"] in task_ids and edge["target"] in task_ids:
            incoming[edge["target"]].append(edge["source"])
    paths, pending = {}, set(task_ids)
    while pending:
        ready = sorted(key for key in pending if all(p in paths for p in incoming[key]))
        if not ready:
            return {"intervals": intervals, "critical_path": {"status": "cycle", "node_ids": [], "duration_ms": None}}
        for key in ready:
            parent = max(incoming[key], key=lambda p: paths[p][0], default=None)
            cost, path = paths[parent] if parent else (0, [])
            paths[key] = (cost + durations.get(key, 0), [*path, key])
            pending.remove(key)
    duration, path = max(paths.values(), key=lambda pair: pair[0], default=(0, []))
    complete = bool(task_ids) and task_ids <= durations.keys() and all(i["duration_ms"] is not None for i in intervals)
    return {"intervals": intervals, "critical_path": {"status": "observed" if complete else "incomplete",
            "node_ids": path if complete else [], "duration_ms": duration if complete else None,
            "method": "DAG longest path; per-task union of observed operation intervals; excludes unmeasured waiting"}}


def _plan_contract(value: object) -> dict:
    if not isinstance(value, dict) or not value:
        return {}
    return {
        "scope": _ids(value.get("scope")),
        "behavior": value.get("behavior") if isinstance(value.get("behavior"), str) else "",
        "verification": value.get("verification") if isinstance(value.get("verification"), str) else "",
    }


def _ids(value: object) -> list[str]:
    return [key for key in value if isinstance(key, str)] if isinstance(value, list) else []


STUDIO_ATTEMPT_EVENTS = {
    "task.attempt.started", "task.attempt.failed", "task.attempt.succeeded",
    "task.attempt.completed", "task.attempt.cancelled", "task.attempt.superseded", "task.attempt.deadlettered",
}


def attempt_bindings_match(start: dict, end: dict) -> bool:
    """Trace and Studio must reject conflicting declarations, even on a reused attempt ID."""
    for field in ("workflow_run_id", "operation_id", "lease_id", "dispatch_id"):
        first = str(start.get(field) or "").strip()
        last = str(end.get(field) or "").strip()
        if first and last and first != last:
            return False
    return True


def _reconciled_expiry(
    group: list[tuple[dict, ZfEvent]], admissions: dict[str, tuple[int, ZfEvent]],
) -> bool:
    """A shadow lease may expire before the kernel admits the actual operation result."""
    (first, start), (middle, expiry), (last, receipt) = group
    failed, result = expiry.payload, receipt.payload
    if (expiry.type != "task.attempt.failed" or failed.get("mode") != "shadow"
            or failed.get("shadow_only") is not True or failed.get("failure_class") != "lease_expired"
            or result.get("reconciled_shadow_expiry") is not True):
        return False
    terminal = admitted_result_status(str(result.get("source_event_type") or ""))
    if (not terminal or receipt.type != f"task.attempt.{terminal}" or result.get("status") != terminal
            or result.get("failure_class") != ("semantic_result_failed" if terminal == "failed" else "")):
        return False
    admission = admissions.get(receipt.causation_id or "")
    if not admission or result.get("admission_event_id") != receipt.causation_id:
        return False
    seq, event = admission
    if not first["seq"] < middle["seq"] < seq < last["seq"]:
        return False
    chain = (start, expiry, event, receipt)
    if len({e.id for e in chain if e.id}) != 4:
        return False
    if any(e.origin != "kernel" or e.task_id != start.task_id for e in chain):
        return False
    run = first["workflow_run_id"]
    if any(e.payload.get("run_id", run) != run for e in (start, expiry, receipt)):
        return False
    # Ordinary legacy pairs may omit a binding. Replacing a terminal needs all of them.
    for field in ("attempt_id", "workflow_run_id", "operation_id", "lease_id", "dispatch_id"):
        value = start.payload.get(field)
        if not isinstance(value, str) or not value.strip() or failed.get(field) != value or result.get(field) != value:
            return False
    ref = event.payload.get("admitted_call_result_ref")
    return (
        first.get("attempt_id") == middle.get("attempt_id") == last.get("attempt_id")
        and event.payload.get("workflow_run_id") == run
        and event.payload.get("operation_id") == start.payload["operation_id"]
        and event.payload.get("task_id", start.task_id) == start.task_id
        and isinstance(ref, dict) and isinstance(result.get("source_event_id"), str)
        and bool(result["source_event_id"].strip()) and ref.get("source_event_id") == result["source_event_id"]
    )


def _running_attempt(start: ZfEvent, sent: ZfEvent, op: dict) -> bool:
    """Bind a pending attempt to its live operation without publishing lease or dispatch IDs."""
    p = start.payload
    if (op.get("status") != "running" or start.origin != "kernel" or sent.origin != "kernel"
            or sent.task_id != start.task_id or not p.get("instance_id")
            or not p["instance_id"] == sent.payload.get("role_instance") == op.get("role_instance")):
        return False
    for field in ("workflow_run_id", "task_id", "operation_id", "dispatch_id", "lease_id", "attempt_id"):
        value = p.get(field)
        if not value or value != sent.payload.get(field):
            return False
        if field not in {"lease_id", "attempt_id"} and value != op.get(field):
            return False
    # Fanout operations use the dispatch as their attempt and lease. The kernel's
    # sent record above still has to match both original attempt credentials.
    binding = op.get("active_attempt_id"), op.get("lease_id")
    return binding in ((p["attempt_id"], p["lease_id"]), (p["dispatch_id"], p["dispatch_id"]))


def _failure_deadletter(group: list[tuple[dict, ZfEvent]]) -> bool:
    """The scheduler escalates an exhausted failure without starting a second attempt."""
    (first, start), (middle, failed), (last, dead) = group
    if (failed.type != "task.attempt.failed" or dead.type != "task.attempt.deadlettered"
            or not first["seq"] < middle["seq"] < last["seq"] or len({start.id, failed.id, dead.id}) != 3
            or dead.causation_id != failed.id):
        return False
    identity = start.payload
    keys = ("workflow_run_id", "task_id", "attempt_id", "operation_id", "lease_id", "dispatch_id")
    if not all(isinstance(identity.get(key), str) and identity[key].strip() for key in keys):
        return False
    for row, event in group:
        if (event.origin != "kernel" or event.actor != "orchestrator" or not row.get("attempt_id")
                or event.payload.get("reconciled_shadow_expiry")
                or event.task_id != identity["task_id"] or event.correlation_id != identity["workflow_run_id"]
                or event.payload.get("run_id") != identity["workflow_run_id"]
                or event.payload.get("schema_version") != "task-attempt.v1"
                or any(event.payload.get(k) != identity.get(k)
                       for k in (*keys, "identity_version", "placement_epoch", "parent_task_id"))):
            return False
    failure, escalation = failed.payload, dead.payload
    return (failure.get("mode") == "enforce" and failure.get("shadow_only") is False
            and failure.get("retryable") is False and escalation.get("retryable") is False
            and escalation.get("recovery_owner") == "human" and type(escalation.get("max_attempts")) is int
            and escalation["max_attempts"] > 0 and bool(failure.get("failure_class"))
            and failure["failure_class"] == escalation.get("failure_class"))


def bind_studio_attempts(timeline: list[dict], events: list[tuple[int, ZfEvent]], operations: dict) -> None:
    """Publish event references only. Group first so late duplicates invalidate earlier pairs."""
    groups: dict[str, list[tuple[dict, ZfEvent]]] = {}
    latest: dict[str, ZfEvent] = {}
    sent: dict[str, ZfEvent | None] = {}
    started: dict[str, str] = {}
    admissions: dict[str, tuple[int, ZfEvent]] = {}
    for row, (seq, event) in zip(timeline, events, strict=True):
        if event.type == "workflow.operation.settled":
            admissions[event.id] = (seq, event)
            continue
        if event.type == "task.attempt.started":
            latest[str(event.payload.get("operation_id") or "")] = event
        elif event.type == "task.attempt.sent":
            key = str(event.payload.get("attempt_id") or "")
            sent[key] = event if key in groups and key not in sent else None
        elif event.type == "workflow.operation.started" and event.origin == "kernel":
            started[event.id] = str(event.payload.get("operation_id") or "")
        # Trace also closes attempts on supersession or dead-lettering. A
        # later success must not take the place of either terminal event.
        if event.type not in STUDIO_ATTEMPT_EVENTS:
            continue
        attempt = str(event.payload.get("attempt_id") or "").strip()
        if not attempt or event.origin not in {"", "kernel"}:
            row["attempt_conflict"] = True
            continue
        groups.setdefault(attempt, []).append((row, event))

    for group in groups.values():
        first, start = group[0]
        last, terminal = group[-1]
        if first.get("attempt_id") and start.type == "task.attempt.started":
            if len(group) == 1:
                key = str(start.payload.get("operation_id") or "")
                op = operations.get(key, {})
                delivery = sent.get(first["attempt_id"])
                if (latest.get(key) is start and delivery and started.get(op.get("started_event_id")) == key
                        and _running_attempt(start, delivery, op)):
                    first["running_operation_start_id"] = op["started_event_id"]
                continue
            if len(group) == 3 and _failure_deadletter(group):
                failure = group[1][0]
                failure["attempt_start_id"] = first["id"]
                failure["deadletter_event_id"] = last["id"]
                last["supplements_failure"] = True
                continue
            if len(group) == 3 and _reconciled_expiry(group, admissions):
                group[1][0]["attempt_reconciled_by"] = last["id"]
                last["attempt_start_id"] = first["id"]
                continue
            if (len(group) == 2 and not terminal.payload.get("reconciled_shadow_expiry")
                    and terminal.type != start.type and first["seq"] < last["seq"]
                    and first["id"] != last["id"] and first["task_id"] == last["task_id"]
                    and first["attempt_id"] == last.get("attempt_id")
                    and attempt_bindings_match(start.payload, terminal.payload)):
                last["attempt_start_id"] = first["id"]
                continue
        for row, _ in group:
            row["attempt_conflict"] = True


def studio_header(event: ZfEvent, run_id: str) -> dict:
    """Expose only the facts needed to pair attempts and reconstruct plan changes."""
    p = event.payload
    if event.type in STUDIO_ATTEMPT_EVENTS:
        attempt = p.get("attempt_id")
        if (event.origin in {"", "kernel"} and run_id and p.get("workflow_run_id") == run_id
                and event.task_id and p.get("task_id", event.task_id) == event.task_id
                and isinstance(attempt, str) and attempt):
            return {"attempt_id": attempt, "workflow_run_id": run_id, "causation_id": event.causation_id}
    elif event.type == "task_map.admitted":
        digest = p.get("task_map_digest")
        return {"plan": {"task_ids": _ids(p.get("task_ids")),
                         "task_map_digest": digest if isinstance(digest, str) else ""}}
    elif event.type == "task.created":
        task = p.get("task")
        if isinstance(task, dict) and task:
            return {"plan": {"task": {"blocked_by": _ids(task.get("blocked_by")),
                                       "contract": _plan_contract(task.get("contract"))}}}
    elif event.type == "task.contract.update":
        revision = p.get("contract_authority_sequence")
        return {"plan": {
            "contract_authority_sequence": revision if isinstance(revision, (str, int)) else None,
            "reopened_from_terminal": p.get("reopened_from_terminal") is True,
            "contract": _plan_contract(p.get("contract")),
        }}
    elif event.type == "task.updated":
        updates = p.get("updates")
        if isinstance(updates, dict) and isinstance(updates.get("blocked_by"), list):
            return {"plan": {"updates": {"blocked_by": _ids(updates["blocked_by"])}}}
        return {"plan": {}}
    elif event.type == "task.superseded":
        return {"plan": {}}
    return {}
