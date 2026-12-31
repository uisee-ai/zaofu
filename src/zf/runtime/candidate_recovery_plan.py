"""Derive an owner review from an admitted mixed failure and its failed Plan.

Historical evidence can identify owners. Only the current Plan failure can
authorize a successor, and only after an explicit owner decision.
"""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from subprocess import TimeoutExpired

from zf.core.events import ZfEvent
from zf.runtime.candidate_anchor_owner_wait import CandidateAnchorWaits
from zf.runtime.candidate_continuation import _git_commit
from zf.runtime.candidate_failure_checkpoint import aggregate_candidate_binding
from zf.runtime.candidate_finding_partition import partition_candidate_findings, partition_product_tasks
from zf.runtime.candidate_scope_review import reviewed_task_ids, scope_review_options
from zf.runtime.replan_resynth import _resynth_trigger
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.run_manager_action_admission import action_gate_reason
from zf.runtime.sidecar_refs import hydrate_sidecar_ref

ACTION = "candidate-recovery-decision"
DECISION = "candidate.recovery.decided"
REJECTED = "candidate.recovery.rejected"
INVALID = (ValueError, KeyError, TypeError, OSError, TimeoutExpired)
BINDINGS = ("task_map_generation", "plan_artifact_package_digest")
MAX_ATTEMPTS = 2  # Same ceiling as plan_candidate_rework.


def digest(value: dict) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def in_run(event: ZfEvent, run: str) -> bool:
    p = event.payload
    return bool(run and (p.get("workflow_run_id") or p.get("run_id") or p.get("trace_id")
                         or event.correlation_id) == run)


def _admitted(scoped, event, decision):
    p = event.payload
    return any(e.type == "orchestrator.semantic.decision.admitted" and e.actor == "zf-cli"
               and e.causation_id == event.causation_id and e.payload.get("decision") == decision
               and e.payload.get("checkpoint") == "semantic_failure"
               and e.payload.get("operation_id") == p["orchestrator_operation_id"]
               and e.payload.get("decision_ref") == p["orchestrator_decision_ref"]
               for e in scoped[:scoped.index(event)])


def _associated_gates(state, events, scoped, owner, marker, pending, obligations):
    """Bind legacy notices to the exact reader duty or an adjacent anchor timeout."""
    by_id = {e.id: e for e in scoped}
    root = marker.task_id
    rows = [{"event_id": owner.id, "kind": "plan_failure"}]
    # Older orphan notices omit correlation. Only bind the kernel warning chain
    # when this root belongs to exactly one run and has had no later attempt.
    runs = {e.payload.get("workflow_run_id") for e in events if e.task_id == root
            and e.origin == "kernel" and e.payload.get("workflow_run_id")}
    if runs == {owner.payload.get("workflow_run_id")}:
        by_id.update({e.id: e for e in events if e.origin == "kernel" and e.actor == "zf-cli"
                      and e.type in {"task.orphan_warning", "task.orphaned"} and e.task_id == root
                      and not e.correlation_id and not e.payload.get("workflow_run_id")})
    start = marker if marker.type == "orchestrator.semantic.failure.requested" else owner
    unknown = {o["finding_id"] for o in obligations if o["disposition"]["classification"] == "execution_unknown"}
    for i, e in enumerate(events):
        if e.type != "human.escalate" or e.id == owner.id or e.id not in pending:
            continue
        p = e.payload
        if p.get("decision_token") or p.get("checkpoint_id") or i <= events.index(owner):
            continue
        if (e.actor == "orchestrator" and e.task_id == root and not e.origin and not e.correlation_id
                and not e.causation_id and set(p) == {"reason", "failure_class"}
                and p["failure_class"] == "orphaned_task"):
            orphan = events[i-1]
            warning = by_id.get(orphan.causation_id)
            if (orphan.id in by_id and orphan.type == "task.orphaned" and orphan.task_id == root
                    and orphan.actor == "zf-cli" and warning and warning.type == "task.orphan_warning"
                    and warning.task_id == root and events.index(start) < events.index(warning) < i-1
                    and not any(x.task_id == root and x.type in {"task.attempt.started", "task.done", "task.cancelled", "task.requeued"}
                                for x in events[events.index(warning):])):
                rows.append({"event_id": e.id, "kind": "anchor_timeout", "source_event_id": orphan.id})
            continue
        if (e.id not in by_id or e.actor != "zf-cli" or not p.get("orchestrator_decision_ref")
                or not _admitted(scoped, e, "escalate")):
            continue
        submission = next((x for x in events[:i] if x.id == e.causation_id), None)
        if (not submission or submission.type != "orchestrator.semantic.decision.submitted"
                or submission.payload.get("operation_id") != p["orchestrator_operation_id"]):
            continue
        request = by_id.get(submission.payload.get("source_event_id"))
        if not request or request.type != "orchestrator.semantic.failure.requested":
            continue
        body = request.payload
        if (request.actor == "run-manager" and request.task_id == root and request.causation_id == marker.id
                and body.get("target_stage_id") == "reader-obligation-followup"
                and body.get("reader_marker_id") == marker.id and body.get("authorizes_delivery") is False
                and body.get("reader_evidence_unresolved") is True and unknown
                and body.get("task_map_generation") == marker.payload["task_map_generation"]
                and set(body.get("reader_unresolved_finding_ids") or []) == unknown):
            hydrate_sidecar_ref(state, body["reader_report_ref"])
            rows.append({"event_id": e.id, "kind": "reverify", "source_event_id": request.id,
                         "report_digest": body["reader_report_ref"]["sha256"]})
    return rows


@dataclass
class RecoveryPlan:
    review: dict
    marker: ZfEvent
    options: dict
    gates: dict

    def select(self, ids: list, reason: str) -> list[dict]:
        if not isinstance(ids, list) or not all(isinstance(t, str) for t in ids) or sorted(set(ids)) != ids:
            raise ValueError("expected unique, sorted task ids")
        if self.review.get("mode") == "review_only":
            if ids:
                raise ValueError("Candidate re-review cannot authorize task changes")
            return []
        reviews = [{"finding_id": key, "task_ids": sorted(set(ids).intersection(opt["task_ids"])),
                    "rationale": reason} for key, opt in self.options.items() if set(ids).intersection(opt["task_ids"])]
        obligations = self.marker.payload["rework_summary"]["candidate_obligations"]
        selected = reviewed_task_ids(reviews, self.options, obligations)
        required = set(self.review["required_task_ids"])
        if (not required <= set(ids) or set(ids) != required | selected
                or not selected - set(self.review["previous_task_ids"])):
            raise ValueError("select a wider, evidence-bound repair scope and retain all product owners")
        return reviews


def _plan_failure(scoped, marker, failure):
    p = marker.payload
    after = scoped[scoped.index(marker)+1:]
    result = next((e for e in reversed(after) if e.type in {"prd.plan.failed", "prd.plan.passed"}), None)
    if (not result or result.type != "prd.plan.failed" or result.actor != "zf-cli"
            or p.get("rework_of") != failure.id or p.get("candidate_failure_id") != failure.id
            or p.get("resume_scope") != "failed_children_only" or p.get("flow_kind") != "prd"
            or not _admitted(scoped, marker, "return_to_plan")):
        raise ValueError("no current failed candidate Plan")
    aggregate = next((e for e in after if e.id == result.causation_id), None)
    start = next((e for e in after if e.type == "fanout.started"
                  and e.payload.get("fanout_id") == result.payload.get("fanout_id")), None)
    trigger = next((e for e in after if start and e.id == start.payload.get("trigger_event_id")), None)
    if (not aggregate or aggregate.type != "fanout.aggregate.completed" or aggregate.payload.get("status") != "failed"
            or not start or not start.payload.get("fanout_id") or not trigger or trigger.type != "prd.requested"
            or aggregate.payload.get("fanout_id") != start.payload["fanout_id"]
            or not after.index(trigger) < after.index(start) < after.index(aggregate) < after.index(result)
            or not all(p[k] and p[k] == trigger.payload.get(k) == result.payload.get(k) for k in
                       (*BINDINGS, "rework_of", "rework_attempt", "pdd_id", "target_ref", "task_ids"))
            or any(e.type in {"task_map.ready", "candidate.ready", "task.pipeline.generation.admitted"}
                   or (e.type == "prd.requested" and e.id != trigger.id) for e in after)):
        raise ValueError("failed Plan generation changed")
    return result


def build_plan(state: Path, root: Path, config, events: list[ZfEvent], run: str) -> RecoveryPlan:
    from zf.runtime.run_manager import _pending_human_decisions

    scoped = [e for e in events if e.origin == "kernel" and in_run(e, run)]
    from zf.runtime.candidate_rejected_review import rejected_review_plan

    review = rejected_review_plan(state, root, config, events, run, scoped)
    if review:
        return review
    marker = next((e for e in reversed(scoped) if e.type == "orchestrator.replan_requested"
                   and e.payload.get("classification") != "owner_candidate_replan"), None)
    if (not marker or marker.actor != "zf-cli" or marker.payload.get("classification") != "oa_semantic_return_to_plan"
            or not marker.task_id or marker.task_id != marker.payload.get("pdd_id")):
        raise ValueError("no current candidate replan")
    p = marker.payload
    task = marker.task_id
    entry = build_run_admission_projection(events).runs.get(run)
    waits = CandidateAnchorWaits(events)
    if not entry or entry.status != "running" or not waits.holds(run, task):
        raise ValueError("no active owner-held candidate anchor")
    failure = next(e for e in reversed(scoped) if e.type in {"verify.failed", "test.failed"} and e.payload.get("pdd_id") == task)
    if failure.payload.get("failure_kind") != "mixed":
        raise ValueError("expected a mixed failure")
    result = _plan_failure(scoped, marker, failure)
    pending = {r["event_id"]: r for r in _pending_human_decisions(events)}
    owner = waits.plan_owner(scoped, result, task, p["task_map_generation"],
                             {eid for eid, row in pending.items() if row["review_only"] and row["explicit_decision_token"]})
    if not owner or owner.payload.get("blocking_scope") != "run" or owner.payload.get("pdd_id") != task:
        raise ValueError("waiting for an owner decision bound to the failed Plan")
    rec_id = owner.payload["checkpoint_id"].removeprefix("recommendation:")
    recommendation = next(e for e in events if e.id == rec_id)
    # Only read evidence from the original OA checkpoint. No old failure is resubmitted.
    bound = aggregate_candidate_binding(state, events[:events.index(marker)], failure_id=failure.id, run_id=run, task_id=task)
    if (not all(p[k] == bound[k] for k in (*BINDINGS, "source_commit", "candidate_event_id"))
            or p["target_ref"] != bound["candidate_ref"] or not root
            or _git_commit(root, bound["candidate_ref"]) != bound["source_commit"]):
        raise ValueError("frozen candidate or Plan has moved")
    decision = hydrate_sidecar_ref(state, p["orchestrator_decision_ref"]).payload
    rows = p["rework_summary"]["candidate_obligations"]
    dispositions = [row["disposition"] for row in rows]
    if any("replan_task_ids" in row for row in rows):
        required, obligations = partition_candidate_findings(bound["findings"], dispositions, for_replan=True)
    else:
        # Validate historical markers against the contract used to admit them.
        required, obligations = partition_product_tasks(bound["findings"], dispositions)
        for item in obligations:
            item.pop("replan_task_ids", None)
    if decision["decision"] != "return_to_plan" or rows != obligations:
        raise ValueError("candidate obligation evidence changed")
    options = scope_review_options(state, bound, run, p["plan_artifact_package_ref"])
    eligible = {row["finding_id"] for row in rows if row["disposition"]["classification"] != "execution_unknown"}
    options = {key: value for key, value in options.items() if key in eligible}
    owners = {path: task_id for v in options.values() for path, task_id in v["path_owners"].items()}
    paths = {path for row in rows if row["finding_id"] in eligible
             if isinstance(row["evidence"].get("allowed_scope"), list)
             for path in row["evidence"]["allowed_scope"] if isinstance(path, str)}
    choices = sorted(required.union(*(v["task_ids"] for v in options.values())))
    associated = _associated_gates(state, events, scoped, owner, marker, pending, obligations)
    gates = {row["event_id"]: pending[row["event_id"]]["decision_token"] for row in associated}
    if any(e.type == "human.escalation.acknowledged" and e.payload.get("decision_token") in gates.values()
           for e in events):
        raise ValueError("an owner decision is already pending")
    attempt = int(p["rework_attempt"]) + 1
    action = {"action": ACTION, "pdd_id": task, "task_id": task, "workflow_run_id": run,
              "source_event_ids": [result.id], "task_map_generation": p["task_map_generation"],
              "failure_class": "prd_plan_failed", "target_commit": p["source_commit"]}
    remaining = [v for k, v in pending.items() if k not in gates]
    blocker = action_gate_reason(state, events, action, remaining)
    if not 1 < attempt <= MAX_ATTEMPTS:
        blocker = "candidate_replan_attempt_limit"
    if not set(choices) - set(p["task_ids"]):
        blocker = "no_additional_evidence_bound_owners"
    if (not config or not config.workflow.admission_replan.enabled or _resynth_trigger(config, flow_kind="prd") != "prd.requested"):
        blocker = "prd_resynthesis_disabled"
    review = {
        "workflow_run_id": run, "pdd_id": task, "marker_id": marker.id, "plan_failure_id": result.id,
        "candidate_failure_id": failure.id, "candidate_event_id": bound["candidate_event_id"],
        "candidate_ref": bound["candidate_ref"], "source_commit": p["source_commit"],
        "task_map_generation": p["task_map_generation"], "plan_artifact_package_digest": p["plan_artifact_package_digest"],
        "recovery_case_id": recommendation.payload["recovery_case_id"], "attempt": attempt,
        "previous_task_ids": p["task_ids"], "required_task_ids": sorted(required), "task_ids": choices,
        "path_owners": owners, "unassigned_paths": sorted(paths - owners.keys()),
        "gates": associated, "blocker": blocker, "reason": str(result.payload.get("reason") or "")[:500],
        "blocking_event_ids": [x["event_id"] for x in remaining] if blocker == "human_decision_pending" else [],
        "findings": [{"finding_id": row["finding_id"], "classification": row["disposition"]["classification"],
                      "task_ids": options.get(row["finding_id"], {}).get("task_ids", [])} for row in rows],
    }
    return RecoveryPlan({**review, "plan_id": digest(review)}, marker, options, gates)
