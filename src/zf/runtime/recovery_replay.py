"""Reconcile incomplete recovery receipts under the Run Manager tick lease."""

from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from zf.core.events import ZfEvent
from zf.runtime.pause_lifecycle import is_dispatch_paused
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.task_pipeline_contexts import admitted_workflow_versions, superseded_workflow_version
from zf.runtime.terminal_events import latest_quiescent_run_terminal
from zf.runtime.worker_recovery_effect import worker_recovery_effect_contract

_PREFIX = "run.manager.action."
_EVENT_ONLY = {"worker-lifecycle-recover", "semantic-replan-request"}


def record_effect(writer, verification: ZfEvent) -> None:
    """A verification receipt identifies one effect, even across reused checkpoints."""
    body = verification.payload
    expected = body.get("effect_expected_events") or []
    sequence = body.get("effect_required_sequence") or []
    if not expected and not sequence:
        return
    from zf.runtime.run_manager import _action_payload

    writer.emit(
        _PREFIX + "effect.pending", actor="run-manager", causation_id=verification.id,
        correlation_id=body.get("workflow_run_id") or body.get("trace_id") or None,
        payload={
            "schema_version": "run-manager.action.effect.v1", **_action_payload(body),
            "effect_id": "action-effect-" + sha256(verification.id.encode()).hexdigest()[:32],
            "receipt_verification_event_id": verification.id,
            "expected_event_types": expected, "failure_event_types": body.get("effect_failure_events") or [],
            "required_sequence": sequence, "status": "pending",
        },
    )


def _matches(plan: ZfEvent, request: ZfEvent) -> bool:
    action, payload = plan.payload, request.payload
    if (request.actor != "run-manager" or not action.get("checkpoint_id")
            or any((action.get(k) or "") != (payload.get(k) or "")
                   for k in ("checkpoint_id", "workflow_run_id", "task_id"))):
        return False
    if action["action"] == "worker-lifecycle-recover":
        return (request.type == "worker.respawn.requested" and bool(action.get("instance_id"))
                and payload.get("instance_id") == action["instance_id"])
    return (request.type in (action.get("expected_downstream_events") or [])
            and payload.get("schema_version") == "semantic-replan-request.v1"
            and payload.get("source") == "run_manager_semantic_replan"
            and bool(action.get("request_id")) and payload.get("request_id") == action["request_id"]
            and payload.get("task_map_ref") == action.get("task_map_ref"))


def _recover_request(writer, plan, children, outcome):
    """Only these actuators have a single durable event as their entire side effect."""
    action = plan.payload
    requests = [e for e in children if not e.type.startswith(_PREFIX)]
    if not requests and outcome is None:
        # No request crossed the ledger boundary. Return the case to normal
        # policy, including all preconditions, approval gates and attempt caps.
        writer.emit(_PREFIX + "verify.failed", actor="run-manager", causation_id=plan.id,
                    payload={**action, "schema_version": "run-manager.action.verify.v1",
                             "status": "failed", "reason": "interrupted before durable request",
                             "observed_event_types": [], "replayed_plan_event_id": plan.id})
        return None
    if len(requests) != 1 or not _matches(plan, requests[0]):
        return None
    request, = requests
    if outcome and outcome.payload.get("event_id") != request.id:
        return None
    if outcome is None:
        outcome = writer.emit(_PREFIX + "applied", actor="run-manager", causation_id=plan.id,
            payload={**action, "status": "applied", "event_id": request.id, "emitted_event_ids": [request.id],
                     "replayed_plan_event_id": plan.id})
    contract = (worker_recovery_effect_contract(action) if action["action"] == "worker-lifecycle-recover"
                else {"effect_expected_events": ["task_map.ready", "flow.discovery.completed"],
                      "effect_failure_events": ["flow.discovery.failed", "task_map.amend.failed"]})
    return outcome, {**action, **contract, "effect_request_event_id": request.id}, [request.id]


def reconcile_recovery_receipts(state_dir: Path, writer, config, events: list[ZfEvent], action_filter) -> bool:
    """Replay acknowledgements only. Never repeat a controlled action or provider call."""
    from zf.runtime.run_manager import _post_verify_action

    if is_dispatch_paused(state_dir, events=events):
        return False
    plans = {}
    children = defaultdict(list)
    latest = {}
    tracked = set()
    for event in events:
        if event.origin != "kernel":
            continue
        body = event.payload
        if event.causation_id in tracked:
            children[event.causation_id].append(event)
        if event.type.startswith(_PREFIX):
            tracked.add(event.id)
        if event.actor == "run-manager" and event.type == _PREFIX + "planned" and body.get("recovery_case_id"):
            key = body["recovery_case_id"]
            plans[key] = event
        if event.type.startswith(_PREFIX) and body.get("recovery_case_id"):
            latest[body["recovery_case_id"]] = event
    incomplete = {_PREFIX + k for k in ("planned", "applied", "verify.passed")}
    plans = {case: plan for case, plan in plans.items() if latest[case].type in incomplete}
    if not plans:
        return False
    generations = admitted_workflow_versions(events)
    entries = build_run_admission_projection(events).runs
    changed = False
    for case, plan in plans.items():
        p = plan.payload
        name, run = p.get("action"), p.get("workflow_run_id") or ""
        if (action_filter is not None and name not in action_filter
                or run in entries and entries[run].status != "running"
                or superseded_workflow_version(generations, p)
                or latest_quiescent_run_terminal(events, run_id=run) is not None):
            continue
        outcomes = [e for e in children[plan.id] if e.type == _PREFIX + "applied"]
        if len(outcomes) > 1:
            continue
        outcome = outcomes[0] if outcomes else None
        if outcome and any(outcome.payload.get(k) != p.get(k) for k in (
                "workflow_run_id", "task_id", "checkpoint_id", "recovery_case_id", "action", "task_map_generation")):
            continue
        last = latest[case]
        if last.type == _PREFIX + "verify.passed":
            if (outcome and last.actor == "run-manager" and last.causation_id == outcome.id
                    and (last.payload.get("effect_expected_events") or last.payload.get("effect_required_sequence"))
                    and not any(e.type == _PREFIX + "effect.pending" for e in children[last.id])):
                record_effect(writer, last)
                changed = True
            continue
        if name in _EVENT_ONLY:
            recovered = _recover_request(writer, plan, children[plan.id], outcome)
            if recovered is None:
                changed |= not children[plan.id]
                continue
            outcome, action, ids = recovered
        elif outcome:
            # Generic actuators can prove a write through a controlled action
            # receipt. Never infer success from a matching event type alone.
            action = outcome.payload
            result = action.get("controlled_action_result") or {}
            ids = [action.get("event_id"), *result.get("emitted_event_ids", [])]
            receipts = [e for e in children[plan.id] if e.id in ids and not e.type.startswith(_PREFIX)]
            ids = [e.id for e in receipts if e.type in (action.get("expected_downstream_events") or [])]
            if not result.get("ok") or not ids:
                continue
        else:
            continue
        _post_verify_action(writer, action, {"ok": True, "emitted_event_ids": ids},
                            causation_id=outcome.id, state_dir=state_dir, config=config)
        changed = True
    return changed
