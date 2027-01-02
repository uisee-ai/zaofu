"""Read-only operator context for current workflow holds. Never issue approval tokens."""

from __future__ import annotations

from typing import Any

from zf.core.events import ZfEvent
from zf.core.security.redaction import redact_text
from zf.runtime.plan_coverage_notice import coverage_reason
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.task_pipeline_contexts import admitted_workflow_versions


def run_of(event: ZfEvent) -> str:
    p = event.payload
    return str(p.get("workflow_run_id") or p.get("run_id") or event.correlation_id or "")


def _message(value: object) -> str:
    return redact_text(str(value or ""))[:600]


# The Inbox index and in-memory cards must invalidate the same held judgment.
JUDGE_WAIT_EVENTS = {
    "goal.closure.synthesized", "goal.closure.superseded", "goal.closure.blocked",
    "goal.closure.rejected", "flow.goal.closed", "task_map.ready", "candidate.ready",
    "task.pipeline.generation.admitted", "plan.artifact_package.admitted",
}


def _judge_waits(events: list[ZfEvent], run_id: str, admission) -> list[dict[str, Any]]:
    """Show only human review notices bound to the currently held kernel judgment."""
    requests: dict[str, str] = {}
    holds: dict[str, ZfEvent] = {}
    waiting: dict[str, dict[str, Any]] = {}
    for event in events:
        if event.origin != "kernel":
            continue
        run = run_of(event)
        if not run or (run_id and run != run_id):
            continue
        body = event.payload
        if event.type == "workflow.invoke.accepted":
            requests[run] = str(body.get("request_id") or "")
        elif event.type in JUDGE_WAIT_EVENTS:
            holds.pop(run, None)
            waiting.pop(run, None)
            if (event.type == "goal.closure.blocked" and requests.get(run)
                    and event.actor == "zf-cli" and body.get("recommended_action") == "human"):
                holds[run] = event
        elif event.type == "runtime.attention.needed" and run in holds:
            hold = holds[run]
            entry = admission.runs.get(run)
            if (not entry or entry.status not in {"running", "paused"}
                    or event.causation_id != hold.id or event.actor != "zf-cli"
                    or body.get("failure_class") != "goal_closure_blocked"
                    or body.get("human_action_required") is not True
                    or body.get("owner_route") != "run_manager"
                    or any(not body.get(k) or body[k] != hold.payload.get(k)
                           for k in ("target_commit", "task_map_generation", "workflow_run_id"))):
                continue
            waiting[run] = {
                "run_id": run, "request_id": requests[run], "event_id": event.id,
                "task_id": str(hold.payload.get("pdd_id") or hold.task_id or ""),
                "owner": "run_manager", "scope": "verification", "created_at": event.ts,
                "reason": _message(hold.payload.get("summary") or hold.payload.get("reason")),
                "next_step": "inspect_evidence",
            }
    return list(waiting.values())


def owner_waits(events: list[ZfEvent], *, run_id: str = "", admission=None) -> list[dict[str, Any]]:
    """Resolve pending decisions to accepted requests, excluding unrelated and terminal runs."""
    from zf.runtime.run_manager import _blocking_human_decisions

    from zf.runtime.provider_gate_projection import provider_waits

    human = any(e.type == "human.escalate" and (not run_id or run_of(e) == run_id) for e in events)
    provider = any(e.type == "provider.failure.detected" and (not run_id or run_of(e) == run_id) for e in events)
    judge = any(e.type == "runtime.attention.needed" and e.payload.get("human_action_required") is True
                and (not run_id or run_of(e) == run_id) for e in events)
    if not human and not provider and not judge:
        return []
    admission = admission or build_run_admission_projection(events)
    result = provider_waits(events, run_id, admission) if provider else []
    if judge:
        result.extend(_judge_waits(events, run_id, admission))
    if not human:
        return result
    pending = {row["event_id"]: row for row in _blocking_human_decisions(events)}
    accepted = {}
    rejected = {}
    failures = {}
    decisions = {}
    notices = []
    for event in events:
        if event.origin not in {"kernel", ""}:
            continue
        run = run_of(event)
        if not run or (run_id and run_id != run):
            continue
        p = event.payload
        if event.type == "workflow.invoke.accepted" and event.origin == "kernel":
            accepted[run] = event
        elif (event.type == "prd.plan.failed" and event.origin == "kernel"
              and p.get("status") == "failed" and p.get("failure_kind") == "infra"
              and (p.get("resume_scope") in ("candidate_diagnosis_only", "failed_children_only") or coverage_reason(p))):
            failures[run, event.id] = event
        elif (event.type == "orchestrator.semantic.decision.admitted" and event.origin == "kernel"
              and event.causation_id and p.get("decision") == "escalate" and p.get("status") == "admitted"):
            decisions[run, event.causation_id] = _message(p.get("summary"))
        elif event.type == "plan.rejected" and event.actor == "operator":
            rejected[run] = event
        elif event.type in {"plan.approved", "plan.approval.requested"}:
            rejected.pop(run, None)
        elif (event.id in pending and event.type == "human.escalate"
              and event.actor in {"orchestrator", "run-manager", "zf-cli"} and run in accepted):
            # Resolve only preceding evidence on the same causal chain. The
            # submitted role output alone is never an admitted explanation.
            key = (run, event.causation_id)
            detail = decisions.get(key, "") if event.actor == "zf-cli" else ""
            failure = failures.get(key)
            evidence = False
            if (failure and event.task_id and failure.payload.get("pdd_id") == event.task_id
                    and p.get("source_event_id") == failure.id):
                evidence = failure.payload.get("resume_scope") == "candidate_diagnosis_only"
                findings = failure.payload.get("findings")
                detail = _message(coverage_reason(failure.payload))
                if not detail and isinstance(findings, list) and findings and isinstance(findings[0], dict):
                    detail = _message(findings[0].get("message"))
            notices.append((run, event, detail, evidence))
    for run, event, detail, evidence in notices:
        entry = admission.runs.get(run)
        if not entry or entry.status not in {"running", "paused"}:
            continue
        source = accepted[run]
        gate = pending[event.id]
        p = event.payload
        scope = gate["blocking_scope"]
        role = "run_manager" if scope == "verification" or event.actor == "run-manager" else "workflow_owner"
        # Only the dedicated review endpoint can decide whether a bound action is safe.
        item = {
            "run_id": run, "request_id": str(source.payload.get("request_id") or ""),
            "event_id": event.id, "task_id": str(gate.get("task_id") or source.task_id or ""),
            "owner": role, "scope": scope, "created_at": event.ts,
            "reason": detail or _message(gate["question"] or gate["reason"]),
            "resume_condition": _message(p.get("resume_condition")),
            "next_step": ("inspect_evidence" if scope == "verification" or evidence else
                          "review_request" if gate.get("explicit_decision_token") else "review_blocker"),
        }
        if run in rejected:
            decision = rejected[run]
            item.update(reject_reason=_message(decision.payload.get("reason")), rejection_id=decision.id)
        result.append(item)
    return result


def discovery_wait(events: list[ZfEvent], run: str, task: str, pending_ids: set[str]) -> bool:
    """Protect the failed child of the current discovery fanout, never an entire run."""
    generation = admitted_workflow_versions(events).get(run)
    if not generation or not pending_ids:
        return False
    scoped = [e for e in events if e.origin in {"kernel", ""} and run_of(e) == run]
    by_id = {e.id: e for e in scoped}
    positions = {e.id: idx for idx, e in enumerate(scoped)}
    for i in range(len(scoped) - 1, -1, -1):
        gate = scoped[i]
        if gate.type != "human.escalate" or gate.actor != "orchestrator" or gate.id not in pending_ids:
            continue
        failure = by_id.get(gate.causation_id)
        if (not failure or failure.type != "flow.discovery.failed" or failure.origin != "kernel"
                or failure.id != gate.payload.get("source_event_id")
                or failure.payload.get("status") != "failed"
                or not gate.task_id or failure.payload.get("pdd_id") != gate.task_id
                or failure.payload.get("task_map_generation") != generation):
            continue
        fanout = failure.payload.get("fanout_id")
        aggregate = by_id.get(failure.causation_id)
        if (not fanout or not aggregate or aggregate.origin != "kernel"
                or not positions[aggregate.id] < positions[failure.id] < i
                or aggregate.type != "fanout.aggregate.completed" or aggregate.payload.get("status") != "failed"
                or not all(aggregate.payload.get(k) == failure.payload.get(k)
                           for k in ("fanout_id", "task_map_generation", "stage_id", "pdd_id"))):
            continue
        operations = {e.payload["operation_id"] for e in scoped[:positions[aggregate.id]]
                      if e.type == "fanout.child.dispatched" and e.payload.get("stage_id") == failure.payload.get("stage_id")
                      and e.origin == "kernel" and e.payload.get("operation_id")
                      and (e.task_id or e.payload.get("task_id")) == task
                      and e.payload.get("fanout_id") == fanout and e.payload.get("task_map_generation") == generation}
        if not operations:
            continue
        for e in reversed(scoped):
            if e.type in {"flow.discovery.passed", "flow.discovery.requested", "task_map.admitted"}:
                return False
            if (e.task_id or e.payload.get("task_id")) != task or e.origin != "kernel":
                continue
            if e.type in {"task.dispatched", "task.pipeline.stage.dispatched", "task.attempt.started",
                          "task.attempt.completed", "task.attempt.failed", "fanout.child.dispatched"}:
                return (e.type == "task.attempt.failed" and e.payload.get("operation_id") in operations
                        and positions[e.id] < i)
    return False
