"""Versioned owner decisions and the read-only progress of a candidate Plan successor."""

from pathlib import Path

from zf.core.events import ZfEvent
from zf.core.state.locks import locked_path
from zf.runtime.candidate_recovery_plan import ACTION, DECISION, INVALID, REJECTED, build_plan, digest, in_run


def decisions(events, run):
    return [e for e in events if e.type == DECISION and e.origin == "kernel" and e.actor == "web"
            and e.causation_id and in_run(e, run)]


def progress(events, approval: ZfEvent) -> dict:
    """A trigger is a dispatch request. Require its own admitted successor for recovery."""
    p = approval.payload
    run = p["workflow_run_id"]
    response = {"decision_id": approval.id, "decision": p["decision"], "note": p["reason"],
                "selected_task_ids": p["task_ids"], "status": p["decision"]}
    if p["decision"] != "approve":
        return response
    if p["review"].get("mode") == "review_only":
        from zf.runtime.candidate_rejected_review import review_progress

        return review_progress(events, approval, response)
    response["status"] = "approved"
    fanout = ""
    ready = ""
    for event in events[events.index(approval)+1:]:
        if event.origin != "kernel" or not in_run(event, run):
            continue
        body = event.payload
        if event.type == REJECTED and event.causation_id == approval.id and event.actor == "run-manager":
            return {**response, "status": body["status"], "blocker": body["reason"]}
        if (event.type == "orchestrator.replan_requested" and event.causation_id == approval.id
                and event.actor == "run-manager" and body.get("candidate_recovery_decision_id") == approval.id):
            response.update(status="executing", successor_marker_id=event.id)
        if (event.type == "prd.requested" and body.get("candidate_recovery_decision_id") == approval.id
                and body.get("rework_of") == p["plan_failure_id"] and response.get("successor_marker_id")
                and event.causation_id == response["successor_marker_id"] and body.get("task_ids") == p["task_ids"]):
            response["trigger_id"] = event.id
        if (event.type == "fanout.started" and response.get("trigger_id")
                and body.get("trigger_event_id") == response["trigger_id"] and body.get("fanout_id")):
            fanout = body["fanout_id"]
            response.update(status="verifying", fanout_id=fanout, started_event_id=event.id)
        if fanout and body.get("fanout_id") == fanout:
            if event.type in {"prd.plan.failed", "fanout.cancelled"}:
                return {**response, "status": "failed", "blocker": str(body.get("reason") or event.type)[:500],
                        "outcome_id": event.id}
            if event.type == "task_map.ready":
                ready = event.id
                response["task_map_event_id"] = ready
        if (ready and event.type == "task.pipeline.generation.admitted"
                and body.get("trigger_event_id") == ready and body.get("task_map_generation")
                and body["task_map_generation"] != p["review"]["task_map_generation"]):
            return {**response, "status": "recovered", "outcome_id": event.id,
                    "successor_generation": body["task_map_generation"]}
        if event.type in {"run.aborted", "run.cancelled", "run.failed", "run.completed", "run.goal.cancelled",
                          "run.goal.failed", "run.goal.completed"}:
            return {**response, "status": "superseded", "blocker": event.type, "outcome_id": event.id}
    return response


def recovery_view(state: Path, root: Path, config, events, run: str) -> dict:
    if not run:
        return {}
    history = decisions(events, run)
    last = history[-1] if history else None
    current = progress(events, last) if last else {}
    if last and last.payload["decision"] == "approve" and current["status"] not in {"failed", "superseded", "recovered"}:
        return {**last.payload["review"], **current, "can_decide": False}
    if not any(in_run(e, run) and (e.type == "prd.plan.failed" and e.payload.get("rework_of")
                                   or e.type == "orchestrator.semantic.rework.rejected"
                                   and e.payload.get("decision") == "return_to_plan") for e in events):
        return {}
    try:
        plan = build_plan(state, root, config, events, run)
    except INVALID as exc:
        if last:
            return {**last.payload["review"], **current, "can_decide": False}
        from zf.runtime.run_manager import _pending_human_decisions

        failed = {e.id for e in events if e.type == "human.escalate" and e.origin == "kernel"
                  and e.payload.get("failure_class") in {"prd_plan_failed", "orchestrator_semantic_rework_rejected"}
                  and in_run(e, run)}
        if failed and any(gate["event_id"] in failed for gate in _pending_human_decisions(events)):
            return {"status": "unavailable", "blocker": str(exc)[:250], "can_decide": False}
        return {}
    if not last or last.payload["plan_failure_id"] != plan.review["plan_failure_id"]:
        current = {"status": "waiting_human"}
    return {**plan.review, **current, "can_decide": True, "revision": last.id if last else ""}


def reserved_gate(events, event_id):
    """A competing Inbox command must not change an already authorized decision."""
    for e in reversed(events):
        if e.type == DECISION and e.origin == "kernel" and e.actor == "web" and event_id in e.payload["gate_tokens"]:
            return (e.payload["decision"] == "approve"
                    and progress(events, e)["status"] in {"approved", "executing", "verifying"})
    return False


def _submit(service, requested, payload):
    if (service.actor != "web" or service.surface != "web" or requested.actor != "web"
            or requested.type != "web.action.requested" or requested.payload.get("action") != ACTION
            or requested.payload.get("source_session_id") or requested.payload.get("legacy_route")
            or payload.get("actor", "web") != "web"
            or payload.get("project_id", requested.payload.get("project_id")) != requested.payload.get("project_id")):
        raise ValueError("direct project owner action required")
    payload = {k: v for k, v in payload.items() if k not in {"actor", "project_id"}}
    run = payload.get("workflow_run_id")
    if (set(payload) != {"workflow_run_id", "plan_id", "revision", "decision", "task_ids", "reason"}
            or not isinstance(run, str) or not run or not isinstance(payload["reason"], str)
            or not payload["reason"].strip() or len(payload["reason"]) > 2000
            or payload["decision"] not in ("approve", "pause", "decline", "rediagnose")):
        raise ValueError("a scoped decision and a reason are required")
    log = service.writer.event_log
    offset = log.current_offset()
    events = log.read_all()
    history = decisions(events, run)
    identity = digest(payload)
    last = history[-1] if history else None
    if last and last.payload["submission_digest"] == identity:
        return last
    if last and progress(events, last)["status"] in {"approved", "executing", "verifying"}:
        raise ValueError("the approved recovery is already in progress")
    plan = build_plan(service.state_dir, service.project_root, service.config, events, run)
    review = plan.review
    if payload["plan_id"] != review["plan_id"] or payload["revision"] != (last.id if last else ""):
        raise ValueError("review changed, refresh the failed Plan")
    if payload["decision"] == "approve":
        if review["blocker"]:
            raise ValueError(review["blocker"])
        plan.select(payload["task_ids"], payload["reason"])
    elif payload["task_ids"] != []:
        raise ValueError("only approval may select a task scope")
    return service.writer.append(ZfEvent(
        type=DECISION, origin="kernel", actor="web", task_id=review["pdd_id"], correlation_id=run,
        causation_id=requested.id, payload={
            **payload, "schema_version": "candidate-recovery-decision.v1", "submission_digest": identity,
            "review": review, "plan_failure_id": review["plan_failure_id"], "gate_tokens": plan.gates,
            "recovery_case_id": review["recovery_case_id"],
        }), expected_offset=offset)


def decide_recovery(service, requested, action, requested_action, payload):
    with locked_path(service.state_dir / "locks" / "human-decision"):
        try:
            decision = _submit(service, requested, payload)
        except INVALID as exc:
            return service._failed(requested=requested, action=action, requested_action=requested_action, task_id=None,
                                   status="stale_decision", status_code=409, reason=str(exc)[:300])
    meta = {"event_id": decision.id, "decision": decision.payload["decision"]}
    service._completed(requested=requested, action=action, requested_action=requested_action, task_id=decision.task_id,
                       event=decision, status="recorded", extra=meta)
    return {"_status_code": 202, "ok": True, "status": "recorded", "action": action, **meta}
