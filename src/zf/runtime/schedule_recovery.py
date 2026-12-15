"""Bind each handoff to a durable schedule claim and the original control action."""

from __future__ import annotations

from zf.core.state.locks import FileLock
from zf.core.task.store import TaskStore
from zf.runtime.call_result_envelope import canonical_json_sha256 as digest
from zf.runtime.provider_usage import normalize_provider_usage
from zf.runtime.schedule_calendar import text
from zf.runtime.schedule_ledger import ACTOR, read_body, record, write_body


def _aggregate(states):
    return next(iter(states)) if len(states) == 1 else "mixed"


def _review_status(history, row, items, runs):
    """Resolve approved candidates before filtering, without changing prior ledger facts."""
    definition = history.definitions.get(row["id"])
    current = definition and not definition.get("deleted") and definition["revision"] == row["revision"]
    pending = 0
    states = set()
    for item in items:
        if item.get("reason") != "approval_required":
            if item.get("status") == "waiting":
                states.add("waiting")
            continue
        key = digest([row["id"], row["revision"], "approval", approval_request(item)])
        decision = history.runs.get(key)
        if not decision or not decision.get("approval_ref"):
            if current:
                pending += 1
            else:
                item["decision"] = "superseded"
                states.add("superseded")
            continue
        item.update(decision=decision["status"], decision_occurrence=key)
        ids = decision.get("run_ids", [])
        if ids:
            runs.extend(ids)
            if len(ids) == 1:
                item["run_id"] = ids[0]
        elif not decision.get("finished_at"):
            states.add("approved")
        else:
            states.add(decision["status"] if decision["status"] != "completed" else "cancelled")
    row.update(historical_status=row["status"], historical_proposed=row["proposed"], proposed=pending)
    if pending or "waiting" in states:
        return "waiting"
    for run in runs:
        outcome, _ = history.outcomes.get(run, ("submitted", ""))
        states.add("dispatched" if outcome == "submitted" else outcome)
    # Recovery controls belong only to the underlying occurrence that owns its trace.
    if "needs_owner" in states:
        return "check_dispatch"
    return _aggregate(states) if states else "waiting"


def project_outcomes(history, rows, state, *, candidates=None):
    for row in rows:
        if row.get("kind") == "prompt" and row.get("usage"):
            # Old receipts may hold the raw provider session and cumulative counters.
            row["usage"] = normalize_provider_usage(row["usage"])["turn"]
        runs = list(row.get("run_ids", []))
        if row.get("proposed") and row.get("result_ref") and row["status"] == "waiting":
            try:
                items = candidates if candidates is not None else read_body(state, row["result_ref"])["candidates"]
                row["status"] = _review_status(history, row, items, runs)
            except (ValueError, TypeError, OSError, KeyError):
                row["reason"] = "proposal_evidence_unavailable"
        if runs:
            evidence = [history.outcomes.get(run, ("submitted", "")) for run in runs]
            row["downstream"] = _aggregate({status for status, _ in evidence})
            row["downstream_refs"] = [ref for _, ref in evidence if ref]


def workflow_result(service, items):
    runs = [i["run_id"] for i in items if i["status"] == "dispatched" and i["run_id"]]
    return {
        "status": "waiting"
        if any(i["status"] == "waiting" for i in items)
        else "completed",
        "dispatched": sum(i["status"] == "dispatched" for i in items),
        "proposed": sum(i["reason"] == "approval_required" for i in items),
        "run_ids": runs,
        "result_ref": write_body(
            service.state, {"candidates": items}, "schedule_workflow"
        ),
    }


def submit(service, control, start, items, item, proposal):
    """Close the race between two independent scans of the same unbound task."""
    task_id = item["task_id"]
    with FileLock(service.locks / ("task-" + digest(task_id))):
        history = service.ledger.read()
        row = history.runs[start.correlation_id]
        job = history.definitions.get(row["id"])
        if not job or job.get("deleted") or job["revision"] != row["revision"]:
            item.update(status="skipped", reason="definition_changed")
            return
        if any(
            other.get("submitting_task") == task_id
            and (not other.get("finished_at") or other["status"] == "needs_owner")
            for other in history.runs.values()
        ):
            item.update(reason="pending_receipt")
            return
        task = TaskStore(service.state / "kanban.json").get(task_id)
        from zf.runtime.workflow_requests import load_workflow_request

        request_id = task.execution_binding.request_id if task else ""
        if (
            not task
            or task.execution_binding.workflow_run_id
            or task.active_dispatch_id
            or request_id != item["request_id"]
            or (
                request_id
                and load_workflow_request(service.state, request_id).get("status")
                in {"submitted", "running"}
            )
        ):
            item.update(status="skipped", reason="active_or_bound")
            return
        record(
            service,
            "execution.submitting",
            {
                "occurrence": row["occurrence"],
                "submitting_task": task_id,
                "submission_ref": write_body(
                    service.state,
                    {"candidates": items, "start": start.id},
                    "schedule_submission",
                ),
            },
            start.id,
        )
        result = control.execute(
            action="workflow-start",
            requested_action="workflow-start",
            requested=start,
            payload={
                **proposal["payload"],
                "proposal_event_id": proposal["proposal_event_id"],
            },
        )
        if result.get("ok"):
            item.update(
                status="dispatched",
                reason="",
                run_id=result.get("workflow_run_id")
                or result.get("run_id")
                or result.get("request_id")
                or "",
                request_id=result.get("request_id") or item["request_id"],
                invoke_id=result.get("workflow_invoke_event_id")
                or result.get("event_id", ""),
            )
        else:
            item.update(reason=result.get("reason") or result["status"])
            item["request_id"] = result.get("request_id") or item["request_id"]
            item["blockers"] = [
                {
                    k: b[k][:400]
                    for k in ("kind", "title", "fix_it")
                    if isinstance(b.get(k), str)
                }
                for b in (result.get("blockers") or [])[:10]
                if isinstance(b, dict)
            ]


def _recover_submission(service, row):
    """Research invokes descend from start directly. PRDs pass through submit + acceptance."""
    snapshot = read_body(service.state, row["submission_ref"])
    items = snapshot["candidates"]
    task_id = row["submitting_task"]
    item = next(i for i in items if i["task_id"] == task_id)
    events = service.log.read_all()
    by_id = {event.id: event for event in events}
    start = by_id.get(snapshot["start"])
    if not (
        start
        and start.type == "schedule.execution.started"
        and start.actor == ACTOR
        and start.origin == "kernel"
        and start.causation_id == row["trace_id"]
        and start.correlation_id == row["occurrence"]
    ):
        return None
    matches = []
    for e in events:
        if (
            e.type != "workflow.invoke.requested"
            or e.actor != ACTOR
            or e.task_id != task_id
        ):
            continue
        p = e.payload
        run = p.get("workflow_run_id")
        if not run or p.get("task_id") != task_id:
            continue
        if e.causation_id == start.id and p.get("source") == "scheduler":
            matches.append(e)
            continue
        accepted = by_id.get(e.causation_id)
        if (
            not accepted
            or accepted.type != "workflow.submit.accepted"
            or accepted.actor != "zf-cli"
        ):
            continue
        submitted = by_id.get(accepted.causation_id)
        if (
            submitted
            and submitted.type == "workflow.submit.requested"
            and submitted.actor == ACTOR
            and submitted.causation_id == start.id
            and submitted.task_id == accepted.task_id == task_id
            and submitted.correlation_id
            == accepted.correlation_id
            == e.correlation_id
            == p.get("request_id")
            and accepted.payload.get("run_id") == run
        ):
            matches.append(e)
    if len(matches) != 1:
        return None
    invoke = matches[0]
    run = invoke.payload["workflow_run_id"]
    task = TaskStore(service.state / "kanban.json").get(task_id)
    if not task:
        return None
    binding = task.execution_binding
    if binding.workflow_run_id:
        if binding.workflow_run_id != run:
            return None
    elif not binding.request_id or binding.request_id != invoke.payload.get(
        "request_id"
    ):
        return None
    item.update(
        status="dispatched",
        reason="",
        run_id=run,
        invoke_id=invoke.id,
        request_id=invoke.payload.get("request_id", ""),
    )
    # Further candidates were never submitted. A later scan will recheck them.
    for other in items:
        if other["status"] == "matched":
            other.update(status="skipped", reason="interrupted_scan")
    return {**workflow_result(service, items), "receipt_id": invoke.id}


def recover(service, history, row):
    if ref := row.get("receipt_ref"):
        return read_body(service.state, ref)
    if row["kind"] == "workflow" and row.get("submission_ref"):
        return _recover_submission(service, row)
    if row["kind"] == "report" and (receipt := history.receipts.get(row["occurrence"])):
        return {
            "status": "completed"
            if receipt.type == "automation.run.completed"
            else "failed",
            "receipt_id": receipt.id,
        }
    return None


def approval_request(item):
    # Different scans can surface the same proposal. The first decision binds every copy.
    return digest(["schedule.approval", item["task_id"], item["proposal_digest"]])


def review(service, operation, payload, now):
    from zf.runtime.project_schedules import ScheduleConflict

    occurrence = text(payload, "occurrence")
    row = service.ledger.read().runs.get(occurrence)
    if not row:
        raise ValueError("unknown occurrence")
    if operation == "approve":
        if (
            row["kind"] != "workflow"
            or row["status"] != "waiting"
            or not row.get("result_ref")
        ):
            raise ScheduleConflict("pending proposal required")
        items = read_body(service.state, row["result_ref"])["candidates"]
        chosen = next(
            (
                i
                for i in items
                if i["task_id"] == text(payload, "task_id")
                and i["reason"] == "approval_required"
                and i["proposal_digest"] == text(payload, "proposal_digest")
            ),
            None,
        )
        if not chosen:
            raise ScheduleConflict("proposal changed")
        approval = {
            "parent": occurrence,
            "task_id": chosen["task_id"],
            "proposal_digest": chosen["proposal_digest"],
            "proposal_event_id": chosen["proposal_event_id"],
        }
        return {
            "run": service.enqueue(
                {
                    "id": row["id"],
                    "revision": row["revision"],
                    "request_id": approval_request(approval),
                },
                now,
                approval=approval,
            )
        }
    with FileLock(service.locks / digest(row["id"]), timeout_seconds=0):
        history = service.ledger.read()
        row = history.runs[occurrence]
        if row["status"] != "needs_owner" or row["trace_id"] != text(
            payload, "trace_id"
        ):
            raise ScheduleConflict("current unverified occurrence required")
        result = recover(service, history, row)
        reason = text(payload, "reason", limit=512)
        if not result:
            if operation != "abandon" or not reason:
                raise ScheduleConflict("no matching receipt; owner decision required")
            result = {"status": "cancelled", "reason": "owner_closed_unknown"}
        record(
            service,
            "execution.reviewed",
            {
                "occurrence": occurrence,
                "reason": "",
                "reviewed_at": now.isoformat(),
                "review_ref": write_body(
                    service.state,
                    {
                        "decision": operation,
                        "reason": reason,
                        "trace_id": row["trace_id"],
                    },
                    "schedule_review",
                ),
                **result,
            },
            row["trace_id"],
        )
        from zf.runtime.schedule_inbox import close_reviews

        updated = service.ledger.read().runs[occurrence]
        close_reviews(service, updated)
        return {"run": updated}
