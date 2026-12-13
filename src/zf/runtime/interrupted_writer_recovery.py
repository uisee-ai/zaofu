"""Fence a stopped Writer from ordinary dispatch and replay its exact child once."""
from __future__ import annotations

from zf.core.events.model import ZfEvent
from zf.runtime.run_admission import run_dispatch_block_reason, task_workflow_run_id
from zf.runtime.workflow_operation import reduce_workflow_operations

_STOP_REASONS = {
    "graceful_stop_inflight_cleanup": "graceful_stop",
    "zf_start_boot_reconcile": "zf_start_boot_reconcile",
}


def validate_writer_retry(runtime, manifest, child, dispatch: ZfEvent, operation: dict) -> None:
    """Validate the immutable parent before releasing its slot or touching its worktree."""
    from zf.runtime.reader_replan_feedback import _fresh_retry_repair_inputs
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    parent = dispatch.payload
    request = hydrate_sidecar_ref(runtime.state_dir, operation["request_ref"]).payload
    frozen = request["request"]
    if (operation.get("operation_type") != "fanout_writer_child"
            or request.get("operation_type") != "fanout_writer_child"
            or not parent.get("request_hash") or operation.get("request_hash") != parent["request_hash"]
            or child.get("request_hash") != parent["request_hash"]
            or child.get("run_id") != parent.get("dispatch_id")
            or operation.get("dispatch_id") != parent.get("dispatch_id")
            or any(not parent.get(k) or operation.get(k) != parent[k]
                   or child.get(k) != parent[k] or request.get(k) != parent[k]
                   for k in ("operation_id", "workflow_run_id", "task_id", "role_instance"))):
        raise ValueError("writer retry parent identity mismatch")
    candidate = {**(child.get("payload") or {}), **child, "fanout_id": manifest["fanout_id"],
                 "stage_id": manifest["stage_id"]}
    if any(candidate.get(k) != parent.get(k) or frozen.get(k) != parent.get(k)
           for k in ("fanout_id", "stage_id", "child_id", "task_map_generation",
                     "contract_snapshot_digest", "required_reads")):
        raise ValueError("writer retry child or frozen inputs changed")
    candidate["retry_of_operation_id"] = parent["operation_id"]
    candidate["handoff_authority_contract"] = {"operation_type": "fanout_writer_child"}
    trigger = candidate.get("trigger_payload") or {}
    fields = {key: candidate.get(key) or trigger.get(key) for key in (
        "rework_feedback", "operator_feedback", "repair_reason", "repaired_failure_event_id",
    )}
    _fresh_retry_repair_inputs(
        runtime.state_dir, candidate, fields=fields,
        workflow_run_id=parent["workflow_run_id"], task_id=parent["task_id"],
    )


def _resume(runtime, task, events, manifest, dispatch, requeue, op) -> str:
    from zf.runtime.recovery_authorization import current_run_grant
    from zf.runtime.task_attempt_operation_settlement import settle_terminal_operation_attempt
    from zf.runtime.run_continuation import bind_action_dependencies, blocking_decisions_for_action
    from zf.runtime.run_manager import _pending_human_decisions
    from zf.runtime.run_scope import events_for_run

    p = dispatch.payload
    role = p.get("role_instance")
    run = p.get("workflow_run_id")
    if not manifest:
        return "writer_fanout_manifest_unavailable"
    child = runtime._fanout_child(manifest, p.get("child_id"))
    if (not child or child.get("status") != "dispatched" or task.active_dispatch_id
            or task.assigned_to or not run or task_workflow_run_id(task, events=events) != run
            or requeue.payload.get("from_assignee") != role
            or not p.get("dispatch_id") or p["dispatch_id"] != requeue.payload.get("from_dispatch_id")):
        return "writer_requeue_identity_mismatch"
    later = events[events.index(dispatch) + 1:]
    if any(e.type in {"task.dispatched", "dev.build.done", "task.ref.updated", "fanout.child.dispatched"}
           and (e.task_id or e.payload.get("task_id")) == task.id for e in later):
        return "writer_has_later_work"
    stopped = next((e for e in later if e.id == op.get("last_event_id")), None)
    if (op.get("status") != "suspended" or not op.get("request_ref") or not stopped
            or stopped.type != "workflow.operation.interrupted" or stopped.actor != "zf-cli"
            or stopped.origin != "kernel" or stopped.payload.get("reason") != _STOP_REASONS[requeue.payload["source"]]
            or stopped.payload.get("source_attempt_id") != p["dispatch_id"]
            or any(stopped.payload.get(k) != p.get(k)
                   for k in ("operation_id", "request_hash", "workflow_run_id", "task_id"))):
        return "writer_interruption_not_verified"
    blocker = run_dispatch_block_reason(runtime, run_id=run)
    if blocker or runtime._dispatch_globally_paused():
        return blocker or "dispatch_paused"
    scope = bind_action_dependencies([{"action": "rerun_fanout_child", **op}], runtime.task_store.list_all())[0]
    pending = _pending_human_decisions(events_for_run(events, run_id=run) or events)
    if blocking_decisions_for_action(pending, scope, events=events):
        return "writer_recovery_requires_owner_decision"
    grant, error = current_run_grant(runtime.config, events, run)
    if grant or error:
        return error or "writer_recovery_requires_owner_decision"
    # Match the bounded lost-dispatch recovery allowance. A failed attempt to
    # replace this slot also consumes it, even if transport never acknowledged.
    limit = max(1, int((manifest.get("aggregate_config") or {}).get("max_retries") or 0))
    if (int(p.get("attempt") or 1) > limit
            or any(e.type == "fanout.child.dispatch_lost" and e.payload.get("run_id") == p["dispatch_id"]
                   for e in later)):
        return "writer_recovery_exhausted"
    state = runtime._last_worker_state.get(role, "idle")
    if (state not in {"idle", "busy"} or role in runtime._hard_cap_exceeded
            or (state == "busy" and runtime._last_worker_task_id.get(role) != task.id)
            or runtime._fanout_role_has_active_provider_turn(role)):
        return "writer_role_unavailable"
    settle_terminal_operation_attempt(runtime, stopped)
    decision = runtime._rerun_fanout_child(p["fanout_id"], p["child_id"], stop_event=stopped)
    return "" if decision.action == "rerun_fanout_child" else decision.reason


def ordinary_dispatch_candidates(runtime, candidates: list, events: list[ZfEvent]) -> list:
    """Claim only shutdown requeues owned by a live scoped fanout, before generic dispatch."""
    if not candidates:
        return candidates
    ids = {task.id for task in candidates}
    dispatched, requeued = {}, {}
    for event in events:
        if event.type not in {"fanout.child.dispatched", "task.requeued"}:
            continue
        if event.actor != "zf-cli" or (event.type == "fanout.child.dispatched" and event.origin != "kernel"):
            continue
        task_id = event.task_id or event.payload.get("task_id")
        if task_id in ids:
            if event.type == "task.requeued":
                requeued[task_id] = event
            else:
                dispatched[task_id] = event
                requeued.pop(task_id, None)
    if not requeued or not dispatched:
        return candidates
    operations = reduce_workflow_operations(events)
    terminal = {"completed", "cancelled", "timed_out", "failed"}
    reserved = set()
    for task in candidates:
        old, stop = dispatched.get(task.id), requeued.get(task.id)
        if not old or not stop or stop.payload.get("source") not in _STOP_REASONS:
            continue
        p = old.payload
        manifest = runtime._fanout_manifest(p.get("fanout_id"))
        operation = operations.get(p.get("operation_id"), {})
        if manifest:
            if (manifest.get("topology") != "fanout_writer_scoped" or manifest.get("status") in terminal
                    or (manifest.get("aggregate") or {}).get("status") in terminal):
                continue
        elif operation.get("operation_type") != "fanout_writer_child":
            continue
        reserved.add(task.id)
        reason = _resume(runtime, task, events, manifest, old, stop, operation)
        if not reason or any(e.type == "dispatch.blocked" and e.causation_id == stop.id
                             and e.payload.get("reason") == reason for e in events):
            continue
        runtime.event_writer.append(ZfEvent(
            type="dispatch.blocked", actor="zf-cli", task_id=task.id, causation_id=stop.id,
            correlation_id=old.correlation_id,
            payload={**{k: p.get(k) for k in ("workflow_run_id", "fanout_id", "child_id",
                                             "operation_id", "dispatch_id", "role_instance")},
                     "reason": reason, "source": "interrupted_writer_recovery", "owner": "operator",
                     "recommended_action": "Verify the original task ref and Writer inputs before rerun_fanout_child."},
        ))
    return [task for task in candidates if task.id not in reserved]
