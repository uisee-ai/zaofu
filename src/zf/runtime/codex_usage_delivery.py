"""Corroborate registered Codex usage with the exact input of a running operation."""
from __future__ import annotations

import hashlib
from pathlib import Path

from yaml import YAMLError

from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.task_attempt_liveness import iso_epoch


def _matches(digest: str, prompt: str) -> bool:
    return digest == hashlib.sha256(prompt.encode()).hexdigest()


def _fanout_prompt(role: str, dispatch) -> str:
    from zf.runtime.injection import build_task_prompt

    path = dispatch.payload["briefing_path"]
    kind = "fanout_child" if dispatch.type == "fanout.child.dispatched" else "fanout_synth"
    return build_task_prompt(role, Path(path), kind)


def _sent_prompt(events, dispatch, operation, started, digest: str) -> bool:
    """Check the current physical delivery, including any extra retry instructions."""
    role = operation["role_instance"]
    kind = {"fanout_reader_child": "fanout.child.dispatched", "fanout_writer_child": "fanout.child.dispatched",
            "fanout_synth": "fanout.synth.dispatched"}.get(operation.get("operation_type"))
    task = operation.get("task_id")
    if (dispatch.type != kind or not task
            or any(value and value != task for value in (dispatch.task_id, dispatch.payload.get("task_id")))):
        return False
    sent = next((e for e in reversed(events) if e.origin == "kernel" and e.actor == "orchestrator"
                 and e.type == "task.attempt.sent" and e.payload.get("operation_id") == operation["operation_id"]
                 and e.payload.get("dispatch_id") == operation["dispatch_id"]), None)
    if not sent or not 0 < iso_epoch(sent.ts) <= iso_epoch(dispatch.ts):
        return False
    p = sent.payload
    if (p.get("task_id") != task or p.get("role_instance") != role or not p.get("attempt_id")
            or not p.get("lease_id") or p.get("run_id") != operation["workflow_run_id"]):
        return False
    claim = next((e for e in reversed(events) if e.type == "task.attempt.delivery_claimed"
                  and e.origin == "kernel" and e.actor == "orchestrator"
                  and e.payload.get("attempt_id") == p["attempt_id"]), None)
    if (not claim or not 0 < iso_epoch(claim.ts) <= started
            or any(claim.payload.get(k) != p[k] for k in ("task_id", "operation_id", "dispatch_id", "run_id", "lease_id"))):
        return False
    if "delivery_prompt_sha256" in p:
        return digest == p["delivery_prompt_sha256"]
    # Older ledgers recorded only the exact briefing path. No prefix matches.
    return _matches(digest, _fanout_prompt(role, dispatch))


def matches_registered_delivery(events, usage, dispatch, hook, row: dict, operations: dict) -> bool:
    """An exclusive physical send can start a native turn before send_task returns."""
    operation = operations[row["operation_id"]]
    sample = usage.registered_prompt
    path = dispatch.payload.get("briefing_path")
    if not sample or not path or path != row.get("briefing_ref"):
        return False
    turn, started, digest = sample
    session = usage.provider_session_id
    role = row["instance_id"]
    if any(op["operation_id"] != row["operation_id"] and op.get("status") == "running"
           and op.get("provider_session_id") == session for op in operations.values()):
        return False
    if not (0 < iso_epoch(row.get("delivery_claimed_at", "")) <= started
            <= iso_epoch(usage.timestamp) and 0 < iso_epoch(dispatch.ts) <= iso_epoch(usage.timestamp)):
        return False
    if not _sent_prompt(events, dispatch, operation, started, digest):
        return False
    if (hook and hook.causation_id != dispatch.id and hook.payload.get("session_id") != session
            and 0 < iso_epoch(hook.ts) < iso_epoch(row["delivery_claimed_at"])):
        hook = None
    if not hook and usage.registered_first_turn != (turn, started):
        return False
    if hook:
        if (hook.payload.get("session_id") != session or hook.payload.get("turn_id") != turn
                or not started <= iso_epoch(hook.ts) <= iso_epoch(usage.timestamp)
                or hook.causation_id not in (None, "", dispatch.id)
                or hook.payload.get("submitted_prompt_sha256", digest) != digest):
            return False
    previous = operation.get("provider_session_id")
    if not previous or previous == session:
        return True
    # Context delivery may have pinned the old session before the kernel
    # recycled it. A different session requires the exact rotation receipt.
    rotation = next((e for e in reversed(events) if e.type == "worker.recycled" and e.actor == role), None)
    if not rotation or not 0 < iso_epoch(rotation.ts) <= started:
        return False
    p = rotation.payload
    return (p.get("session_strategy") == "reader_task_boundary_clear_codex"
            and p.get("old_session") == previous and p.get("new_session") in ("", session)
            and p.get("instance_id") == role and p.get("task_id") == row.get("task_id")
            and p.get("trace_id") == row.get("run_id") and p.get("dispatch_id") == row.get("dispatch_id"))


def matches_resident_delivery(state: Path, events, usage, role: str, operation: dict) -> bool:
    """Require an exact kernel hook in addition to the native input for resident calls."""
    sample = getattr(usage, "registered_prompt", None)
    if not sample or operation.get("provider_session_id") or operation.get("role_instance") != role:
        return False
    turn, started, digest = sample
    session = usage.provider_session_id
    hook = next((e for e in reversed(events) if e.origin == "kernel"
                 and e.type == "codex.hook.user_prompt_submit" and e.actor == role), None)
    if (not hook or hook.payload.get("session_id") != session or hook.payload.get("turn_id") != turn
            or hook.payload.get("submitted_prompt_sha256") != digest
            or not started <= iso_epoch(hook.ts) <= iso_epoch(usage.timestamp)):
        return False
    try:
        registry = RoleSessionRegistry(state / "role_sessions.yaml", project_root=str(state.parent))
    except (OSError, ValueError, YAMLError):
        return False
    if str(registry.get(role) or "") != session:
        return False
    if operation.get("operation_type") == "orchestrator_agent_semantic":
        from zf.runtime.orchestrator_agent_transport import checkpoint_prompt

        path = state / "briefings" / f"orchestrator-{operation['operation_id']}.md"
        latest = next((e for e in reversed(events) if e.origin == "kernel"
                       and e.type in {"workflow.operation.started", "workflow.operation.retry_started"}
                       and e.payload.get("operation_id") == operation["operation_id"]), None)
        if (not latest or not 0 < iso_epoch(latest.ts) <= started
                or latest.payload.get("workflow_run_id") != operation["workflow_run_id"]
                or latest.payload.get("dispatch_id") != operation.get("dispatch_id")):
            return False
        trigger = next((e for e in reversed(events) if e.origin == "kernel" and e.id == latest.causation_id), None)
        resume = bool(trigger and trigger.payload.get("checkpoint_dispatch_retry_attempt")
                      and trigger.payload.get("missing_result_turn_event_id"))
        return _matches(digest, checkpoint_prompt(path, resume=resume))
    dispatch = next((e for e in reversed(events) if e.origin == "kernel"
                     and e.type in {"fanout.child.dispatched", "fanout.synth.dispatched"}
                     and e.payload.get("role_instance") == role), None)
    if not dispatch or not dispatch.payload.get("briefing_path"):
        return False
    p = dispatch.payload
    return (hook.causation_id in (None, "", dispatch.id)
            and p.get("workflow_run_id") == operation["workflow_run_id"]
            and p.get("operation_id") == operation["operation_id"]
            and (p.get("dispatch_id") or p.get("run_id")) == operation.get("dispatch_id")
            and 0 < iso_epoch(dispatch.ts) <= iso_epoch(hook.ts)
            and _sent_prompt(events, dispatch, operation, started, digest))
