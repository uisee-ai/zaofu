"""Projections layer: tasks (moved verbatim from web/server.py)."""
from __future__ import annotations

from dataclasses import asdict
from fastapi import HTTPException
from pathlib import Path
from typing import Any
from zf.core.config.schema import ZfConfig
from zf.core.events.factory import event_log_from_project
from zf.core.events.model import ZfEvent
from zf.web.task_deliverables import verified_task_files
from zf.web.projections.task_properties import task_properties
from zf.core.security.redaction import redact_obj
from zf.core.task.kanban_projection import kanban_column_label
from zf.core.task.kanban_projection import kanban_column_projection
from zf.core.task.kanban_projection import workflow_projection
from zf.core.task.lifecycle import derive_phase
from zf.core.task.schema import Task
from zf.core.task.schema import TaskContract
from zf.core.task.schema import TaskEvidence
from zf.core.task.schema import task_contract_from_mapping
from zf.core.task.store import TaskStore
from zf.integrations.feishu.views import TaskView
from zf.runtime.execution_route import project_execution_route
from zf.runtime.execution_route import project_route_summary
from zf.runtime.goal_terminal_settlement import (
    goal_terminal_matches_current_task,
)
from zf.runtime.run_archive import read_task_runs
from zf.runtime.run_admission import task_workflow_run_id
from zf.runtime.run_scope import event_run_id
from zf.runtime.run_scope import run_aliases
from zf.runtime.workflow_anchor import is_workflow_managed_task
from zf.web.projections.board_execution import board_executions
from zf.web.board_bootstrap import work_links
from zf.web.operator_contract import kanban_agent_evidence_model
from zf.web.operator_contract import kanban_agent_status_model
import json
from zf.web.projections.common import _artifact_ref_warnings_from_events, _deep_kanban_enabled, _first_artifact_ref_path, _first_nonempty, _git, _optional_str, _payload_mentions, _payload_search_text, _resolve_project_root_for_state, _string_list
from zf.web.projections.summaries import _refs_from_events, _safe_handoff_summary_projection, _safe_task_capsule_projection, _safe_task_operations_projection, _safe_task_progress_projection, _safe_task_run_panel_projection
from zf.web.projections.events import _EVENT_LOG_RUN_ID, _diagnostics, _event_log_fingerprint, _event_log_run_summary, _event_to_dict, _events_with_exact_task_id, _events_with_seq, _stage_summary, _trace_id_from_events
from zf.web.projections.workflow_graph import _workflow_judge_configured, _workflow_terminal_success_event
from zf.web.projections.operator import _operator_task_evidence
from zf.web.projections.agents import _workdir_for_instance
from zf.web.projections.task_fanout_runtime import _latest_task_fanout_runtimes
from zf.web.projections.event_task_index import group_task_events as _group_task_events
from zf.web.projections.event_task_index import cached_group_task_events
from zf.web.projections.fanouts import _candidate_detail, _fanout_child_projection, _fanout_manifest, _fanout_progress


_TASK_TIMELINE_CACHE: dict[tuple[str, str, int, bool, int, int], dict[str, Any]] = {}


_TASK_TIMELINE_CACHE_MAX = 128
_FANOUT_TERMINAL_STATUSES = {
    "completed",
    "failed",
    "blocked",
    "cancelled",
    "timed_out",
    "suspended",
}
_FANOUT_CHILD_PHASES = {
    "queued": "fanout_child_queued",
    "dispatched": "fanout_child_running",
    "running": "fanout_child_running",
    "started": "fanout_child_running",
    "completed": "fanout_child_completed",
    "passed": "fanout_child_completed",
    "failed": "fanout_child_failed",
    "blocked": "fanout_child_failed",
    "timed_out": "fanout_child_failed",
}
_GLOBAL_FAILURE_EVENTS = {
    "candidate.conflict",
    "candidate.stale",
    "candidate.quality.failed",
    "integration.failed",
    "plan.rejected",
    "product.plan.blocked",
    "prd.blocked",
    "refactor.plan.blocked",
    "task.contract.invalid",
    "test.failed",
    "verify.failed",
    "judge.failed",
    "zaofu.refactor.plan.blocked",
    "zaofu.refactor.scan.blocked",
}
_PLAN_FAILURE_EVENTS = {
    "plan.rejected",
    "product.plan.blocked",
    "prd.blocked",
    "refactor.plan.blocked",
    "task.contract.invalid",
    "zaofu.refactor.plan.blocked",
    "zaofu.refactor.scan.blocked",
}
_PLAN_FAILURE_SUPERSEDING_EVENTS = {
    "plan.ready",
    "product.plan.ready",
    "prd.ready",
    "prd.approved",
    "refactor.plan.ready",
    "zaofu.refactor.plan.ready",
    "task_map.ready",
    "task_map.amended",
    "gap_plan.ready",
    "goal.gap_plan.ready",
    "flow.gap_plan.ready",
    "module.parity.gap_plan.ready",
}
_QUALITY_FAILURE_EVENTS = {
    "verify.failed",
    "test.failed",
    "judge.failed",
}
_QUALITY_FAILURE_SUPERSEDING_EVENTS = {
    "task_map.ready",
    "task_map.amended",
    "workflow.resume.applied",
    "fanout.started",
    "fanout.child.dispatched",
    "fanout.child.completed",
    "candidate.ready",
}
_GLOBAL_FAILURE_REF_KEYS = {
    "candidate_ref",
    "candidate_branch",
    "candidate_id",
    "candidate_task_map_ref",
    "feature_id",
    "latest_task_map_ref",
    "new_task_map_ref",
    "old_task_map_ref",
    "pdd_id",
    "plan_ref",
    "source_index_ref",
    "target_ref",
    "task_map_ref",
}
from zf.runtime.control_actions_helpers import (
    task_has_completion_gate_evidence as _task_has_completion_gate_evidence,
)
_TERMINAL_TASK_STATUSES = {"done", "cancelled", "superseded", "archived"}
_RUN_COMPLETED_PROJECTION_RESET_EVENTS = {
    "run.goal.started",
    "task.created",
    "task.contract.update",
    "task_map.ready",
    "task_map.amended",
    "gap_plan.ready",
    "goal.gap_plan.ready",
    "flow.gap_plan.ready",
    "module.parity.gap_plan.ready",
    "flow.discovery.requested",
    "flow.discovery.completed",
    "flow.goal.closed",
    "task.assigned",
    "task.dispatched",
    "fanout.started",
    "fanout.child.dispatched",
    "candidate.ready",
    "verify.failed",
    "test.failed",
    "judge.failed",
    "run.failed",
}


def _task_counts(state_dir: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    path = state_dir / "kanban.json"
    if not path.exists():
        return counts
    try:
        tasks = TaskStore(path).list_all_with_archive()
    except Exception:
        return counts
    for task in tasks:
        status = str(getattr(task, "status", "") or "unknown")
        counts[status] = counts.get(status, 0) + 1
    return counts


def _workflow_events_with_candidate_context(
    task: Task | str,
    task_events: list[tuple[int, ZfEvent]],
    all_events: list[tuple[int, ZfEvent]] | None = None,
    state_dir: Path | None = None,
    config: ZfConfig | None = None,
    *,
    task_refs: dict[str, Any] | None = None,
) -> list[tuple[int, ZfEvent]]:
    """Add projection-only workflow hints from candidate-level fanout events.

    Lane-pipeline fanouts publish candidate/stage events with ``task_id=None``.
    They still carry the task id in payload fields such as
    ``completed_task_ids``, ``upstream_task_id`` or ``findings``. The task card
    should display those workflow facts without mutating kernel truth.
    """
    task_id = task.id if isinstance(task, Task) else str(task)
    if not task_id:
        return task_events
    context_refs = set()
    if isinstance(task, Task) and all_events:
        if task_refs is None:
            task_refs = _refs_from_events(task_events, task=task, state_dir=state_dir, config=config)
        context_refs = _task_failure_context_refs(task, task_refs)
    projected: list[tuple[int, ZfEvent]] = []
    superseded_task_event_ids: set[str] = set()
    for seq, event in task_events:
        event_id = str(getattr(event, "id", "") or "")
        if (
            isinstance(task, Task)
            and all_events
            and event.type in _QUALITY_FAILURE_EVENTS
            and _global_failure_superseded_for_task(
                task.id,
                seq,
                event,
                all_events,
                context_refs=context_refs,
            )
        ):
            if event_id:
                superseded_task_event_ids.add(event_id)
            continue
        projected.append((seq, event))
    has_impl_gate = any(
        event.type in {
            "static_gate.passed",
            "static_gate.failed",
            "static_gate.skipped",
        }
        for _, event in projected
    )
    for seq, event in task_events:
        event_id = str(getattr(event, "id", "") or "")
        if event_id and event_id in superseded_task_event_ids:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if not has_impl_gate and _candidate_impl_completed_for_task(
            event.type,
            payload,
            task_id,
        ):
            projected.append((
                seq,
                _projection_workflow_event(
                    "static_gate.passed",
                    task_id,
                    event,
                    reason="candidate implementation fanout completed",
                ),
            ))
            has_impl_gate = True
        failure_type = _candidate_failure_workflow_event_type(
            event.type,
            payload,
            task_id,
        )
        if failure_type:
            if (
                isinstance(task, Task)
                and all_events
                # Child failures are normalized below; supersession must use
                # that workflow failure type rather than the transport type.
                and _global_failure_superseded_for_task(
                    task.id,
                    seq,
                    event,
                    all_events,
                    context_refs=context_refs,
                    projected_failure_type=failure_type,
                )
            ):
                continue
            projected.append((
                seq,
                _projection_workflow_event(
                    failure_type,
                    task_id,
                    event,
                    reason=_candidate_failure_reason(payload, task_id, event.type),
                    rework_target="dev",
                ),
            ))
    if isinstance(task, Task) and all_events:
        existing_event_ids = {
            str(getattr(event, "id", "") or "")
            for _, event in projected
            if getattr(event, "id", "")
        }
        # A global failure that happened BEFORE this task's first event cannot be
        # a failure OF this task. Without this guard, a project reused across
        # rounds leaks stale prd.blocked / candidate failures from an earlier run
        # (task_id=None, matched only by a shared/empty context ref) onto a
        # brand-new task, injecting phantom review.rejected -> verify_state=failed
        # -> the card shows "blocked" while the task is actually in_progress
        # (feishu e2e). seq is the append-only log position, so it is chronological.
        task_start_seq = min((seq for seq, _ in task_events), default=-1)
        for seq, event in all_events:
            if seq < task_start_seq:
                continue
            event_id = str(getattr(event, "id", "") or "")
            if event_id and event_id in existing_event_ids:
                continue
            if not _global_failure_applies_to_task(
                task.id,
                event,
                context_refs=context_refs,
            ):
                continue
            if _global_failure_superseded_for_task(
                task.id,
                seq,
                event,
                all_events,
                context_refs=context_refs,
            ):
                continue
            payload = event.payload if isinstance(event.payload, dict) else {}
            projected.append((
                seq,
                _projection_workflow_event(
                    _global_failure_projection_type(event.type),
                    task.id,
                    event,
                    reason=_candidate_failure_reason(payload, task.id, event.type),
                    rework_target=_global_failure_rework_target(event.type, payload),
                ),
            ))
            if event_id:
                existing_event_ids.add(event_id)
    if len(projected) == len(task_events):
        return task_events
    return sorted(projected, key=lambda item: item[0])


def _task_failure_context_refs(task: Task, task_refs: dict[str, Any]) -> set[str]:
    refs = {str(value).strip() for value in task_refs.values() if _usable_failure_ref(value)}
    contract = task.contract
    for attr in (
        "feature_id",
        "plan_ref",
        "source_index_ref",
        "spec_ref",
        "tdd_ref",
        "critic_gate_ref",
        "product_contract_ref",
    ):
        refs.add(str(getattr(contract, attr, "") or "").strip())
    evidence_contract = getattr(contract, "evidence_contract", {}) or {}
    if isinstance(evidence_contract, dict):
        source_refs = evidence_contract.get("source_refs") or {}
        if isinstance(source_refs, dict):
            refs.update(
                str(value).strip()
                for value in source_refs.values()
                if _usable_failure_ref(value)
            )
        elif isinstance(source_refs, list):
            refs.update(
                str(value).strip()
                for value in source_refs
                if _usable_failure_ref(value)
            )
    return {ref for ref in refs if _usable_failure_ref(ref)}


def _usable_failure_ref(value: object) -> bool:
    ref = str(value or "").strip()
    if len(ref) < 3:
        return False
    return ref.lower() not in {"head", "main", "master", "true", "false"}


def _global_failure_applies_to_task(
    task_id: str,
    event: ZfEvent,
    *,
    context_refs: set[str],
) -> bool:
    event_type = str(getattr(event, "type", "") or "")
    if event_type not in _GLOBAL_FAILURE_EVENTS:
        return False
    return _event_context_applies_to_task(task_id, event, context_refs=context_refs)


def _event_context_applies_to_task(
    task_id: str,
    event: ZfEvent,
    *,
    context_refs: set[str],
) -> bool:
    payload = event.payload if isinstance(event.payload, dict) else {}
    if getattr(event, "task_id", None) == task_id:
        return True
    if task_id in _payload_task_ids(payload):
        return True
    for key in _GLOBAL_FAILURE_REF_KEYS:
        value = payload.get(key)
        if _usable_failure_ref(value) and str(value).strip() in context_refs:
            return True
    return any(_payload_mentions(payload, ref) for ref in context_refs)


def _global_failure_superseded_for_task(
    task_id: str,
    failure_seq: int,
    failure: ZfEvent,
    all_events: list[tuple[int, ZfEvent]],
    *,
    context_refs: set[str],
    projected_failure_type: str = "",
) -> bool:
    failure_type = projected_failure_type or str(
        getattr(failure, "type", "") or ""
    )
    if failure_type in _PLAN_FAILURE_EVENTS:
        superseding_events = _PLAN_FAILURE_SUPERSEDING_EVENTS
    elif failure_type in _QUALITY_FAILURE_EVENTS:
        superseding_events = _QUALITY_FAILURE_SUPERSEDING_EVENTS
    else:
        return False
    failure_workflow_run_id = _event_workflow_run_id(failure)
    for seq, event in all_events:
        if seq <= failure_seq:
            continue
        if str(getattr(event, "type", "") or "") not in superseding_events:
            continue
        event_workflow_run_id = _event_workflow_run_id(event)
        if (
            failure_workflow_run_id
            and event_workflow_run_id
            and event_workflow_run_id != failure_workflow_run_id
        ):
            continue
        if _event_context_applies_to_task(task_id, event, context_refs=context_refs):
            return True
    return False


def _event_workflow_run_id(event: ZfEvent) -> str:
    payload = event.payload if isinstance(event.payload, dict) else {}
    return str(
        payload.get("workflow_run_id")
        or getattr(event, "correlation_id", "")
        or ""
    ).strip()


def _global_failure_projection_type(event_type: str) -> str:
    if event_type in {"test.failed", "verify.failed", "judge.failed"}:
        return event_type
    if event_type in _PLAN_FAILURE_EVENTS:
        return "review.rejected"
    return "verify.failed"


def _global_failure_rework_target(event_type: str, payload: dict[str, Any]) -> str:
    target = str(
        payload.get("rework_target")
        or payload.get("target_role")
        or payload.get("route_to")
        or ""
    ).strip()
    if target:
        return target
    if event_type in _PLAN_FAILURE_EVENTS:
        return "plan"
    return "dev"


def _projection_workflow_event(
    event_type: str,
    task_id: str,
    source: ZfEvent,
    *,
    reason: str,
    rework_target: str = "",
) -> ZfEvent:
    payload = {
        "reason": reason,
        "source_event_id": source.id,
        "source_event_type": source.type,
        "projection_only": True,
    }
    if rework_target:
        payload["rework_target"] = rework_target
    return ZfEvent(
        type=event_type,
        actor="zf-web-projection",
        task_id=task_id,
        payload=payload,
        correlation_id=source.correlation_id,
    )


def _candidate_impl_completed_for_task(
    event_type: str,
    payload: dict[str, Any],
    task_id: str,
) -> bool:
    if event_type == "candidate.ready":
        return task_id in _payload_task_ids(payload)
    if event_type != "fanout.aggregate.completed":
        return False
    status = str(payload.get("status") or "").strip().lower()
    if status != "completed":
        return False
    stage_id = str(payload.get("stage_id") or "").strip().lower()
    if stage_id and not any(token in stage_id for token in ("impl", "implementation")):
        return False
    return task_id in _payload_task_ids(payload)


def _candidate_failure_workflow_event_type(
    event_type: str,
    payload: dict[str, Any],
    task_id: str,
) -> str:
    if task_id not in _payload_task_ids(payload):
        return ""
    if event_type in {"verify.failed", "test.failed", "judge.failed"}:
        return event_type
    if event_type not in {
        "fanout.child.failed",
        "review.child.failed",
        "verify.child.failed",
        "test.child.failed",
        "judge.child.failed",
        "workflow.child.failed",
    }:
        return ""
    stage_id = str(payload.get("stage_id") or "").lower()
    child_id = str(payload.get("child_id") or "").lower()
    marker = f"{stage_id} {child_id} {event_type}".lower()
    if "judge" in marker:
        return "judge.failed"
    if "test" in marker or "verify" in marker:
        return "verify.failed"
    if "review" in marker:
        return "review.rejected"
    return ""


def _payload_task_ids(payload: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    for key in ("task_id", "upstream_task_id"):
        value = str(payload.get(key) or "").strip()
        if value:
            ids.add(value)
    for key in ("completed_task_ids", "failed_task_ids", "task_ids"):
        raw = payload.get(key)
        if isinstance(raw, list):
            ids.update(str(item).strip() for item in raw if str(item).strip())
    findings = payload.get("findings")
    if isinstance(findings, list):
        for item in findings:
            if not isinstance(item, dict):
                continue
            for key in ("task_id", "upstream_task_id"):
                value = str(item.get(key) or "").strip()
                if value:
                    ids.add(value)
    return ids


def _candidate_failure_reason(
    payload: dict[str, Any],
    task_id: str,
    fallback: str,
) -> str:
    findings = payload.get("findings")
    if isinstance(findings, list):
        for item in findings:
            if not isinstance(item, dict):
                continue
            if task_id not in {
                str(item.get("task_id") or "").strip(),
                str(item.get("upstream_task_id") or "").strip(),
            }:
                continue
            reason = str(
                item.get("message")
                or item.get("summary")
                or item.get("title")
                or item.get("reason")
                or ""
            ).strip()
            if reason:
                return reason
    return str(payload.get("reason") or fallback).strip() or fallback


def _latest_task_fanout_runtime(
    state_dir: Path,
    task_id: str,
    all_events: list[tuple[int, ZfEvent]],
    *, include_report: bool = True,
) -> dict[str, Any]:
    """Return the newest fanout child runtime for a task, projection-only."""
    if not task_id:
        return {}
    return _latest_task_fanout_runtimes(
        state_dir, {task_id}, include_report=include_report, rows=all_events,
    ).get(task_id, {})


def _fanout_phase_override(latest_fanout: dict[str, Any]) -> str:
    fanout_status = str(latest_fanout.get("fanout_status") or "").lower()
    if not latest_fanout or fanout_status in _FANOUT_TERMINAL_STATUSES:
        return ""
    child_status = str(latest_fanout.get("child_status") or "").lower()
    return _FANOUT_CHILD_PHASES.get(child_status, "fanout_child_running")


def _fanout_workflow_override(
    workflow: dict[str, Any],
    latest_fanout: dict[str, Any],
) -> dict[str, Any]:
    phase = _fanout_phase_override(latest_fanout)
    if not phase:
        return workflow
    child_status = str(latest_fanout.get("child_status") or "observed")
    out = dict(workflow)
    out["workflow_phase"] = "impl"
    out["impl_exit_gate_state"] = "pending"
    if out.get("verify_state") in {"empty", "pending"}:
        out["verify_state"] = "waiting"
    badges = [
        dict(item) for item in out.get("badges", []) or []
        if not (
            item.get("kind") == "verify"
            and item.get("state") in {"pending", "empty"}
        )
    ]
    badges.append({
        "kind": "fanout_child",
        "label": f"fanout {child_status}",
        "tone": _fanout_child_badge_tone(child_status),
        "state": child_status,
    })
    out["badges"] = badges
    return out


def _task_card_route_summary(
    task: Task,
    task_events: list[tuple[int, ZfEvent]],
    *,
    latest_fanout: dict[str, Any],
    aliases: dict[str, str],
) -> dict[str, Any]:
    """Project the current run on cards while preserving history elsewhere."""

    event_rows = [event for _, event in task_events]
    current_run_id = str(
        latest_fanout.get("workflow_run_id")
        or task_workflow_run_id(task, events=event_rows)
        or ""
    ).strip()
    scope_kind = "task_history_legacy"
    scoped_events = task_events
    if current_run_id:
        canonical_run_id = aliases.get(current_run_id, "")
        task_run_ids = {
            resolved
            for event in event_rows
            if (resolved := event_run_id(event, aliases=aliases))
        }
        scoped_events = []
        if canonical_run_id:
            include_unscoped = task_run_ids == {canonical_run_id}
            scoped_events = [
                (seq, event)
                for seq, event in task_events
                if event_run_id(event, aliases=aliases) == canonical_run_id
                or (
                    include_unscoped
                    and not event_run_id(event, aliases=aliases)
                )
            ]
        scope_kind = "current_run"
    elif latest_fanout and int(latest_fanout.get("seq") or 0) > 0:
        # Older fanout manifests may not carry run identity. The latest start
        # boundary is safer for a card than merging every historical fanout.
        start_seq = int(latest_fanout["seq"])
        scoped_events = [
            (seq, event) for seq, event in task_events if seq >= start_seq
        ]
        scope_kind = "latest_fanout"

    summary = project_route_summary(scoped_events, task_id=task.id)
    summary["run_scope"] = {
        "kind": scope_kind,
        "workflow_run_id": current_run_id,
        "fanout_id": str(latest_fanout.get("fanout_id") or ""),
    }
    summary["history_available"] = len(scoped_events) < len(task_events)
    return summary


def _kanban_display_projection(
    task: Task,
    *,
    phase: str | None,
    ready: bool,
    workflow: dict[str, Any],
) -> dict[str, Any]:
    projection = kanban_column_projection(
        task,
        phase=phase,
        ready=ready,
        extra_badges=_workflow_column_badges(workflow),
    )
    column = projection.column
    label = projection.label
    reason = projection.reason
    badges = list(projection.badges)
    if (
        _workflow_has_failure(workflow)
        and column != "done"
        and str(task.status or "").strip().lower() not in _TERMINAL_TASK_STATUSES
    ):
        column = "blocked"
        label = kanban_column_label(column)
        reason = _workflow_failure_reason(workflow)
        badges = [*badges, "failed"]
    return {
        "column": column,
        "label": label,
        "reason": reason,
        "badges": list(dict.fromkeys(badges)),
    }


def task_card_projection(
    task: Task,
    *,
    display_status: str,
    projection_reconciled: bool,
    phase: str | None = None,
    latest: dict[str, Any] | None = None,
    display_column: str = "",
    current_attention_label: str = "",
) -> dict[str, Any]:
    """Build the terminal-aware, rebuildable Board summary contract."""

    canonical_status = str(task.status or "").strip().lower()
    projected_status = str(display_status or canonical_status).strip().lower()
    effective_terminal = projected_status in _TERMINAL_TASK_STATUSES
    outcome = (
        "success"
        if projected_status == "done"
        else projected_status
        if projected_status in {"cancelled", "superseded", "archived"}
        else ""
    )
    attention_label = ""
    if not effective_terminal and display_column == "blocked":
        attention_label = str(
            task.blocked_reason
            or current_attention_label
            or "task requires operator attention"
        ).strip()
    attention_required = bool(attention_label)
    attention = {
        "required": attention_required,
        "severity": "error" if attention_required else "none",
        "code": "task_blocked" if attention_required else "",
        "label": attention_label if attention_required else "",
        "since": str((latest or {}).get("ts") or "") if attention_required else "",
        "source_ref": str((latest or {}).get("id") or "") if attention_required else "",
    }
    activity_at = (
        task.completed_at
        or task.cancelled_at
        or str((latest or {}).get("ts") or "")
        or task.created_at
    )
    return {
        "schema_version": "task-card.v1",
        "task_id": task.id,
        "title": task.title,
        "lifecycle": {
            "canonical_status": canonical_status,
            "display_status": projected_status,
            "effective_terminal": effective_terminal,
            "outcome": outcome,
            "reconciled": projection_reconciled,
            "canonical_drift": projection_reconciled,
        },
        "owner": {
            "actor_id": task.assigned_to or "",
            "role": str(task.assigned_to or "").split("-", 1)[0],
        },
        "current_stage": None if effective_terminal else (phase or canonical_status),
        "progress": None,
        "attention": attention,
        "activity": {
            "kind": "completed" if effective_terminal else "active",
            "at": activity_at,
        },
    }


def _workflow_has_failure(workflow: dict[str, Any]) -> bool:
    return any(
        str(workflow.get(key) or "") == "failed"
        for key in ("impl_exit_gate_state", "verify_state", "judge_state")
    )


def _workflow_column_badges(workflow: dict[str, Any]) -> list[str]:
    badges: list[str] = []
    if _workflow_has_failure(workflow):
        badges.append("failed")
    for badge in workflow.get("badges", []) or []:
        if not isinstance(badge, dict):
            continue
        if str(badge.get("tone") or "") == "err":
            label = str(badge.get("label") or badge.get("kind") or "").strip()
            badges.append(label or "failed")
    return badges


def _workflow_failure_reason(workflow: dict[str, Any]) -> str:
    reason = str(workflow.get("rework_reason") or "").strip()
    if reason:
        return f"workflow_failure:{reason}"
    for key in ("judge_state", "verify_state", "impl_exit_gate_state"):
        if str(workflow.get(key) or "") == "failed":
            return f"workflow_failure:{key}=failed"
    return "workflow_failure"


def _fanout_child_badge_tone(status: str) -> str:
    value = str(status or "").lower()
    if value in {"completed", "passed"}:
        return "ok"
    if value in {"failed", "blocked", "timed_out"}:
        return "err"
    if value in {"queued", "dispatched", "running", "started"}:
        return "warn"
    return "muted"


def _task_detail(
    state_dir: Path,
    task_id: str,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
) -> dict | None:
    path = state_dir / "kanban.json"
    if not path.exists():
        return None
    task = TaskStore(path).get(task_id)
    if task is None:
        return None

    # The global failure predicate needs the original (untruncated) payload.
    # Pin one ledger cut for the task, run and progress projections.
    all_events = _events_with_seq(state_dir, config=config)
    execution = board_executions(
        state_dir, _resolve_project_root_for_state(state_dir, project_root), config, [task], all_events,
        run_aliases(event for _, event in all_events),
    )[task.id]
    closeout, _ = _task_display_completion(
        task, _completed_goal_task_closeouts_for_projection(all_events),
        _current_completed_run_closeout_for_projection(all_events),
    )
    if closeout is not None and task.status not in _TERMINAL_TASK_STATUSES:
        execution.update(state="done", active_instances=[], waiting_for="")
    task_events = _task_mentions(state_dir, config, all_events, task_id)
    latest_fanout = _latest_task_fanout_runtime(state_dir, task.id, all_events)
    trace_id = _trace_id_from_events(task_events)
    # A large ledger can fit only one derived view. Keep the incremental
    # mentions view and extract references once from its matching rows.
    task_refs = _refs_from_events(task_events, task=task)
    refs = task_refs
    if latest_fanout:
        refs = {**refs, **{
            key: latest_fanout.get(key, "")
            for key in (
                "fanout_id",
                "child_id",
                "run_id",
                "workdir",
                "source_branch",
                "source_commit",
                "task_ref",
                "lane_id",
                "affinity_tag",
                "assignment_strategy",
            )
            if latest_fanout.get(key, "")
        }}
    role_instance = task.assigned_to or refs.get("role_instance") or ""
    workdir = _workdir_for_instance(
        state_dir,
        role_instance,
        config=config,
        project_root=project_root,
    )
    briefing = _task_briefing(state_dir, task_id)
    diagnostics = _diagnostics(state_dir, trace_id) if trace_id else {
        "trace_id": "",
        "items": [],
        "empty": True,
    }
    phase = derive_phase(task, [event for _, event in task_events]) if task_events else None
    phase = _fanout_phase_override(latest_fanout) or phase
    workflow = workflow_projection(
        task,
        _workflow_events_with_candidate_context(task, task_events, all_events, task_refs=task_refs),
        phase=phase,
        judge_configured=_workflow_judge_configured(config),
        terminal_success_event=_workflow_terminal_success_event(config),
    ).to_dict()
    workflow = _fanout_workflow_override(workflow, latest_fanout)
    kanban_display = _kanban_display_projection(
        task,
        phase=phase,
        ready=False,
        workflow=workflow,
    )
    verify = _stage_summary(task_events, {"test.", "verify.", "judge."})
    review = _stage_summary(task_events, {"review."})
    try:
        runs = _task_runs(
            state_dir,
            project_root=_resolve_project_root_for_state(state_dir, project_root),
            task_id=task_id,
            rows=all_events,
        ).get("runs", [])
    except Exception:
        runs = []
    status_model = {
        **kanban_agent_status_model(),
        "task_status": task.status,
        "terminal": task.status in {"done", "cancelled"},
    }
    interaction_evidence = _operator_task_evidence(state_dir, task_id)
    evidence_model = {
        **kanban_agent_evidence_model(),
        "task_status": task.status,
        "task_status_source": "TaskStore(active/archive)",
        "run_completed_implies_task_done": False,
        "execution": {
            "event_count": len(task_events),
            "run_count": len(runs) if isinstance(runs, list) else 0,
            "trace_id": trace_id or "",
            "fanout_id": refs.get("fanout_id") or "",
            "fanout_child_status": latest_fanout.get("child_status") or "",
            "verify_state": verify["state"],
            "review_state": review["state"],
        },
        "interaction": interaction_evidence,
    }
    progress_projection = _safe_task_progress_projection(
        state_dir, task_id, events=[event for _, event in task_events if event.task_id == task_id],
    )
    task_capsule = _safe_task_capsule_projection(state_dir, task)
    operations_projection = _safe_task_operations_projection(
        state_dir, task_id, config=config, task_events=task_events,
    )
    execution_route = project_execution_route(
        task_events,
        task_id=task_id,
        trace_id=str(trace_id or ""),
    )
    from zf.runtime.long_horizon import TaskEventIndex

    # Handoff needs all events, including run bindings outside the task.
    lh_index = TaskEventIndex(event for _, event in all_events)
    handoff_summary = _safe_handoff_summary_projection(
        state_dir,
        task_id,
        task=task,
        task_events=task_events,
        config=config,
        project_root=project_root,
        index=lh_index,
    )
    pipeline = handoff_summary.get("pipeline")
    if isinstance(pipeline, dict):
        execution_route = {**execution_route,
            "current_stage": handoff_summary["current_stage"],
            "current_stage_label": handoff_summary["current_stage"],
            "current_stage_source": "task_pipeline",
        }
    task_run_panel = _safe_task_run_panel_projection(
        task=task,
        task_events=task_events,
        operations_projection=operations_projection,
        progress_projection=progress_projection,
        runs=runs,
        execution_route=execution_route,
        workdir=workdir,
        role_instance=role_instance,
        transcript_count=int(interaction_evidence.get("transcript_count") or 0),
    )
    artifact_refs = _task_artifact_refs(
        state_dir,
        task_id,
        project_root=project_root,
    )
    artifact_ref_warnings = _artifact_ref_warnings_from_events(task_events)
    if artifact_ref_warnings:
        artifact_refs = dict(artifact_refs or {})
        diagnostics = artifact_refs.get("diagnostics", [])
        if not isinstance(diagnostics, list):
            diagnostics = []
        artifact_refs["diagnostics"] = [*diagnostics, *artifact_ref_warnings]

    task_payload = redact_obj(asdict(task))
    if isinstance(task_payload, dict):
        task_payload.update({
            "source": redact_obj(_task_source_from_events([(seq, event) for seq, event in task_events if event.task_id == task.id])),
            "phase": phase,
            "workflow_phase": workflow["workflow_phase"],
            "impl_exit_gate_state": workflow["impl_exit_gate_state"],
            "verify_state": workflow["verify_state"],
            "judge_state": workflow["judge_state"],
            "verify_lanes": workflow["verify_lanes"],
            "workflow_badges": workflow["badges"],
            "workflow_projection": workflow,
            "kanban_column": kanban_display["column"],
            "kanban_column_label": kanban_display["label"],
            "kanban_column_reason": kanban_display["reason"],
            "kanban_column_badges": kanban_display["badges"],
        })

    return {
        "task": task_payload,
        "properties": redact_obj(task_properties(state_dir, task, task_events)),
        "execution": redact_obj(execution),
        "contract": redact_obj(asdict(task.contract)),
        "artifact_refs": redact_obj(artifact_refs),
        "deliverables": [
            {"name": redact_obj(path.name), "sha256": digest}
            for digest, path in verified_task_files(artifact_refs, state_dir=state_dir,
                project_root=project_root or state_dir.parent).items()
        ],
        "evidence": redact_obj(asdict(task.evidence)) if task.evidence else {},
        "status_model": status_model,
        "evidence_model": redact_obj(evidence_model),
        "runs": redact_obj(runs),
        "progress_projection": redact_obj(progress_projection),
        "task_capsule": redact_obj(task_capsule),
        "operations": redact_obj(operations_projection),
        "execution_route": redact_obj(execution_route),
        "task_run_panel": redact_obj(task_run_panel),
        "handoff_summary": redact_obj(handoff_summary),
        "events": [_event_to_dict(seq, event) for seq, event in task_events[-80:]],
        "trace_id": trace_id,
        "correlation_id": trace_id,
        "links": {
            "trace": trace_id or "",
            "candidate": (
                refs.get("pdd_id")
                or refs.get("candidate_ref")
                or refs.get("candidate_branch")
                or refs.get("candidate_id")
                or ""
            ),
            "fanout": refs.get("fanout_id") or "",
        },
        "role_instance": role_instance,
        "workdir": workdir,
        "briefing": briefing,
        "git": refs,
        "fanout": _task_fanout_projection(state_dir, refs, latest_fanout),
        "phase": phase,
        "workflow_projection": workflow,
        "verify": verify,
        "review": review,
        "diagnostics": diagnostics,
    }


def _task_timeline(
    state_dir: Path,
    task_id: str,
    config: ZfConfig | None = None,
    *,
    limit: int = 200,
    deep: bool = False,
) -> dict | None:
    path = state_dir / "kanban.json"
    if not path.exists():
        return None
    if TaskStore(path).get(task_id) is None:
        return None
    event_limit = max(1, min(int(limit or 200), 1000))
    if not deep:
        try:
            from zf.web.projections import read_model

            projected = read_model.task_timeline(
                state_dir,
                task_id,
                limit=event_limit,
                config=config,
            )
            if projected is not None:
                raw_events: list[tuple[int, ZfEvent]] = []
                for item in projected.get("timeline", []):
                    if not isinstance(item, dict):
                        continue
                    event = read_model.hydrate_event_by_seq(
                        state_dir,
                        int(item.get("seq") or 0),
                        config=config,
                    )
                    if event is not None:
                        raw_events.append((int(item.get("seq") or 0), event))
                trace_id = _trace_id_from_events(raw_events) or projected.get("timeline", [{}])[-1].get("correlation_id", "")
                execution_route = project_execution_route(
                    raw_events,
                    task_id=task_id,
                    trace_id=str(trace_id or ""),
                )
                projected.update({
                    "trace_id": trace_id,
                    "correlation_id": trace_id,
                    "links": {"trace": trace_id or ""},
                    "execution_route": redact_obj(execution_route),
                    "query": {
                        "limit": event_limit,
                        "deep": False,
                        "match": "task_id",
                    },
                    "empty": not projected.get("timeline"),
                })
                return projected
        except Exception:
            pass
    cache_key = (
        str(state_dir.resolve()),
        task_id,
        event_limit,
        bool(deep),
        *_event_log_fingerprint(state_dir),
    )
    cached = _TASK_TIMELINE_CACHE.get(cache_key)
    if cached is not None:
        return dict(cached)
    task_events = _task_events_with_seq(
        state_dir,
        task_id,
        config=config,
        include_payload_mentions=deep,
        limit=event_limit,
    )
    trace_id = _trace_id_from_events(task_events)
    execution_route = project_execution_route(
        task_events,
        task_id=task_id,
        trace_id=str(trace_id or ""),
    )
    result = {
        "schema_version": "task-timeline.v1",
        "task_id": task_id,
        "event_count": len(task_events),
        "timeline": [_event_to_dict(seq, event) for seq, event in task_events],
        "trace_id": trace_id,
        "correlation_id": trace_id,
        "links": {"trace": trace_id or ""},
        "execution_route": redact_obj(execution_route),
        "query": {
            "limit": event_limit,
            "deep": bool(deep),
            "match": "task_id_or_payload" if deep else "task_id",
        },
        "empty": not task_events,
    }
    _TASK_TIMELINE_CACHE[cache_key] = result
    if len(_TASK_TIMELINE_CACHE) > _TASK_TIMELINE_CACHE_MAX:
        _TASK_TIMELINE_CACHE.pop(next(iter(_TASK_TIMELINE_CACHE)), None)
    return result


def _task_artifact_refs(
    state_dir: Path,
    task_id: str,
    *,
    project_root: Path | None = None,
) -> dict:
    path = state_dir / "refs" / "task-index.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    entry = data.get(task_id)
    if not isinstance(entry, dict):
        return {}
    artifact_refs = [
        dict(item) for item in entry.get("artifact_refs", [])
        if isinstance(item, dict)
    ]
    hash_status = [
        dict(item) for item in entry.get("hash_status", [])
        if isinstance(item, dict)
    ]
    accepted_refs = [
        item for item in artifact_refs
        if str(item.get("status") or "accepted") in {"", "accepted"}
    ]
    stale_refs = [
        item for item in artifact_refs
        if str(item.get("status") or "accepted") not in {"", "accepted"}
    ]
    diagnostics = []
    bad_hashes = [
        item for item in hash_status
        if str(item.get("status") or "") in {"missing", "mismatch"}
        and str(item.get("ledger_status") or "accepted") in {"", "accepted"}
    ]
    if bad_hashes:
        diagnostics.append({
            "type": "artifact_hash_failure",
            "severity": "error",
            "count": len(bad_hashes),
        })
    task_map_summary = {}
    task_map_ref = _first_artifact_ref_path(accepted_refs, {"task_map", "work_unit_map"})
    if task_map_ref:
        try:
            from zf.runtime.task_map import resolve_artifact_file, summarize_task_map_file

            task_map_path = resolve_artifact_file(
                task_map_ref,
                project_root=project_root or state_dir.parent,
                state_dir=state_dir,
            )
            task_map_summary = summarize_task_map_file(task_map_path)
        except Exception as exc:
            task_map_summary = {
                "path": task_map_ref,
                "passed": False,
                "errors": [str(exc)],
            }
    return {
        "schema_version": "task-artifact-ledger.v1",
        "task_index_path": str(path),
        "manifest_event_id": entry.get("manifest_event_id", ""),
        "manifest_role": entry.get("manifest_role", ""),
        "contract_refs": entry.get("contract_refs", {}),
        "artifact_refs_by_kind": entry.get("artifact_refs_by_kind", {}),
        "artifact_refs": artifact_refs,
        "accepted_artifact_refs": accepted_refs,
        "stale_artifact_refs": stale_refs,
        "hash_status": hash_status,
        "handoff_contract": entry.get("handoff_contract", {}),
        "task_map_summary": task_map_summary,
        "diagnostics": diagnostics,
    }


def _task_diff(
    state_dir: Path,
    task_id: str,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
) -> dict:
    path = state_dir / "kanban.json"
    if not path.exists():
        raise HTTPException(404, f"task {task_id!r} not found")
    task = TaskStore(path).get(task_id)
    if task is None:
        raise HTTPException(404, f"task {task_id!r} not found")

    task_events = _task_events_with_seq(
        state_dir,
        task_id,
        config=config,
        include_payload_mentions=False,
    )
    git = _refs_from_events(task_events, task=task, state_dir=state_dir, config=config)
    project_root = _resolve_project_root_for_state(state_dir, project_root)
    role_instance = task.assigned_to or git.get("role_instance") or ""
    workdir = _workdir_for_instance(
        state_dir,
        str(role_instance),
        config=config,
        project_root=project_root,
    )
    project_path = Path(str(workdir.get("project_path") or project_root))
    cwd = project_path if (project_path / ".git").exists() else project_root
    if not (cwd / ".git").exists():
        return {
            "task_id": task_id,
            "base": "",
            "head": "",
            "files": [],
            "diff": "",
            "truncated": False,
            "error": "git repository not available",
        }

    base = str(git.get("base_commit") or git.get("base_ref") or "")
    head = str(
        git.get("task_ref")
        or git.get("source_commit")
        or git.get("commit")
        or ""
    )
    if not head:
        return {
            "task_id": task_id,
            "base": base,
            "head": "",
            "files": [],
            "diff": "",
            "truncated": False,
            "error": "task has no source_commit or task_ref",
        }

    range_spec = f"{base}..{head}" if base else f"{head}^!"
    files_out = _git(
        cwd,
        ["diff", "--name-only", range_spec, "--", ".", ":(exclude).zf/**"],
    )
    diff_out = _git(
        cwd,
        [
            "diff",
            "--no-ext-diff",
            "--find-renames",
            "--unified=3",
            range_spec,
            "--",
            ".",
            ":(exclude).zf/**",
        ],
        max_bytes=90_000,
    )
    return {
        "task_id": task_id,
        "base": base,
        "head": head,
        "range": range_spec,
        "cwd": str(cwd),
        "files": [line for line in files_out.text.splitlines() if line],
        "diff": redact_obj(diff_out.text),
        "truncated": diff_out.truncated,
        "error": files_out.error or diff_out.error,
    }


def _kanban(state_dir: Path, config: ZfConfig | None = None, *, include_detail_bodies: bool = True,
            project_root: Path | None = None) -> list[dict]:
    """Tasks list with derived phase (R-TASK-STATE-AXIS-01)."""
    path = state_dir / "kanban.json"
    if not path.exists():
        return []
    ts = TaskStore(path)
    tasks = ts.list_all()
    try:
        ready_ids = {t.id for t in ts.ready()}
    except Exception:
        from zf.web.projections.projection_failures import record_projection_failure
        record_projection_failure("task_ready")
        ready_ids = set()
    events_path = state_dir / "events.jsonl"
    events = []
    if events_path.exists():
        try:
            from zf.web.projections.events import events_read_days

            events = events_read_days(state_dir, 1, config=config)
        except Exception:
            from zf.web.projections.projection_failures import record_projection_failure
            record_projection_failure("task_recent_events")
            events = []
    from zf.web.projections.events import _events_state

    all_events, event_epoch, event_fingerprint = _events_state(state_dir, config=config)
    aliases = run_aliases(event for _, event in all_events)
    executions = board_executions(
        state_dir, _resolve_project_root_for_state(state_dir, project_root), config, tasks, all_events, aliases,
    )
    legacy_completed_closeout = _current_completed_run_closeout_for_projection(
        all_events
    )
    goal_task_closeouts = _completed_goal_task_closeouts_for_projection(
        all_events
    )
    out = []
    _deep_index = None  # lazily built once for the deep-kanban per-task projections
    # One lowered dump per event (exact _payload_mentions parity), memoized by
    # the event-log fingerprint (was rebuilt per request: seconds on 30k events).
    from zf.web.projections.events import payload_search_texts

    _search_texts = payload_search_texts(state_dir, config=config)
    if len(_search_texts) != len(all_events):  # safety: fall back to local build
        _search_texts = [
            _payload_search_text(getattr(event, "payload", {}) or {})
            for _, event in all_events
        ]
    latest_fanouts = _latest_task_fanout_runtimes(
        state_dir, {t.id for t in tasks}, include_report=include_detail_bodies,
    )
    task_event_groups = cached_group_task_events(
        tasks, all_events, _search_texts, source_key=(str(state_dir.resolve()), event_epoch),
        source_fingerprint=event_fingerprint,
    )
    context_types = (_GLOBAL_FAILURE_EVENTS | _PLAN_FAILURE_SUPERSEDING_EVENTS
                     | _QUALITY_FAILURE_SUPERSEDING_EVENTS)
    workflow_context = [(seq, event) for seq, event in all_events if event.type in context_types]
    for t in tasks:
        if task_event_groups is None:
            needle = t.id.lower()
            task_events = [
                (seq, event) for (seq, event), text in zip(all_events, _search_texts)
                if getattr(event, "task_id", None) == t.id or (needle and needle in text)
            ]
        else:
            task_events = task_event_groups[t.id]
        refs = _refs_from_events(task_events, task=t, state_dir=state_dir, config=config)
        latest_fanout = latest_fanouts.get(t.id, {})
        if latest_fanout:
            refs = {**refs, **{
                key: latest_fanout.get(key, "")
                for key in (
                    "fanout_id",
                    "child_id",
                    "run_id",
                    "workdir",
                    "source_branch",
                    "source_commit",
                    "task_ref",
                    "lane_id",
                    "affinity_tag",
                    "assignment_strategy",
                )
                if latest_fanout.get(key, "")
            }}
        latest = _event_to_dict(*task_events[-1], include_payload=include_detail_bodies) if task_events else None
        candidate_ref = (
            refs.get("pdd_id")
            or refs.get("candidate_ref")
            or refs.get("candidate_branch")
            or refs.get("candidate_id")
            or ""
        )
        evidence_badges = _task_evidence_badges(
            state_dir=state_dir,
            ready=t.id in ready_ids,
            refs=refs,
            latest=latest,
            latest_fanout=latest_fanout,
        )
        why_not_done = {}
        workpad = {}
        retry_metadata = {}
        if _deep_kanban_enabled():
            try:
                from zf.runtime.long_horizon import TaskEventIndex, project_why_not_done

                if _deep_index is None:
                    from zf.web.projections.events import task_event_index

                    _deep_index = task_event_index(state_dir, config=config)
                why_not_done = project_why_not_done(
                    state_dir,
                    t.id,
                    config=config,
                    project_root=_resolve_project_root_for_state(state_dir, None),
                    index=_deep_index,
                ).to_dict()
            except Exception:
                why_not_done = {}
            try:
                from zf.runtime.long_horizon import (
                    project_retry_metadata,
                    project_workpad,
                )

                workpad = project_workpad(
                    state_dir,
                    t.id,
                    config=config,
                    project_root=_resolve_project_root_for_state(state_dir, None),
                ).to_dict()
                retry_metadata = project_retry_metadata(state_dir, t.id).to_dict()
            except Exception:
                workpad = {}
                retry_metadata = {}
        source = _task_source_from_events(task_events)
        phase = derive_phase(t, events) if events else None
        phase = _fanout_phase_override(latest_fanout) or phase
        route_summary = _task_card_route_summary(
            t,
            task_events,
            latest_fanout=latest_fanout,
            aliases=aliases,
        )
        fanout_projection = _task_fanout_projection(state_dir, refs, latest_fanout)
        workflow = workflow_projection(
            t,
            _workflow_events_with_candidate_context(t, task_events, workflow_context, state_dir=state_dir, config=config),
            phase=phase,
            judge_configured=_workflow_judge_configured(config),
            terminal_success_event=_workflow_terminal_success_event(config),
        ).to_dict()
        workflow = _fanout_workflow_override(workflow, latest_fanout)
        kanban_display = _kanban_display_projection(
            t,
            phase=phase,
            ready=t.id in ready_ids,
            workflow=workflow,
        )
        projection_reconciled = False
        completed_closeout, projection_reconcile_reason = _task_display_completion(
            t, goal_task_closeouts, legacy_completed_closeout,
        )
        display_status = t.status
        if (
            completed_closeout is not None
            and str(t.status or "").strip().lower() not in _TERMINAL_TASK_STATUSES
        ):
            projection_reconciled = True
            display_status = "done"
            kanban_display = {
                "column": "done",
                "label": kanban_column_label("done"),
                "reason": (
                    f"{projection_reconcile_reason}_projection_reconciliation"
                ),
                "badges": list(dict.fromkeys([
                    *kanban_display.get("badges", []),
                    projection_reconcile_reason,
                ])),
            }
        card_latest = (
            {
                "id": completed_closeout.id,
                "ts": completed_closeout.ts,
            }
            if projection_reconciled and completed_closeout is not None
            else latest
        )
        card_projection = task_card_projection(
            t,
            display_status=display_status,
            projection_reconciled=projection_reconciled,
            phase=phase,
            latest=card_latest,
            display_column=str(kanban_display.get("column") or ""),
            current_attention_label=(
                _workflow_failure_reason(workflow)
                if _workflow_has_failure(workflow)
                else str(kanban_display.get("reason") or "")
            ),
        )
        card_projection["execution"] = executions[t.id]
        if card_projection["lifecycle"]["effective_terminal"]:
            card_projection["execution"].update(state=display_status, active_instances=[], waiting_for="")
        out.append({
            "id": t.id,
            "title": t.title,
            "status": t.status,
            "display_status": display_status,
            "projection_reconciled": projection_reconciled,
            "projection_reconcile_reason": (
                projection_reconcile_reason
                if projection_reconciled else ""
            ),
            "projection_reconcile_event_id": (
                completed_closeout.id
                if projection_reconciled and completed_closeout is not None
                else ""
            ),
            "effective_terminal": card_projection["lifecycle"]["effective_terminal"],
            "canonical_drift": card_projection["lifecycle"]["canonical_drift"],
            "attention": card_projection["attention"],
            "task_card": card_projection,
            "kanban_column": kanban_display["column"],
            "kanban_column_label": kanban_display["label"],
            "kanban_column_reason": kanban_display["reason"],
            "kanban_column_badges": kanban_display["badges"],
            "workflow_phase": workflow["workflow_phase"],
            "impl_exit_gate_state": workflow["impl_exit_gate_state"],
            "verify_state": workflow["verify_state"],
            "judge_state": workflow["judge_state"],
            "verify_lanes": workflow["verify_lanes"],
            "workflow_badges": workflow["badges"],
            "workflow_projection": workflow,
            "source": source,
            **_local_work_item(t, task_events),
            "contract": work_links(t),
            "priority": getattr(t, "priority", 3),
            "assigned_to": t.assigned_to or "",
            "retry_count": t.retry_count,
            "blocked_reason": t.blocked_reason,
            "phase": phase,
            "created_at": t.created_at,
            "blocked_by": list(t.blocked_by),
            "ready": t.id in ready_ids,
            "skills_required": list(t.skills_required),
            "links": {
                "trace": _first_nonempty([
                    getattr(event, "correlation_id", None)
                    for _, event in reversed(task_events)
                ]) or "",
                "candidate": candidate_ref,
                "fanout": refs.get("fanout_id") or "",
                "fanout_child": refs.get("child_id") or "",
                "fanout_run": refs.get("run_id") or "",
            },
            "fanout": fanout_projection,
            "git": {
                key: refs.get(key, "")
                for key in (
                    "source_commit",
                    "task_ref",
                    "worker_branch",
                    "candidate_ref",
                    "candidate_branch",
                    "pdd_id",
                    "fanout_id",
                )
                if refs.get(key, "")
            },
            "latest_event": latest,
            "evidence_badges": evidence_badges,
            "route_summary": route_summary,
            "work_unit": why_not_done.get("work_unit"),
            "why_not_done": why_not_done.get("why_not_done", []),
            "recommended_action": why_not_done.get("recommended_action", {}),
            "next_required_event": why_not_done.get("next_required_event", ""),
            "freshness": why_not_done.get("freshness", {}),
            "workpad": workpad,
            "retry_metadata": retry_metadata,
        })
    return out


def _task_display_completion(task: Task, goal_closeouts: dict, legacy: ZfEvent | None) -> tuple[ZfEvent | None, str]:
    event = goal_closeouts.get(task.id)
    if event is not None:
        if goal_terminal_matches_current_task(task, event.payload or {}):
            return event, "run_goal_completed"
    elif legacy is not None and not is_workflow_managed_task(task):
        return legacy, "run_completed"
    return None, ""


def _completed_goal_task_closeouts_for_projection(
    events: list[tuple[int, ZfEvent]],
) -> dict[str, ZfEvent]:
    """Select scoped Goal terminals for active task display reconciliation."""
    closeouts: dict[str, ZfEvent] = {}
    for _, event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        if event.type == "run.goal.completed":
            completed = payload.get("completed_task_ids")
            if not isinstance(completed, list):
                continue
            for task_id in completed:
                normalized = str(task_id or "").strip()
                if normalized:
                    closeouts[normalized] = event
            continue
        if event.type not in _RUN_COMPLETED_PROJECTION_RESET_EVENTS:
            continue

        affected = _payload_task_ids(payload)
        event_task_id = str(getattr(event, "task_id", "") or "").strip()
        if event_task_id:
            affected.add(event_task_id)
        for task_id in affected:
            closeouts.pop(task_id, None)

        reset_run_id = _projection_run_id(event)
        if not reset_run_id:
            continue
        for task_id, terminal in list(closeouts.items()):
            if _projection_run_id(terminal) == reset_run_id:
                closeouts.pop(task_id, None)
    return closeouts


def _projection_run_id(event: ZfEvent) -> str:
    payload = event.payload if isinstance(event.payload, dict) else {}
    return str(
        payload.get("workflow_run_id")
        or payload.get("run_id")
        or payload.get("goal_id")
        or event.correlation_id
        or ""
    ).strip()


def _current_completed_run_closeout_for_projection(
    events: list[tuple[int, ZfEvent]],
) -> ZfEvent | None:
    completed_index = -1
    completed_event: ZfEvent | None = None
    for index, (_, event) in enumerate(events):
        if event.type != "run.completed":
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        status = str(
            payload.get("status")
            or payload.get("completion_status")
            or ""
        ).strip()
        if status in {"", "passed", "complete", "completed"}:
            completed_index = index
            completed_event = event
    if completed_event is None:
        return None
    for _, event in events[completed_index + 1:]:
        if event.type in _RUN_COMPLETED_PROJECTION_RESET_EVENTS:
            return None
    return completed_event


def _kanban_column(
    task: Task,
    *,
    phase: str | None = None,
    ready: bool = False,
) -> str:
    """Project runtime task state to the Web Kanban display column.

    ``Task.status`` remains the durable business state. During normal
    harness handoff it commonly stays ``in_progress`` while phase and
    assignee move through review/test/judge, so the Web board needs a
    separate read-only display column.
    """
    return kanban_column_projection(task, phase=phase, ready=ready).column


def _local_work_item(task: Task, events: list[tuple[int, ZfEvent]]) -> dict[str, str]:
    """Recover only the exact legacy contract marker from a confirmed Main Agent proposal."""
    kind = task.contract.work_item_kind
    if not kind:
        for _, event in events:
            if event.type != "task.created" or event.task_id != task.id:
                continue
            request = event.payload.get("request")
            if (not isinstance(request, dict) or request.get("source") != "main-bot-proposal"
                    or not request.get("proposal_event_id")
                    or request["proposal_event_id"] != event.payload.get("proposal_event_id")):
                break
            markers = {s for s in str(request.get("notes") or "").splitlines()
                       if s.startswith("contract.task_type(unmapped): ")}
            if len(markers) == 1:
                kind = markers.pop().removeprefix("contract.task_type(unmapped): ").strip().lower()
            break
    if kind not in ("feat", "issue"):
        return {}
    return {"work_item_kind": kind, "parent_task_id": task.contract.parent_task_id}


def _task_source_from_events(task_events: list[tuple[int, ZfEvent]]) -> str:
    for _, event in task_events:
        if getattr(event, "type", "") != "task.created":
            continue
        payload = getattr(event, "payload", {}) or {}
        if not isinstance(payload, dict):
            continue
        request = payload.get("request")
        if isinstance(request, dict):
            source = str(request.get("source") or "").strip()
            if source:
                return source
        source = str(payload.get("source") or "").strip()
        if source:
            return source
    return ""


def _task_evidence_badges(
    *,
    state_dir: Path,
    ready: bool,
    refs: dict,
    latest: dict | None,
    latest_fanout: dict | None = None,
) -> list[dict]:
    badges = []
    if ready:
        badges.append({"kind": "todo", "label": "todo", "tone": "ok"})
    if refs.get("source_commit") or refs.get("task_ref"):
        badges.append({"kind": "code", "label": "code", "tone": "info"})
    if refs.get("candidate_ref") or refs.get("candidate_branch") or refs.get("pdd_id"):
        badges.append({"kind": "candidate", "label": "candidate", "tone": "info"})
    if refs.get("fanout_id"):
        fanout_id = str(refs.get("fanout_id") or "")
        if latest_fanout and latest_fanout.get("fanout_id") == fanout_id:
            progress = latest_fanout["progress"]
        else:
            manifest = _fanout_manifest(state_dir, fanout_id)
            children = [child for child in manifest.get("children", []) or [] if isinstance(child, dict)]
            progress = _fanout_progress(children)
        label = (
            f"fanout {progress['done']}/{progress['total']}"
            if progress["total"] else "fanout"
        )
        badges.append({"kind": "fanout", "label": label, "tone": "warn"})
    if latest and str(latest.get("type") or "").endswith((".failed", ".rejected")):
        badges.append({"kind": "failed", "label": "failed", "tone": "err"})
    return badges


def _task_fanout_projection(
    state_dir: Path,
    refs: dict,
    latest_fanout: dict[str, Any] | None = None,
) -> dict:
    projection = {
        key: refs.get(key, "")
        for key in (
            "fanout_id",
            "child_id",
            "run_id",
            "workdir",
            "source_branch",
            "task_map_ref",
            "source_index_ref",
            "lane_id",
            "affinity_tag",
            "assignment_strategy",
        )
        if refs.get(key, "")
    }
    if latest_fanout:
        projection.update({
            key: latest_fanout.get(key, "")
            for key in (
                "fanout_id",
                "child_id",
                "workflow_run_id",
                "run_id",
                "workdir",
                "source_branch",
                "source_commit",
                "task_ref",
                "lane_id",
                "affinity_tag",
                "assignment_strategy",
                "pipeline_id",
                "root_fanout_id",
                "upstream_fanout_id",
                "upstream_child_id",
                "upstream_stage_slot",
                "role_instance",
                "stage_id",
                "fanout_status",
                "child_status",
            )
            if latest_fanout.get(key, "")
        })
        child = latest_fanout.get("child")
        if isinstance(child, dict):
            projection["current_child"] = child
        progress = latest_fanout.get("progress")
        if isinstance(progress, dict) and progress.get("total"):
            projection["progress"] = progress
        projection["current"] = True
    fanout_id = str(refs.get("fanout_id") or "")
    if not fanout_id:
        return projection
    if latest_fanout and latest_fanout.get("fanout_id") == fanout_id and "progress" in latest_fanout:
        return projection
    manifest = _fanout_manifest(state_dir, fanout_id)
    children = [
        child
        for child in manifest.get("children", []) or []
        if isinstance(child, dict)
    ]
    progress = _fanout_progress(children)
    if progress.get("total"):
        projection["progress"] = progress
    return projection


def _task_runs(
    state_dir: Path, *, project_root: Path, task_id: str,
    rows: list[tuple[int, ZfEvent]] | None = None,
) -> dict:
    runs = redact_obj(read_task_runs(
        project_root=project_root,
        state_dir=state_dir,
        task_id=task_id,
        events=(event for _, event in rows) if rows is not None else None,
    ))
    fallback = _event_log_run_summary(state_dir, rows=rows)
    if (
        fallback is not None
        and task_id in set(fallback.get("summary", {}).get("task_ids", []) or [])
        and not any(str(item.get("run_id") or "") == _EVENT_LOG_RUN_ID for item in runs)
    ):
        runs.append(redact_obj(fallback))
    return {
        "task_id": task_id,
        "runs": runs,
    }


def _task_id_from_payload(payload: dict) -> str | None:
    task_id = str(payload.get("task_id") or "")
    return task_id or None


def _task_contract_from_payload(value: object) -> TaskContract:
    return task_contract_from_mapping(value)


def _task_updates_from_payload(task: Task, payload: dict) -> dict:
    updates: dict[str, Any] = {}
    if "status" in payload:
        status = str(payload.get("status") or "").strip()
        if status in {
            "backlog",
            "ready",
            "todo",
            "in_progress",
            "review",
            "testing",
            "blocked",
            "done",
            "cancelled",
        }:
            updates["status"] = "backlog" if status in {"ready", "todo"} else status
    for key in ("title", "blocked_reason"):
        if key in payload:
            updates[key] = str(payload.get(key) or "")
    if "priority" in payload:
        updates["priority"] = _task_priority(payload.get("priority"))
    if "assigned_to" in payload or "owner" in payload:
        updates["assigned_to"] = _optional_str(payload.get("assigned_to") or payload.get("owner"))
    if "skills_required" in payload or "skills" in payload:
        updates["skills_required"] = _string_list(payload.get("skills_required") or payload.get("skills"))
    if "blocked_by" in payload:
        updates["blocked_by"] = _string_list(payload.get("blocked_by"))
    if isinstance(payload.get("contract"), dict):
        current = asdict(task.contract)
        current.update(payload["contract"])
        updates["contract"] = _task_contract_from_payload(current)
    if isinstance(payload.get("evidence"), dict):
        evidence = _task_evidence_from_payload(task, payload["evidence"])
        if evidence is not None:
            updates["evidence"] = evidence
    return updates


def _task_metadata_payload(payload: dict) -> dict:
    return {
        key: payload.get(key)
        for key in ("labels", "notes", "description", "pdd_id", "tdd_id", "trace_id", "fanout_id", "run_id")
        if key in payload
    }


def _task_priority(value: object) -> int:
    try:
        priority = int(value)
    except (TypeError, ValueError):
        priority = 3
    return max(0, min(5, priority))


def _task_evidence_from_payload(task: Task, value: object) -> TaskEvidence | None:
    if not isinstance(value, dict):
        return None
    current = asdict(task.evidence) if task.evidence is not None else asdict(TaskEvidence())
    changed = False
    for key in ("commit", "output_summary", "verified_at"):
        if key in value:
            current[key] = str(value.get(key) or "")
            changed = True
    if "files_touched" in value:
        current["files_touched"] = _string_list(value.get("files_touched"))
        changed = True
    if "commits" in value:
        current["commits"] = _string_list(value.get("commits"))
        changed = True
    return TaskEvidence(**current) if changed else None


def _ship_blockers(
    state_dir: Path,
    payload: dict,
    config: ZfConfig | None = None,
) -> list[str]:
    candidate_id = _first_nonempty([
        payload.get("candidate_ref"),
        payload.get("candidate_id"),
        payload.get("pdd_id"),
    ])
    task_id = str(payload.get("task_id") or "")
    if not candidate_id and task_id:
        detail = _task_detail(state_dir, task_id, config=config)
        links = detail.get("links", {}) if isinstance(detail, dict) else {}
        git = detail.get("git", {}) if isinstance(detail, dict) else {}
        candidate_id = _first_nonempty([
            links.get("candidate") if isinstance(links, dict) else None,
            git.get("pdd_id") if isinstance(git, dict) else None,
            git.get("candidate_ref") if isinstance(git, dict) else None,
            git.get("candidate_branch") if isinstance(git, dict) else None,
        ])

    blockers: list[str] = []
    if not candidate_id:
        blockers.append("candidate_ref or pdd_id required")
        return blockers

    candidate = _candidate_detail(state_dir, str(candidate_id), config=config)
    if candidate.get("empty"):
        blockers.append(f"candidate projection {candidate_id!r} not found")
    blockers.extend(str(blocker) for blocker in candidate.get("blockers", []) or [])
    if not candidate.get("ship_ready"):
        blockers.append("candidate is not ship_ready")
    return sorted(set(blockers))


def _task_mentions(state_dir, config, rows, task_id):
    """Fold full-text references only across verified appends of this ledger."""
    from zf.web.projections.events import _derived_cached

    return _derived_cached(
        state_dir, f"mentions:{task_id}", config,
        lambda: _events_mentioning_task(rows, task_id),
        fold=lambda previous, tail: previous + _events_mentioning_task(tail, task_id),
        pinned=rows,
    )


def _events_mentioning_task(events: list[tuple[int, ZfEvent]], task_id: str) -> list[tuple[int, ZfEvent]]:
    return [
        (seq, event) for seq, event in events
        if event.task_id == task_id or _payload_mentions(event.payload, task_id)
    ]


def _task_events_with_seq(
    state_dir: Path,
    task_id: str,
    config: ZfConfig | None = None,
    *,
    include_payload_mentions: bool = True,
    limit: int | None = None,
) -> list[tuple[int, object]]:
    if not task_id:
        return []
    if not include_payload_mentions:
        events = _events_with_exact_task_id(state_dir, task_id, config=config)
    else:
        events = _events_mentioning_task(_events_with_seq(state_dir, config=config), task_id)
    if limit is not None and limit > 0:
        return events[-limit:]
    return events


def _task_briefing(state_dir: Path, task_id: str) -> dict:
    root = state_dir / "briefings"
    if not root.exists():
        return {"path": "", "text": "", "truncated": False}
    matches = sorted(path for path in root.glob("*.md") if task_id in path.name)
    if not matches:
        return {"path": "", "text": "", "truncated": False}
    text = matches[0].read_text(encoding="utf-8")
    truncated = len(text) > 24_000
    if truncated:
        text = text[:24_000]
    return {
        "path": str(matches[0]),
        "text": redact_obj(text),
        "truncated": truncated,
    }


def _task_index_with_archive(state_dir: Path) -> dict[str, object]:
    path = state_dir / "kanban.json"
    if not path.exists():
        return {}
    try:
        return {
            task.id: task
            for task in TaskStore(path).list_all_with_archive(last_days=None)
        }
    except Exception:
        return {}


def _task_views(state_dir: Path) -> list[TaskView]:
    """Reuse Feishu's TaskView shape."""
    path = state_dir / "kanban.json"
    if not path.exists():
        return []
    ts = TaskStore(path)
    out: list[TaskView] = []
    for t in ts.list_all():
        out.append(TaskView(
            task_id=t.id,
            title=t.title,
            status=t.status,
            assigned_to=t.assigned_to or "",
            blocked_reason=t.blocked_reason,
        ))
    return out
