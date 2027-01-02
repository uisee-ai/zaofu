"""Transport edge for one durable Orchestrator Agent operation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from zf.core.events.model import ZfEvent
from zf.core.workflow.flow_metadata import flow_metadata_for
from zf.runtime.cli_command import zf_cli_cmd
from zf.runtime.orchestrator_agent_briefing import (
    build_orchestrator_agent_operation_briefing,
)
from zf.runtime.orchestrator_agent_operations import (
    activate_orchestrator_agent_operation,
    fail_orchestrator_agent_operation,
    interrupt_orchestrator_agent_operation,
    prepared_operation_from_checkpoint_event,
    retry_orchestrator_agent_operation,
    workflow_operation_service,
)
from zf.runtime.orchestrator_agent_recovery import (
    request_orchestrator_agent_checkpoint_respawn,
)
from zf.runtime.orchestrator_agent_role import (
    configured_orchestrator_role,
    orchestrator_instance_id,
)
from zf.runtime.transport import transport_error_diagnostics
from zf.runtime.workflow_operation import reduce_workflow_operations


def checkpoint_prompt(briefing_path: Path, *, resume: bool = False) -> str:
    """Render the same exact locator for dispatch and accounting verification."""
    prompt = (
        "Execute the typed Orchestrator Agent semantic checkpoint in "
        f"{briefing_path}. Read every required source and submit exactly "
        "one typed result; do not mutate canonical runtime state."
    )
    if resume:
        prompt += (
            " Resume the same checkpoint after the prior turn ended without a typed result. "
            "Reuse its saved read receipts/cursor, consume remaining required inputs, and submit "
            "the typed result or a supported failure; a chat summary does not close this obligation."
        )
    return prompt


def dispatch_orchestrator_agent_operation(
    runtime: Any,
    orch_role: Any,
    trigger: ZfEvent,
) -> None:
    from zf.core.state.locks import locked_path

    if flow_metadata_for(runtime.config, payload=trigger.payload).get("milestone_handoff") is True:
        with locked_path(runtime.state_dir / "locks" / "milestone-successor-dispatch"):
            return _dispatch_checkpoint(runtime, orch_role, trigger)
    return _dispatch_checkpoint(runtime, orch_role, trigger)


def _dispatch_checkpoint(runtime: Any, orch_role: Any, trigger: ZfEvent) -> None:
    from zf.runtime.orchestrator_agent_obsolete import reconcile_obsolete_checkpoint_operations

    reconcile_obsolete_checkpoint_operations(
        workflow_operation_service(runtime), role_instance=orchestrator_instance_id(runtime),
    )
    prepared = prepared_operation_from_checkpoint_event(runtime, trigger)
    from zf.runtime.orchestrator_advisory_queue import next_advisory_event, paused_business_checkpoint

    events = runtime.event_log.read_all()
    if prepared:
        operation = reduce_workflow_operations(events).get(prepared.operation_id, {})
        if operation.get("status") == "superseded" or paused_business_checkpoint(events, operation):
            return
    next_event = next_advisory_event(events, orchestrator_instance_id(runtime))
    if next_event is not None and next_event.payload.get("operation_id") != (
        prepared.operation_id if prepared else ""
    ):
        return
    if prepared is None or orchestrator_checkpoint_busy(
        runtime, exclude_operation_id=prepared.operation_id,
    ):
        return  # Requested operation remains durable for the next free turn.
    successor = prepared.context.input_body.get("milestone_successor_ref") if prepared.context else None
    if successor:
        if not trigger.payload.get("checkpoint_dispatch_retry_attempt") and prepared.status != "requested":
            return
        from zf.runtime.milestone_successor import successor_is_current

        if not successor_is_current(runtime, successor, prepared.workflow_run_id):
            workflow_operation_service(runtime).supersede(
                operation_id=prepared.operation_id, request_hash=prepared.request_hash,
                workflow_run_id=prepared.workflow_run_id, reason="milestone_candidate_replaced",
                causation_id=trigger.id, correlation_id=prepared.workflow_run_id)
            return
    briefing = build_orchestrator_agent_operation_briefing(
        state_dir=runtime.state_dir,
        prepared=prepared,
        cli_command=zf_cli_cmd(),
    )
    briefings_dir = runtime.state_dir / "briefings"
    briefings_dir.mkdir(parents=True, exist_ok=True)
    briefing_path = briefings_dir / f"orchestrator-{prepared.operation_id}.md"
    briefing_path.write_text(briefing, encoding="utf-8")
    trigger_payload = trigger.payload if isinstance(trigger.payload, dict) else {}
    retry_attempt = int(
        trigger_payload.get("checkpoint_dispatch_retry_attempt") or 0
    )
    max_retry_attempts = int(
        trigger_payload.get("checkpoint_dispatch_retry_max_attempts") or 1
    )
    missing_result = bool(retry_attempt and trigger_payload.get("missing_result_turn_event_id"))
    prompt = checkpoint_prompt(briefing_path, resume=missing_result)
    if retry_attempt:
        if trigger_payload.get("unsent_failure_event_id"):
            from zf.runtime.orchestrator_unsent_recovery import claim_unsent_retry

            if not claim_unsent_retry(runtime, trigger, prepared.operation_id):
                return
        else:
            retry_orchestrator_agent_operation(
                runtime, prepared, retry_attempt=retry_attempt,
                dispatch_id=trigger.id, causation_id=trigger.id,
                reason=("retry_after_closed_turn_without_result" if missing_result
                        else "retry_after_orchestrator_pane_respawn"),
            )
    else:
        if successor:
            if runtime._active_task_for_instance(orch_role.instance_id) is not None:
                return
            launched = runtime._respawn_instance(
                orch_role, recovery_reason=f"milestone_successor:{prepared.operation_id}",
                inject_idle_prompt=False, force_fresh_session=True)
            if launched.action != "respawn":
                return
            if not successor_is_current(runtime, successor, prepared.workflow_run_id):
                return
        activate_orchestrator_agent_operation(
            runtime,
            prepared,
            dispatch_id=trigger.id,
            causation_id=trigger.id,
        )
    try:
        runtime._record_skill_provenance(role=orch_role, task_id=None)
        context = runtime._dispatch_context(
            role=orch_role,
            briefing_path=briefing_path,
            task_id=None,
            trace_id=prepared.workflow_run_id,
        )
        runtime._send_transport_task(
            orchestrator_instance_id(runtime),
            briefing_path,
            prompt,
            context,
        )
    except Exception as exc:
        payload = {
            "trigger_event_id": trigger.id,
            "operation_id": prepared.operation_id,
            "error": str(exc),
        }
        payload.update(transport_error_diagnostics(exc))
        runtime.event_writer.append(ZfEvent(
            type="orchestrator.dispatch_failed",
            actor="zf-cli",
            payload=payload,
            causation_id=trigger.id,
            correlation_id=prepared.workflow_run_id,
        ))
        pane_dead = str(payload.get("dead_reason") or "") == "pane_dead"
        if pane_dead and retry_attempt < max_retry_attempts:
            interrupt_orchestrator_agent_operation(
                runtime,
                prepared,
                reason=f"transient_transport:pane_dead:{type(exc).__name__}",
                causation_id=trigger.id,
            )
            next_attempt = retry_attempt + 1
            request_orchestrator_agent_checkpoint_respawn(
                runtime,
                operation_id=prepared.operation_id,
                request_hash=prepared.request_hash,
                workflow_run_id=prepared.workflow_run_id,
                checkpoint_event_id=trigger.id,
                trigger_event_id=trigger.id,
                causation_id=trigger.id,
                reason="pane_dead_checkpoint_dispatch_failed",
                source_event_type="orchestrator.dispatch_failed",
                retry_attempt=next_attempt,
                max_attempts=max_retry_attempts,
            )
        elif retry_attempt:
            workflow_operation_service(runtime).block(
                operation_id=prepared.operation_id,
                request_hash=prepared.request_hash,
                workflow_run_id=prepared.workflow_run_id,
                reason=(
                    "orchestrator checkpoint transport retry exhausted: "
                    f"{type(exc).__name__}: {exc}"
                ),
                causation_id=trigger.id,
                correlation_id=prepared.workflow_run_id,
            )
        else:
            fail_orchestrator_agent_operation(
                runtime,
                prepared,
                reason=f"{type(exc).__name__}: {exc}",
                causation_id=trigger.id,
            )


def orchestrator_checkpoint_busy(runtime: Any, *, exclude_operation_id: str = "") -> bool:
    role_instance = orchestrator_instance_id(runtime)
    from zf.runtime.orchestrator_advisory_queue import guidance_inflight

    events = runtime.event_log.read_all()
    if guidance_inflight(events, role_instance):
        return True
    return any(
        row.get("operation_id") != exclude_operation_id
        and row.get("operation_type") == "orchestrator_agent_semantic"
        and row.get("role_instance") == role_instance
        and row.get("status") in {"reserved", "running", "suspended"}
        for row in reduce_workflow_operations(events).values()
    )


def dispatch_pending_orchestrator_checkpoint(runtime: Any) -> None:
    """Drain one durable request, including after restart or a lost wake."""
    role = configured_orchestrator_role(runtime)
    if role is None:
        return
    from zf.runtime.orchestrator_agent_obsolete import reconcile_obsolete_checkpoint_operations

    reconcile_obsolete_checkpoint_operations(
        workflow_operation_service(runtime), role_instance=orchestrator_instance_id(runtime),
    )
    events = runtime.event_log.read_all()
    operations = reduce_workflow_operations(events)
    if any(row.get("operation_type") == "orchestrator_agent_semantic"
           and row.get("role_instance") == orchestrator_instance_id(runtime)
           and row.get("status") in {"reserved", "running", "suspended"}
           for row in operations.values()):
        return
    for event in events:
        if event.type != "orchestrator.semantic.checkpoint.requested":
            continue
        operation = operations.get(str(event.payload.get("operation_id") or ""), {})
        from zf.runtime.orchestrator_unsent_recovery import unsent_checkpoint_retry

        if operation.get("status") == "requested" or (
            event.payload.get("unsent_failure_event_id")
            and unsent_checkpoint_retry(runtime, event, operation, events)
        ):
            from zf.runtime.orchestrator_advisory_queue import paused_business_checkpoint

            if not paused_business_checkpoint(events, operation):
                runtime._notify_orchestrator_agent(event)
                return


__all__ = ["dispatch_orchestrator_agent_operation"]
