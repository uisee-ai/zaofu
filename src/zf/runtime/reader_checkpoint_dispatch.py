"""Consume a native stop/resume admission before ordinary transport recovery."""
from pathlib import Path
from typing import Any, Mapping, Sequence

from zf.core.events.model import ZfEvent
from zf.core.state.task_attempts import task_attempt_id
from zf.runtime.provider_dispatch_wait import latest_reader_gate
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_operation import operation_request_hash, reduce_workflow_operations


def pending_reader_restart(state_dir: Path, events: Sequence[ZfEvent],
                           operation: Mapping[str, Any], dispatch: ZfEvent) -> ZfEvent | None:
    data = dispatch.payload
    call = data.get("payload") or {}
    if (dispatch.origin != "kernel" or data.get("role_instance") != operation.get("role_instance")
            or any(call.get(k) != operation.get(field) for k, field in (
                ("operation_id", "operation_id"), ("request_hash", "request_hash"),
                ("attempt_id", "active_attempt_id"), ("workflow_run_id", "workflow_run_id")))):
        return None
    return _restart_decision(state_dir, events, operation, data)


def initial_reader_transport(
    runtime: Any, call: Any, dispatch_id: str, cause: str, *, fanout_id: str, child_id: str,
) -> tuple[str, str] | None:
    """A stop can retire an unsent lease before the first child dispatch exists."""
    if not call or not call.task_id or call.ensure_status not in {"requested", "running"}:
        return dispatch_id, cause
    from zf.runtime.task_attempt_runtime import task_attempt_store

    row = task_attempt_store(runtime).get(task_attempt_id(call.workflow_run_id, call.task_id, dispatch_id))
    if not row or row["status"] != "superseded" or not row.get("unsent_external_gate"):
        return dispatch_id, cause
    events = runtime.event_log.read_all()
    op = reduce_workflow_operations(events).get(call.operation_id, {})
    if (row.get("sent_at") or row.get("delivery_claimed_at")
            or row.get("operation_id") != call.operation_id or row.get("instance_id") != call.role_instance
            or op.get("request_hash") != call.request_hash or op.get("active_attempt_id") != call.attempt_id
            or op.get("workflow_run_id") != call.workflow_run_id or op.get("role_instance") != call.role_instance
            or op.get("task_id") != call.task_id or op.get("status") != call.ensure_status):
        return None
    # On replay after a successful send, let the receipt check use the new transport.
    if op.get("status") == "running" and op.get("dispatch_id"):
        return op["dispatch_id"], cause
    stopped = next((e for e in events if e.id == row.get("terminal_event_id")), None)
    if (not stopped or stopped.type != "workflow.operation.interrupted" or stopped.origin != "kernel"
            or stopped.payload.get("source_attempt_id") != dispatch_id
            or stopped.payload.get("operation_id") != call.operation_id
            or stopped.payload.get("request_hash") != call.request_hash):
        return None
    gate = latest_reader_gate(events, fanout_id=fanout_id, child_id=child_id, dispatch_id=dispatch_id)
    if (not gate or gate.causation_id != cause or gate.payload.get("input_not_sent") is not True
            or gate.payload.get("role_instance") != call.role_instance
            or gate.payload.get("reason") != row["unsent_external_gate"]):
        return None
    decision = _restart_decision(runtime.state_dir, events, op, gate.payload)
    if not decision or not events.index(gate) < events.index(stopped) < events.index(decision):
        return None
    return f"{dispatch_id}-resume-{decision.id}", decision.id


def _restart_decision(state_dir: Path, events: Sequence[ZfEvent],
                      operation: Mapping[str, Any], data: Mapping[str, Any]) -> ZfEvent | None:
    if (operation.get("status") != "requested"
            or operation.get("operation_type") != "fanout_reader_child"):
        return None
    admission = next((e for e in events if e.id == operation.get("last_event_id")), None)
    if (admission is None or admission.origin != "kernel"
            or admission.type != "workflow.operation.redrive_admitted"
            or admission.payload.get("recovery_decision_owner") != "kernel_replay"
            or admission.payload.get("source_attempt_id") != operation.get("active_attempt_id")
            or any(admission.payload.get(k) != operation.get(k) for k in (
                "operation_id", "request_hash", "workflow_run_id", "task_id"))):
        return None
    decision = next((e for e in events if e.id == admission.payload.get("recovery_decision_event_id")), None)
    # The kernel admission supplies authority; legacy CLI planned events have
    # an empty origin, but must still be the exact bound mechanical checkpoint.
    if (decision is None or decision.origin not in {"", "kernel"} or decision.actor != "zf-cli"
            or decision.type != "workflow.resume.planned"
            or decision.payload.get("safe_resume_action") != "redrive_interrupted_reader_operation"
            or decision.payload.get("checkpoint_kind") != "workflow_operation"
            or any(decision.payload.get(k) != operation.get(k) for k in (
                "operation_id", "request_hash", "workflow_run_id", "task_id"))):
        return None
    try:
        body = hydrate_sidecar_ref(state_dir, operation.get("request_ref") or {}).payload
        request = body["request"]
        if (operation_request_hash(body) != operation.get("request_hash")
                or request.get("fanout_id") != data.get("fanout_id")
                or request.get("child_id") != data.get("child_id")):
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return decision
