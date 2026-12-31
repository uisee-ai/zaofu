"""Workflow resume deterministic apply actions."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.state.atomic_io import atomic_write_text
from zf.core.task.store import TaskStore
from zf.runtime.candidate_freeze_recovery_identity import (
    batch_candidate_replay_rejection,
    superseding_reader_freeze,
)
from zf.runtime.workflow_resume import (
    STAGE_TRANSITION_STALLED_EVENT,
    TASK_REF_REPAIR_REQUESTED_EVENT,
    WORKFLOW_RESUME_APPLIED_EVENT,
    WORKFLOW_RESUME_EVENT,
    WORKFLOW_RESUME_PLANNED_EVENT,
    WORKFLOW_RESUME_REJECTED_EVENT,
    WorkflowBatchResumeCheckpoint,
    WorkflowOperationResumeCheckpoint,
    WorkflowResumeCheckpoint,
    _batch_checkpoint_superseded_reason,
    _candidate_reverify_checkpoint_recovered,
    _later_successful_task_pipeline_operation,
    _live_operation_attempt,
    _payload_has_resume_marker,
    _resume_iso_epoch,
    _task_attempt_rows,
    build_workflow_resume_projection,
    write_workflow_resume_projection,
)


@dataclass(frozen=True)
class WorkflowResumeApplyResult:
    checkpoint: Any
    applied: bool
    reason: str
    emitted_event_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        checkpoint = (
            self.checkpoint.to_dict()
            if hasattr(self.checkpoint, "to_dict")
            else dict(self.checkpoint)
            if isinstance(self.checkpoint, dict)
            else {}
        )
        return {
            "checkpoint": checkpoint,
            "applied": self.applied,
            "reason": self.reason,
            "emitted_event_ids": list(self.emitted_event_ids),
        }


def apply_workflow_resume(
    state_dir: Path,
    config: object,
    *,
    event_writer: EventWriter | None = None,
    task_store: TaskStore | None = None,
    project_root: Path | None = None,
    dry_run: bool = False,
    gate_dispatcher=None,
    delegate_batch_to_watcher: bool = False,
    checkpoint_id: str = "",
    override_task_map_ref: str = "",
    force_gate_dispatch: bool = False,
    stage_feedback: tuple[str, list[str]] | None = None,
) -> dict[str, Any]:
    state_dir = Path(state_dir)
    event_log = (
        event_writer.event_log
        if event_writer is not None else EventLog(state_dir / "events.jsonl")
    )
    writer = event_writer or EventWriter(event_log)
    store = task_store or TaskStore(state_dir / "kanban.json")
    events = event_log.read_all()
    rejections = _resume_context_rejections(
        state_dir,
        config,
        project_root=project_root,
    )
    if rejections:
        emitted_event_ids: list[str] = []
        if not dry_run:
            rejected = writer.append(ZfEvent(
                type=WORKFLOW_RESUME_REJECTED_EVENT,
                actor="zf-cli",
                payload={
                    "source": "workflow_resume",
                    "reason": "resume context rejected",
                    "rejections": rejections,
                    "state_dir": str(state_dir),
                    "project_root": str(project_root) if project_root else "",
                },
            ))
            emitted_event_ids.append(rejected.id)
        return {
            "schema_version": "workflow-resume.apply.v0",
            "projection_path": "",
            "projection": {
                "schema_version": "workflow-resume.rejected.v0",
                "state_dir": str(state_dir),
                "summary": {"tasks": 0, "pending": 0, "by_action": {}},
                "checkpoints": [],
            },
            "applied": 0,
            "rejected": len(rejections),
            "rejections": rejections,
            "results": [],
            "emitted_event_ids": emitted_event_ids,
        }
    projection = build_workflow_resume_projection(
        state_dir,
        config,
        events=events,
        tasks=store.list_all(),
    )
    projection_path = write_workflow_resume_projection(state_dir, projection)
    checkpoints = [
        WorkflowResumeCheckpoint(**item)
        for item in projection.get("checkpoints", [])
        if isinstance(item, dict)
    ]
    batch_checkpoints = [
        WorkflowBatchResumeCheckpoint(**item)
        for item in projection.get("batch_checkpoints", [])
        if isinstance(item, dict)
    ]
    operation_checkpoints = [
        WorkflowOperationResumeCheckpoint(**item)
        for item in projection.get("operation_checkpoints", [])
        if isinstance(item, dict)
    ]
    checkpoint_filter = str(checkpoint_id or "").strip()
    if checkpoint_filter:
        checkpoints = [
            checkpoint for checkpoint in checkpoints
            if checkpoint.idempotency_key == checkpoint_filter
        ]
        batch_checkpoints = [
            checkpoint for checkpoint in batch_checkpoints
            if checkpoint.checkpoint_id == checkpoint_filter
        ]
        operation_checkpoints = [
            checkpoint for checkpoint in operation_checkpoints
            if checkpoint.checkpoint_id == checkpoint_filter
        ]
    if stage_feedback is not None and (
        not checkpoint_filter or len(checkpoints) != 1 or batch_checkpoints or operation_checkpoints
        or checkpoints[0].safe_resume_action != "needs_stage_replan"
    ):
        return {"applied": 0, "rejected": 1, "no_op_reason": "stage feedback requires a current reader checkpoint"}
    results: list[WorkflowResumeApplyResult] = []
    for checkpoint in checkpoints:
        if checkpoint.safe_resume_action == "no_action":
            results.append(WorkflowResumeApplyResult(
                checkpoint=checkpoint,
                applied=False,
                reason="no pending resume action",
            ))
            continue
        if (
            _idempotency_seen(events, checkpoint.idempotency_key)
            and _idempotent_resume_effect_seen(store, events, checkpoint)
        ):
            results.append(WorkflowResumeApplyResult(
                checkpoint=checkpoint,
                applied=False,
                reason="resume action already applied",
            ))
            continue
        if _semantically_duplicate_resume_pending(events, checkpoint):
            results.append(WorkflowResumeApplyResult(
                checkpoint=checkpoint,
                applied=False,
                reason="similar resume action already applied without downstream progress",
            ))
            continue
        if dry_run:
            results.append(WorkflowResumeApplyResult(
                checkpoint=checkpoint,
                applied=False,
                reason="dry run",
            ))
            continue
        result = _apply_checkpoint(
            store,
            writer,
            checkpoint,
            config=config,
            state_dir=state_dir,
            gate_dispatcher=gate_dispatcher,
            force_gate_dispatch=force_gate_dispatch,
            events=events,
            stage_feedback=stage_feedback,
        )
        results.append(result)
        events.extend(
            event for event in writer.event_log.read_all()
            if event.id in set(result.emitted_event_ids)
        )
    batch_results: list[WorkflowResumeApplyResult] = []
    batch_checkpoints, collapsed = _collapse_batch_checkpoints(batch_checkpoints)
    for checkpoint in collapsed:
        batch_results.append(WorkflowResumeApplyResult(
            checkpoint=checkpoint,
            applied=False,
            reason="collapsed into newer checkpoint for same pdd/action",
        ))
    for checkpoint in batch_checkpoints:
        if checkpoint.safe_resume_action == "no_action":
            batch_results.append(WorkflowResumeApplyResult(
                checkpoint=checkpoint,
                applied=False,
                reason="no pending resume action",
            ))
            continue
        if _batch_idempotency_seen(events, checkpoint):
            batch_results.append(WorkflowResumeApplyResult(
                checkpoint=checkpoint,
                applied=False,
                reason="resume action already applied",
            ))
            continue
        if dry_run:
            batch_results.append(WorkflowResumeApplyResult(
                checkpoint=checkpoint,
                applied=False,
                reason="dry run",
            ))
            continue
        result = _apply_batch_checkpoint(
            writer,
            checkpoint,
            state_dir=state_dir,
            # Fresh task_map.ready / candidate.ready events wake the live watcher.
            # Direct delivery is reserved for an offline recovery or a historical gate.
            gate_dispatcher=None if delegate_batch_to_watcher else gate_dispatcher,
            force_gate_dispatch=force_gate_dispatch,
            override_task_map_ref=override_task_map_ref,
            events=events,
            project_root=project_root or state_dir.parent,
        )
        batch_results.append(result)
        events.extend(
            event for event in writer.event_log.read_all()
            if event.id in set(result.emitted_event_ids)
        )
    operation_results: list[WorkflowResumeApplyResult] = []
    for checkpoint in operation_checkpoints:
        if checkpoint.safe_resume_action == "no_action":
            operation_results.append(WorkflowResumeApplyResult(
                checkpoint=checkpoint,
                applied=False,
                reason="operation still has a live attempt lease",
            ))
            continue
        if dry_run:
            operation_results.append(WorkflowResumeApplyResult(
                checkpoint=checkpoint,
                applied=False,
                reason="dry run",
            ))
            continue
        result = _apply_operation_checkpoint(
            store,
            writer,
            checkpoint,
            state_dir=state_dir,
        )
        operation_results.append(result)
        events.extend(
            event for event in writer.event_log.read_all()
            if event.id in set(result.emitted_event_ids)
        )
    applied_count = (
        sum(1 for item in results if item.applied)
        + sum(1 for item in batch_results if item.applied)
        + sum(1 for item in operation_results if item.applied)
    )
    rejected_count = sum(
        1
        for item in [*results, *batch_results, *operation_results]
        if not item.applied and item.reason.startswith("rejected:")
    )
    pending_count = sum(
        1 for checkpoint in checkpoints
        if checkpoint.safe_resume_action != "no_action"
    )
    batch_pending_count = sum(
        1 for checkpoint in batch_checkpoints
        if checkpoint.safe_resume_action != "no_action"
    )
    operation_pending_count = sum(
        1 for checkpoint in operation_checkpoints
        if checkpoint.safe_resume_action != "no_action"
    )
    return {
        "schema_version": "workflow-resume.apply.v0",
        "projection_path": str(projection_path),
        "projection": projection,
        "checkpoint_id": checkpoint_filter,
        "applied": applied_count,
        "rejected": rejected_count,
        "no_op_reason": (
            "checkpoint not found"
            if checkpoint_filter
            and not checkpoints
            and not batch_checkpoints
            and not operation_checkpoints
            else
            "no pending resume action"
            if pending_count == 0
            and batch_pending_count == 0
            and operation_pending_count == 0
            else ""
        ),
        "results": [item.to_dict() for item in results],
        "batch_results": [item.to_dict() for item in batch_results],
        "operation_results": [
            item.to_dict() for item in operation_results
        ],
    }


def _apply_operation_checkpoint(
    store: TaskStore,
    writer: EventWriter,
    checkpoint: WorkflowOperationResumeCheckpoint,
    *,
    state_dir: Path,
) -> WorkflowResumeApplyResult:
    from zf.runtime.workflow_operation import (
        WorkflowOperationService,
        reduce_workflow_operations,
    )

    operation_events = writer.event_log.read_all()
    operations = reduce_workflow_operations(operation_events)
    current = operations.get(checkpoint.operation_id)
    if current is None:
        return WorkflowResumeApplyResult(
            checkpoint=checkpoint,
            applied=False,
            reason="operation no longer exists",
        )
    superseding_operation_id = _later_successful_task_pipeline_operation(
        current,
        operations.values(),
    )
    if superseding_operation_id:
        return WorkflowResumeApplyResult(
            checkpoint=checkpoint,
            applied=False,
            reason=(
                "operation was superseded by later successful Task Pipeline "
                f"operation {superseding_operation_id}"
            ),
        )
    redrive_actions = {
        "redrive_interrupted_reader_operation",
        "redrive_interrupted_budget_synth_operation",
        "redrive_interrupted_budget_reader_operation",
        "redrive_interrupted_task_pipeline_operation",
        "redrive_cancelled_interrupted_task_pipeline_operation",
        "redrive_undispatched_task_pipeline_operation",
        "redrive_abstained_task_verification",
        "redrive_budget_amended_task_pipeline_operation",
        "redrive_budget_amended_synth_operation",
        "redrive_budget_amended_reader_operation",
    }
    current_status = str(current.get("status") or "")
    live_attempt = _live_operation_attempt(
        _task_attempt_rows(state_dir),
        operation_id=checkpoint.operation_id,
        now_epoch=datetime.now(timezone.utc).timestamp(),
        created_after_epoch=(
            _resume_iso_epoch(str(current.get("last_event_at") or ""))
            if current_status == "suspended"
            else 0.0
        ),
    )
    if live_attempt is not None:
        return WorkflowResumeApplyResult(
            checkpoint=checkpoint,
            applied=False,
            reason=(
                "operation has a newer live TaskAttempt; stale resume action "
                "was not applied"
            ),
        )
    if current_status in {"failed", "superseded"} or (
        current_status == "settled"
        and checkpoint.safe_resume_action != "redrive_abstained_task_verification"
    ) or (
        current_status == "blocked"
        and checkpoint.safe_resume_action not in {
            "redrive_budget_amended_task_pipeline_operation",
            "redrive_budget_amended_synth_operation",
            "redrive_budget_amended_reader_operation",
        }
    ) or (
        current_status == "cancelled"
        and checkpoint.safe_resume_action not in redrive_actions
    ):
        return WorkflowResumeApplyResult(
            checkpoint=checkpoint,
            applied=False,
            reason="operation already terminal",
        )
    if (
        checkpoint.safe_resume_action in {
            "redrive_budget_amended_task_pipeline_operation",
            "redrive_budget_amended_synth_operation",
            "redrive_budget_amended_reader_operation",
        }
    ):
        from zf.runtime.workflow_operation_task_pipeline import (
            find_task_pipeline_budget_amendment,
        )

        amendment = find_task_pipeline_budget_amendment(
            writer.event_log.read_all(),
            current,
        )
        if (
            amendment is None
            or amendment.id != checkpoint.recovery_decision_event_id
        ):
            return WorkflowResumeApplyResult(
                checkpoint=checkpoint,
                applied=False,
                reason="budget amendment is missing, stale, or out of scope",
            )
    if checkpoint.safe_resume_action in {
        "redrive_interrupted_budget_synth_operation",
        "redrive_interrupted_budget_reader_operation",
    }:
        from zf.runtime.synth_budget_recovery import pending_reader_budget_amendment

        if pending_reader_budget_amendment(writer.event_log.read_all(), current) is None:
            return WorkflowResumeApplyResult(
                checkpoint=checkpoint, applied=False,
                reason="pending reader budget amendment no longer valid",
            )
    if checkpoint.safe_resume_action == "cancel_terminal_reader_operation":
        from zf.runtime.terminal_reader_operation import terminal_reader_event

        if not terminal_reader_event(current, writer.event_log.read_all()):
            return WorkflowResumeApplyResult(
                checkpoint=checkpoint, applied=False,
                reason="reader carrier no longer has a terminal occurrence",
            )
    if checkpoint.safe_resume_action == "redrive_undispatched_task_pipeline_operation":
        from zf.runtime.undispatched_pipeline_recovery import undispatched_pipeline_request

        if current_status != "cancelled" or not undispatched_pipeline_request(
            current, state_dir, operation_events,
        ):
            return WorkflowResumeApplyResult(
                checkpoint=checkpoint, applied=False,
                reason="pipeline request no longer has proof of no scheduler delivery",
            )
    if checkpoint.safe_resume_action == "redrive_abstained_task_verification":
        from zf.runtime.abstained_verify_recovery import recoverable_abstention

        if not recoverable_abstention(current, operation_events, state_dir):
            return WorkflowResumeApplyResult(
                checkpoint=checkpoint, applied=False,
                reason="verifier retry is no longer eligible or has already been consumed",
            )
    planned = writer.append(ZfEvent(
        type=WORKFLOW_RESUME_PLANNED_EVENT,
        actor="zf-cli",
        task_id=checkpoint.task_id or checkpoint.parent_task_id or None,
        payload={
            **checkpoint.to_dict(),
            "checkpoint_kind": "workflow_operation",
        },
        causation_id=checkpoint.last_event_id or None,
        correlation_id=checkpoint.workflow_run_id or None,
    ))
    service = WorkflowOperationService(
        state_dir=state_dir,
        event_log=writer.event_log,
        event_writer=writer,
    )
    if checkpoint.safe_resume_action in redrive_actions:
        budget_redrive = (
            checkpoint.safe_resume_action in {
                "redrive_budget_amended_task_pipeline_operation",
                "redrive_budget_amended_synth_operation",
                "redrive_budget_amended_reader_operation",
            }
        )
        redriven = service.admit_redrive(
            operation_id=checkpoint.operation_id,
            request_hash=checkpoint.request_hash,
            workflow_run_id=checkpoint.workflow_run_id,
            task_id=checkpoint.task_id,
            source_attempt_id=str(current.get("active_attempt_id") or ""),
            recovery_decision_event_id=(
                checkpoint.recovery_decision_event_id
                if budget_redrive
                else planned.id
            ),
            reason=(
                "Owner budget amendment admitted a bounded operation redrive"
                if budget_redrive
                else "Controlled same-target verifier execution recovery"
                if checkpoint.safe_resume_action == "redrive_abstained_task_verification"
                else "Kernel replay restored a never-dispatched pipeline request"
                if checkpoint.safe_resume_action == "redrive_undispatched_task_pipeline_operation"
                else "Kernel replay admitted after explicit runtime restart"
            ),
            recovery_decision_owner=(
                "operator_budget_amendment"
                if budget_redrive
                else "kernel_replay"
            ),
        )
        emitted = [planned.id]
        if redriven is not None:
            emitted.append(redriven.id)
        applied = writer.append(ZfEvent(
            type=WORKFLOW_RESUME_APPLIED_EVENT,
            actor="zf-cli",
            task_id=checkpoint.task_id or checkpoint.parent_task_id or None,
            payload={
                **checkpoint.to_dict(),
                "checkpoint_kind": "workflow_operation",
                "mode": checkpoint.safe_resume_action,
                "redrive_event_id": redriven.id if redriven is not None else "",
            },
            causation_id=redriven.id if redriven is not None else planned.id,
            correlation_id=checkpoint.workflow_run_id or None,
        ))
        emitted.append(applied.id)
        return WorkflowResumeApplyResult(
            checkpoint=checkpoint,
            applied=True,
            reason="Workflow operation admitted for restart replay",
            emitted_event_ids=emitted,
        )
    cancelled = service.cancel(
        operation_id=checkpoint.operation_id,
        request_hash=checkpoint.request_hash,
        workflow_run_id=checkpoint.workflow_run_id,
        task_id=checkpoint.task_id,
        reason=(
            "workflow_resume_cancelled_terminal_reader"
            if checkpoint.safe_resume_action == "cancel_terminal_reader_operation"
            else "workflow_resume_cancelled_interrupted_operation"
            if checkpoint.safe_resume_action == "cancel_interrupted_operation"
            else "workflow_resume_cancelled_stale_operation"
        ),
        causation_id=planned.id,
        correlation_id=checkpoint.workflow_run_id,
    )
    emitted = [planned.id]
    if cancelled is not None:
        emitted.append(cancelled.id)
    parent_task_id = checkpoint.parent_task_id or checkpoint.task_id
    attempts = _task_attempt_rows(state_dir)
    live_sibling_id = next((
        str(row.get("operation_id") or "")
        for row in operations.values()
        if checkpoint.workflow_run_id
        and row.get("operation_id") != checkpoint.operation_id
        and row.get("workflow_run_id") == checkpoint.workflow_run_id
        and (row.get("parent_task_id") or row.get("task_id")) == parent_task_id
        and row.get("status") == "running"
        and _live_operation_attempt(
            attempts, operation_id=str(row.get("operation_id") or ""),
            now_epoch=datetime.now(timezone.utc).timestamp(),
        ) is not None
    ), "")
    if checkpoint.safe_resume_action == "cancel_stale_operation" and parent_task_id:
        task = store.get(parent_task_id)
        if task is not None and task.status == "in_progress" and not live_sibling_id:
            store.update(
                parent_task_id,
                status="blocked",
                blocked_reason=f"stale_workflow_operation:{checkpoint.operation_id}",
                active_dispatch_id="",
            )
            status_event = writer.append(ZfEvent(
                type="task.status_changed",
                actor="zf-cli",
                task_id=parent_task_id,
                payload={
                    "from": "in_progress",
                    "to": "blocked",
                    "source": "workflow_operation_resume",
                    "operation_id": checkpoint.operation_id,
                    "workflow_run_id": checkpoint.workflow_run_id,
                },
                causation_id=(cancelled.id if cancelled is not None else planned.id),
                correlation_id=checkpoint.workflow_run_id or None,
            ))
            emitted.append(status_event.id)
    applied = writer.append(ZfEvent(
        type=WORKFLOW_RESUME_APPLIED_EVENT,
        actor="zf-cli",
        task_id=checkpoint.task_id or checkpoint.parent_task_id or None,
        payload={
            **checkpoint.to_dict(),
            "checkpoint_kind": "workflow_operation",
            "mode": checkpoint.safe_resume_action,
            "cancelled_event_id": cancelled.id if cancelled is not None else "",
            "live_sibling_operation_id": live_sibling_id,
        },
        causation_id=cancelled.id if cancelled is not None else planned.id,
        correlation_id=checkpoint.workflow_run_id or None,
    ))
    emitted.append(applied.id)
    return WorkflowResumeApplyResult(
        checkpoint=checkpoint,
        applied=True,
        reason="workflow operation cancelled",
        emitted_event_ids=emitted,
    )


def _apply_checkpoint(
    store: TaskStore,
    writer: EventWriter,
    checkpoint: WorkflowResumeCheckpoint,
    *,
    config=None,
    state_dir: Path | None = None,
    gate_dispatcher=None,
    events=None,
    force_gate_dispatch: bool = False,
    stage_feedback: tuple[str, list[str]] | None = None,
    ) -> WorkflowResumeApplyResult:
    emitted: list[str] = []

    planned_event = writer.append(_planned_event(checkpoint))
    emitted.append(planned_event.id)

    checkpoint_event = writer.append(ZfEvent(
        type=WORKFLOW_RESUME_EVENT,
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload=checkpoint.to_dict(),
        causation_id=planned_event.id,
    ))
    emitted.append(checkpoint_event.id)

    if checkpoint.safe_resume_action == "needs_stage_dispatch":
        return _apply_stage_dispatch(store, writer, checkpoint, emitted)

    if checkpoint.safe_resume_action == "needs_task_ref_repair":
        return _apply_task_ref_repair(writer, checkpoint, emitted)

    if checkpoint.safe_resume_action == "needs_assignment_correction":
        return _apply_assignment_correction(
            store,
            writer,
            checkpoint,
            emitted,
            config=config,
            state_dir=state_dir,
        )

    if checkpoint.safe_resume_action == "handoff_exhausted_task_replan":
        return _apply_task_cap_handoff(writer, checkpoint, emitted, config=config, state_dir=state_dir)

    if checkpoint.safe_resume_action == "needs_stage_replan":
        return _apply_stage_replan(
            writer,
            checkpoint,
            emitted,
            config=config,
            events=events,
            state_dir=state_dir,
            stage_feedback=stage_feedback,
        )

    if checkpoint.safe_resume_action == "needs_rework_dispatch":
        return _apply_rework_dispatch(
            store,
            writer,
            checkpoint,
            emitted,
            config=config,
            state_dir=state_dir,
        )

    if checkpoint.safe_resume_action == "needs_terminal_closeout":
        return _apply_terminal_closeout(store, writer, checkpoint, emitted)

    forced_gate_dispatch = (
        force_gate_dispatch
        and checkpoint.safe_resume_action == "blocked_external_gate"
    )
    if (
        (checkpoint.safe_resume_action == "needs_gate_dispatch"
         or forced_gate_dispatch)
        and gate_dispatcher is not None
    ):
        # B7 (doc 91 P4 / R25 ISSUE-006): out-of-band 直接执行缺失
        # handoff — 不再只发标记事件回灌瘫痪的主循环 cursor(R25:
        # resume.applied 发了,消费者还是同一条积压路径,恢复无效;
        # 当时靠人工构造 Orchestrator 调 _maybe_start_reader_fanout)。
        # 幂等由孵化侧 _fanout_started(trigger_event_id 判重)保证。
        blocking = None
        for event in events or []:
            if getattr(event, "id", "") == checkpoint.blocking_event_id:
                blocking = event
                break
        if blocking is None:
            _emit_gate_unroutable(writer, checkpoint, emitted,
                                  reason="blocking event missing from log")
            return _apply_stalled(writer, checkpoint, emitted)
        try:
            gate_dispatcher(blocking)
        except Exception as exc:
            return WorkflowResumeApplyResult(
                checkpoint,
                False,
                f"gate dispatch failed: {exc}",
                _append_rejected(
                    writer, checkpoint, emitted,
                    f"gate dispatch failed: {exc}",
                ),
            )
        applied_event = writer.append(ZfEvent(
            type=WORKFLOW_RESUME_APPLIED_EVENT,
            actor="zf-cli",
            task_id=checkpoint.task_id,
            payload={
                **checkpoint.to_dict(),
                "mode": (
                    "operator_forced_gate_dispatch"
                    if forced_gate_dispatch
                    else "out_of_band_gate_dispatch"
                ),
            },
            causation_id=checkpoint.blocking_event_id,
        ))
        emitted.append(applied_event.id)
        return WorkflowResumeApplyResult(
            checkpoint, True, "out-of-band gate dispatch executed", emitted,
        )

    if checkpoint.safe_resume_action in {
        "blocked_external_gate",
        "needs_gate_dispatch",
    }:
        if checkpoint.safe_resume_action == "needs_gate_dispatch":
            # 131 后续(r5 SCENE-001):completion 被认账、计划 aggregate,
            # 但无 gate dispatcher 可执行 → 以前静默 stalled,监工只能
            # 事后考古"为什么没动"。显式可见。
            _emit_gate_unroutable(writer, checkpoint, emitted,
                                  reason="no gate dispatcher available in this context")
        return _apply_stalled(writer, checkpoint, emitted)

    return WorkflowResumeApplyResult(
        checkpoint,
        False,
        f"rejected: unsupported resume action {checkpoint.safe_resume_action}",
        _append_rejected(
            writer,
            checkpoint,
            emitted,
            f"unsupported resume action {checkpoint.safe_resume_action}",
        ),
    )


def _apply_task_cap_handoff(writer, checkpoint, emitted, *, config, state_dir):
    """Recheck the task chain under lock before restoring a missed owner decision."""
    from zf.core.state.locks import locked_path
    from zf.runtime.escalation import EscalationManager
    from zf.runtime.escalation_terminal import handoff_task_replan_cap, missing_task_cap_handoff
    from zf.runtime.reader_replan_index import ReaderReplanIndex
    from zf.runtime.stage_failure_replan import plan_reader_stage_replan

    with locked_path(state_dir / "locks" / "reader-stage-recovery"):
        events = writer.event_log.read_all()
        index = ReaderReplanIndex(events)
        failure = index.by_id.get(checkpoint.blocking_event_id)
        scope = failure and missing_task_cap_handoff(index, failure)
        if (not scope or scope[:2] != (checkpoint.workflow_run_id, checkpoint.task_id)
                or plan_reader_stage_replan(config, events, failure, event_index=index,
                                            state_dir=state_dir) != (None, "cap_exhausted")):
            reason = "task cap handoff is no longer current"
            return WorkflowResumeApplyResult(checkpoint, False, reason, _append_rejected(
                writer, checkpoint, emitted, reason))
        escalation = handoff_task_replan_cap(failure, scope, EscalationManager(state_dir, config))
        if not escalation:
            return WorkflowResumeApplyResult(checkpoint, False, "task cap already handed off", emitted)
        emitted.append(escalation.id)
        applied = writer.append(ZfEvent(
            type=WORKFLOW_RESUME_APPLIED_EVENT, actor="zf-cli", task_id=scope[1],
            payload={**checkpoint.to_dict(), "mode": "task_cap_handoff",
                     "escalation_event_id": escalation.id},
            causation_id=failure.id, correlation_id=scope[0],
        ))
        emitted.append(applied.id)
        return WorkflowResumeApplyResult(checkpoint, True, "task cap handed to operator", emitted)


def _apply_stage_replan(
    writer: EventWriter,
    checkpoint: WorkflowResumeCheckpoint,
    emitted: list[str],
    *,
    config: object,
    events: list[ZfEvent] | None,
    state_dir: Path | None = None,
    stage_feedback: tuple[str, list[str]] | None = None,
) -> WorkflowResumeApplyResult:
    if config is None:
        return WorkflowResumeApplyResult(
            checkpoint,
            False,
            "rejected: missing config for stage replan",
            _append_rejected(writer, checkpoint, emitted, "missing config"),
        )
    event_list = list(events or writer.event_log.read_all())
    failure_event = next(
        (event for event in event_list if event.id == checkpoint.blocking_event_id),
        None,
    )
    if failure_event is None:
        return WorkflowResumeApplyResult(
            checkpoint,
            False,
            "rejected: blocking failure event missing",
            _append_rejected(
                writer,
                checkpoint,
                emitted,
                "blocking failure event missing",
            ),
        )
    from zf.runtime.stage_failure_replan import plan_reader_stage_replan

    replan_event, note = plan_reader_stage_replan(config, event_list, failure_event, state_dir=state_dir)
    if replan_event is None:
        applied = writer.append(ZfEvent(
            type=WORKFLOW_RESUME_APPLIED_EVENT,
            actor="zf-cli",
            task_id=checkpoint.task_id,
            payload={
                **checkpoint.to_dict(),
                "mode": "stage_replan_noop",
                "reason": note,
            },
            causation_id=failure_event.id,
            correlation_id=failure_event.correlation_id,
        ))
        emitted.append(applied.id)
        return WorkflowResumeApplyResult(
            checkpoint,
            True,
            f"stage replan noop: {note}",
            emitted,
        )
    if replan_event.type == "candidate.ready" and replan_event.payload.get("freeze_id"):
        current = superseding_reader_freeze(
            reversed(writer.event_log.read_all()),
            checkpoint.workflow_run_id or replan_event.correlation_id or "",
            replan_event.payload["freeze_id"], replan_event.payload.get("candidate_head_commit", ""),
        )
        if current:
            reason = f"stage replan superseded by current candidate freeze {current.id}"
            return WorkflowResumeApplyResult(
                checkpoint, False, reason, _append_rejected(writer, checkpoint, emitted, reason),
            )
    if stage_feedback is not None:
        from zf.runtime.reader_replan_feedback import bind_operator_feedback

        request_id, feedback = stage_feedback
        bind_operator_feedback(replan_event, feedback, request_id=request_id)
    replan = writer.append(replan_event)
    emitted.append(replan.id)
    if replan.type != replan_event.type:
        reason = (
            "stage replan trigger rejected as "
            f"{replan.type}; expected {replan_event.type}"
        )
        return WorkflowResumeApplyResult(
            checkpoint,
            False,
            reason,
            _append_rejected(writer, checkpoint, emitted, reason),
        )
    applied = writer.append(ZfEvent(
        type=WORKFLOW_RESUME_APPLIED_EVENT,
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload={
            **checkpoint.to_dict(),
            "mode": "stage_replan_trigger",
            "replan_event_id": replan.id,
            "replan_event_type": replan.type,
            "reason": note,
        },
        causation_id=failure_event.id,
        correlation_id=failure_event.correlation_id,
    ))
    emitted.append(applied.id)
    return WorkflowResumeApplyResult(
        checkpoint,
        True,
        "stage replan trigger emitted",
        emitted,
    )


def _apply_batch_checkpoint(
    writer: EventWriter,
    checkpoint: WorkflowBatchResumeCheckpoint,
    *,
    state_dir: Path,
    gate_dispatcher=None,
    override_task_map_ref: str = "",
    events: list[ZfEvent] | None = None,
    project_root: Path | None = None,
    # FIX-2:batch 侧暂不支持强制路由,仅收下参数保持调用面一致;
    # per-task 侧见 _apply_checkpoint 的 forced_gate_dispatch。
    force_gate_dispatch: bool = False,
) -> WorkflowResumeApplyResult:
    emitted: list[str] = []
    superseded_reason = _batch_checkpoint_superseded_reason(events or [], checkpoint)
    if superseded_reason:
        return _reject_batch(
            writer,
            checkpoint,
            emitted,
            superseded_reason,
        )
    if (
        override_task_map_ref
        and checkpoint.safe_resume_action in {
            "repair_failed_children",
            "trigger_rework",
        }
        and not Path(override_task_map_ref).is_file()
    ):
        reason = f"override task_map_ref not found: {override_task_map_ref}"
        return WorkflowResumeApplyResult(
            checkpoint,
            False,
            f"rejected: {reason}",
            _append_batch_rejected(writer, checkpoint, emitted, reason),
        )
    planned_event = writer.append(_batch_planned_event(checkpoint))
    emitted.append(planned_event.id)
    checkpoint_event = writer.append(_batch_checkpoint_event(checkpoint, planned_event.id))
    emitted.append(checkpoint_event.id)

    if checkpoint.safe_resume_action == "repair_failed_children":
        task_ids = _task_ids_from_failed_children(
            checkpoint.failed_children,
            state_dir=state_dir,
            fanout_id=checkpoint.fanout_id,
            task_map_ref=override_task_map_ref or checkpoint.task_map_ref,
        )
        failed_task_ids = list(task_ids)
        if task_ids:
            from zf.runtime.rework_task_scope import expand_rework_task_ids

            task_ids = expand_rework_task_ids(
                task_ids,
                task_map_ref=override_task_map_ref or checkpoint.task_map_ref,
                state_dir=state_dir,
                project_root=project_root or state_dir.parent,
                completed_task_ids=set(checkpoint.completed_task_ids),
            )
        resume_scope = (
            "failed_children_and_downstream"
            if task_ids != failed_task_ids
            else "failed_children_only"
            if task_ids
            else "all_tasks_rework"
        )
        return _apply_batch_task_map_ready(
            writer,
            checkpoint,
            emitted,
            reason=(
                "failed children rework requested"
                if task_ids
                else "reader fanout failure rework requested"
            ),
            task_ids=task_ids,
            resume_scope=resume_scope,
            state_dir=state_dir,
            project_root=project_root,
            gate_dispatcher=gate_dispatcher,
            override_task_map_ref=override_task_map_ref,
        )
    if checkpoint.safe_resume_action == "resume_queued_children":
        task_ids = _task_ids_from_failed_children(
            checkpoint.pending_children,
            state_dir=state_dir,
            fanout_id=checkpoint.fanout_id,
            task_map_ref=override_task_map_ref or checkpoint.task_map_ref,
        )
        if not task_ids:
            return _reject_batch(
                writer,
                checkpoint,
                emitted,
                "missing queued task ids",
            )
        return _apply_batch_task_map_ready(
            writer,
            checkpoint,
            emitted,
            reason="scheduler queue timeout resumed",
            task_ids=task_ids,
            resume_scope="gap_tasks_only",
            state_dir=state_dir,
            gate_dispatcher=gate_dispatcher,
            override_task_map_ref=override_task_map_ref,
        )
    if checkpoint.safe_resume_action == "trigger_rework":
        return _apply_batch_task_map_ready(
            writer,
            checkpoint,
            emitted,
            reason="candidate rework requested",
            task_ids=[],
            resume_scope="all_tasks_rework",
            state_dir=state_dir,
            gate_dispatcher=gate_dispatcher,
            override_task_map_ref=override_task_map_ref,
        )
    if checkpoint.safe_resume_action == "reemit_candidate_ready":
        return _apply_batch_candidate_ready(
            writer,
            checkpoint,
            emitted,
            gate_dispatcher=gate_dispatcher,
        )
    return WorkflowResumeApplyResult(
        checkpoint,
        False,
        f"rejected: unsupported batch resume action {checkpoint.safe_resume_action}",
        _append_batch_rejected(
            writer,
            checkpoint,
            emitted,
            f"unsupported batch resume action {checkpoint.safe_resume_action}",
        ),
    )


def _collapse_batch_checkpoints(
    batch_checkpoints: list[WorkflowBatchResumeCheckpoint],
) -> tuple[list[WorkflowBatchResumeCheckpoint], list[WorkflowBatchResumeCheckpoint]]:
    """avbs-r4 F12: rescan 把账本里每条未处理拒绝各自展开成 checkpoint,
    重启后同 pdd 4 连发 resume batch,全靠 fanout supersede 兜底(浪费
    记账并诱发 cap 污染)。同 (pdd, action) 只保留最后一个——投影按事件
    序构建,最后即最新。
    """
    latest: dict[tuple[str, str], int] = {}
    for idx, checkpoint in enumerate(batch_checkpoints):
        key = (
            str(checkpoint.pdd_id or checkpoint.fanout_id or checkpoint.checkpoint_id),
            str(checkpoint.safe_resume_action),
        )
        latest[key] = idx
    kept_indexes = set(latest.values())
    kept: list[WorkflowBatchResumeCheckpoint] = []
    collapsed: list[WorkflowBatchResumeCheckpoint] = []
    for idx, checkpoint in enumerate(batch_checkpoints):
        (kept if idx in kept_indexes else collapsed).append(checkpoint)
    return kept, collapsed


def _apply_batch_task_map_ready(
    writer: EventWriter,
    checkpoint: WorkflowBatchResumeCheckpoint,
    emitted: list[str],
    *,
    reason: str,
    task_ids: list[str],
    resume_scope: str,
    state_dir: Path,
    project_root: Path | None = None,
    gate_dispatcher=None,
    override_task_map_ref: str = "",
) -> WorkflowResumeApplyResult:
    if not checkpoint.pdd_id:
        return _reject_batch(writer, checkpoint, emitted, "missing pdd_id")
    if not checkpoint.task_map_ref:
        return _reject_batch(writer, checkpoint, emitted, "missing task_map_ref")
    if resume_scope == "failed_children_only" and not task_ids:
        return _reject_batch(writer, checkpoint, emitted, "missing failed task_ids")
    source_commit = checkpoint.source_commit or checkpoint.candidate_base_commit
    candidate_base = checkpoint.candidate_base_commit or source_commit
    if not source_commit or not candidate_base:
        # A plan/reader-stage rework (e.g. refactor flow-plan whose gate rejected
        # the synth's plan) has no candidate yet, so candidate_base_commit is
        # empty. Its rework base is the workflow target_ref (e.g. master), not a
        # candidate commit — without this fallback the resume dead-ends with
        # "missing source_commit/candidate_base_commit" and the rework never fires.
        fallback_base = str(checkpoint.target_ref or "").strip()
        if fallback_base:
            source_commit = source_commit or fallback_base
            candidate_base = candidate_base or fallback_base
        else:
            return _reject_batch(
                writer,
                checkpoint,
                emitted,
                "missing source_commit/candidate_base_commit",
            )
    task_map_ref, task_map_repair = _task_map_ref_for_batch_resume(
        state_dir,
        checkpoint,
        override_task_map_ref=override_task_map_ref,
    )
    payload: dict[str, Any] = {
        **_resume_plan_identity(state_dir, checkpoint),
        "pdd_id": checkpoint.pdd_id,
        "feature_id": checkpoint.feature_id or checkpoint.pdd_id,
        "trace_id": checkpoint.trace_id or checkpoint.fanout_id,
        "upstream_fanout_id": checkpoint.upstream_fanout_id or checkpoint.fanout_id,
        "task_map_ref": task_map_ref,
        "source_index_ref": checkpoint.source_index_ref,
        "source_commit": source_commit,
        "candidate_base_commit": candidate_base,
        "target_ref": checkpoint.target_ref,
        "candidate_ref": checkpoint.candidate_ref,
        "candidate_head_commit": checkpoint.candidate_head_commit,
        "rework_of": checkpoint.source_event_id,
        "rework_attempt": 1,
        "rework_source": checkpoint.source_event_type,
        "source": "workflow_resume_batch",
        "resume_scope": resume_scope,
        "resume_checkpoint_ref": checkpoint.checkpoint_id,
        "idempotency_key": checkpoint.checkpoint_id,
        "failed_children": list(checkpoint.failed_children),
        "completed_task_ids": list(checkpoint.completed_task_ids),
        "operator_authorized": bool(checkpoint.escalated),
        "operator_recovery": {
            "upstream_fanout_id": checkpoint.upstream_fanout_id or checkpoint.fanout_id,
            "source": "workflow_resume_batch",
        },
    }
    if task_map_repair:
        payload["task_map_repair"] = task_map_repair
    from zf.runtime.resume_plan_preview import resumed_plan_refs

    payload.update(resumed_plan_refs(
        payload, writer.event_log.read_all(), state_dir=state_dir, project_root=project_root,
    ))
    if task_ids:
        payload["task_ids"] = list(task_ids)
    # avbs-r4 F2: findings 随 rework 走(orchestrator_fanout 已有
    # rework_feedback → child briefing 管线,此前 batch 不填该键 = 盲 rework)
    if getattr(checkpoint, "rework_feedback", None):
        feedback = _writer_resume_feedback(
            payload,
            list(checkpoint.rework_feedback),
        )
        if feedback:
            payload["rework_feedback"] = feedback
    event = writer.append(ZfEvent(
        type="task_map.ready",
        actor="zf-cli",
        payload=payload,
        causation_id=checkpoint.blocking_event_id or checkpoint.source_event_id,
        correlation_id=checkpoint.trace_id or None,
    ))
    emitted.append(event.id)
    dispatcher_error = _dispatch_resume_event(gate_dispatcher, event)
    if dispatcher_error:
        return WorkflowResumeApplyResult(
            checkpoint,
            False,
            f"rejected: batch dispatcher failed: {dispatcher_error}",
            _append_batch_rejected(
                writer,
                checkpoint,
                emitted,
                f"batch dispatcher failed: {dispatcher_error}",
            ),
        )
    applied = writer.append(_batch_applied_event(checkpoint, reason, event.id))
    emitted.append(applied.id)
    return WorkflowResumeApplyResult(checkpoint, True, reason, emitted)


_RESUME_PLAN_IDENTITY_KEYS = (
    "workflow_run_id",
    "flow_kind",
    "requirement_spec_ref",
    "requirement_spec_digest",
    "objective_ref",
    "prd_ref",
    "issue_ref",
    "task_map_generation",
    "plan_artifact_package_id",
    "plan_artifact_package_ref",
    "plan_artifact_package_digest",
    "run_contract_ref",
    "run_contract_digest",
    "goal_claim_set_ref",
    "goal_claim_set_digest",
)


def _writer_resume_feedback(
    payload: Mapping[str, Any], feedback: list[str],
) -> list[str]:
    """Preserve findings unless their supersession is proven by evidence."""

    return feedback


def _resume_plan_identity(
    state_dir: Path,
    checkpoint: WorkflowBatchResumeCheckpoint,
) -> dict[str, Any]:
    """Recover the current Package identity from the fanout being resumed."""

    try:
        events = EventLog(Path(state_dir) / "events.jsonl").read_all()
    except OSError:
        return {}
    fanout_ids = {
        value
        for value in (
            checkpoint.upstream_fanout_id,
            checkpoint.fanout_id,
        )
        if value
    }
    fanout: ZfEvent | None = None
    for event in reversed(events):
        payload = event.payload if isinstance(event.payload, dict) else {}
        if (
            event.type == "fanout.started"
            and str(payload.get("fanout_id") or "") in fanout_ids
        ):
            fanout = event
            break
    if fanout is None or not isinstance(fanout.payload, dict):
        return {}

    source: dict[str, Any] = {}
    children = fanout.payload.get("expected_children")
    for child in children if isinstance(children, list) else []:
        if not isinstance(child, dict):
            continue
        child_payload = (
            child.get("payload")
            if isinstance(child.get("payload"), dict)
            else {}
        )
        source = {**child_payload, **child}
        if not checkpoint.failed_children or str(child.get("child_id") or "") in set(
            checkpoint.failed_children
        ):
            break

    trigger_event_id = str(fanout.payload.get("trigger_event_id") or "")
    if trigger_event_id:
        trigger = next(
            (event for event in events if event.id == trigger_event_id),
            None,
        )
        if trigger is not None and isinstance(trigger.payload, dict):
            source = {**trigger.payload, **source}
    return {
        key: source[key]
        for key in _RESUME_PLAN_IDENTITY_KEYS
        if source.get(key) not in (None, "")
    }


def _apply_batch_candidate_ready(
    writer: EventWriter,
    checkpoint: WorkflowBatchResumeCheckpoint,
    emitted: list[str],
    *,
    gate_dispatcher=None,
    registration_binding: dict[str, Any] | None = None,
) -> WorkflowResumeApplyResult:
    missing = [
        name for name, value in {
            "fanout_id": checkpoint.fanout_id,
            "pdd_id": checkpoint.pdd_id,
            "candidate_ref": checkpoint.candidate_ref,
            "candidate_base_commit": checkpoint.candidate_base_commit,
            "candidate_head_commit": checkpoint.candidate_head_commit,
            "completed_task_ids": checkpoint.completed_task_ids,
        }.items()
        if not value
    ]
    if missing:
        return _reject_batch(
            writer,
            checkpoint,
            emitted,
            "missing candidate.ready fields: " + ", ".join(missing),
        )
    payload = {
        "fanout_id": checkpoint.fanout_id,
        "upstream_fanout_id": checkpoint.upstream_fanout_id or checkpoint.fanout_id,
        "pdd_id": checkpoint.pdd_id,
        "feature_id": checkpoint.feature_id or checkpoint.pdd_id,
        "trace_id": checkpoint.trace_id or checkpoint.fanout_id,
        "workflow_run_id": checkpoint.workflow_run_id or checkpoint.trace_id,
        "flow_kind": checkpoint.flow_kind or checkpoint.request_kind,
        "request_kind": checkpoint.request_kind or checkpoint.flow_kind,
        "candidate_snapshot_event_id": checkpoint.candidate_snapshot_event_id,
        "freeze_id": checkpoint.freeze_id,
        "candidate_ref": checkpoint.candidate_ref,
        "candidate_base_commit": checkpoint.candidate_base_commit,
        "candidate_head_commit": checkpoint.candidate_head_commit,
        "diff_ref": checkpoint.diff_ref or (
            f"{checkpoint.candidate_base_commit}.."
            f"{checkpoint.candidate_head_commit}"
        ),
        "completed_task_ids": list(checkpoint.completed_task_ids),
        "task_map_ref": checkpoint.task_map_ref,
        "source_index_ref": checkpoint.source_index_ref,
        "source": "workflow_resume_batch",
        "resume_checkpoint_ref": checkpoint.checkpoint_id,
        "idempotency_key": checkpoint.checkpoint_id,
        "rework_of": checkpoint.source_event_id,
        "rework_source": checkpoint.source_event_type,
        "operator_recovery": {
            "upstream_fanout_id": checkpoint.upstream_fanout_id or checkpoint.fanout_id,
            "source": "workflow_resume_batch",
        },
    }
    if registration_binding:
        payload.update(registration_binding)
    events = writer.event_log.read_all()
    reason = batch_candidate_replay_rejection(events, payload)
    if not reason and not registration_binding:
        from zf.runtime.writer_candidate_replay import writer_candidate_source
        try:
            producer = writer_candidate_source(events, checkpoint)
        except ValueError as exc:
            return _reject_batch(writer, checkpoint, emitted, str(exc))
        if producer:
            upstream = producer.payload["fanout_id"]
            payload = {**producer.payload, **payload, "fanout_id": upstream, "upstream_fanout_id": upstream,
                       "operator_recovery": {**payload["operator_recovery"], "upstream_fanout_id": upstream},
                       "candidate_event_id": producer.id, "candidate_snapshot_event_id": ""}

    if reason:
        return _reject_batch(writer, checkpoint, emitted, reason)
    event = writer.append(ZfEvent(
        type="candidate.ready",
        origin="kernel",
        actor="zf-cli",
        payload=payload,
        causation_id=checkpoint.blocking_event_id or checkpoint.source_event_id,
        correlation_id=checkpoint.trace_id or None,
    ))
    emitted.append(event.id)
    dispatcher_error = _dispatch_resume_event(gate_dispatcher, event)
    if dispatcher_error:
        return WorkflowResumeApplyResult(
            checkpoint,
            False,
            f"rejected: batch dispatcher failed: {dispatcher_error}",
            _append_batch_rejected(
                writer,
                checkpoint,
                emitted,
                f"batch dispatcher failed: {dispatcher_error}",
            ),
        )
    applied = writer.append(_batch_applied_event(
        checkpoint,
        "candidate.ready re-emitted",
        event.id,
    ))
    emitted.append(applied.id)
    return WorkflowResumeApplyResult(
        checkpoint,
        True,
        "candidate.ready re-emitted",
        emitted,
    )


def _apply_stage_dispatch(
    store: TaskStore,
    writer: EventWriter,
    checkpoint: WorkflowResumeCheckpoint,
    emitted: list[str],
) -> WorkflowResumeApplyResult:
    task = store.get(checkpoint.task_id)
    if task is None:
        return WorkflowResumeApplyResult(
            checkpoint,
            False,
            "rejected: task not found",
            _append_rejected(writer, checkpoint, emitted, "task not found"),
        )
    target_status = _target_status(checkpoint.expected_next_role, task.status)
    if target_status != task.status:
        # P0-2 (2026-07-09): event-first. Append the event BEFORE the projection
        # so a crash between them cannot leave events.jsonl (the single truth)
        # missing the transition while kanban already shows it. already-done
        # re-derives from events, so a lagging projection self-heals on rebuild.
        status_event = writer.append(ZfEvent(
            type="task.status_changed",
            actor="zf-cli",
            task_id=checkpoint.task_id,
            payload={
                "from": task.status,
                "to": target_status,
                "source": "workflow_resume",
                "trigger_event": checkpoint.source_event_type,
                "trigger_event_id": checkpoint.last_trusted_event_id,
                "idempotency_key": checkpoint.idempotency_key,
            },
            causation_id=checkpoint.last_trusted_event_id or None,
        ))
        emitted.append(status_event.id)
        store.update(checkpoint.task_id, status=target_status)
    assigned = writer.append(ZfEvent(
        type="task.assigned",
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload={
            "role": checkpoint.expected_next_role,
            "assignee": checkpoint.expected_next_role,
            "source": "workflow_resume",
            "trigger_event": checkpoint.source_event_type,
            "trigger_event_id": checkpoint.last_trusted_event_id,
            "effective_trigger_event": checkpoint.source_event_type,
            "idempotency_key": checkpoint.idempotency_key,
        },
        causation_id=checkpoint.last_trusted_event_id or None,
    ))
    emitted.append(assigned.id)
    dispatched = writer.append(ZfEvent(
        type="task.dispatched",
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload={
            "role": checkpoint.expected_next_role,
            "assignee": checkpoint.expected_next_role,
            "source": "workflow_resume",
            "trigger_event": checkpoint.source_event_type,
            "trigger_event_id": checkpoint.last_trusted_event_id,
            "effective_trigger_event": checkpoint.source_event_type,
            "idempotency_key": checkpoint.idempotency_key,
        },
        causation_id=assigned.id,
    ))
    emitted.append(dispatched.id)
    # P0-2: project the assignment only after task.assigned + task.dispatched are
    # durable, so a crash cannot leave assigned_to set with no assign event —
    # which already-done reads as "already dispatched" → task stuck assigned but
    # never actually sent.
    store.update(checkpoint.task_id, assigned_to=checkpoint.expected_next_role)
    applied = writer.append(_applied_event(checkpoint, "task dispatched"))
    emitted.append(applied.id)
    return WorkflowResumeApplyResult(checkpoint, True, "task dispatched", emitted)


def _apply_task_ref_repair(
    writer: EventWriter,
    checkpoint: WorkflowResumeCheckpoint,
    emitted: list[str],
) -> WorkflowResumeApplyResult:
    repair = writer.append(ZfEvent(
        type=TASK_REF_REPAIR_REQUESTED_EVENT,
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload={
            "task_id": checkpoint.task_id,
            "failure_class": "task_ref_handoff_deadend",
            "source_event_id": checkpoint.last_trusted_event_id,
            "blocking_event_id": checkpoint.blocking_event_id,
            "resume_checkpoint_ref": checkpoint.idempotency_key,
            "idempotency_key": checkpoint.idempotency_key,
            "reason": checkpoint.reason,
        },
        causation_id=checkpoint.last_trusted_event_id or None,
    ))
    emitted.append(repair.id)
    applied = writer.append(_applied_event(checkpoint, "task ref repair requested"))
    emitted.append(applied.id)
    return WorkflowResumeApplyResult(
        checkpoint,
        True,
        "task ref repair requested",
        emitted,
    )


def _apply_assignment_correction(
    store: TaskStore,
    writer: EventWriter,
    checkpoint: WorkflowResumeCheckpoint,
    emitted: list[str],
    *,
    config=None,
    state_dir: Path | None = None,
) -> WorkflowResumeApplyResult:
    task = store.get(checkpoint.task_id)
    target_role, target_reason = _resolve_rework_target_role(
        checkpoint,
        task,
        config=config,
        state_dir=state_dir,
    )
    if not target_role:
        return WorkflowResumeApplyResult(
            checkpoint,
            False,
            f"rejected: {target_reason}",
            _append_rejected(writer, checkpoint, emitted, target_reason),
        )
    if task is not None:
        store.update(
            checkpoint.task_id,
            status="in_progress" if task.status != "done" else task.status,
            assigned_to=target_role,
        )
    assigned = writer.append(ZfEvent(
        type="task.assigned",
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload={
            "role": target_role,
            "assignee": target_role,
            "source": "workflow_resume_assignment_correction",
            "target_resolution": target_reason,
            "reason": checkpoint.reason,
            "trigger_event": checkpoint.source_event_type,
            "trigger_event_id": checkpoint.last_trusted_event_id,
            "idempotency_key": checkpoint.idempotency_key,
        },
        causation_id=checkpoint.last_trusted_event_id or None,
    ))
    emitted.append(assigned.id)
    applied = writer.append(_applied_event(checkpoint, "assignment corrected"))
    emitted.append(applied.id)
    return WorkflowResumeApplyResult(
        checkpoint,
        True,
        "assignment corrected",
        emitted,
    )


def _apply_rework_dispatch(
    store: TaskStore,
    writer: EventWriter,
    checkpoint: WorkflowResumeCheckpoint,
    emitted: list[str],
    *,
    config=None,
    state_dir: Path | None = None,
) -> WorkflowResumeApplyResult:
    task = store.get(checkpoint.task_id)
    target_role, target_reason = _resolve_rework_target_role(
        checkpoint,
        task,
        config=config,
        state_dir=state_dir,
    )
    if not target_role:
        return WorkflowResumeApplyResult(
            checkpoint,
            False,
            f"rejected: {target_reason}",
            _append_rejected(writer, checkpoint, emitted, target_reason),
        )
    if task is not None:
        store.update(
            checkpoint.task_id,
            status="in_progress",
            assigned_to=target_role,
        )
    rework = writer.append(ZfEvent(
        type="task.rework.requested",
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload={
            "task_id": checkpoint.task_id,
            "role": target_role,
            "assignee": target_role,
            "source": "workflow_resume",
            "target_resolution": target_reason,
            "reason": checkpoint.reason or "workflow resume rework",
            "trigger_event_type": checkpoint.source_event_type,
            "trigger_event_id": checkpoint.last_trusted_event_id,
            "expected_next_stage": checkpoint.expected_next_stage,
            "idempotency_key": checkpoint.idempotency_key,
        },
        causation_id=checkpoint.last_trusted_event_id or None,
    ))
    emitted.append(rework.id)
    assigned = writer.append(ZfEvent(
        type="task.assigned",
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload={
            "role": target_role,
            "assignee": target_role,
            "source": "workflow_resume_rework",
            "target_resolution": target_reason,
            "trigger_event": checkpoint.source_event_type,
            "trigger_event_id": checkpoint.last_trusted_event_id,
            "rework_request_event_id": rework.id,
            "idempotency_key": checkpoint.idempotency_key,
        },
        causation_id=rework.id,
    ))
    emitted.append(assigned.id)
    applied = writer.append(_applied_event(checkpoint, "rework requested"))
    emitted.append(applied.id)
    return WorkflowResumeApplyResult(checkpoint, True, "rework requested", emitted)


_CONTROL_REWORK_ROLES = {"", "orchestrator"}
_DESIGN_REWORK_ROLES = {"arch", "critic"}
_GENERIC_IMPL_ROLES = {"dev", "impl", "writer", "coding", "coding-agent"}


def _resolve_rework_target_role(
    checkpoint: WorkflowResumeCheckpoint,
    task,
    *,
    config=None,
    state_dir: Path | None = None,
) -> tuple[str, str]:
    requested = str(checkpoint.expected_next_role or "").strip()
    if not requested:
        requested = "dev"
    lane_task = _is_lane_task(task, config=config)
    if _role_allowed_for_resume_rework(requested, config=config, lane_task=lane_task):
        return requested, "checkpoint.expected_next_role"

    if lane_task or requested in _CONTROL_REWORK_ROLES:
        lane_role = _lane_impl_role_for_task(
            task,
            config=config,
            state_dir=state_dir,
        )
        if lane_role and _role_allowed_for_resume_rework(
            lane_role,
            config=config,
            lane_task=True,
        ):
            return lane_role, "lane_affinity.impl"

    contract = getattr(task, "contract", None)
    for source, candidate in (
        ("task.contract.owner_instance", getattr(contract, "owner_instance", "")),
        ("task.contract.owner_role", getattr(contract, "owner_role", "")),
        ("task.contract.rework_to", getattr(contract, "rework_to", "")),
    ):
        role = str(candidate or "").strip()
        if _role_allowed_for_resume_rework(role, config=config, lane_task=lane_task):
            return role, source

    if requested == "dev" and _role_allowed_for_resume_rework(
        "dev",
        config=config,
        lane_task=False,
    ):
        return "dev", "legacy.default_dev"

    return "", (
        "workflow resume rework target is not a runnable implementation role: "
        f"{requested or '<empty>'}"
    )


def _role_allowed_for_resume_rework(
    role: str,
    *,
    config=None,
    lane_task: bool,
) -> bool:
    name = str(role or "").strip()
    if not name or name in _CONTROL_REWORK_ROLES:
        return False
    if lane_task and name in _DESIGN_REWORK_ROLES:
        return False
    role_config = _role_config(config, name)
    if role_config is None:
        return config is None and name not in _DESIGN_REWORK_ROLES
    if lane_task and str(getattr(role_config, "role_kind", "") or "") == "reader":
        return False
    return True


def _role_config(config, name: str):
    for role in list(getattr(config, "roles", []) or []):
        if name in {
            str(getattr(role, "instance_id", "") or ""),
            str(getattr(role, "name", "") or ""),
        }:
            return role
    return None


def _is_lane_task(task, *, config=None) -> bool:
    if task is None:
        return False
    workflow = getattr(config, "workflow", None)
    if not getattr(workflow, "affinity_lanes", None):
        return False
    contract = getattr(task, "contract", None)
    evidence = getattr(contract, "evidence_contract", {}) or {}
    if not isinstance(evidence, dict):
        evidence = {}
    source = str(evidence.get("source") or "").strip()
    affinity_tag = str(evidence.get("affinity_tag") or "").strip()
    owner_role = str(getattr(contract, "owner_role", "") or "").strip()
    return bool(
        affinity_tag
        or source == "refactor_task_map"
        or owner_role.startswith("dev-")
        or owner_role in _GENERIC_IMPL_ROLES
    )


def _lane_impl_role_for_task(
    task,
    *,
    config=None,
    state_dir: Path | None = None,
) -> str:
    if task is None or config is None:
        return ""
    contract = getattr(task, "contract", None)
    evidence = getattr(contract, "evidence_contract", {}) or {}
    if not isinstance(evidence, dict):
        evidence = {}
    task_map_ref = _evidence_task_map_ref(evidence)
    task_map = _read_task_map(task_map_ref, state_dir=state_dir)
    affinity_key = str(task_map.get("affinity_key") or "affinity_tag").strip()
    affinity_tag = str(evidence.get(affinity_key) or evidence.get("affinity_tag") or "").strip()
    task_item = _task_map_item(task_map, str(getattr(task, "id", "") or ""))
    if not affinity_tag and task_item:
        affinity_tag = str(task_item.get(affinity_key) or task_item.get("affinity_tag") or "").strip()
    lane_id = ""
    if task_item:
        lane_id = str(task_item.get("lane_id") or task_item.get("lane") or "").strip()
    lane_map = task_map.get("lane_affinity_map")
    if not lane_id and isinstance(lane_map, dict) and affinity_tag:
        lane_id = str(lane_map.get(affinity_tag) or "").strip()
    if not lane_id and affinity_tag.startswith("lane"):
        lane_id = affinity_tag
    profile_name = str(task_map.get("lane_profile") or "").strip()
    profiles = getattr(getattr(config, "workflow", None), "affinity_lanes", {}) or {}
    profile = profiles.get(profile_name) if profile_name else None
    if profile is None and len(profiles) == 1:
        profile = next(iter(profiles.values()))
    if profile is None:
        return ""
    for lane in list(getattr(profile, "lanes", []) or []):
        if str(getattr(lane, "id", "") or "") == lane_id:
            return str(getattr(lane, "impl", "") or "").strip()
    dispatch_role = _impl_role_from_active_dispatch(task, profile)
    if dispatch_role:
        return dispatch_role
    return ""


def _impl_role_from_active_dispatch(task, profile) -> str:
    dispatch_id = str(getattr(task, "active_dispatch_id", "") or "").strip()
    if not dispatch_id:
        return ""
    for lane in list(getattr(profile, "lanes", []) or []):
        impl_role = str(getattr(lane, "impl", "") or "").strip()
        if impl_role and impl_role in dispatch_id:
            return impl_role
    return ""


def _evidence_task_map_ref(evidence: dict) -> str:
    refs = evidence.get("source_refs")
    if isinstance(refs, dict):
        return str(refs.get("task_map_ref") or "").strip()
    return ""


def _read_task_map(ref: str, *, state_dir: Path | None = None) -> dict:
    text = str(ref or "").strip()
    if not text:
        return {}
    path = Path(text)
    if not path.is_absolute() and state_dir is not None:
        path = Path(state_dir) / path
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _task_map_item(task_map: dict, task_id: str) -> dict:
    tasks = task_map.get("tasks")
    if not isinstance(tasks, list):
        return {}
    for item in tasks:
        if not isinstance(item, dict):
            continue
        if str(item.get("task_id") or item.get("id") or "") == task_id:
            return item
    return {}


def _apply_terminal_closeout(
    store: TaskStore,
    writer: EventWriter,
    checkpoint: WorkflowResumeCheckpoint,
    emitted: list[str],
) -> WorkflowResumeApplyResult:
    task = store.get(checkpoint.task_id)
    if task is None:
        return WorkflowResumeApplyResult(
            checkpoint,
            False,
            "rejected: task not found",
            _append_rejected(writer, checkpoint, emitted, "task not found"),
        )

    previous_status = task.status
    if task.status != "done":
        # P0-2 (2026-07-09): event-first. Append the terminal events BEFORE the
        # store projection (which, for a TERMINAL status, also archives + pops the
        # task). The old order projected/archived first, so a crash before the
        # events left events.jsonl missing the terminal record while the archive
        # showed done — and build() iterates active only, so it never re-emitted
        # them → the terminal event was lost forever. already-done re-derives from
        # events; applying the projection last self-heals on rebuild.
        status_changed = writer.append(ZfEvent(
            type="task.status_changed",
            actor="zf-cli",
            task_id=checkpoint.task_id,
            payload={
                "from": previous_status,
                "to": "done",
                "source": "workflow_resume",
                "trigger_event": checkpoint.source_event_type,
                "trigger_event_id": checkpoint.last_trusted_event_id,
                "idempotency_key": checkpoint.idempotency_key,
            },
            causation_id=checkpoint.last_trusted_event_id or None,
        ))
        emitted.append(status_changed.id)

    done_evidence = writer.append(ZfEvent(
        type="task.done.evidence",
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload={
            "task_id": checkpoint.task_id,
            "source": "workflow_resume",
            "trigger_event": checkpoint.source_event_type,
            "trigger_event_id": checkpoint.last_trusted_event_id,
            "source_event_id": checkpoint.last_trusted_event_id,
            "safe_resume_action": checkpoint.safe_resume_action,
            "idempotency_key": checkpoint.idempotency_key,
            "evidence_event_ids": list(checkpoint.evidence_event_ids),
            "reason": checkpoint.reason,
        },
        causation_id=checkpoint.last_trusted_event_id or None,
    ))
    emitted.append(done_evidence.id)
    # P0-2: project the terminal status only after both terminal events are
    # durable. For a TERMINAL status this archives + pops the task, so doing it
    # last guarantees the archive can never lead the events.jsonl truth.
    if task.status != "done":
        store.update(checkpoint.task_id, status="done")
    applied = writer.append(_applied_event(checkpoint, "task terminal closeout"))
    emitted.append(applied.id)
    return WorkflowResumeApplyResult(
        checkpoint,
        True,
        "task terminal closeout",
        emitted,
    )


def _emit_gate_unroutable(
    writer: EventWriter,
    checkpoint: WorkflowResumeCheckpoint,
    emitted: list[str],
    *,
    reason: str,
) -> None:
    try:
        event = writer.append(ZfEvent(
            type="workflow.resume.gate_unroutable",
            actor="zf-cli",
            task_id=checkpoint.task_id,
            payload={
                "task_id": checkpoint.task_id,
                "expected_next_stage": checkpoint.expected_next_stage,
                "expected_next_role": checkpoint.expected_next_role,
                "checkpoint_idempotency_key": checkpoint.idempotency_key,
                "reason": reason,
            },
            causation_id=checkpoint.last_trusted_event_id or None,
        ))
        emitted.append(event.id)
    except Exception:
        pass


def _apply_stalled(
    writer: EventWriter,
    checkpoint: WorkflowResumeCheckpoint,
    emitted: list[str],
) -> WorkflowResumeApplyResult:
    stalled = writer.append(ZfEvent(
        type=STAGE_TRANSITION_STALLED_EVENT,
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload={
            "task_id": checkpoint.task_id,
            "source_event_id": checkpoint.last_trusted_event_id,
            "expected_next_stage": checkpoint.expected_next_stage,
            "expected_role_family": checkpoint.expected_next_role,
            "safe_resume_action": checkpoint.safe_resume_action,
            "idempotency_key": checkpoint.idempotency_key,
            "reason": checkpoint.reason,
        },
        causation_id=checkpoint.last_trusted_event_id or None,
    ))
    emitted.append(stalled.id)
    applied = writer.append(_applied_event(checkpoint, "stage transition stalled"))
    emitted.append(applied.id)
    return WorkflowResumeApplyResult(
        checkpoint,
        True,
        "stage transition stalled",
        emitted,
    )


def _batch_planned_event(checkpoint: WorkflowBatchResumeCheckpoint) -> ZfEvent:
    return ZfEvent(
        type=WORKFLOW_RESUME_PLANNED_EVENT,
        actor="zf-cli",
        payload={
            **checkpoint.to_dict(),
            "checkpoint_kind": "batch",
            "idempotency_key": checkpoint.checkpoint_id,
        },
        causation_id=checkpoint.blocking_event_id or checkpoint.source_event_id or None,
    )


def _batch_checkpoint_event(
    checkpoint: WorkflowBatchResumeCheckpoint,
    planned_event_id: str,
) -> ZfEvent:
    return ZfEvent(
        type=WORKFLOW_RESUME_EVENT,
        origin="kernel",
        actor="zf-cli",
        payload={
            **checkpoint.to_dict(),
            "checkpoint_kind": "batch",
            "idempotency_key": checkpoint.checkpoint_id,
        },
        causation_id=planned_event_id,
    )


def _batch_applied_event(
    checkpoint: WorkflowBatchResumeCheckpoint,
    reason: str,
    emitted_event_id: str,
) -> ZfEvent:
    return ZfEvent(
        type=WORKFLOW_RESUME_APPLIED_EVENT,
        origin="kernel",
        actor="zf-cli",
        payload={
            **checkpoint.to_dict(),
            "checkpoint_kind": "batch",
            "idempotency_key": checkpoint.checkpoint_id,
            "emitted_event_id": emitted_event_id,
            "reason": reason,
        },
        causation_id=checkpoint.blocking_event_id or checkpoint.source_event_id or None,
    )


def _applied_event(checkpoint: WorkflowResumeCheckpoint, reason: str) -> ZfEvent:
    return ZfEvent(
        type=WORKFLOW_RESUME_APPLIED_EVENT,
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload={
            "task_id": checkpoint.task_id,
            "safe_resume_action": checkpoint.safe_resume_action,
            "idempotency_key": checkpoint.idempotency_key,
            "source_event_id": checkpoint.last_trusted_event_id,
            "reason": reason,
        },
        causation_id=checkpoint.last_trusted_event_id or None,
    )


def _planned_event(checkpoint: WorkflowResumeCheckpoint) -> ZfEvent:
    return ZfEvent(
        type=WORKFLOW_RESUME_PLANNED_EVENT,
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload={
            "task_id": checkpoint.task_id,
            "safe_resume_action": checkpoint.safe_resume_action,
            "expected_next_stage": checkpoint.expected_next_stage,
            "expected_next_role": checkpoint.expected_next_role,
            "idempotency_key": checkpoint.idempotency_key,
            "source_event_id": checkpoint.last_trusted_event_id,
            "blocking_event_id": checkpoint.blocking_event_id,
            "reason": checkpoint.reason,
        },
        causation_id=checkpoint.last_trusted_event_id or None,
    )


def _append_rejected(
    writer: EventWriter,
    checkpoint: WorkflowResumeCheckpoint,
    emitted: list[str],
    reason: str,
) -> list[str]:
    rejected = writer.append(ZfEvent(
        type=WORKFLOW_RESUME_REJECTED_EVENT,
        actor="zf-cli",
        task_id=checkpoint.task_id,
        payload={
            "task_id": checkpoint.task_id,
            "safe_resume_action": checkpoint.safe_resume_action,
            "idempotency_key": checkpoint.idempotency_key,
            "source_event_id": checkpoint.last_trusted_event_id,
            "reason": reason,
        },
        causation_id=checkpoint.last_trusted_event_id or None,
    ))
    emitted.append(rejected.id)
    return emitted


def _append_batch_rejected(
    writer: EventWriter,
    checkpoint: WorkflowBatchResumeCheckpoint,
    emitted: list[str],
    reason: str,
) -> list[str]:
    rejected = writer.append(ZfEvent(
        type=WORKFLOW_RESUME_REJECTED_EVENT,
        actor="zf-cli",
        payload={
            **checkpoint.to_dict(),
            "checkpoint_kind": "batch",
            "idempotency_key": checkpoint.checkpoint_id,
            "reason": reason,
        },
        causation_id=checkpoint.blocking_event_id or checkpoint.source_event_id or None,
    ))
    emitted.append(rejected.id)
    return emitted


def _task_map_ref_for_batch_resume(
    state_dir: Path,
    checkpoint: WorkflowBatchResumeCheckpoint,
    *,
    override_task_map_ref: str = "",
) -> tuple[str, dict[str, Any]]:
    override = str(override_task_map_ref or "").strip()
    if override:
        override_path = Path(override)
        if not override_path.is_file():
            raise FileNotFoundError(
                f"override task_map_ref does not exist: {override}"
            )
        return str(override_path), {
            "kind": "operator_task_map_override",
            "original_task_map_ref": checkpoint.task_map_ref,
            "repaired_task_map_ref": str(override_path),
        }
    original_ref = checkpoint.task_map_ref
    path = Path(original_ref)
    if not path.is_file():
        return original_ref, {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return original_ref, {}
    if not isinstance(payload, dict):
        return original_ref, {}
    changed = _quote_task_map_filter_globs(payload)
    if not changed:
        return original_ref, {}
    out_path = (
        Path(state_dir)
        / "artifacts"
        / "workflow-resume"
        / checkpoint.checkpoint_id
        / "task_map.json"
    )
    atomic_write_text(
        out_path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return str(out_path), {
        "kind": "quote_unquoted_shell_glob_filters",
        "original_task_map_ref": original_ref,
        "repaired_task_map_ref": str(out_path),
    }


_UNQUOTED_FILTER_GLOB_RE = re.compile(
    r"(?P<sep>^|\s)(?P<option>--filter\s+)"
    r"(?P<value>(?!['\"])[^\s;|&]+[*?][^\s;|&]*)"
)


def _quote_task_map_filter_globs(payload: dict[str, Any]) -> bool:
    changed = False
    tasks = payload.get("tasks")
    if not isinstance(tasks, list):
        return False
    for task in tasks:
        if not isinstance(task, dict):
            continue
        command = task.get("verification")
        if not isinstance(command, str):
            continue
        fixed = _UNQUOTED_FILTER_GLOB_RE.sub(
            lambda match: (
                f"{match.group('sep')}{match.group('option')}"
                f"'{match.group('value')}'"
            ),
            command,
        )
        if fixed == command:
            continue
        task["verification"] = fixed
        changed = True
    return changed


def _reject_batch(
    writer: EventWriter,
    checkpoint: WorkflowBatchResumeCheckpoint,
    emitted: list[str],
    reason: str,
) -> WorkflowResumeApplyResult:
    return WorkflowResumeApplyResult(
        checkpoint,
        False,
        f"rejected: {reason}",
        _append_batch_rejected(writer, checkpoint, emitted, reason),
    )


def _batch_idempotency_seen(
    events: list[ZfEvent],
    checkpoint: WorkflowBatchResumeCheckpoint,
) -> bool:
    if checkpoint.safe_resume_action == "reemit_candidate_ready":
        return _candidate_reverify_checkpoint_recovered(events, checkpoint)
    seen = False
    invalidated = False
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        if (
            _payload_has_resume_marker(payload, checkpoint.checkpoint_id)
            and event.type in {
            WORKFLOW_RESUME_APPLIED_EVENT,
            WORKFLOW_RESUME_REJECTED_EVENT,
            "task_map.ready",
            "candidate.ready",
            "orchestrator.replan_requested",
            }
        ):
            seen = True
            continue
        if not seen or event.type != "fanout.cancelled":
            continue
        reason = str(payload.get("reason") or payload.get("error") or "")
        stage_id = str(payload.get("stage_id") or "")
        if (
            "task_map validation failed" in reason
            and (not stage_id or stage_id == checkpoint.stage_id)
        ):
            invalidated = True
        if "writer fanout task_map has no tasks" in reason:
            invalidated = True
    return seen and not invalidated


def _idempotency_seen(events: list[ZfEvent], key: str) -> bool:
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        if str(payload.get("idempotency_key") or "") == key:
            if event.type in {
                WORKFLOW_RESUME_APPLIED_EVENT,
                WORKFLOW_RESUME_REJECTED_EVENT,
                "task.assigned",
                "task.rework.requested",
                "task_map.ready",
                "candidate.ready",
                "orchestrator.replan_requested",
                TASK_REF_REPAIR_REQUESTED_EVENT,
                STAGE_TRANSITION_STALLED_EVENT,
            }:
                return True
    return False


def _idempotent_resume_effect_seen(
    store: TaskStore,
    events: list[ZfEvent],
    checkpoint: WorkflowResumeCheckpoint,
) -> bool:
    """Return whether an existing idempotency marker has the intended effect.

    Older ``needs_terminal_closeout`` recovery emitted only
    ``stage.transition.stalled`` plus ``workflow.resume.applied``. That marker
    must not permanently block a later deterministic closeout when the task is
    still active.
    """

    if checkpoint.safe_resume_action != "needs_terminal_closeout":
        return True
    task = store.get(checkpoint.task_id)
    if task is not None and task.status == "done":
        return True
    for event in events:
        if event.task_id != checkpoint.task_id:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if str(payload.get("idempotency_key") or "") != checkpoint.idempotency_key:
            continue
        if event.type in {"task.done", "task.done.evidence"}:
            return True
        if (
            event.type == "task.status_changed"
            and str(payload.get("to") or payload.get("status") or "") == "done"
        ):
            return True
    return False


def _semantically_duplicate_resume_pending(
    events: list[ZfEvent],
    checkpoint: WorkflowResumeCheckpoint,
) -> bool:
    if checkpoint.safe_resume_action not in {
        "needs_rework_dispatch",
        "needs_assignment_correction",
    }:
        return False
    latest_match_idx = -1
    for idx, event in enumerate(events):
        if event.type != WORKFLOW_RESUME_APPLIED_EVENT:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if str(event.task_id or payload.get("task_id") or "") != checkpoint.task_id:
            continue
        if str(payload.get("safe_resume_action") or "") != checkpoint.safe_resume_action:
            continue
        if str(payload.get("expected_next_stage") or "") != checkpoint.expected_next_stage:
            continue
        if str(payload.get("reason") or "") != checkpoint.reason:
            continue
        latest_match_idx = idx
    if latest_match_idx < 0:
        return False
    return not _resume_progress_after_index(events, latest_match_idx, checkpoint.task_id)


_RESUME_DOWNSTREAM_PROGRESS_EVENTS = frozenset({
    "task.assigned",
    "task.dispatched",
    "task.rework.requested",
    "task.ref.updated",
    "dev.build.done",
    "dev.failed",
    "review.approved",
    "review.rejected",
    "test.passed",
    "test.failed",
    "verify.passed",
    "verify.failed",
    "task.done.evidence",
    "task.done",
})


def _resume_progress_after_index(
    events: list[ZfEvent],
    start_idx: int,
    task_id: str,
) -> bool:
    for event in events[start_idx + 1:]:
        if event.type not in _RESUME_DOWNSTREAM_PROGRESS_EVENTS:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        event_task_id = str(event.task_id or payload.get("task_id") or "")
        if not event_task_id or event_task_id == task_id:
            return True
    return False


_QUEUED_CHILD_TASK_ID_RE = re.compile(
    r"^queued-(?P<task_id>[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-\d+)-\d+$"
)
_TASK_ID_SUFFIX_RE = re.compile(
    r"(?P<task_id>[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-\d+)$"
)


def _task_id_from_failed_child(raw: str) -> str:
    text = str(raw or "").strip()
    queued_match = _QUEUED_CHILD_TASK_ID_RE.match(text)
    if queued_match:
        return queued_match.group("task_id")
    suffix_match = _TASK_ID_SUFFIX_RE.search(text)
    if suffix_match:
        return suffix_match.group("task_id")
    return ""


def _task_ids_from_failed_children(
    failed_children: list[str],
    *,
    state_dir: Path | None = None,
    fanout_id: str = "",
    task_map_ref: str = "",
) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    fanout_child_tasks = _task_ids_by_fanout_child(
        state_dir=state_dir,
        fanout_id=fanout_id,
    )
    task_map_tasks = _task_map_tasks_by_child_hint(task_map_ref)
    for raw in failed_children:
        text = str(raw or "").strip()
        if not text or text.startswith("candidate:"):
            continue
        task_id = (
            fanout_child_tasks.get(text, "")
            or _task_id_from_task_map_hint(text, task_map_tasks)
            or _task_id_from_failed_child(text)
        )
        if task_id and task_id not in seen:
            seen.add(task_id)
            out.append(task_id)
    return out


def _task_ids_by_fanout_child(
    *,
    state_dir: Path | None,
    fanout_id: str,
) -> dict[str, str]:
    if state_dir is None or not fanout_id:
        return {}
    manifest_path = Path(state_dir) / "fanouts" / fanout_id / "manifest.json"
    if not manifest_path.is_file():
        return {}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    children = manifest.get("children")
    if not isinstance(children, list):
        return {}
    out: dict[str, str] = {}
    for child in children:
        if not isinstance(child, dict):
            continue
        child_id = str(child.get("child_id") or "").strip()
        if not child_id:
            continue
        payload = child.get("payload")
        payload = payload if isinstance(payload, dict) else {}
        task_id = next((
            str(value or "").strip()
            for value in (
                child.get("task_id"),
                payload.get("task_id"),
                payload.get("upstream_task_id"),
            )
            if str(value or "").strip()
        ), "")
        if task_id:
            out[child_id] = task_id
    return out


def _task_map_tasks_by_child_hint(task_map_ref: str) -> list[dict[str, str]]:
    ref = str(task_map_ref or "").strip()
    if not ref:
        return []
    path = Path(ref)
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    tasks = payload.get("tasks") if isinstance(payload, dict) else None
    if not isinstance(tasks, list):
        return []
    out: list[dict[str, str]] = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        task_id = _first_task_id(task.get("task_id"), task.get("id"))
        if not task_id:
            continue
        hints = {
            "task_id": task_id,
            "affinity_tag": str(task.get("affinity_tag") or "").strip(),
            "child_id": str(task.get("child_id") or "").strip(),
            "upstream_child_id": str(task.get("upstream_child_id") or "").strip(),
        }
        out.append(hints)
    return out


def _task_id_from_task_map_hint(
    failed_child: str,
    tasks: list[dict[str, str]],
) -> str:
    normalized_child = _normalize_child_hint(failed_child)
    if not normalized_child:
        return ""
    for task in tasks:
        task_id = task.get("task_id", "")
        for key in ("task_id", "child_id", "upstream_child_id"):
            hint = _normalize_child_hint(task.get(key, ""))
            if hint and hint == normalized_child:
                return task_id
        affinity = _normalize_child_hint(task.get("affinity_tag", ""))
        if affinity and (
            normalized_child == affinity
            or normalized_child.endswith(f"-{affinity}")
            or f"-{affinity}-" in normalized_child
        ):
            return task_id
    return ""


def _normalize_child_hint(value: object) -> str:
    text = str(value or "").strip().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def _first_task_id(*values: object) -> str:
    for value in values:
        text = str(value or "").strip()
        if _TASK_ID_SUFFIX_RE.fullmatch(text):
            return text
    return ""


def _dispatch_resume_event(gate_dispatcher, event: ZfEvent) -> str:
    if gate_dispatcher is None:
        return ""
    try:
        gate_dispatcher(event)
    except Exception as exc:
        return str(exc)
    return ""


def _target_status(role: str, current: str) -> str:
    normalized = role.strip().lower()
    if normalized.startswith(("review", "critic", "code_review")):
        return "review"
    if normalized.startswith(
        ("verify", "verifier", "test", "tester", "qa", "judge")
    ):
        return "testing"
    if normalized.startswith(("dev", "developer", "builder", "writer", "arch")):
        return "in_progress"
    return current


def _resume_context_rejections(
    state_dir: Path,
    config: object,
    *,
    project_root: Path | None,
) -> list[dict[str, str]]:
    if project_root is None:
        return []
    root = Path(project_root).resolve()
    actual_state_dir = Path(state_dir).resolve()
    rejections: list[dict[str, str]] = []
    session_path = actual_state_dir / "session.yaml"
    session_root: Path | None = None
    if session_path.exists():
        try:
            from zf.core.state.session import SessionStore

            session = SessionStore(session_path).load()
            session_root = (
                Path(session.project_root).resolve()
                if session.project_root else None
            )
        except Exception as exc:
            rejections.append({
                "code": "session_unreadable",
                "reason": str(exc),
                "session_path": str(session_path),
            })

    configured_state_dir = str(
        getattr(getattr(config, "project", None), "state_dir", "") or ""
    )
    if configured_state_dir:
        expected = Path(configured_state_dir)
        if not expected.is_absolute():
            expected = root / expected
        expected = expected.resolve()
        runtime_override_allowed = (
            _state_dir_matches_env_override(actual_state_dir, root)
            or (session_root is not None and session_root == root)
        )
        if expected != actual_state_dir and not runtime_override_allowed:
            rejections.append({
                "code": "state_dir_mismatch",
                "reason": "state dir does not match zf.yaml project.state_dir",
                "expected_state_dir": str(expected),
                "actual_state_dir": str(actual_state_dir),
            })

    if session_root is not None and session_root != root:
        rejections.append({
            "code": "session_project_root_mismatch",
            "reason": "session.yaml project_root does not match current project root",
            "expected_project_root": str(root),
            "actual_project_root": str(session_root),
            "session_path": str(session_path),
        })

    return rejections


def _state_dir_matches_env_override(actual_state_dir: Path, project_root: Path) -> bool:
    raw = os.environ.get("ZF_STATE_DIR", "").strip()
    if not raw:
        return False
    env_state_dir = Path(raw).expanduser()
    if not env_state_dir.is_absolute():
        env_state_dir = project_root / env_state_dir
    try:
        return env_state_dir.resolve() == actual_state_dir
    except Exception:
        return False


__all__ = [
    "WorkflowResumeApplyResult",
    "apply_workflow_resume",
]
