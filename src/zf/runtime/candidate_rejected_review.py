"""Reopen one rejected aggregate decision through the existing owner review.

The approval requests a new semantic checkpoint. It grants neither a new
Writer scope nor permission to apply the previous decision.
"""
from zf.core.events import ZfEvent
from zf.runtime.candidate_aggregate_review import candidate_review_binding
from zf.runtime.candidate_continuation import _git_commit
from zf.runtime.candidate_finding_partition import partition_candidate_findings
from zf.runtime.candidate_recovery_plan import (
    ACTION, REJECTED, RecoveryPlan, _associated_gates, digest, in_run,
)
from zf.runtime.candidate_review_effect import review_outcome, review_plan_progress
from zf.runtime.candidate_scope_review import unassigned_changes
from zf.runtime.orchestrator_agent_execution_policy import run_goal_objective_snapshot
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.run_manager_action_admission import action_gate_reason
from zf.runtime.sidecar_refs import hydrate_sidecar_ref

REQUEST = "orchestrator.semantic.failure.requested"


def rejected_review_plan(state, root, config, events, run, scoped):
    from zf.runtime.run_manager import _pending_human_decisions

    rejected = next((e for e in reversed(scoped) if e.actor == "zf-cli"
                     and e.type == "orchestrator.semantic.rework.rejected"
                     and e.payload.get("decision") == "return_to_plan"), None)
    if not rejected:
        return None
    tail = scoped[scoped.index(rejected)+1:]
    if any(e.type in {"orchestrator.replan_requested", "candidate.ready", "task_map.ready",
                      "plan.artifact_package.admitted", "task.pipeline.generation.admitted",
                      "test.failed", "verify.failed", REQUEST} for e in tail):
        return None
    p = rejected.payload
    by_id = {e.id: e for e in scoped}
    original = by_id.get(p.get("source_event_id"))
    if (not original or original.type != REQUEST or original.actor != "run-manager"
            or original.payload.get("recovery_scope") != "candidate"
            or original.payload.get("target_operation_id") or original.payload.get("candidate_recovery_decision_id")):
        return None
    q = original.payload
    if (len(q.get("failure_event_ids", [])) != 1 or p.get("applied") is not False
            or p.get("checkpoint_policy") != "blocking" or p.get("checkpoint") != "semantic_failure"
            or review_outcome(events, original)[0] != rejected):
        raise ValueError("incomplete rejected Candidate decision")
    failure = by_id[q["failure_event_ids"][0]]
    task = original.task_id
    entry = build_run_admission_projection(events).runs.get(run)
    if (not task or not entry or entry.status != "running" or not root
            or run_goal_objective_snapshot(events, run)["objective_event_id"] != q.get("run_goal_objective_event_id")):
        raise ValueError("Candidate review is no longer current")
    bound = candidate_review_binding(state, config, events, failure)
    if (not bound or bound.get("binding_error") or task != bound["anchor_task_id"]
            or q["task_map_generation"] != bound["task_map_generation"]
            or _git_commit(root, bound["candidate_ref"]) != bound["source_commit"]):
        raise ValueError("Candidate evidence, policy or frozen commit changed")
    submitted = next(e for e in events if e.id == rejected.causation_id)
    ref = submitted.payload["control_result_ref"]
    if (ref != p.get("decision_ref") or not any(
            e.type == "orchestrator.semantic.decision.admitted" and e.actor == "zf-cli"
            and e.causation_id == submitted.id and e.payload.get("decision_ref") == ref
            and e.payload.get("operation_id") == p["operation_id"]
            and e.payload.get("source_event_id") == original.id
            for e in scoped[:scoped.index(rejected)])):
        raise ValueError("original decision admission missing")
    decision = hydrate_sidecar_ref(state, ref).payload
    if (decision.get("decision") != "return_to_plan" or decision.get("source_event_id") != original.id
            or decision.get("operation_id") != p["operation_id"] or decision.get("workflow_run_id") != run
            or any(decision.get(k) != bound[k] for k in ("task_map_generation", "plan_artifact_package_digest"))):
        raise ValueError("original decision identity changed")
    directives = [d for d in decision["delta"]["directives"] if d.get("action") == "return_to_plan"]
    if len(directives) != 1:
        raise ValueError("expected one replan directive")
    _, rows = partition_candidate_findings(bound["findings"], directives[0].get("finding_dispositions"),
                                          for_replan=True)
    pending = {d["event_id"]: d for d in _pending_human_decisions(events)}
    gates = [e for e in tail if e.type == "human.escalate" and e.actor == "run-manager"
             and e.payload.get("failure_class") == "orchestrator_semantic_rework_rejected"
             and e.payload.get("blocking_scope") == "run" and e.id in pending
             and pending[e.id]["review_only"] and pending[e.id]["explicit_decision_token"]]
    owner = next((e for e in reversed(gates) if any(
        a.type == "run.manager.agent.recommendation" and a.actor == "run-manager" and in_run(a, run)
        and e.payload.get("checkpoint_id") == "recommendation:" + a.id
        and e.payload.get("source_event_ids") == [a.id] and a.payload.get("source_event_ids") == [rejected.id]
        for a in events)), None)
    if not owner:
        return None
    recommendation = next(e for e in events if e.id == owner.payload["source_event_ids"][0])
    associated = _associated_gates(state, events, scoped, owner, original, pending, [])
    associated[0]["kind"] = "rejected_review"
    tokens = {g["event_id"]: pending[g["event_id"]]["decision_token"] for g in associated}
    if any(e.type == "human.escalation.acknowledged" and e.payload.get("decision_token") in tokens.values()
           for e in events):
        raise ValueError("owner decision already pending")
    remaining = [v for key, v in pending.items() if key not in tokens]
    action = {"action": ACTION, "workflow_run_id": run, "task_id": task, "pdd_id": bound["pdd_id"],
              "task_map_generation": bound["task_map_generation"], "source_event_ids": [rejected.id],
              "failure_class": owner.payload["failure_class"], "target_commit": bound["source_commit"]}
    blocker = action_gate_reason(state, events, action, remaining)
    review = {
        **{k: bound[k] for k in ("candidate_event_id", "candidate_ref", "source_commit", "task_map_generation",
                                 "plan_artifact_package_digest")},
        "mode": "review_only", "workflow_run_id": run, "pdd_id": task, "marker_id": original.id,
        "plan_failure_id": rejected.id, "candidate_failure_id": failure.id, "attempt": 1,
        "recovery_case_id": recommendation.payload["recovery_case_id"], "gates": associated,
        "blocker": blocker, "reason": str(p.get("reason") or "")[:500], "previous_task_ids": [],
        "task_ids": [], "required_task_ids": [], "path_owners": {},
        "unassigned_paths": unassigned_changes(state, bound, run, decision["plan_artifact_package_ref"], rows),
        "blocking_event_ids": [x["event_id"] for x in remaining] if blocker == "human_decision_pending" else [],
        "findings": [{"finding_id": row["finding_id"], "classification": row["disposition"]["classification"],
                      "task_ids": row.get("replan_task_ids") or row["task_ids"]} for row in rows],
    }
    return RecoveryPlan({**review, "plan_id": digest(review)}, original, {}, tokens)


def review_request(plan, approval):
    review = plan.review
    original = plan.marker.payload
    key = "oa-candidate-recheck-" + review["plan_id"][:24]
    return ZfEvent(type=REQUEST, actor="run-manager", origin="kernel", task_id=approval.task_id,
        correlation_id=key, causation_id=approval.id, payload={
            **{k: original[k] for k in ("schema_version", "problem_class", "workflow_run_id", "flow_kind",
                "task_map_generation", "task_id", "pdd_id", "failure_event_ids", "recovery_scope",
                "run_goal_objective_event_id")},
            "request_id": key, "checkpoint_id": key, "failure_fingerprint": key,
            "recovery_case_id": review["recovery_case_id"], "candidate_recovery_decision_id": approval.id,
            "prior_rejection_id": review["plan_failure_id"], "candidate_event_id": review["candidate_event_id"],
            "source_commit": review["source_commit"], "plan_artifact_package_digest": review["plan_artifact_package_digest"],
            "source_event_ids": [review["candidate_failure_id"]], "failure_count": 1,
            "unassigned_paths": review["unassigned_paths"],
            "summary": "Re-review the original evidence. Return to planning or escalate. " + approval.payload["reason"],
        })


def review_progress(events, approval, response):
    review = approval.payload["review"]
    result = {**response, "status": "approved"}
    trigger = None
    visible = events
    for e in events[events.index(approval)+1:]:
        if e.origin != "kernel" or not in_run(e, review["workflow_run_id"]):
            continue
        if e.type == REJECTED and e.causation_id == approval.id and e.actor == "run-manager":
            return {**result, "status": "failed", "blocker": e.payload["reason"]}
        if (e.type == REQUEST and e.causation_id == approval.id and e.actor == "run-manager"
                and e.payload.get("candidate_recovery_decision_id") == approval.id
                and e.payload.get("prior_rejection_id") == review["plan_failure_id"]):
            result.update(status="executing", trigger_id=e.id)
            trigger = e
        if e.type in {"run.cancelled", "run.aborted", "run.failed", "run.completed", "run.goal.failed",
                      "run.goal.cancelled", "run.goal.completed"}:
            visible = events[:events.index(e)]
            result.update(status="superseded", blocker=e.type)
            break
    if not trigger:
        return result
    outcome, ok = review_outcome(visible, trigger)
    if not outcome:
        return result
    if not ok or outcome.payload.get("decision") != "return_to_plan":
        return {**result, "status": "failed", "blocker": outcome.payload.get("reason") or outcome.type}
    return {**response, "trigger_id": trigger.id, **review_plan_progress(events, outcome)}
