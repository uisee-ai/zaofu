"""Workflow breakpoint resume projection and deterministic recovery actions."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import yaml

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.state.atomic_io import atomic_write_text
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.core.workflow.graph import compile_workflow_graph
from zf.runtime.candidate_freeze_recovery_identity import superseding_reader_freeze
from zf.runtime.candidate_rework import _feedback_lines_from_payload
from zf.runtime.failure_kind import (
    FAILURE_KIND_INFRA,
    failure_kind_from_payload,
    is_fanout_runtime_timeout_payload,
)
from zf.runtime.role_context import RoleContext, infer_role_context
from zf.runtime.workflow_operation_task_pipeline import (
    find_task_pipeline_budget_amendment,
)
from zf.runtime.workflow_reconciler import WorkflowGraphReconciler


WORKFLOW_RESUME_SCHEMA_VERSION = "workflow-resume.v0"
WORKFLOW_RESUME_EVENT = "workflow.resume.checkpoint"
WORKFLOW_RESUME_PLANNED_EVENT = "workflow.resume.planned"
WORKFLOW_RESUME_APPLIED_EVENT = "workflow.resume.applied"
WORKFLOW_RESUME_REJECTED_EVENT = "workflow.resume.rejected"
STAGE_TRANSITION_STALLED_EVENT = "stage.transition.stalled"
TASK_REF_REPAIR_REQUESTED_EVENT = "task.ref.repair.requested"
_REPLAYABLE_RUNTIME_STOPS = frozenset({"graceful_stop", "fast_stop", "zf_start_boot_reconcile"})
_CONTROL_REWORK_ROLES = {"", "orchestrator"}
_DESIGN_REWORK_ROLES = {"arch", "critic"}
_GENERIC_IMPL_ROLES = {"dev", "impl", "writer", "coding", "coding-agent"}
_CANDIDATE_ENVIRONMENT_FAILURE_CLASSES = frozenset({
    "candidate_dependency_missing",
    "candidate_environment_setup_failed",
})


def _candidate_environment_retry_only(payload: dict[str, Any]) -> bool:
    """Keep candidate setup failures out of task-level rework scope."""

    return (
        str(payload.get("failure_scope") or "") == "candidate"
        and str(payload.get("failure_class") or "")
        in _CANDIDATE_ENVIRONMENT_FAILURE_CLASSES
        and not _string_list(payload.get("failed_children"))
    )

@dataclass(frozen=True)
class WorkflowResumeCheckpoint:
    task_id: str
    last_trusted_event_id: str
    last_completed_stage: str
    expected_next_stage: str
    expected_next_role: str
    blocking_event_id: str
    safe_resume_action: str
    idempotency_key: str
    evidence_event_ids: list[str] = field(default_factory=list)
    reason: str = ""
    source_event_type: str = ""
    workflow_run_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class WorkflowBatchResumeCheckpoint:
    checkpoint_id: str
    source_event_id: str
    source_event_type: str
    blocking_event_id: str
    safe_resume_action: str
    pdd_id: str = ""
    feature_id: str = ""
    fanout_id: str = ""
    stage_id: str = ""
    trace_id: str = ""
    workflow_run_id: str = ""
    flow_kind: str = ""
    request_kind: str = ""
    candidate_snapshot_event_id: str = ""
    freeze_id: str = ""
    task_map_ref: str = ""
    source_index_ref: str = ""
    source_commit: str = ""
    target_ref: str = ""
    candidate_ref: str = ""
    candidate_base_commit: str = ""
    candidate_head_commit: str = ""
    diff_ref: str = ""
    upstream_fanout_id: str = ""
    completed_task_ids: list[str] = field(default_factory=list)
    failed_children: list[str] = field(default_factory=list)
    pending_children: list[str] = field(default_factory=list)
    evidence_event_ids: list[str] = field(default_factory=list)
    # avbs-r4 F2: reviewer findings 必须随 rework 走,否则盲 rework
    rework_feedback: list[str] = field(default_factory=list)
    reason: str = ""
    escalated: bool = False
    mutating_resume_supported: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class WorkflowOperationResumeCheckpoint:
    checkpoint_id: str
    operation_id: str
    request_hash: str
    workflow_run_id: str
    task_id: str
    parent_task_id: str
    status: str
    last_event_id: str
    safe_resume_action: str
    recovery_decision_event_id: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_workflow_resume_projection(
    state_dir: Path,
    config: object,
    *,
    events: list[ZfEvent] | None = None,
    tasks: list[Task] | None = None,
) -> dict[str, Any]:
    checkpoints = build_workflow_resume_checkpoints(
        state_dir,
        config,
        events=events,
        tasks=tasks,
    )
    pending = [
        item for item in checkpoints
        if item.safe_resume_action != "no_action"
    ]
    event_list = list(events if events is not None else _read_events(Path(state_dir)))
    batch_checkpoints = build_workflow_batch_resume_checkpoints(
        state_dir,
        events=event_list,
    )
    pending_batch = [
        item for item in batch_checkpoints
        if item.safe_resume_action != "no_action"
    ]
    stale_workers = build_stale_worker_diagnostics(state_dir)
    from zf.runtime.workflow_operation import reduce_workflow_operations

    workflow_operations = reduce_workflow_operations(event_list)
    operation_checkpoints = build_workflow_operation_resume_checkpoints(
        state_dir,
        events=event_list,
    )
    pending_operations = [
        item
        for item in operation_checkpoints
        if item.safe_resume_action != "no_action"
    ]
    resumable_operation_ids = {
        item.operation_id
        for item in operation_checkpoints
        if item.safe_resume_action != "no_action"
    }
    classified_operation_ids = {
        item.operation_id for item in operation_checkpoints
    }
    resumable_operations = [
        row for row in workflow_operations.values()
        if str(row.get("operation_id") or "") in classified_operation_ids
        and (
            str(row.get("status") or "")
            in {"requested", "reserved", "running", "suspended"}
            or str(row.get("operation_id") or "")
            in resumable_operation_ids
        )
    ]
    return {
        "schema_version": WORKFLOW_RESUME_SCHEMA_VERSION,
        "is_derived_projection": True,
        "state_dir": str(Path(state_dir)),
        "summary": {
            "tasks": len(checkpoints),
            "pending": len(pending),
            "batch_checkpoints": len(batch_checkpoints),
            "batch_pending": len(pending_batch),
            "stale_workers": len(stale_workers),
            "workflow_operations": len(workflow_operations),
            "resumable_operations": len(resumable_operations),
            "operation_checkpoints": len(operation_checkpoints),
            "operation_pending": len(pending_operations),
            "by_action": _count_by_action(checkpoints),
            "by_batch_action": _count_batch_by_action(batch_checkpoints),
        },
        "checkpoints": [item.to_dict() for item in checkpoints],
        "batch_checkpoints": [item.to_dict() for item in batch_checkpoints],
        "workflow_operations": list(workflow_operations.values()),
        "operation_checkpoints": [
            item.to_dict() for item in operation_checkpoints
        ],
        "worker_registry": {
            "source": "role_sessions.yaml",
            "stale": stale_workers,
        },
    }


def build_workflow_operation_resume_checkpoints(
    state_dir: Path,
    *,
    events: list[ZfEvent] | None = None,
) -> list[WorkflowOperationResumeCheckpoint]:
    """Classify non-terminal operations by canonical attempt liveness."""

    from zf.runtime.workflow_operation import reduce_workflow_operations

    event_list = list(events if events is not None else _read_events(Path(state_dir)))
    from zf.runtime.terminal_reader_operation import terminal_reader_event
    from zf.runtime.undispatched_pipeline_recovery import undispatched_pipeline_request

    from zf.runtime.abstained_verify_recovery import recoverable_abstention

    from zf.runtime.synth_budget_recovery import pending_reader_budget_amendment

    operations = reduce_workflow_operations(event_list)
    attempts = _task_attempt_rows(Path(state_dir))
    now = datetime.now(timezone.utc).timestamp()
    checkpoints: list[WorkflowOperationResumeCheckpoint] = []
    for operation in operations.values():
        status = str(operation.get("status") or "")
        task_pipeline_stage = str(
            operation.get("task_pipeline_stage") or ""
        ).strip()
        legacy_cancelled_restart = (
            status == "cancelled"
            and bool(task_pipeline_stage)
            and str(operation.get("reason") or "")
            == "workflow_resume_cancelled_interrupted_operation"
        )
        abstained = recoverable_abstention(operation, event_list, Path(state_dir))
        undispatched = undispatched_pipeline_request(operation, Path(state_dir), event_list)
        budget_amendment = find_task_pipeline_budget_amendment(
            event_list,
            operation,
        )
        if (
            status not in {"requested", "reserved", "running", "suspended"}
            and not legacy_cancelled_restart
            and not undispatched
            and not abstained
            and budget_amendment is None
        ):
            continue
        if _later_successful_task_pipeline_operation(
            operation,
            operations.values(),
        ):
            continue
        operation_id = str(operation.get("operation_id") or "")
        live_attempt = _live_operation_attempt(
            attempts,
            operation_id=operation_id,
            now_epoch=now,
        )
        newer_live_attempt = _live_operation_attempt(
            attempts,
            operation_id=operation_id,
            now_epoch=now,
            created_after_epoch=_resume_iso_epoch(
                str(operation.get("last_event_at") or "")
            ),
        )
        if operation.get("operation_type") == "run_manager_reflect":
            action = "no_action"
            reason = "Run Manager owns durable reflection reconciliation; no TaskAttempt lease is expected"
        elif budget_amendment is not None and live_attempt is not None:
            action = "no_action"
            reason = "budget-blocked operation already has a live TaskAttempt"
        elif budget_amendment is not None:
            action = (
                "redrive_budget_amended_task_pipeline_operation"
                if task_pipeline_stage
                else ("redrive_budget_amended_synth_operation"
                      if operation.get("operation_type") == "fanout_synth"
                      else "redrive_budget_amended_reader_operation")
            )
            reason = "owner amended every exceeded budget dimension after the budget stop"
        elif (
            status == "suspended"
            and pending_reader_budget_amendment(event_list, operation) is not None
            and newer_live_attempt is None
        ):
            action = ("redrive_interrupted_budget_synth_operation"
                      if operation.get("operation_type") == "fanout_synth"
                      else "redrive_interrupted_budget_reader_operation")
            reason = "budget-amended reader was stopped before its transport restart"
        elif status == "suspended" and newer_live_attempt is not None:
            action = "no_action"
            reason = (
                "operation has a newer live TaskAttempt after interruption"
            )
        elif abstained:
            action = "redrive_abstained_task_verification"
            reason = "admitted verifier execution failed; one same-target retry is available"
        elif (task_pipeline_stage and status == "requested" and operation.get("redrive_count")
              and operation.get("last_event_type") == "workflow.operation.redrive_admitted"
              and not operation.get("active_attempt_id")):
            action = "no_action"
            reason = "admitted Task stage replay awaits scheduler dispatch"
        elif undispatched and status == "cancelled":
            action = "redrive_undispatched_task_pipeline_operation"
            reason = "stale cleanup cancelled a pipeline request before any TaskAttempt existed"
        elif undispatched:
            action = "no_action"
            reason = "pipeline request awaits scheduler dispatch; no TaskAttempt has existed"
        elif legacy_cancelled_restart:
            action = "redrive_cancelled_interrupted_task_pipeline_operation"
            reason = (
                "legacy workflow resume cancelled an operation that had been "
                "interrupted by an explicit runtime stop"
            )
        elif (
            status == "suspended"
            and terminal_reader_event(operation, event_list)
        ):
            action = "cancel_terminal_reader_operation"
            reason = "reader carrier already has an exact terminal occurrence"
        elif (
            status == "suspended"
            and task_pipeline_stage
            and str(operation.get("reason") or "")
            in (_REPLAYABLE_RUNTIME_STOPS | {"task_pipeline_attempt_lease_expired", "completion_audit_retry"})
        ):
            action = "redrive_interrupted_task_pipeline_operation"
            reason = (
                "Task Pipeline operation was interrupted by a replayable "
                "runtime stop and retains request identity"
            )
        elif (
            status == "suspended"
            and str(operation.get("operation_type") or "") in {"fanout_reader_child", "fanout_synth"}
            and str(operation.get("reason") or "") in _REPLAYABLE_RUNTIME_STOPS
        ):
            action = "redrive_interrupted_reader_operation"
            reason = "reader operation retains its pinned request after runtime stop"
        elif status == "suspended":
            action = "cancel_interrupted_operation"
            reason = "operation was interrupted by an explicit runtime stop"
        elif live_attempt is not None:
            action = "no_action"
            reason = "operation has a live scheduler-owned TaskAttempt lease"
        else:
            action = "cancel_stale_operation"
            reason = "operation has no live scheduler-owned TaskAttempt lease"
        request_hash = str(operation.get("request_hash") or "")
        checkpoint_id = "op-resume-" + hashlib.sha256(
            "|".join((
                operation_id,
                request_hash,
                str(operation.get("last_event_id") or ""),
                action,
                budget_amendment.id if budget_amendment is not None else "",
            )).encode("utf-8")
        ).hexdigest()[:24]
        checkpoints.append(WorkflowOperationResumeCheckpoint(
            checkpoint_id=checkpoint_id,
            operation_id=operation_id,
            request_hash=request_hash,
            workflow_run_id=str(operation.get("workflow_run_id") or ""),
            task_id=str(operation.get("task_id") or ""),
            parent_task_id=str(operation.get("parent_task_id") or ""),
            status=status,
            last_event_id=str(operation.get("last_event_id") or ""),
            safe_resume_action=action,
            recovery_decision_event_id=(
                budget_amendment.id if budget_amendment is not None else ""
            ),
            reason=reason,
        ))
    return checkpoints


def _later_successful_task_pipeline_operation(
    operation: Mapping[str, Any],
    operations: Any,
) -> str:
    """Return a later same-stage success that makes this operation historical."""

    operation_id = str(operation.get("operation_id") or "")
    workflow_run_id = str(operation.get("workflow_run_id") or "")
    task_id = str(operation.get("task_id") or "")
    stage = str(operation.get("task_pipeline_stage") or "")
    last_event_epoch = _resume_iso_epoch(
        str(operation.get("last_event_at") or "")
    )
    if not all((operation_id, workflow_run_id, task_id, stage)):
        return ""
    for candidate in operations:
        candidate_id = str(candidate.get("operation_id") or "")
        if not candidate_id or candidate_id == operation_id:
            continue
        if str(candidate.get("workflow_run_id") or "") != workflow_run_id:
            continue
        if str(candidate.get("task_id") or "") != task_id:
            continue
        if str(candidate.get("task_pipeline_stage") or "") != stage:
            continue
        if str(candidate.get("status") or "") != "settled":
            continue
        if str(candidate.get("semantic_verdict") or "") != "passed":
            continue
        if _resume_iso_epoch(str(candidate.get("last_event_at") or "")) <= (
            last_event_epoch
        ):
            continue
        return candidate_id
    return ""


def _task_attempt_rows(state_dir: Path) -> list[dict[str, Any]]:
    try:
        body = json.loads((state_dir / "task_attempts.json").read_text(
            encoding="utf-8",
        ))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return []
    attempts = body.get("attempts") if isinstance(body, dict) else {}
    return [
        dict(row)
        for row in (attempts or {}).values()
        if isinstance(row, dict)
    ]


def _live_operation_attempt(
    attempts: list[dict[str, Any]],
    *,
    operation_id: str,
    now_epoch: float,
    created_after_epoch: float = 0.0,
) -> dict[str, Any] | None:
    candidates = [
        row
        for row in attempts
        if str(row.get("operation_id") or "") == operation_id
        and str(row.get("status") or "")
        in {"prepared", "delivering", "sent"}
        and _resume_iso_epoch(str(row.get("lease_expires_at") or ""))
        > now_epoch
        and (
            created_after_epoch <= 0.0
            or _resume_iso_epoch(str(row.get("created_at") or ""))
            > created_after_epoch
        )
    ]
    return max(
        candidates,
        key=lambda row: (
            _resume_iso_epoch(str(row.get("created_at") or "")),
            int(row.get("ordinal") or 0),
        ),
        default=None,
    )


def _resume_iso_epoch(value: str) -> float:
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def write_workflow_resume_projection(
    state_dir: Path,
    projection: dict[str, Any],
) -> Path:
    path = Path(state_dir) / "projections" / "workflow_resume.json"
    atomic_write_text(
        path,
        json.dumps(projection, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return path


def build_workflow_resume_checkpoints(
    state_dir: Path,
    config: object,
    *,
    events: list[ZfEvent] | None = None,
    tasks: list[Task] | None = None,
) -> list[WorkflowResumeCheckpoint]:
    state_dir = Path(state_dir)
    event_list = list(events if events is not None else _read_events(state_dir))
    task_list = list(tasks if tasks is not None else _read_tasks(state_dir))
    graph = compile_workflow_graph(config)  # type: ignore[arg-type]
    progress_events = set(graph.event_sets.stage_progress_events)
    progress_events.update(graph.event_sets.terminal_success_events)
    reconciler = WorkflowGraphReconciler()
    inflight_fanouts, unroutable_keys = _filing_guard_indexes(event_list)
    checkpoints: list[WorkflowResumeCheckpoint] = []
    checkpoints.extend(_reader_stage_replan_checkpoints(event_list, task_list, config, state_dir=state_dir))
    task_event_index = _index_events_for_tasks(
        event_list, {task.id for task in task_list if isinstance(task.id, str) and task.id}
    )
    for task in task_list:
        if task.status in {"done", "cancelled"}:
            continue
        task_events = (list(task_event_index.get(task.id, [])) if isinstance(task.id, str)
                       else _events_for_task(event_list, task.id))
        ref_checkpoint = _task_ref_repair_checkpoint(task, task_events)
        if ref_checkpoint is not None:
            checkpoints.append(ref_checkpoint)
            continue
        progress = _latest_progress_event(task_events, progress_events)
        if progress is None:
            continue
        assignment_correction = _assignment_correction_checkpoint(
            task,
            progress,
            config,
            events=event_list,
        )
        if assignment_correction is not None:
            checkpoints.append(assignment_correction)
            continue
        if _progress_waiting_for_task_ref_repair(task_events, progress):
            continue
        decisions = reconciler.plan(
            graph=graph,
            events=task_events,
            task=task,
            trigger_event=progress,
        )
        ready = [
            decision for decision in decisions
            if decision.ready and decision.action_plan is not None
        ]
        if not ready:
            if progress.type in graph.event_sets.handoff_success_events:
                already_done = _action_already_done(
                    task=task,
                    events=task_events,
                    all_events=event_list,
                    source_event=progress,
                    action="needs_gate_dispatch",
                    target_role="",
                )
                checkpoint = (
                    _no_action_checkpoint(task, progress, decisions)
                    if already_done
                    else _stalled_checkpoint(task, progress, decisions)
                )
                # ZF-E2E-PRDCTL-P1-4: same filing guards as the ready path.
                if checkpoint.safe_resume_action != "no_action":
                    stall_suppression = _filing_suppression_reason(
                        task_events=task_events,
                        all_events=event_list,
                        progress=progress,
                        event_sets=graph.event_sets,
                        inflight_fanouts=inflight_fanouts,
                    )
                    if (
                        not stall_suppression
                        and checkpoint.idempotency_key in unroutable_keys
                    ):
                        stall_suppression = (
                            "checkpoint previously proved gate-unroutable; "
                            "re-filing cannot succeed"
                        )
                    if stall_suppression:
                        checkpoint = replace(
                            checkpoint,
                            safe_resume_action="no_action",
                            blocking_event_id="",
                            reason=stall_suppression,
                        )
                checkpoints.append(checkpoint)
            continue
        ready.sort(key=lambda item: _action_priority(
            item.action_plan.action_type if item.action_plan else ""
        ))
        decision = ready[0]
        plan = decision.action_plan
        if plan is None:
            continue
        action = _safe_action_for_plan(plan.action_type)
        target_role = str(plan.payload.get("target_role") or "")
        already_done = _action_already_done(
            task=task,
            events=task_events,
            all_events=event_list,
            source_event=progress,
            action=action,
            target_role=target_role,
        )
        invalid_existing_action = False
        if already_done and action == "needs_rework_dispatch":
            invalid_existing_action = _existing_rework_action_targets_non_lane_role(
                task=task,
                events=task_events,
                source_event=progress,
                config=config,
            )
        if already_done:
            action = "needs_rework_dispatch" if invalid_existing_action else "no_action"
        # 131-P2-4:RM 只对 attempt-ready failure 派 rework。avbs-r5 活锁:
        # 旧 task.assigned 触发 silent_stall → 重派 rework,把 assignment
        # 之后已到达的 completion 应答直接丢弃(task.rework.requested 251 次)。
        if action == "needs_rework_dispatch" and not _rework_attempt_ready(
            task_events, task.id,
        ):
            action = "no_action"
        # ZF-E2E-PRDCTL-P1-4:立案前三连守卫(2026-07-12)。凡 stall 类
        # 信号消费者必先核完成证据——RM 侧此前只有 order-scoped 检查,
        # 完成证据早于假 stall 信号时照样立案(深水轮重跑 3 个健康任务、
        # csvstats 轮 4 次 gate_unroutable no-op 的共同根)。
        suppression = ""
        if action == "needs_stage_dispatch" and _is_control_role(
            target_role, config,
        ):
            suppression = (
                "next stage-dispatch targets non-runnable control role: "
                f"{target_role}"
            )
        if not suppression and action not in {"no_action", ""}:
            suppression = _filing_suppression_reason(
                task_events=task_events,
                all_events=event_list,
                progress=progress,
                event_sets=graph.event_sets,
                inflight_fanouts=inflight_fanouts,
            )
            if not suppression:
                candidate_key = _idempotency_key(
                    task.id,
                    progress.id,
                    action,
                    (
                        f"{target_role or decision.stage_id}:invalid-existing-action"
                        if invalid_existing_action
                        else target_role or decision.stage_id
                    ),
                )
                if candidate_key in unroutable_keys:
                    suppression = (
                        "checkpoint previously proved gate-unroutable; "
                        "re-filing cannot succeed"
                    )
        if suppression:
            action = "no_action"
        checkpoints.append(WorkflowResumeCheckpoint(
            task_id=task.id,
            last_trusted_event_id=progress.id,
            last_completed_stage=_stage_from_event(progress.type),
            expected_next_stage=decision.stage_id,
            expected_next_role=target_role,
            blocking_event_id=(
                ""
                if suppression or (already_done and not invalid_existing_action)
                else progress.id
            ),
            safe_resume_action=action,
            idempotency_key=_idempotency_key(
                task.id,
                progress.id,
                action,
                (
                    f"{target_role or decision.stage_id}:invalid-existing-action"
                    if invalid_existing_action
                    else target_role or decision.stage_id
                ),
            ),
            evidence_event_ids=[progress.id],
            reason=(
                suppression
                if suppression else
                "existing next action targets non-runnable lane role"
                if invalid_existing_action else
                "next action already exists after checkpoint"
                if already_done else decision.reason
            ),
            source_event_type=progress.type,
        ))
    return checkpoints


_FANOUT_TERMINAL_EVENTS = frozenset({
    "fanout.aggregate.completed", "fanout.timed_out", "fanout.cancelled",
})


def _filing_guard_indexes(events: list[ZfEvent]) -> tuple[dict[str, dict], set[str]]:
    """One pass over the log for the P1-4 filing guards: in-flight fanouts
    (started without a terminal) and checkpoint keys that already proved
    gate-unroutable."""
    inflight: dict[str, dict] = {}
    unroutable_keys: set[str] = set()
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        if event.type == "workflow.resume.gate_unroutable":
            key = str(payload.get("checkpoint_idempotency_key") or "")
            if key:
                unroutable_keys.add(key)
            continue
        fanout_id = str(payload.get("fanout_id") or "")
        if not fanout_id:
            continue
        if event.type == "fanout.started":
            inflight[fanout_id] = payload
        elif event.type in _FANOUT_TERMINAL_EVENTS:
            inflight.pop(fanout_id, None)
    return inflight, unroutable_keys


def _filing_suppression_reason(
    *,
    task_events: list[ZfEvent],
    all_events: list[ZfEvent],
    progress: ZfEvent,
    event_sets: object,
    inflight_fanouts: dict[str, dict],
) -> str:
    """Suppress actionable checkpoints when the task itself is fine.

    ① closeout evidence: the task has a terminal-success event with no
    later task-scoped failure — a stall signal arriving *after* completion
    is a false positive regardless of ordering vs. the signal.
    ② sibling wait: the task's stage fanout is still aggregating; the
    aggregate owns the stage and per-task gate proposals cannot route.
    """
    terminal_success = set(getattr(event_sets, "terminal_success_events", ()) or ())
    failure_events = set(getattr(event_sets, "rework_trigger_events", ()) or ())
    failure_events.update(getattr(event_sets, "rework_triage_trigger_events", ()) or ())
    last_success_idx = -1
    last_failure_idx = -1
    for idx, event in enumerate(task_events):
        if event.type in terminal_success:
            last_success_idx = idx
        elif event.type in failure_events or event.type.endswith(".failed"):
            last_failure_idx = idx
    if last_success_idx >= 0 and last_failure_idx <= last_success_idx:
        return (
            "task closeout evidence present with no later failure; "
            "stall signal is a false positive"
        )
    if _task_pipeline_owns_next_stage(all_events, progress):
        return (
            "blocking Task Pipeline owns the next stage; legacy workflow "
            "resume must not file a parallel gate checkpoint"
        )
    payload = progress.payload if isinstance(progress.payload, dict) else {}
    fanout_id = str(payload.get("fanout_id") or "")
    if fanout_id and fanout_id in inflight_fanouts:
        return f"waiting_for_sibling: fanout {fanout_id} still aggregating"
    return ""


def _task_pipeline_owns_next_stage(
    events: list[ZfEvent],
    progress: ZfEvent,
) -> bool:
    """Recognize a typed Impl result owned by an admitted v4 generation."""

    if progress.type != "dev.build.done" or not progress.task_id:
        return False
    payload = _payload(progress)
    generation = str(payload.get("task_map_generation") or "").strip()
    workflow_run_id = str(payload.get("workflow_run_id") or "").strip()
    if (
        str(payload.get("task_pipeline_stage") or "").strip() != "impl"
        or not generation
        or not workflow_run_id
    ):
        return False
    for event in reversed(events):
        if event.type != "task.pipeline.generation.admitted":
            continue
        admitted = _payload(event)
        if (
            str(admitted.get("task_map_generation") or "").strip() == generation
            and str(admitted.get("workflow_run_id") or "").strip()
            == workflow_run_id
            and progress.task_id in {
                str(value).strip()
                for value in admitted.get("task_ids") or []
                if str(value).strip()
            }
        ):
            return True
    return False


def build_workflow_batch_resume_checkpoints(
    state_dir: Path,
    *,
    events: list[ZfEvent] | None = None,
) -> list[WorkflowBatchResumeCheckpoint]:
    state_dir = Path(state_dir)
    event_list = list(events if events is not None else _read_events(state_dir))
    anchors = _batch_resume_anchors(event_list)
    aggregates: dict[str, WorkflowBatchResumeCheckpoint] = {}
    integrations: dict[str, WorkflowBatchResumeCheckpoint] = {}
    integration_fanout_ids: set[str] = set()
    completion_rejections: dict[str, WorkflowBatchResumeCheckpoint] = {}
    escalated_integration_ids: set[str] = set()
    escalations: list[WorkflowBatchResumeCheckpoint] = []
    failure_inputs: list[ZfEvent] | None = None

    for event in event_list:
        payload = _payload(event)
        if event.type == "run.goal.completion.rejected":
            reasons = {
                str(item) for item in payload.get("invalid_reasons") or []
                if str(item).strip()
            }
            recoverable = {
                "verification_evidence_missing",
                "verification_target_mismatch",
            }
            from zf.runtime.goal_verification import GOAL_COMPLETION_REVERIFY_CAP

            attempt = int(payload.get("completion_recovery_attempt") or 0)
            if reasons and reasons <= recoverable and 0 < attempt <= GOAL_COMPLETION_REVERIFY_CAP:
                completion_rejections[event.id] = _batch_checkpoint_from_event(
                    event,
                    source_event_type=event.type,
                    safe_resume_action="reemit_candidate_ready",
                    evidence_event_ids=[event.id],
                    anchor=_anchor_for_event(event, anchors),
                )
            continue
        if event.type == "fanout.aggregate.completed":
            from zf.runtime.product_milestone_review import STAGE as milestone_review_stage

            # The software program owns this Reader's recovery on its integrated target.
            if payload.get("stage_id") == milestone_review_stage:
                continue
            status = str(payload.get("status") or "completed")
            if status == "completed":
                continue
            if failure_inputs is None:
                from zf.runtime.workflow_batch_failure_inputs import select_batch_failure_inputs

                failure_inputs = select_batch_failure_inputs(event_list)
            candidate_trigger = _candidate_trigger_for_failed_fanout(
                failure_inputs,
                event,
            )
            from zf.runtime.candidate_reader_recovery_owner import admitted_reader_recovery_owns_failure

            if candidate_trigger is not None and admitted_reader_recovery_owns_failure(event_list, event):
                continue
            from zf.runtime.candidate_registration_failure import obsolete_roster_failure

            # The product was never evaluated. Run Manager owns the existing infrastructure
            # failure until it diagnoses the fixed input or a new native freeze resumes dispatch.
            if candidate_trigger is not None and obsolete_roster_failure(state_dir, failure_inputs, event, candidate_trigger):
                continue
            candidate_runtime_retry = (
                candidate_trigger is not None
                and _candidate_runtime_failure_only(failure_inputs, event)
            )
            if _reader_stage_replan_owns_failed_batch(failure_inputs, event):
                if not candidate_runtime_retry:
                    continue
            anchor = _anchor_for_event(event, anchors)
            if candidate_trigger is not None:
                try:
                    candidate_trigger = _candidate_authority_event(
                        event_list, candidate_trigger,
                    )
                except ValueError as exc:
                    checkpoint = _batch_checkpoint_from_event(
                        event, source_event_type=event.type,
                        safe_resume_action="blocked_external_gate",
                        evidence_event_ids=[event.id], anchor=anchor,
                    )
                    aggregates[checkpoint.fanout_id] = replace(
                        checkpoint, safe_resume_action="blocked_external_gate",
                        mutating_resume_supported=False, reason=str(exc),
                    )
                    continue
                candidate_anchor = _payload(candidate_trigger)
                anchor = {
                    **anchor,
                    **candidate_anchor,
                    "candidate_snapshot_event_id": str(
                        candidate_anchor.get("candidate_snapshot_event_id")
                        or candidate_trigger.id
                    ),
                }
            checkpoint = _batch_checkpoint_from_event(
                event,
                source_event_type=event.type,
                safe_resume_action=(
                    "reemit_candidate_ready"
                    if candidate_runtime_retry
                    else _batch_safe_action(payload)
                ),
                evidence_event_ids=[event.id],
                anchor=anchor,
            )
            if checkpoint.fanout_id:
                aggregates[checkpoint.fanout_id] = checkpoint
            continue

        if event.type == "integration.failed":
            fanout_id = str(payload.get("fanout_id") or "").strip()
            aggregate = aggregates.get(fanout_id) if fanout_id else None
            checkpoint = _batch_checkpoint_from_event(
                event,
                source_event_type=event.type,
                safe_resume_action=_batch_safe_action(payload, aggregate=aggregate),
                evidence_event_ids=[
                    item for item in [
                        aggregate.source_event_id if aggregate else "",
                        event.id,
                    ] if item
                ],
                aggregate=aggregate,
                anchor=_anchor_for_event(event, anchors),
            )
            integrations[event.id] = checkpoint
            if checkpoint.fanout_id:
                integration_fanout_ids.add(checkpoint.fanout_id)
            continue

        if event.type == "fanout.cancelled":
            if not _fanout_cancelled_resume_supported(payload):
                continue
            checkpoint = _batch_checkpoint_from_event(
                event,
                source_event_type=event.type,
                safe_resume_action=_batch_safe_action(payload),
                evidence_event_ids=[event.id],
                anchor=_anchor_for_event(event, anchors),
            )
            if checkpoint.fanout_id:
                aggregates[checkpoint.fanout_id] = checkpoint
            continue

        if event.type != "human.escalate":
            continue
        source_id = str(
            payload.get("rework_of")
            or payload.get("source_event_id")
            or payload.get("trigger_event_id")
            or ""
        ).strip()
        base = integrations.get(source_id) if source_id else None
        if base is None and str(payload.get("rework_source") or "") == "integration.failed":
            base = _latest_matching_integration(integrations, event)
        if base is None:
            continue
        escalated_integration_ids.add(base.source_event_id)
        escalations.append(_escalated_batch_checkpoint(event, base))

    out: list[WorkflowBatchResumeCheckpoint] = []
    out.extend(completion_rejections.values())
    out.extend(escalations)
    out.extend(
        checkpoint for event_id, checkpoint in integrations.items()
        if event_id not in escalated_integration_ids
    )
    out.extend(
        checkpoint for fanout_id, checkpoint in aggregates.items()
        if fanout_id not in integration_fanout_ids
    )
    return [
        checkpoint for checkpoint in out
        if not _batch_checkpoint_recovered(event_list, checkpoint)
        and not _batch_checkpoint_superseded(event_list, checkpoint)
    ]


def _reader_stage_replan_owns_failed_batch(
    events: list[ZfEvent],
    aggregate_event: ZfEvent,
) -> bool:
    """Keep reader Plan failures with stage replan, even with inherited refs."""

    payload = _payload(aggregate_event)
    fanout_id = str(payload.get("fanout_id") or "").strip()
    failure_event_type = str(payload.get("failure_event") or "").strip()
    if not fanout_id or not failure_event_type:
        return False
    result_events = [
        event
        for event in events
        if event.type == failure_event_type
        and str(_payload(event).get("fanout_id") or "") == fanout_id
    ]
    if any(
        isinstance(_payload(event).get("gap_tasks"), list)
        and any(
            isinstance(task, dict) and str(task.get("task_id") or "").strip()
            for task in _payload(event).get("gap_tasks") or []
        )
        for event in result_events
    ):
        return True
    reader_started = any(
        event.type == "fanout.started"
        and str(_payload(event).get("fanout_id") or "") == fanout_id
        and str(_payload(event).get("topology") or "") == "fanout_reader"
        for event in events
    )
    if reader_started and str(payload.get("failure_class") or "") in {
        "plan_artifact_package_protocol",
        "plan_candidate_review_identity",
        "plan_candidate_preflight",
    }:
        return True
    started = next((
        event for event in reversed(events)
        if event.type == "fanout.started"
        and str(_payload(event).get("fanout_id") or "") == fanout_id
    ), None)
    if started is not None and _payload(started).get("topology") == "fanout_reader":
        trigger_id = str(_payload(started).get("trigger_event_id") or "")
        trigger = next((event for event in events if event.id == trigger_id), None)
        if trigger is not None and trigger.type == "flow.discovery.requested":
            # Candidate/task-map refs are inputs to discovery, not authority
            # to reopen implementation tasks after a reader failure.
            return True
    if (
        str(payload.get("task_map_ref") or "").strip()
        or _string_list(payload.get("completed_task_ids"))
        or str(payload.get("candidate_ref") or "").strip()
        or str(payload.get("candidate_head_commit") or "").strip()
    ):
        return False
    if not reader_started:
        return False
    return bool(result_events)


def _candidate_trigger_for_failed_fanout(
    events: list[ZfEvent],
    aggregate_event: ZfEvent,
) -> ZfEvent | None:
    fanout_id = str(_payload(aggregate_event).get("fanout_id") or "").strip()
    if not fanout_id:
        return None
    started = next(
        (
            event
            for event in reversed(events)
            if event.type == "fanout.started"
            and str(_payload(event).get("fanout_id") or "") == fanout_id
        ),
        None,
    )
    if started is None:
        return None
    trigger_event_id = str(
        _payload(started).get("trigger_event_id") or ""
    ).strip()
    if not trigger_event_id:
        return None
    return next(
        (
            event
            for event in reversed(events)
            if event.id == trigger_event_id and event.type == "candidate.ready"
        ),
        None,
    )


def _runtime_failure_findings_only(payload: Mapping[str, Any]) -> bool:
    findings = payload.get("findings")
    categories = {
        str(item.get("category") or "").strip()
        for item in findings or []
        if isinstance(item, Mapping)
    } if isinstance(findings, list) else set()
    return bool(categories) and categories == {"runtime_failure"}


def _candidate_runtime_failure_only(
    events: list[ZfEvent],
    aggregate_event: ZfEvent,
) -> bool:
    """Classify candidate reader failure as runtime-only, including old logs."""

    payload = _payload(aggregate_event)
    fanout_id = str(payload.get("fanout_id") or "").strip()
    child_failures = [
        event
        for event in events
        if event.type.endswith(".child.failed")
        and str(_payload(event).get("fanout_id") or "") == fanout_id
    ] if fanout_id else []
    from zf.runtime.verification_result import verification_result_from_payload

    if any(
        str(verification_result_from_payload(_payload(event)).get("verdict") or "")
        in {"rejected", "blocked"}
        for event in child_failures
    ):
        return False
    if failure_kind_from_payload(payload) == FAILURE_KIND_INFRA:
        return True
    if _runtime_failure_findings_only(payload):
        return True
    if not fanout_id:
        return False
    return bool(child_failures) and all(
        event.actor == "zf-cli"
        and is_fanout_runtime_timeout_payload(_payload(event))
        for event in child_failures
    )


def _candidate_authority_event(
    events: list[ZfEvent],
    candidate: ZfEvent,
) -> ZfEvent:
    """Follow recovery wrappers to their immutable candidate freeze."""

    by_id = {
        event.id: event
        for event in events
        if event.type == "candidate.ready"
    }
    current = candidate
    visited: set[str] = set()
    while current.id not in visited:
        visited.add(current.id)
        body = _payload(current)
        if str(body.get("schema_version") or "") == "candidate-freeze-receipt.v1":
            from zf.runtime.candidate_freeze_recovery_identity import native_freeze_for_recovery

            return native_freeze_for_recovery(events, current)
        parent_id = str(
            body.get("candidate_snapshot_event_id")
            or body.get("candidate_event_id")
            or ""
        ).strip()
        parent = by_id.get(parent_id)
        if parent is None:
            break
        current = parent
    return candidate


def _task_ref_repair_checkpoint(
    task: Task,
    events: list[ZfEvent],
) -> WorkflowResumeCheckpoint | None:
    latest_rejection: ZfEvent | None = None
    for event in events:
        if event.type != "task.ref.rejected":
            continue
        trigger_id = str(_payload(event).get("trigger_event_id") or "")
        if _task_ref_rejection_recovered(events, event, trigger_id):
            continue
        latest_rejection = event
    if latest_rejection is None:
        return None
    trigger_event_id = str(_payload(latest_rejection).get("trigger_event_id") or "")
    evidence = [latest_rejection.id]
    if trigger_event_id:
        evidence.insert(0, trigger_event_id)
    return WorkflowResumeCheckpoint(
        task_id=task.id,
        last_trusted_event_id=trigger_event_id or latest_rejection.id,
        last_completed_stage="impl",
        expected_next_stage="task_ref_repair",
        expected_next_role="dev",
        blocking_event_id=latest_rejection.id,
        safe_resume_action="needs_task_ref_repair",
        idempotency_key=_idempotency_key(
            task.id,
            trigger_event_id or latest_rejection.id,
            "needs_task_ref_repair",
            "task_ref",
        ),
        evidence_event_ids=evidence,
        reason=str(_payload(latest_rejection).get("reason") or "task ref rejected"),
        source_event_type="task.ref.rejected",
    )


def _task_ref_rejection_recovered(
    events: list[ZfEvent],
    rejection: ZfEvent,
    trigger_id: str,
) -> bool:
    seen_rejection = False
    for event in events:
        if event.id == rejection.id:
            seen_rejection = True
            continue
        if not seen_rejection:
            continue
        if event.type == "dev.build.done" and event.id != trigger_id:
            return True
        payload = _payload(event)
        event_key = str(
            payload.get("trigger_event_id")
            or payload.get("source_event_id")
            or ""
        )
        if trigger_id and event_key != trigger_id:
            continue
        if event.type in {
            "task.ref.updated",
            TASK_REF_REPAIR_REQUESTED_EVENT,
            WORKFLOW_RESUME_APPLIED_EVENT,
            "task.rework.requested",
        }:
            return True
        if event.type == "task.dispatched" and str(
            payload.get("trigger_event") or payload.get("trigger_event_type") or ""
        ) == TASK_REF_REPAIR_REQUESTED_EVENT:
            return True
    return False


def _batch_checkpoint_from_event(
    event: ZfEvent,
    *,
    source_event_type: str,
    safe_resume_action: str,
    evidence_event_ids: list[str],
    aggregate: WorkflowBatchResumeCheckpoint | None = None,
    anchor: dict[str, Any] | None = None,
) -> WorkflowBatchResumeCheckpoint:
    payload = _payload(event)
    anchor = anchor or {}
    fanout_id = _first_nonempty(payload.get("fanout_id"), aggregate.fanout_id if aggregate else "")
    pdd_id = _first_nonempty(
        payload.get("pdd_id"),
        anchor.get("pdd_id"),
        aggregate.pdd_id if aggregate else "",
    )
    feature_id = _first_nonempty(
        payload.get("feature_id"),
        anchor.get("feature_id"),
        aggregate.feature_id if aggregate else "",
        pdd_id,
    )
    stage_id = _first_nonempty(payload.get("stage_id"), aggregate.stage_id if aggregate else "")
    source_commit = _first_nonempty(
        payload.get("source_commit"),
        anchor.get("source_commit"),
        aggregate.source_commit if aggregate else "",
    )
    candidate_base_commit = _first_nonempty(
        payload.get("candidate_base_commit"),
        payload.get("base_commit"),
        anchor.get("candidate_base_commit"),
        anchor.get("source_commit"),
        aggregate.candidate_base_commit if aggregate else "",
        source_commit,
    )
    candidate_head_commit = _first_nonempty(
        payload.get("candidate_head_commit"),
        payload.get("head_commit"),
        anchor.get("candidate_head_commit"),
        aggregate.candidate_head_commit if aggregate else "",
    )
    candidate_ref = _first_nonempty(
        payload.get("candidate_ref"),
        payload.get("target_ref"),
        anchor.get("candidate_ref"),
        aggregate.candidate_ref if aggregate else "",
    )
    if safe_resume_action == "reemit_candidate_ready" and _string_list(
        anchor.get("completed_task_ids")
    ):
        completed_task_ids = _string_list(anchor.get("completed_task_ids"))
    else:
        completed_task_ids = _unique_strings([
            *_string_list(aggregate.completed_task_ids if aggregate else []),
            *_string_list(payload.get("completed_task_ids")),
            *(
                [] if source_event_type == "integration.failed"
                else _string_list(payload.get("task_ids"))
            ),
        ])
    failed_task_ids = (
        []
        if _candidate_environment_retry_only(payload)
        else _string_list(payload.get("failed_task_ids"))
    )
    failed_children = _unique_strings([
        *_string_list(aggregate.failed_children if aggregate else []),
        *_string_list(payload.get("failed_children")),
        *failed_task_ids,
    ])
    pending_children = _unique_strings([
        *_string_list(aggregate.pending_children if aggregate else []),
        *_string_list(payload.get("pending_children")),
        *_string_list(payload.get("queued_children")),
    ])
    action = (
        "repair_failed_children"
        if failed_children and safe_resume_action == "blocked_external_gate"
        else safe_resume_action
    )
    return WorkflowBatchResumeCheckpoint(
        checkpoint_id=_idempotency_key(
            "__batch__",
            event.id,
            action,
            fanout_id or pdd_id or source_event_type,
        ),
        source_event_id=event.id,
        source_event_type=source_event_type,
        blocking_event_id=event.id,
        safe_resume_action=action,
        pdd_id=pdd_id,
        feature_id=feature_id,
        fanout_id=fanout_id,
        upstream_fanout_id=_first_nonempty(
            _payload_upstream_fanout_id(payload),
            aggregate.upstream_fanout_id if aggregate else "",
            fanout_id,
        ),
        stage_id=stage_id,
        trace_id=_first_nonempty(
            payload.get("trace_id"),
            event.correlation_id,
            anchor.get("trace_id"),
            aggregate.trace_id if aggregate else "",
        ),
        workflow_run_id=_first_nonempty(
            payload.get("workflow_run_id"),
            payload.get("run_id"),
            anchor.get("workflow_run_id"),
            anchor.get("run_id"),
            event.correlation_id,
            aggregate.workflow_run_id if aggregate else "",
        ),
        flow_kind=_first_nonempty(
            payload.get("flow_kind"),
            anchor.get("flow_kind"),
            aggregate.flow_kind if aggregate else "",
        ),
        request_kind=_first_nonempty(
            payload.get("request_kind"),
            anchor.get("request_kind"),
            aggregate.request_kind if aggregate else "",
        ),
        candidate_snapshot_event_id=_first_nonempty(
            payload.get("candidate_snapshot_event_id"),
            anchor.get("candidate_snapshot_event_id"),
            aggregate.candidate_snapshot_event_id if aggregate else "",
        ),
        freeze_id=_first_nonempty(
            payload.get("freeze_id"),
            anchor.get("freeze_id"),
            aggregate.freeze_id if aggregate else "",
        ),
        task_map_ref=_first_nonempty(
            payload.get("task_map_ref"),
            anchor.get("task_map_ref"),
            aggregate.task_map_ref if aggregate else "",
        ),
        source_index_ref=_first_nonempty(
            payload.get("source_index_ref"),
            anchor.get("source_index_ref"),
            aggregate.source_index_ref if aggregate else "",
        ),
        source_commit=source_commit,
        target_ref=_first_nonempty(
            payload.get("target_ref"),
            anchor.get("target_ref"),
            aggregate.target_ref if aggregate else "",
        ),
        candidate_ref=candidate_ref,
        candidate_base_commit=candidate_base_commit,
        candidate_head_commit=candidate_head_commit,
        diff_ref=_first_nonempty(
            payload.get("diff_ref"),
            anchor.get("diff_ref"),
            aggregate.diff_ref if aggregate else "",
            (
                f"{candidate_base_commit}..{candidate_head_commit}"
                if candidate_base_commit and candidate_head_commit
                else ""
            ),
        ),
        completed_task_ids=completed_task_ids,
        failed_children=failed_children,
        pending_children=pending_children,
        evidence_event_ids=_unique_strings(evidence_event_ids),
        rework_feedback=_unique_strings([
            *(aggregate.rework_feedback if aggregate else []),
            *_feedback_lines_from_payload(payload),
        ])[:40],
        reason=_first_nonempty(
            payload.get("reason"),
            payload.get("status"),
            aggregate.reason if aggregate else "",
        ),
    )


def _escalated_batch_checkpoint(
    event: ZfEvent,
    base: WorkflowBatchResumeCheckpoint,
) -> WorkflowBatchResumeCheckpoint:
    payload = _payload(event)
    evidence = _unique_strings([*base.evidence_event_ids, event.id])
    return WorkflowBatchResumeCheckpoint(
        checkpoint_id=_idempotency_key(
            "__batch__",
            event.id,
            base.safe_resume_action,
            base.fanout_id or base.pdd_id or base.source_event_id,
        ),
        source_event_id=base.source_event_id,
        source_event_type="human.escalate",
        blocking_event_id=event.id,
        safe_resume_action=base.safe_resume_action,
        pdd_id=_first_nonempty(payload.get("pdd_id"), base.pdd_id),
        feature_id=_first_nonempty(payload.get("feature_id"), base.feature_id),
        fanout_id=_first_nonempty(payload.get("fanout_id"), base.fanout_id),
        upstream_fanout_id=_first_nonempty(
            _payload_upstream_fanout_id(payload),
            base.upstream_fanout_id,
            base.fanout_id,
        ),
        stage_id=base.stage_id,
        trace_id=_first_nonempty(payload.get("trace_id"), event.correlation_id, base.trace_id),
        workflow_run_id=_first_nonempty(
            payload.get("workflow_run_id"),
            payload.get("run_id"),
            base.workflow_run_id,
        ),
        flow_kind=_first_nonempty(payload.get("flow_kind"), base.flow_kind),
        request_kind=_first_nonempty(payload.get("request_kind"), base.request_kind),
        candidate_snapshot_event_id=base.candidate_snapshot_event_id,
        freeze_id=base.freeze_id,
        task_map_ref=base.task_map_ref,
        source_index_ref=base.source_index_ref,
        source_commit=base.source_commit,
        target_ref=base.target_ref,
        candidate_ref=base.candidate_ref,
        candidate_base_commit=base.candidate_base_commit,
        candidate_head_commit=base.candidate_head_commit,
        diff_ref=base.diff_ref,
        completed_task_ids=list(base.completed_task_ids),
        failed_children=list(base.failed_children),
        pending_children=list(base.pending_children),
        evidence_event_ids=evidence,
        rework_feedback=_unique_strings([
            *base.rework_feedback,
            *_feedback_lines_from_payload(payload),
        ])[:40],
        reason=_first_nonempty(payload.get("reason"), base.reason),
        escalated=True,
    )


def _batch_safe_action(
    payload: dict[str, Any],
    *,
    aggregate: WorkflowBatchResumeCheckpoint | None = None,
) -> str:
    if (
        str(payload.get("failure_kind") or "") == "scheduler_queue_timeout"
        and _string_list(payload.get("queued_children"))
    ):
        return "resume_queued_children"
    if _candidate_environment_retry_only(payload):
        return (
            "trigger_rework"
            if str(payload.get("task_map_ref") or "").strip()
            or (aggregate is not None and aggregate.task_map_ref)
            else "blocked_external_gate"
        )
    failed_children = _string_list(payload.get("failed_children"))
    failed_task_ids = (
        []
        if _candidate_environment_retry_only(payload)
        else _string_list(payload.get("failed_task_ids"))
    )
    if aggregate is not None:
        failed_children.extend(aggregate.failed_children)
    if failed_children or failed_task_ids:
        return "repair_failed_children"
    pending_children = _string_list(payload.get("pending_children"))
    if aggregate is not None:
        pending_children.extend(aggregate.pending_children)
    if pending_children:
        return "wait_for_children"
    findings = payload.get("findings")
    finding_categories = {
        str(item.get("category") or "")
        for item in findings if isinstance(item, dict)
    } if isinstance(findings, list) else set()
    candidate_needs_repair = bool(
        finding_categories
        & {"candidate_quality", "candidate_integration", "stale_task_ref"}
    ) or str(
        payload.get("candidate_status")
        or payload.get("quality_status")
        or ""
    ).strip().lower() in {
        "failed",
        "quality_failed",
        "integration_failed",
        "rejected",
    } or str(
        payload.get("source_event_type") or payload.get("event_type") or ""
    ) in {
        "candidate.quality.failed",
        "integration.failed",
    }
    completed_task_ids = _string_list(payload.get("completed_task_ids"))
    candidate_ref = str(payload.get("candidate_ref") or payload.get("target_ref") or "").strip()
    candidate_head = str(payload.get("candidate_head_commit") or payload.get("head_commit") or "").strip()
    if aggregate is not None:
        completed_task_ids.extend(aggregate.completed_task_ids)
        candidate_ref = candidate_ref or aggregate.candidate_ref
        candidate_head = candidate_head or aggregate.candidate_head_commit
    if candidate_needs_repair:
        if str(payload.get("task_map_ref") or "").strip() or (
            aggregate is not None and aggregate.task_map_ref
        ):
            return "trigger_rework"
        return "blocked_external_gate"
    if candidate_ref and candidate_head and completed_task_ids:
        return "reemit_candidate_ready"
    if str(payload.get("task_map_ref") or "").strip() or (
        aggregate is not None and aggregate.task_map_ref
    ):
        return "trigger_rework"
    return "blocked_external_gate"


def _fanout_cancelled_resume_supported(payload: dict[str, Any]) -> bool:
    reason = str(payload.get("reason") or payload.get("error") or "")
    if not str(payload.get("task_map_ref") or "").strip():
        return False
    if "task_map validation failed" in reason:
        return False
    if "writer fanout task_map has no tasks" in reason:
        return False
    if str(payload.get("failure_kind") or "") == "scheduler_queue_timeout":
        return bool(_string_list(payload.get("queued_children")))
    return "writer fanout has more tasks than writer role instances" in reason


def _latest_matching_integration(
    integrations: dict[str, WorkflowBatchResumeCheckpoint],
    event: ZfEvent,
) -> WorkflowBatchResumeCheckpoint | None:
    payload = _payload(event)
    pdd_id = str(payload.get("pdd_id") or "").strip()
    fanout_id = str(payload.get("fanout_id") or "").strip()
    for checkpoint in reversed(list(integrations.values())):
        if fanout_id and checkpoint.fanout_id == fanout_id:
            return checkpoint
        if pdd_id and checkpoint.pdd_id == pdd_id:
            return checkpoint
    return None


def _batch_checkpoint_recovered(
    events: list[ZfEvent],
    checkpoint: WorkflowBatchResumeCheckpoint,
) -> bool:
    if checkpoint.safe_resume_action == "resume_queued_children":
        return _queued_children_checkpoint_recovered(events, checkpoint)
    if checkpoint.safe_resume_action == "reemit_candidate_ready":
        return _candidate_reverify_checkpoint_recovered(events, checkpoint)
    recovered = False
    invalidated = False
    source_seen = False
    for event in events:
        if event.id == checkpoint.source_event_id:
            source_seen = True
            continue
        if not source_seen:
            continue
        payload = _payload(event)
        if (
            _payload_has_resume_marker(payload, checkpoint.checkpoint_id)
            and event.type in {
            "workflow.resume.applied",
            "task_map.ready",
            "candidate.ready",
            "lane.stage.completed",
            "fanout.aggregate.completed",
            "verify.passed",
            "test.passed",
            "judge.passed",
            "run.completed",
            "orchestrator.replan_requested",
            }
        ):
            recovered = True
            continue
        if event.type in {
            "lane.stage.completed",
            "fanout.aggregate.completed",
            "candidate.ready",
            "verify.passed",
            "test.passed",
            "judge.passed",
            "run.completed",
        } and _batch_success_matches_checkpoint(payload, checkpoint):
            recovered = True
            continue
        if not recovered:
            continue
        if event.type != "fanout.cancelled":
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
    return recovered and not invalidated


def _candidate_reverify_checkpoint_recovered(
    events: list[ZfEvent],
    checkpoint: WorkflowBatchResumeCheckpoint,
) -> bool:
    """Require evidence from this recovery action, not legacy closeout."""

    def same_run(event: ZfEvent) -> bool:
        linked_run = event.payload.get("workflow_run_id") or event.correlation_id
        return event.origin in {"", "kernel"} and (
            not checkpoint.workflow_run_id or linked_run == checkpoint.workflow_run_id
        )

    source_seen = False
    latest_candidate_id = ""
    latest_candidate_idx = -1
    terminal_recovery = False
    for idx, event in enumerate(events):
        if event.id == checkpoint.source_event_id:
            source_seen = True
            continue
        if not source_seen or not same_run(event):
            continue
        payload = _payload(event)
        if _payload_has_resume_marker(payload, checkpoint.checkpoint_id):
            if event.type == "candidate.ready":
                latest_candidate_id = event.id
                latest_candidate_idx = idx
            elif event.type in {"test.passed", "run.completed"}:
                terminal_recovery = True
    if terminal_recovery:
        return True
    if not latest_candidate_id:
        return False
    if any(
        event.type == "fanout.started" and same_run(event)
        and (not checkpoint.stage_id or event.payload.get("stage_id") == checkpoint.stage_id)
        and str(_payload(event).get("trigger_event_id") or "")
        == latest_candidate_id
        for event in events[latest_candidate_idx + 1:]
    ):
        return True
    # Older recovery identified a per-task writer candidate as a frozen pipeline
    # snapshot. Retry that exact rejected handoff once from its verified producer.
    last = events[latest_candidate_idx]
    if last.payload.get("candidate_snapshot_event_id") and not checkpoint.freeze_id and any(
        same_run(e) and e.origin == "kernel" and e.type == "task.fanout.rejected" and e.causation_id == last.id
        and e.payload.get("stage_id") == checkpoint.stage_id
        and e.payload.get("reason") == "invalid_candidate_reader_assignment"
        and e.payload.get("error") == "Candidate Reader retrigger lacks its frozen candidate"
        for e in events[latest_candidate_idx + 1:]
    ):
        from zf.runtime.writer_candidate_replay import writer_candidate_source
        try:
            if writer_candidate_source(events, checkpoint):
                return False
        except ValueError:
            pass
    return not any(
        event.type == "orchestrator.decision.recorded"
        and idx > latest_candidate_idx
        and str(_payload(event).get("trigger_event_id") or "")
        == latest_candidate_id
        and str(_payload(event).get("outcome_reason") or "") == "out_of_scope"
        for idx, event in enumerate(events)
    )


def _queued_children_checkpoint_recovered(
    events: list[ZfEvent],
    checkpoint: WorkflowBatchResumeCheckpoint,
) -> bool:
    source_idx = next(
        (
            idx
            for idx, event in enumerate(events)
            if event.id == checkpoint.source_event_id
        ),
        -1,
    )
    if source_idx < 0:
        return False
    queued_child_ids = set(checkpoint.pending_children)
    queued_task_ids = {
        task_id
        for child_id in queued_child_ids
        if (task_id := _queued_child_task_id(child_id))
    }
    for event in events[source_idx + 1:]:
        payload = _payload(event)
        if _payload_has_resume_marker(payload, checkpoint.checkpoint_id) and (
            event.type
            in {
                WORKFLOW_RESUME_APPLIED_EVENT,
                "task_map.ready",
                "candidate.ready",
                "run.completed",
            }
        ):
            return True
        if event.type == "fanout.child.completed":
            child_id = str(payload.get("child_id") or "")
            task_id = str(payload.get("task_id") or event.task_id or "")
            if child_id in queued_child_ids or task_id in queued_task_ids:
                return True
        if event.type not in {
            "lane.stage.completed",
            "candidate.ready",
            "verify.passed",
            "test.passed",
            "judge.passed",
            "run.completed",
        }:
            continue
        completed_task_ids = set(_string_list(payload.get("completed_task_ids")))
        task_id = str(payload.get("task_id") or event.task_id or "")
        if task_id:
            completed_task_ids.add(task_id)
        if queued_task_ids.intersection(completed_task_ids):
            return True
    return False


def _queued_child_task_id(child_id: str) -> str:
    text = str(child_id or "").strip()
    if not text.startswith("queued-"):
        return ""
    body = text[len("queued-"):]
    task_id, separator, ordinal = body.rpartition("-")
    if not separator or not ordinal.isdigit():
        return ""
    return task_id


def _payload_has_resume_marker(payload: dict[str, Any], checkpoint_id: str) -> bool:
    checkpoint_id = str(checkpoint_id or "").strip()
    if not checkpoint_id:
        return False
    markers = {
        str(payload.get("idempotency_key") or "").strip(),
        str(payload.get("resume_checkpoint_ref") or "").strip(),
    }
    return checkpoint_id in markers or any(
        marker.startswith(checkpoint_id + ":")
        for marker in markers
        if marker
    )


def _batch_checkpoint_superseded(
    events: list[ZfEvent],
    checkpoint: WorkflowBatchResumeCheckpoint,
) -> bool:
    return bool(_batch_checkpoint_superseded_reason(events, checkpoint))


def _batch_checkpoint_superseded_reason(
    events: list[ZfEvent],
    checkpoint: WorkflowBatchResumeCheckpoint,
) -> str:
    if checkpoint.safe_resume_action in {"repair_failed_children", "trigger_rework"}:
        return _repair_checkpoint_superseded_reason(events, checkpoint)
    if checkpoint.safe_resume_action != "reemit_candidate_ready":
        return ""
    current = superseding_reader_freeze(
        reversed(events), checkpoint.workflow_run_id or checkpoint.trace_id,
        checkpoint.freeze_id, checkpoint.candidate_head_commit,
    )
    if current:
        return f"stale batch checkpoint superseded by current candidate freeze {current.id}"
    from zf.runtime.candidate_repair_resume import candidate_repair_supersedes

    repair_reason = candidate_repair_supersedes(events, checkpoint)
    if repair_reason:
        return repair_reason
    if not checkpoint.candidate_head_commit:
        return ""
    source_idx = next(
        (idx for idx, event in enumerate(events) if event.id == checkpoint.source_event_id),
        -1,
    )
    if source_idx < 0:
        return ""
    for event in events[source_idx + 1:]:
        payload = _payload(event)
        if event.type == "candidate.quality.passed":
            commit = str(payload.get("commit") or payload.get("candidate_head_commit") or "").strip()
            if (
                commit
                and commit != checkpoint.candidate_head_commit
                and _same_candidate_scope(payload, checkpoint, branch_key="branch")
            ):
                return (
                    "stale batch checkpoint superseded by newer candidate "
                    f"quality pass {event.id}"
                )
            continue
        if event.type != "candidate.ready":
            continue
        if str(payload.get("source") or "") == "workflow_resume_batch":
            continue
        head = str(payload.get("candidate_head_commit") or "").strip()
        if (
            head
            and head != checkpoint.candidate_head_commit
            and _same_candidate_scope(payload, checkpoint)
        ):
            return (
                "stale batch checkpoint superseded by newer candidate.ready "
                f"{event.id}"
            )
    return ""


def _repair_checkpoint_superseded_reason(
    events: list[ZfEvent],
    checkpoint: WorkflowBatchResumeCheckpoint,
) -> str:
    """BF-2(r6.1 断点复盘):同一失败周期的重复 repair 去重。

    human.escalate 与 integration.failed 会对同一个失败 fanout 各生成
    一个 repair 批检查点,6 分钟内起两个 fanout(后者立即 supersede
    前者)。source 事件之后同 stage 同 pdd 域已有新 fanout.started,
    说明这次失败的修复已经在跑——第二个检查点判 superseded。
    """
    if not checkpoint.stage_id:
        return ""
    source_idx = next(
        (idx for idx, event in enumerate(events) if event.id == checkpoint.source_event_id),
        -1,
    )
    if source_idx < 0:
        return ""
    later_success = _repair_checkpoint_later_success_reason(
        events,
        checkpoint,
        source_idx,
    )
    if later_success:
        return later_success
    known_fanouts = {checkpoint.fanout_id, checkpoint.upstream_fanout_id} - {""}
    # A4(prd-goal e2e finding-9,BF-2 同秒盲区):时序守卫挡不住同秒
    # 并发的多源检查点。补一刀:同 stage 同域存在**进行中**(已 started
    # 无终局)的 fanout,无论先后一律拒——修复已在跑,重复 repair 只会
    # 互噬(30 秒三连 replan 实弹)。
    inflight: dict[str, dict] = {}
    for event in events:
        payload = _payload(event)
        fanout_id = str(payload.get("fanout_id") or "")
        if not fanout_id:
            continue
        if event.type == "fanout.started":
            inflight[fanout_id] = payload
        elif event.type in {
            "fanout.aggregate.completed", "fanout.timed_out", "fanout.cancelled",
        }:
            inflight.pop(fanout_id, None)
    for fanout_id, payload in inflight.items():
        if fanout_id in known_fanouts:
            continue
        if str(payload.get("stage_id") or "") != checkpoint.stage_id:
            continue
        pdd_id = str(payload.get("pdd_id") or payload.get("feature_id") or "")
        checkpoint_scope = {checkpoint.pdd_id, checkpoint.feature_id} - {""}
        if checkpoint_scope and pdd_id and pdd_id not in checkpoint_scope:
            continue
        return (
            f"repair for stage {checkpoint.stage_id} already in flight: "
            f"{fanout_id}"
        )
    for event in events[source_idx + 1:]:
        if event.type != "fanout.started":
            continue
        payload = _payload(event)
        if str(payload.get("stage_id") or "") != checkpoint.stage_id:
            continue
        fanout_id = str(payload.get("fanout_id") or "")
        if not fanout_id or fanout_id in known_fanouts:
            continue
        pdd_id = str(payload.get("pdd_id") or payload.get("feature_id") or "")
        checkpoint_scope = {checkpoint.pdd_id, checkpoint.feature_id} - {""}
        if checkpoint_scope and pdd_id and pdd_id not in checkpoint_scope:
            continue
        return (
            f"repair for stage {checkpoint.stage_id} already started by "
            f"{fanout_id} ({event.id})"
        )
    return ""


def _repair_checkpoint_later_success_reason(
    events: list[ZfEvent],
    checkpoint: WorkflowBatchResumeCheckpoint,
    source_idx: int,
) -> str:
    """Detect a repair checkpoint already closed by later durable progress.

    A dirty-workdir handoff can emit ``integration.failed`` and then be fixed
    by a later ``task.ref.updated`` / ``candidate.ready`` before Run Manager
    consumes the batch checkpoint. In that case a second repair fanout is
    duplicate work and can race the already-progressing flow.
    """
    known_fanouts = {checkpoint.fanout_id, checkpoint.upstream_fanout_id} - {""}
    failed_children = set(checkpoint.failed_children)
    for event in events[source_idx + 1:]:
        payload = _payload(event)
        if event.type == "task.ref.updated" and _task_ref_update_matches_repair(
            events,
            event,
            checkpoint,
            known_fanouts,
            failed_children,
        ):
            return f"repair checkpoint superseded by task.ref.updated {event.id}"
        if event.type == "fanout.child.completed":
            fanout_id = str(payload.get("fanout_id") or "")
            child_id = str(payload.get("child_id") or "")
            if fanout_id in known_fanouts and (
                not failed_children or child_id in failed_children
            ):
                return (
                    "repair checkpoint superseded by completed fanout child "
                    f"{event.id}"
                )
        if event.type in {
            "candidate.ready",
            "test.passed",
            "verify.passed",
            "flow.discovery.completed",
            "judge.passed",
            "run.completed",
        } and _batch_success_matches_checkpoint(payload, checkpoint):
            return f"repair checkpoint superseded by {event.type} {event.id}"
    return ""


def _task_ref_update_matches_repair(
    events: list[ZfEvent],
    event: ZfEvent,
    checkpoint: WorkflowBatchResumeCheckpoint,
    known_fanouts: set[str],
    failed_children: set[str],
) -> bool:
    payload = _payload(event)
    trigger_id = str(payload.get("trigger_event_id") or "")
    task_id = str(event.task_id or payload.get("task_id") or "")
    trigger_payload: dict[str, Any] = {}
    if trigger_id:
        for candidate in events:
            if candidate.id == trigger_id:
                trigger_payload = _payload(candidate)
                break
    fanout_id = str(
        trigger_payload.get("fanout_id")
        or payload.get("fanout_id")
        or ""
    )
    child_id = str(
        trigger_payload.get("child_id")
        or payload.get("child_id")
        or ""
    )
    if fanout_id and known_fanouts and fanout_id not in known_fanouts:
        return False
    if failed_children and child_id:
        return child_id in failed_children
    if failed_children and task_id:
        return any(
            failed == task_id or failed.endswith(f"-{task_id}")
            for failed in failed_children
        )
    return bool(fanout_id and fanout_id in known_fanouts)


def _batch_success_matches_checkpoint(
    payload: dict[str, Any],
    checkpoint: WorkflowBatchResumeCheckpoint,
) -> bool:
    status = str(payload.get("status") or payload.get("quality_status") or "").lower()
    if status in {"failed", "failure", "rejected", "blocked"}:
        return False
    if _string_list(payload.get("failed_children")):
        return False
    scope = {
        checkpoint.pdd_id,
        checkpoint.feature_id,
        checkpoint.trace_id,
        checkpoint.candidate_ref,
        checkpoint.task_map_ref,
    } - {""}
    if not scope:
        return False
    payload_scope = {
        str(payload.get("pdd_id") or ""),
        str(payload.get("feature_id") or ""),
        str(payload.get("trace_id") or ""),
        str(payload.get("candidate_ref") or payload.get("target_ref") or ""),
        str(payload.get("task_map_ref") or ""),
    } - {""}
    if not scope.intersection(payload_scope):
        return False
    completed_task_ids = set(_string_list(payload.get("completed_task_ids")))
    if checkpoint.failed_children and completed_task_ids:
        return any(
            failed == completed
            or failed.endswith(f"-{completed}")
            or completed.endswith(f"-{failed}")
            for failed in checkpoint.failed_children
            for completed in completed_task_ids
        )
    return True


def _same_candidate_scope(
    payload: dict[str, Any],
    checkpoint: WorkflowBatchResumeCheckpoint,
    *,
    branch_key: str = "candidate_ref",
) -> bool:
    run = payload.get("workflow_run_id")
    if run and checkpoint.workflow_run_id and run != checkpoint.workflow_run_id:
        return False
    pdd_id = str(payload.get("pdd_id") or payload.get("feature_id") or "").strip()
    branch = str(payload.get(branch_key) or payload.get("candidate_ref") or "").strip()
    fanout_id = str(payload.get("fanout_id") or payload.get("upstream_fanout_id") or "").strip()
    pdd_matches = bool(
        pdd_id
        and checkpoint.pdd_id
        and pdd_id in {checkpoint.pdd_id, checkpoint.feature_id}
    )
    branch_matches = bool(
        branch
        and checkpoint.candidate_ref
        and branch == checkpoint.candidate_ref
    )
    fanout_matches = bool(
        fanout_id
        and checkpoint.fanout_id
        and fanout_id in {checkpoint.fanout_id, checkpoint.upstream_fanout_id}
    )
    return branch_matches or (pdd_matches and (not fanout_id or fanout_matches))


def _batch_resume_anchors(events: list[ZfEvent]) -> dict[str, dict[str, str]]:
    anchors: dict[str, dict[str, str]] = {}
    anchor_keys = (
        "pdd_id",
        "feature_id",
        "fanout_id",
        "trace_id",
        "workflow_run_id",
        "flow_kind",
        "request_kind",
        "freeze_id",
        "task_map_ref",
        "source_index_ref",
        "source_commit",
        "target_ref",
        "candidate_ref",
        "candidate_base_commit",
        "candidate_head_commit",
        "diff_ref",
    )

    def merge(key: str, payload: dict[str, Any], event: ZfEvent) -> None:
        if not key:
            return
        row = anchors.setdefault(key, {})
        for key_name in anchor_keys:
            value = str(payload.get(key_name) or "").strip()
            if value:
                row[key_name] = value
        if event.correlation_id and not row.get("trace_id"):
            row["trace_id"] = str(event.correlation_id)

    for event in events:
        if event.type not in {
            "task_map.ready",
            "fanout.started",
            "fanout.aggregate.completed",
            "candidate.ready",
            "integration.failed",
        }:
            continue
        payload = _payload(event)
        pdd_id = str(payload.get("pdd_id") or payload.get("feature_id") or "").strip()
        fanout_id = str(payload.get("fanout_id") or "").strip()
        trace_id = str(payload.get("trace_id") or event.correlation_id or "").strip()
        for key in (
            f"pdd:{pdd_id}" if pdd_id else "",
            f"fanout:{fanout_id}" if fanout_id else "",
            f"trace:{trace_id}" if trace_id else "",
        ):
            merge(key, payload, event)
    return anchors


def _anchor_for_event(
    event: ZfEvent,
    anchors: dict[str, dict[str, str]],
) -> dict[str, str]:
    payload = _payload(event)
    keys = [
        f"trace:{payload.get('trace_id') or event.correlation_id}"
        if str(payload.get("trace_id") or event.correlation_id or "").strip() else "",
        f"pdd:{payload.get('pdd_id') or payload.get('feature_id')}"
        if str(payload.get("pdd_id") or payload.get("feature_id") or "").strip() else "",
        f"fanout:{payload.get('fanout_id')}"
        if str(payload.get("fanout_id") or "").strip() else "",
    ]
    merged: dict[str, str] = {}
    for key in keys:
        if key and key in anchors:
            merged.update(anchors[key])
    return merged


def _latest_progress_event(
    events: list[ZfEvent],
    progress_events: set[str],
) -> ZfEvent | None:
    latest: ZfEvent | None = None
    for event in events:
        if event.type in progress_events:
            latest = event
    return latest


def _progress_waiting_for_task_ref_repair(
    events: list[ZfEvent],
    progress: ZfEvent,
) -> bool:
    if progress.type != "dev.build.done":
        return False
    seen_progress = False
    rejected_or_repair = False
    for event in events:
        if event.id == progress.id:
            seen_progress = True
            continue
        if not seen_progress:
            continue
        payload = _payload(event)
        source_id = str(
            payload.get("trigger_event_id")
            or payload.get("source_event_id")
            or ""
        )
        if source_id != progress.id:
            continue
        if event.type == "task.ref.updated":
            return False
        if event.type in {"task.ref.rejected", TASK_REF_REPAIR_REQUESTED_EVENT}:
            rejected_or_repair = True
    return rejected_or_repair


def _stalled_checkpoint(
    task: Task,
    event: ZfEvent,
    decisions: list[Any],
) -> WorkflowResumeCheckpoint:
    expected_stage = ""
    reason = "no ready next-stage decision"
    if decisions:
        expected_stage = str(getattr(decisions[0], "stage_id", "") or "")
        reason = "; ".join(
            str(getattr(item, "reason", "") or "")
            for item in decisions[:3]
            if str(getattr(item, "reason", "") or "")
        ) or reason
    return WorkflowResumeCheckpoint(
        task_id=task.id,
        last_trusted_event_id=event.id,
        last_completed_stage=_stage_from_event(event.type),
        expected_next_stage=expected_stage,
        expected_next_role="",
        blocking_event_id=event.id,
        safe_resume_action="blocked_external_gate",
        idempotency_key=_idempotency_key(
            task.id,
            event.id,
            "blocked_external_gate",
            expected_stage,
        ),
        evidence_event_ids=[event.id],
        reason=reason,
        source_event_type=event.type,
    )


def _no_action_checkpoint(
    task: Task,
    event: ZfEvent,
    decisions: list[Any],
) -> WorkflowResumeCheckpoint:
    expected_stage = ""
    if decisions:
        expected_stage = str(getattr(decisions[0], "stage_id", "") or "")
    return WorkflowResumeCheckpoint(
        task_id=task.id,
        last_trusted_event_id=event.id,
        last_completed_stage=_stage_from_event(event.type),
        expected_next_stage=expected_stage,
        expected_next_role="",
        blocking_event_id="",
        safe_resume_action="no_action",
        idempotency_key=_idempotency_key(
            task.id,
            event.id,
            "no_action",
            expected_stage,
        ),
        evidence_event_ids=[event.id],
        reason="next action already exists after checkpoint",
        source_event_type=event.type,
    )


def _assignment_correction_checkpoint(
    task: Task,
    event: ZfEvent,
    config: object,
    *,
    events: list[ZfEvent],
) -> WorkflowResumeCheckpoint | None:
    current = str(task.assigned_to or "").strip()
    if (
        not current
        or not _is_lane_task(task, config)
        or _task_pipeline_generation_claims_task(task.id, events)
        or _role_allowed_for_lane_rework(current, config)
    ):
        return None
    return WorkflowResumeCheckpoint(
        task_id=task.id,
        last_trusted_event_id=event.id,
        last_completed_stage=_stage_from_event(event.type),
        expected_next_stage="assignment_correction",
        expected_next_role="",
        blocking_event_id=event.id,
        safe_resume_action="needs_assignment_correction",
        idempotency_key=_idempotency_key(
            task.id,
            event.id,
            "needs_assignment_correction",
            current,
        ),
        evidence_event_ids=[event.id],
        reason=f"current assignment targets non-runnable lane role: {current}",
        source_event_type=event.type,
    )


def _task_pipeline_generation_claims_task(
    task_id: str,
    events: list[ZfEvent],
) -> bool:
    """Keep legacy assignment repair away from v4 stage placement."""

    for event in reversed(events):
        if event.type != "task.pipeline.generation.admitted":
            continue
        payload = _payload(event)
        if task_id in {
            str(value).strip()
            for value in payload.get("task_ids") or []
            if str(value).strip()
        }:
            return True
    return False


def _action_already_done(
    *,
    task: Task,
    events: list[ZfEvent],
    all_events: list[ZfEvent] | None = None,
    source_event: ZfEvent,
    action: str,
    target_role: str,
) -> bool:
    source_idx = next(
        (idx for idx, event in enumerate(events) if event.id == source_event.id),
        -1,
    )
    tail = events[source_idx + 1:] if source_idx >= 0 else events
    if action == "needs_stage_dispatch":
        for event in tail:
            if event.type not in {"task.assigned", "task.dispatched"}:
                continue
            payload = _payload(event)
            assignee = str(payload.get("assignee") or payload.get("role") or "")
            if _role_equivalent(assignee, target_role):
                return True
        return _role_equivalent(str(task.assigned_to or ""), target_role)
    if action == "needs_rework_dispatch":
        return any(event.type == "task.rework.requested" for event in tail)
    if action == "needs_terminal_closeout":
        return task.status == "done" or any(
            event.type in {"task.done.evidence", "task.done"}
            for event in tail
        )
    if action == "needs_task_ref_repair":
        return any(
            event.type in {TASK_REF_REPAIR_REQUESTED_EVENT, "task.ref.updated"}
            for event in tail
        )
    if action == "needs_gate_dispatch":
        gate_events = list(all_events or events)
        source_idx = next(
            (idx for idx, event in enumerate(gate_events) if event.id == source_event.id),
            -1,
        )
        tail = gate_events[source_idx + 1:] if source_idx >= 0 else gate_events
        source_ids = _linked_event_ids(source_event)
        source_ids.add(source_event.id)
        for event in tail:
            if _downstream_gate_progress_for_task(event, task.id, source_event):
                return True
            event_ids = _linked_event_ids(event)
            if not event_ids:
                continue
            if event_ids.isdisjoint(source_ids):
                continue
            if event.type in {
                "static_gate.passed",
                "static_gate.failed",
                "static_gate.skipped",
                "fanout.started",
                "fanout.child.completed",
                "fanout.child.failed",
                "fanout.aggregate.completed",
            }:
                return True
        return False
    return False


def _downstream_gate_progress_for_task(
    event: ZfEvent,
    task_id: str,
    source_event: ZfEvent,
) -> bool:
    if not task_id or event.id == source_event.id:
        return False
    payload = _payload(event)
    if event.type == "task.pipeline.stage.dispatched":
        return _event_task_match(event, task_id)
    if event.type == "lane.stage.completed":
        return _event_task_match(event, task_id)
    if event.type in {
        "fanout.aggregate.completed",
        "candidate.ready",
        "test.passed",
        "judge.passed",
    }:
        completed = {
            str(value) for value in payload.get("completed_task_ids") or []
            if str(value).strip()
        }
        return task_id in completed
    return False


def _existing_rework_action_targets_non_lane_role(
    *,
    task: Task,
    events: list[ZfEvent],
    source_event: ZfEvent,
    config: object,
) -> bool:
    if not _is_lane_task(task, config):
        return False
    current = str(task.assigned_to or "").strip()
    if current and not _role_allowed_for_lane_rework(current, config):
        return True
    source_idx = next(
        (idx for idx, event in enumerate(events) if event.id == source_event.id),
        -1,
    )
    tail = events[source_idx + 1:] if source_idx >= 0 else events
    for event in reversed(tail):
        if event.type not in {"task.rework.requested", "task.assigned"}:
            continue
        payload = _payload(event)
        role = str(payload.get("assignee") or payload.get("role") or "").strip()
        if not role:
            continue
        return not _role_allowed_for_lane_rework(role, config)
    return False


def _is_lane_task(task: Task, config: object) -> bool:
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


def _is_control_role(role: str, config: object) -> bool:
    name = str(role or "").strip()
    if not name:
        return False
    if name in _CONTROL_REWORK_ROLES:
        return True
    role_config = _role_config(config, name)
    role_kind = str(getattr(role_config, "role_kind", "") or "")
    return infer_role_context(
        role_name=name,
        role_kind=role_kind,
    ) is RoleContext.COORDINATOR


def _role_allowed_for_lane_rework(role: str, config: object) -> bool:
    name = str(role or "").strip()
    if not name or name in _CONTROL_REWORK_ROLES or name in _DESIGN_REWORK_ROLES:
        return False
    role_config = _role_config(config, name)
    if role_config is None:
        return False
    return str(getattr(role_config, "role_kind", "") or "") != "reader"


def _role_config(config: object, name: str):
    for role in list(getattr(config, "roles", []) or []):
        if name in {
            str(getattr(role, "instance_id", "") or ""),
            str(getattr(role, "name", "") or ""),
        }:
            return role
    return None


def _linked_event_ids(event: ZfEvent) -> set[str]:
    payload = _payload(event)
    out = {
        str(value)
        for value in (
            payload.get("trigger_event_id"),
            payload.get("source_event_id"),
            payload.get("result_event_id"),
            event.causation_id,
        )
        if value
    }
    return out


def _safe_action_for_plan(action_type: str) -> str:
    if action_type == "dispatch_role":
        return "needs_stage_dispatch"
    if action_type == "route_rework":
        return "needs_rework_dispatch"
    if action_type == "complete_task":
        return "needs_terminal_closeout"
    if action_type in {"run_gate", "start_fanout", "aggregate_fanout"}:
        return "needs_gate_dispatch"
    return "blocked_external_gate"


def _reader_stage_replan_checkpoints(
    events: list[ZfEvent],
    tasks: list[Task],
    config: object,
    *,
    state_dir: Path,
) -> list[WorkflowResumeCheckpoint]:
    try:
        from zf.runtime.stage_failure_replan import (
            plan_reader_stage_replan,
            reader_stage_failure_events,
            reader_stage_for_failure,
        )
    except Exception:
        return []
    stage_by_failure = reader_stage_failure_events(config)
    if not stage_by_failure:
        return []
    anchor_task_id = _single_active_workflow_anchor_task_id(tasks)
    from zf.runtime.run_scope import resolve_run_for_event, run_aliases

    out: list[WorkflowResumeCheckpoint] = []
    from zf.runtime.reader_replan_index import ReaderReplanIndex

    event_index = ReaderReplanIndex(events)
    aliases: dict[str, str] | None = None
    for event in events:
        if event.type not in stage_by_failure:
            continue
        replan_event, note = plan_reader_stage_replan(
            config, events, event, event_index=event_index, state_dir=state_dir,
        )
        if replan_event is None and note == "cap_exhausted":
            from zf.runtime.escalation_terminal import missing_task_cap_handoff

            scope = missing_task_cap_handoff(event_index, event)
            if scope:
                action = "handoff_exhausted_task_replan"
                out.append(WorkflowResumeCheckpoint(
                    task_id=scope[1], workflow_run_id=scope[0],
                    last_trusted_event_id=event.id, last_completed_stage=_stage_from_event(event.type),
                    expected_next_stage="operator_review", expected_next_role="",
                    blocking_event_id=event.id, safe_resume_action=action,
                    idempotency_key=_idempotency_key(scope[1], event.id, action, scope[2]),
                    evidence_event_ids=[event.id], reason=note, source_event_type=event.type,
                ))
        if replan_event is None:
            continue
        stage, _selection = reader_stage_for_failure(config, events, event)
        if stage is None:
            continue
        if aliases is None:
            aliases = run_aliases(events)
        stage_id = str(getattr(stage, "id", "") or event.type)
        payload = event.payload if isinstance(event.payload, dict) else {}
        task_id = str(
            event.task_id
            or payload.get("pdd_id")
            or payload.get("feature_id")
            or anchor_task_id
            or ""
        )
        out.append(WorkflowResumeCheckpoint(
            task_id=task_id,
            last_trusted_event_id=event.id,
            last_completed_stage=_stage_from_event(event.type),
            expected_next_stage=f"replan:{stage_id}",
            expected_next_role="",
            blocking_event_id=event.id,
            safe_resume_action="needs_stage_replan",
            idempotency_key=_idempotency_key(
                task_id or "workflow",
                event.id,
                "needs_stage_replan",
                stage_id,
            ),
            evidence_event_ids=[event.id],
            reason=note,
            source_event_type=event.type,
            workflow_run_id=resolve_run_for_event(events, event, _aliases=aliases),
        ))
    return out


def _single_active_workflow_anchor_task_id(tasks: list[Task]) -> str:
    try:
        from zf.runtime.workflow_anchor import is_workflow_fanout_anchor_task
    except Exception:
        return ""
    matches = [
        task.id
        for task in tasks
        if task.status not in {"done", "cancelled"}
        and is_workflow_fanout_anchor_task(task)
    ]
    return matches[0] if len(matches) == 1 else ""


def _action_priority(action_type: str) -> int:
    return {
        "route_rework": 0,
        "complete_task": 1,
        "dispatch_role": 2,
        "run_gate": 3,
        "start_fanout": 4,
        "aggregate_fanout": 5,
    }.get(action_type, 99)


def _stage_from_event(event_type: str) -> str:
    if event_type in {"design.critique.done", "arch.proposal.done"}:
        return "design"
    if event_type in {"dev.build.done", "static_gate.passed", "static_gate.skipped"}:
        return "impl"
    if event_type.startswith("review."):
        return "review"
    if event_type.startswith(("verify.", "test.")):
        return "verify"
    if event_type.startswith("judge."):
        return "judge"
    return event_type.rsplit(".", 1)[0]


def _index_events_for_tasks(
    events: list[ZfEvent], task_ids: set[str],
) -> dict[str, list[ZfEvent]]:
    """Index this snapshot using the same exact task matching as recovery."""
    index: dict[str, list[ZfEvent]] = {}
    if not task_ids:
        return index
    for event in events:
        if event.task_id:
            if isinstance(event.task_id, str) and event.task_id in task_ids:
                index.setdefault(event.task_id, []).append(event)
            continue
        payload = event.payload
        if not isinstance(payload, dict):
            continue
        candidates = {
            str(payload.get(key) or "")
            for key in ("task_id", "source_task_id", "target_task_id", "active_task_id")
        }
        nested = payload.get("task")
        if isinstance(nested, dict):
            candidates.add(str(nested.get("id") or ""))
        for task_id in candidates & task_ids:
            index.setdefault(task_id, []).append(event)
    return index


def _events_for_task(events: list[ZfEvent], task_id: str) -> list[ZfEvent]:
    return [
        event for event in events
        if _event_task_match(event, task_id)
    ]


def _event_task_match(event: ZfEvent, task_id: str) -> bool:
    if not task_id:
        return False
    if event.task_id:
        return event.task_id == task_id
    return _payload_task_id_match(event.payload, task_id)


def _payload_task_id_match(payload: Any, needle: str) -> bool:
    if not needle:
        return False
    if isinstance(payload, dict):
        for key in (
            "task_id",
            "source_task_id",
            "target_task_id",
            "active_task_id",
        ):
            if str(payload.get(key) or "") == needle:
                return True
        nested = payload.get("task")
        if isinstance(nested, dict) and str(nested.get("id") or "") == needle:
            return True
    return False


def _read_events(state_dir: Path) -> list[ZfEvent]:
    try:
        return EventLog(state_dir / "events.jsonl").read_all()
    except Exception:
        return []


def _read_tasks(state_dir: Path) -> list[Task]:
    try:
        return TaskStore(state_dir / "kanban.json").list_all()
    except Exception:
        return []


def build_stale_worker_diagnostics(state_dir: Path) -> list[dict[str, Any]]:
    """Return stale worker registry rows without treating them as task truth."""
    path = Path(state_dir) / "role_sessions.yaml"
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        return [{
            "instance_id": "",
            "reason": "role_sessions_unreadable",
            "detail": str(exc),
        }]
    meta = data.get("instance_meta", {}) if isinstance(data, dict) else {}
    if not isinstance(meta, dict):
        return []
    stale: list[dict[str, Any]] = []
    for instance_id, raw in sorted(meta.items()):
        if not isinstance(raw, dict):
            continue
        reasons = _stale_worker_reasons(raw)
        if reasons:
            stale.append({
                "instance_id": str(instance_id),
                "reasons": reasons,
                "is_task_truth": False,
            })
    return stale


def _stale_worker_reasons(meta: dict[str, Any]) -> list[dict[str, str]]:
    reasons: list[dict[str, str]] = []
    for key in ("pid", "process_pid", "runner_pid"):
        value = meta.get(key)
        if value in (None, ""):
            continue
        pid = _parse_pid(value)
        if pid is None:
            reasons.append({
                "code": "pid_invalid",
                "field": key,
                "value": str(value),
            })
        elif not _pid_alive(pid):
            reasons.append({
                "code": "pid_dead",
                "field": key,
                "value": str(pid),
            })
        break
    for key in ("workdir", "workdir_path", "project_path", "cwd"):
        value = str(meta.get(key) or "")
        if not value:
            continue
        if not Path(value).exists():
            reasons.append({
                "code": "workdir_missing",
                "field": key,
                "value": value,
            })
            break
    return reasons


def _parse_pid(value: object) -> int | None:
    try:
        pid = int(value)
    except (TypeError, ValueError):
        return None
    return pid if pid > 0 else None


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


_COMPLETION_ANSWER_EVENTS = frozenset({
    "workflow.child.completed",
    "dev.build.done",
    "fanout.child.completed",
})


def _rework_attempt_ready(task_events: list[ZfEvent], task_id: str) -> bool:
    """attempt 账本锚定(131-P2-4):两种情形不许派 rework。

    (a) 最后一次 assignment 之后已有 completion 族应答,且该应答之后
        没有新的 rework 触发族失败——此时 rework 会把有效完成丢弃
        (avbs-r5 SCENE-001 实案:silent_stall 是旧 assignment 的过期
        信号,不是质量失败);
    (b) attempt_ledger 最后一条 attempt 未终结——worker 仍持有 lease,
        重派即双写(false-stuck 家族)。
    """
    from zf.runtime.housekeeping import _REWORK_FAILURE_TYPES

    last_assign_idx = -1
    for idx, event in enumerate(task_events):
        if event.type in {"task.assigned", "task.rework.requested"}:
            last_assign_idx = idx
    if last_assign_idx >= 0:
        completion_idx = -1
        for idx in range(last_assign_idx + 1, len(task_events)):
            if task_events[idx].type in _COMPLETION_ANSWER_EVENTS:
                completion_idx = idx
        if completion_idx >= 0 and not any(
            event.type in _REWORK_FAILURE_TYPES
            for event in task_events[completion_idx + 1:]
        ):
            return False
    try:
        from zf.runtime.attempt_ledger import derive_task_ledger
        ledger = derive_task_ledger(task_events, task_id)
        if ledger.attempts and not ledger.attempts[-1].terminal_type:
            return False
    except Exception:
        pass
    return True


def _payload(event: ZfEvent) -> dict[str, Any]:
    payload = event.payload if isinstance(event.payload, dict) else {}
    return payload


def _payload_upstream_fanout_id(payload: dict[str, Any]) -> str:
    operator_recovery = payload.get("operator_recovery")
    if isinstance(operator_recovery, dict):
        value = str(operator_recovery.get("upstream_fanout_id") or "").strip()
        if value:
            return value
    return _first_nonempty(payload.get("upstream_fanout_id"), payload.get("fanout_id"))


def _role_equivalent(a: str, b: str) -> bool:
    if a == b:
        return True
    return bool(a and b and (a.startswith(f"{b}-") or b.startswith(f"{a}-")))


def _idempotency_key(
    task_id: str,
    event_id: str,
    action: str,
    target: str,
) -> str:
    raw = "|".join([task_id, event_id, action, target])
    return "wfres-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _count_by_action(checkpoints: list[WorkflowResumeCheckpoint]) -> dict[str, int]:
    out: dict[str, int] = {}
    for checkpoint in checkpoints:
        out[checkpoint.safe_resume_action] = (
            out.get(checkpoint.safe_resume_action, 0) + 1
        )
    return dict(sorted(out.items()))


def _count_batch_by_action(
    checkpoints: list[WorkflowBatchResumeCheckpoint],
) -> dict[str, int]:
    out: dict[str, int] = {}
    for checkpoint in checkpoints:
        out[checkpoint.safe_resume_action] = (
            out.get(checkpoint.safe_resume_action, 0) + 1
        )
    return dict(sorted(out.items()))


def _string_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, tuple):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _unique_strings(values: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


def _first_nonempty(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


if False:  # TYPE_CHECKING guard for PEP 562 lazy re-exports in __all__
    from zf.runtime.workflow_resume_apply import (
        WorkflowResumeApplyResult,
        apply_workflow_resume,
    )


def __getattr__(name: str) -> Any:
    if name in {"WorkflowResumeApplyResult", "apply_workflow_resume"}:
        from zf.runtime import workflow_resume_apply

        return getattr(workflow_resume_apply, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "STAGE_TRANSITION_STALLED_EVENT",
    "TASK_REF_REPAIR_REQUESTED_EVENT",
    "WORKFLOW_RESUME_APPLIED_EVENT",
    "WORKFLOW_RESUME_EVENT",
    "WORKFLOW_RESUME_PLANNED_EVENT",
    "WORKFLOW_RESUME_REJECTED_EVENT",
    "WORKFLOW_RESUME_SCHEMA_VERSION",
    "WorkflowResumeApplyResult",
    "WorkflowBatchResumeCheckpoint",
    "WorkflowResumeCheckpoint",
    "apply_workflow_resume",
    "build_workflow_batch_resume_checkpoints",
    "build_workflow_resume_checkpoints",
    "build_workflow_resume_projection",
    "build_stale_worker_diagnostics",
    "write_workflow_resume_projection",
]
