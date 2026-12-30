"""Match an aggregate review to its kernel result, including historical pending actions."""

from zf.core.events import ZfEvent


def candidate_effect(payload: dict) -> bool:
    return (payload.get("action") == "orchestrator-rework-triage"
            and payload.get("recovery_scope") == "candidate"
            and payload.get("failure_class") == "candidate_aggregate_requires_semantic_review")


def review_effect(events: list[ZfEvent], pending: dict) -> tuple[ZfEvent | None, bool]:
    source = pending.get("effect_request_event_id")
    if not source:
        return None, False
    request = next((e for e in events if e.id == source), None)
    if (not request or request.origin != "kernel" or request.type != "orchestrator.semantic.failure.requested"
            or request.payload.get("recovery_scope") != "candidate"
            or any(not pending.get(k) or pending[k] != request.payload.get(k)
                   for k in ("workflow_run_id", "request_id", "task_map_generation", "failure_event_ids"))):
        return None, False
    return review_outcome(events, request)


def review_outcome(events: list[ZfEvent], request: ZfEvent) -> tuple[ZfEvent | None, bool]:
    """Admission is intermediate. A replan result must name its actual publication."""
    q = request.payload
    submissions, admissions, markers = {}, {}, {}
    after = False
    for event in events:
        if event.id == request.id:
            after = True
            continue
        if not after:
            continue
        p = event.payload
        kind = event.type
        if kind == "orchestrator.semantic.decision.submitted" and (
            p.get("source_event_id") == request.id and p.get("workflow_run_id") == q["workflow_run_id"]
            and p.get("task_map_generation") == q["task_map_generation"] and p.get("operation_id")
        ):
            submissions[event.id] = p
            continue
        if event.origin != "kernel" or event.actor != "zf-cli":
            continue
        if (kind == "orchestrator.semantic.checkpoint.rejected" and event.causation_id == request.id
                and p.get("source_event_id") == request.id):
            return event, False
        submission = submissions.get(event.causation_id)
        if not submission:
            continue
        if kind == "orchestrator.replan_requested":
            if (event.causation_id in admissions
                    and p.get("orchestrator_decision_ref") == admissions[event.causation_id].get("decision_ref")
                    and p.get("workflow_run_id") == q["workflow_run_id"]
                    and p.get("task_map_generation") == q["task_map_generation"]
                    and p.get("candidate_failure_id") in q["failure_event_ids"]
                    and p.get("plan_artifact_package_digest") == submission.get("plan_artifact_package_digest")
                    and p.get("orchestrator_operation_id") == submission["operation_id"]):
                markers[event.id] = event.causation_id
            continue
        if kind == "orchestrator.semantic.decision.rejected":
            return event, False
        if (p.get("source_event_id") != request.id or p.get("decision_event_id") != event.causation_id
                or p.get("workflow_run_id") != q["workflow_run_id"]
                or p.get("operation_id") != submission["operation_id"]):
            continue
        if kind == "orchestrator.semantic.decision.admitted":
            admissions[event.causation_id] = p
        elif kind == "orchestrator.semantic.rework.rejected":
            return event, False
        elif kind == "orchestrator.semantic.decision.applied":
            admission = admissions.get(event.causation_id)
            ok = bool(admission and p.get("decision_ref") and p.get("applied") is True and p.get("status") == "applied"
                      and p.get("decision") == admission.get("decision")
                      and p.get("decision_ref") == admission.get("decision_ref"))
            if ok and p.get("decision") == "return_to_plan":
                ok = any(markers.get(eid) == event.causation_id for eid in p.get("semantic_replan_event_ids") or [])
            return event, ok
    return None, False


def _same_plan_retry(event: ZfEvent, failed: ZfEvent, previous: dict, ready: str) -> bool:
    """A writer admission retry is caused by the failed map, not the original OA decision."""
    p = event.payload
    attempt = previous.get("rework_attempt")
    return bool(ready and event.type in {"prd.requested", "prd.plan.requested"}
                and event.actor == "zf-cli" and event.causation_id == failed.id
                and p.get("rework_of") == ready and type(attempt) is int
                and p.get("rework_attempt") == attempt + 1
                and all(previous.get(k) and p.get(k) == previous[k] for k in (
                    "task_map_generation", "plan_artifact_package_digest", "source_commit",
                    "task_ids", "resume_scope", "rework_summary"))
                and all(p.get(k) == previous.get(k) for k in ("task_map_digest", "rework_source"))
                and (not p.get("orchestrator_decision_ref")
                     or p["orchestrator_decision_ref"] == previous.get("orchestrator_decision_ref")))


def review_plan_progress(events: list[ZfEvent], outcome: ZfEvent) -> dict:
    """Follow the same successor for automatic decisions and owner-authorized re-reviews."""
    from zf.runtime.candidate_recovery_plan import in_run

    run = outcome.payload["workflow_run_id"]
    marker = None
    plan = {}
    failure = None
    result = {"status": "verifying", "outcome_id": outcome.id}
    markers = set(outcome.payload["semantic_replan_event_ids"])
    for e in events:
        if e.origin != "kernel" or not in_run(e, run):
            continue
        p = e.payload
        if (e.id in markers and e.type == "orchestrator.replan_requested"
                and e.causation_id == outcome.causation_id):
            marker = p
            result["successor_marker_id"] = e.id
        if not marker:
            continue
        if e.type in {"run.cancelled", "run.aborted", "run.failed", "run.completed", "run.goal.failed",
                      "run.goal.cancelled", "run.goal.completed"}:
            return {**result, "status": "superseded", "blocker": e.type}
        if failure:
            if _same_plan_retry(e, failure, plan, result.get("task_map_event_id", "")):
                result = {"status": "verifying", "outcome_id": outcome.id,
                          "successor_marker_id": result["successor_marker_id"], "plan_trigger_id": e.id}
                plan, failure = p, None
            continue
        if (not plan and e.type in {"prd.requested", "prd.plan.requested"} and p.get("rework_of") == marker["candidate_failure_id"]
                and p.get("orchestrator_decision_ref") == outcome.payload["decision_ref"]
                and all(p.get(k) == marker.get(k) for k in ("task_map_generation", "plan_artifact_package_digest"))):
            plan = p
            result["plan_trigger_id"] = e.id
        if (e.type == "fanout.started" and result.get("plan_trigger_id")
                and p.get("trigger_event_id") == result["plan_trigger_id"]):
            result.update(started_event_id=e.id, fanout_id=p.get("fanout_id"))
        ready = result.get("task_map_event_id")
        if (ready and e.type == "prd.plan.failed" and p.get("failure_scope") == "plan_admission"
                and p.get("trigger_event_id") == ready and e.causation_id == ready):
            failure = e
            result.update(status="failed", blocker=p.get("reason") or e.type)
            continue
        if result.get("fanout_id") and p.get("fanout_id") == result["fanout_id"]:
            if e.type in {"prd.plan.failed", "fanout.cancelled"}:
                return {**result, "status": "failed", "blocker": p.get("reason") or e.type}
            if e.type == "task_map.ready":
                result["task_map_event_id"] = e.id
        if (e.type == "task.pipeline.generation.admitted" and result.get("task_map_event_id")
                and p.get("trigger_event_id") == result["task_map_event_id"] and p.get("task_map_generation")
                and p["task_map_generation"] != marker["task_map_generation"]):
            return {**result, "status": "recovered", "successor_generation": p["task_map_generation"]}
    return result
