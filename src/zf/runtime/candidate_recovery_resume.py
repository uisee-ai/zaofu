"""Resume a scope-reviewed Plan through the Run Manager's serialized tick."""

from pathlib import Path

from zf.core.events import EventWriter, ZfEvent
from zf.core.events.log import EventLedgerAdvanced
from zf.core.state.locks import locked_path
from zf.runtime.candidate_recovery_decision import progress
from zf.runtime.candidate_recovery_plan import ACTION, DECISION, INVALID, REJECTED, RecoveryPlan, build_plan
from zf.runtime.replan_resynth import plan_missing_replan_resynth_events

APPLIED = "run.manager.human_decision.applied"


def _marker(plan: RecoveryPlan, approval: ZfEvent) -> ZfEvent:
    body, review = approval.payload, plan.review
    old = plan.marker.payload
    run = review["workflow_run_id"]
    tasks = body["task_ids"]
    reviews = plan.select(tasks, body["reason"])
    feedback = [
        "Produce a scoped successor Plan on the frozen candidate. Preserve completed work and use explicit "
        "replacement tasks for changes. Only the selected owners are in scope. Keep other tasks unchanged.",
        "Resolve the retained contract questions. Require fresh verification of every outstanding check. "
        "An inconclusive check never authorizes code changes or delivery. Source merge requires separate approval.",
        body["reason"],
    ]
    return ZfEvent(type="orchestrator.replan_requested", origin="kernel", actor="run-manager",
                   task_id=approval.task_id, correlation_id=run, causation_id=approval.id, payload={
        **{k: old[k] for k in ("workflow_run_id", "pdd_id", "feature_id", "flow_kind", "task_map_ref",
                              "task_map_generation", "plan_artifact_package_ref", "plan_artifact_package_digest",
                              "target_ref", "source_commit", "candidate_event_id")},
        "schema_version": "owner-candidate-replan.v1", "trace_id": run, "classification": "owner_candidate_replan",
        "candidate_recovery_decision_id": approval.id, "rework_of": review["plan_failure_id"],
        "rework_attempt": review["attempt"], "rework_source": "prd.plan.failed",
        "rework_categories": ["owner_reviewed_plan_scope"], "rework_feedback": feedback,
        "failed_task_ids": tasks, "task_ids": tasks, "resume_scope": "failed_children_only",
        "rework_summary": {
            "required_actions": feedback, "candidate_obligations": old["rework_summary"]["candidate_obligations"],
            "scope_reviews": reviews, "prior_marker_id": plan.marker.id,
            "prior_candidate_failure_id": review["candidate_failure_id"], "unassigned_paths": review["unassigned_paths"],
            "owner_decision_id": approval.id, "authorizes_delivery": False,
        },
    })


def _trigger(state, root, config, writer, approval):
    """Record marker and trigger separately. Recheck the ledger across either crash boundary."""
    log = writer.event_log
    offset = log.current_offset()
    events = log.read_all()
    body = approval.payload
    run = body["workflow_run_id"]
    current = progress(events, approval)
    if current.get("trigger_id") or current["status"] not in {"approved", "executing"}:
        return False
    marker_id = current.get("successor_marker_id")
    before = [e for e in events if e.id != marker_id]
    plan = build_plan(state, root, config, before, run)
    if plan.review["blocker"] == "dispatch_paused":
        return False
    if (plan.review["blocker"] or body["review"] != plan.review or body["gate_tokens"] != plan.gates
            or body["plan_failure_id"] != plan.review["plan_failure_id"] or body["plan_id"] != plan.review["plan_id"]):
        raise ValueError(plan.review["blocker"] or "approval is no longer current")
    if plan.review.get("mode") == "review_only":
        from zf.runtime.candidate_rejected_review import review_request

        writer.append(review_request(plan, approval), expected_offset=offset)
        return True
    expected = _marker(plan, approval)
    if marker_id:
        marker = next(e for e in events if e.id == marker_id)
        if marker.payload != expected.payload:
            raise ValueError("successor marker differs from owner decision")
    else:
        marker = writer.append(expected, expected_offset=offset)
        # Do not race a gate, changed generation or provider switch after the marker.
        offset = log.current_offset()
        actual = log.read_all()
        if actual[-1].id != marker.id:
            return True
        events = actual
    triggers = [e for e in plan_missing_replan_resynth_events(
        events, config=config, state_dir=state, approved_marker_id=marker.id,
    ) if e.type == "prd.requested" and e.payload.get("candidate_recovery_decision_id") == approval.id]
    if len(triggers) != 1:
        raise ValueError("successor planning trigger unavailable")
    trigger = triggers[0]
    if (trigger.payload.get("plan_artifact_package_digest") != plan.review["plan_artifact_package_digest"]
            or trigger.payload.get("task_map_generation") != plan.review["task_map_generation"]
            or trigger.payload.get("rework_of") != body["plan_failure_id"]
            or trigger.payload.get("orchestrator_decision_ref")):
        raise ValueError("successor Plan baseline changed")
    trigger.origin = "kernel"
    trigger.causation_id = marker.id
    writer.append(trigger, expected_offset=offset)
    return True


def _receipts(writer, events, approval, current):
    """Resolve only reviewed notices, and only after observing the exact trigger."""
    body = approval.payload
    receipts = {e.payload.get("source_escalation_event_id") for e in events if e.origin == "kernel"
                and e.type == APPLIED and e.causation_id == approval.id}
    changed = False
    for event_id, token in body["gate_tokens"].items():
        if event_id in receipts:
            continue
        writer.append(ZfEvent(type=APPLIED, actor="run-manager", origin="kernel", task_id=approval.task_id,
            causation_id=approval.id, correlation_id=approval.correlation_id, payload={
                "schema_version": "run-manager.human-decision.v1", "decision_token": token,
                "source_event_id": approval.id, "source_escalation_event_id": event_id,
                "decision": "approve_candidate_replan", "next_route": "controlled_action", "action": ACTION,
                "controlled_action_status": "applied", "trigger_event_id": current["trigger_id"],
                "workflow_run_id": body["workflow_run_id"], "recovery_case_id": body["recovery_case_id"],
            }))
        changed = True
    return changed


def reconcile_candidate_recovery(state: Path, root: Path, writer: EventWriter, config, events, action_filter) -> bool:
    if action_filter is not None and ACTION not in action_filter:
        return False
    outstanding = {}
    for e in events:
        if e.type == DECISION and e.origin == "kernel" and e.actor == "web" and e.causation_id:
            if e.payload.get("decision") == "approve":
                outstanding[e.id] = (e, set(e.payload["gate_tokens"]))
        elif e.causation_id in outstanding and e.origin == "kernel" and e.actor == "run-manager":
            if e.type == APPLIED:
                outstanding[e.causation_id][1].discard(e.payload.get("source_escalation_event_id"))
            elif e.type == REJECTED:
                outstanding.pop(e.causation_id)
    approvals = [e for e, missing in outstanding.values() if missing]
    if not approvals:
        return False
    changed = False
    with locked_path(state / "locks" / "recovery-action-admission"), locked_path(state / "locks" / "human-decision"):
        for approval in approvals:
            events = writer.event_log.read_all()
            current = progress(events, approval)
            if current.get("trigger_id"):
                changed |= _receipts(writer, events, approval, current)
                continue
            if current["status"] not in {"approved", "executing"}:
                continue
            try:
                changed |= _trigger(state, root, config, writer, approval)
            except (EventLedgerAdvanced, OSError):
                continue  # Revalidate on the next serialized tick.
            except INVALID as exc:
                writer.append(ZfEvent(type=REJECTED, actor="run-manager", origin="kernel", task_id=approval.task_id,
                    causation_id=approval.id, correlation_id=approval.correlation_id, payload={
                        "workflow_run_id": approval.payload["workflow_run_id"], "status": "failed",
                        "reason": str(exc)[:300], "recovery_case_id": approval.payload["recovery_case_id"],
                    }))
                changed = True
                continue
            events = writer.event_log.read_all()
            current = progress(events, approval)
            if current.get("trigger_id"):
                changed |= _receipts(writer, events, approval, current)
    return changed
