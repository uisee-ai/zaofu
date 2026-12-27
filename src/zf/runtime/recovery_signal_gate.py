"""Recovery signal unification gate for outer auditors (AC-06).

Outer periodic auditors (``stall_detector``, ``stillness_auditor``,
``goal_idle_driver``) must not race an in-flight ``RecoveryCase`` or violate
a ``dispatch.paused`` / terminal-run fence by issuing competing redrives or
rescans. When a fence is active for the target scope, outer auditors degrade
to read-only observation by recording a deduplicated ``recovery.signal.recorded``
event.

Scope isolation:
- Global fences (``dispatch_paused``, ``quiescent_terminal``) always fail closed.
- Terminal run fences apply to the targeted ``workflow_run_id`` when provided,
  falling back to project-wide check when unscoped.
- In-flight ``RecoveryCase`` fences are scoped by ``(workflow_run_id, task_id,
  operation_id, stage_id, fanout_id)`` when target coordinates are supplied so
  an active recovery on one task/operation/run does not suppress independent
  recovery for an unrelated task/operation/run. Unscoped callers retain
  conservative project-wide blocking for backward compatibility.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from zf.core.events.model import ZfEvent
from zf.runtime.pause_lifecycle import is_dispatch_paused
from zf.runtime.recovery_case import build_recovery_case_projection
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.run_scope import event_run_id, run_aliases
from zf.runtime.terminal_events import latest_quiescent_run_terminal

RECOVERY_SIGNAL_RECORDED = "recovery.signal.recorded"

_INFLIGHT_RECOVERY_CASE_STATUSES = frozenset({
    "action_planned",
    "diagnosing",
    "verifying",
})


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _case_scope_value(row: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        val = _clean(row.get(key))
        if val:
            return val
    bindings = row.get("step_bindings")
    if isinstance(bindings, Mapping):
        for key in keys:
            val = _clean(bindings.get(key))
            if val:
                return val
    return ""


def _case_overlaps_scope(
    row: Mapping[str, Any],
    *,
    workflow_run_id: str = "",
    task_id: str = "",
    operation_id: str = "",
    stage_id: str = "",
    fanout_id: str = "",
) -> bool:
    """Return True unless the active recovery case explicitly belongs to a disjoint scope."""
    target_run = _clean(workflow_run_id)
    target_task = _clean(task_id)
    target_op = _clean(operation_id)
    target_stage = _clean(stage_id)
    target_fanout = _clean(fanout_id)
    if not any((target_run, target_task, target_op, target_stage, target_fanout)):
        return True

    case_run = _case_scope_value(row, "workflow_run_id", "run_id")
    case_task = _case_scope_value(row, "task_id")
    case_op = _case_scope_value(row, "operation_id", "workflow_operation_id")
    case_stage = _case_scope_value(row, "stage_id")
    case_fanout = _case_scope_value(row, "fanout_id")

    if case_run and target_run and case_run != target_run:
        return False
    if case_op and target_op and case_op != target_op:
        return False
    if case_task and target_task and case_task != target_task:
        return False
    if case_fanout and target_fanout and case_fanout != target_fanout:
        return False
    if (
        case_stage
        and target_stage
        and case_stage != target_stage
        and not (case_task and target_task and case_task == target_task)
        and not (case_op and target_op and case_op == target_op)
    ):
        return False
    return True


def _global_fence_blocked(
    state_dir: Path,
    event_list: list[ZfEvent],
    *,
    source: str,
    workflow_run_id: str = "",
) -> tuple[bool, str, dict[str, Any]]:
    if is_dispatch_paused(state_dir, events=event_list):
        return True, "dispatch_paused", {"source": source}

    terminal = latest_quiescent_run_terminal(event_list)
    if terminal is not None:
        return True, "quiescent_terminal", {
            "source": source,
            "terminal_event_id": terminal.id,
            "terminal_event_type": terminal.type,
        }

    run_proj = build_run_admission_projection(event_list)
    target_run = _clean(workflow_run_id)
    if run_proj.runs:
        if target_run and target_run in run_proj.runs:
            entry = run_proj.runs[target_run]
            if entry.terminal:
                return True, "run_blocked_or_terminal", {
                    "source": source,
                    "workflow_run_id": target_run,
                    "terminal_run_ids": [target_run],
                }
        elif not run_proj.active_run_ids:
            terminal_ids = sorted(
                entry.run_id for entry in run_proj.runs.values() if entry.terminal
            )
            return True, "run_blocked_or_terminal", {
                "source": source,
                "terminal_run_ids": terminal_ids,
            }

    return False, "", {}


def outer_recovery_mutation_blocked(
    state_dir: Path,
    events: Iterable[ZfEvent],
    *,
    source: str,
    workflow_run_id: str = "",
    task_id: str = "",
    operation_id: str = "",
    stage_id: str = "",
    fanout_id: str = "",
    case_projection: Mapping[str, Any] | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Return ``(blocked, reason, detail)`` for an outer recovery auditor.

    When target scope coordinates are provided, only in-flight ``RecoveryCase``
    rows overlapping that scope suppress outer mutation; unrelated tasks,
    operations, or runs remain free to recover independently.
    """
    event_list = events if isinstance(events, list) else list(events)
    global_blocked, global_reason, global_detail = _global_fence_blocked(
        state_dir,
        event_list,
        source=source,
        workflow_run_id=workflow_run_id,
    )
    if global_blocked:
        return True, global_reason, global_detail

    case_proj = (
        case_projection
        if isinstance(case_projection, Mapping)
        else build_recovery_case_projection(event_list)
    )
    inflight_cases = [
        str(row.get("recovery_case_id") or "")
        for row in (case_proj.get("cases") or [])
        if isinstance(row, Mapping)
        and str(row.get("status") or "") in _INFLIGHT_RECOVERY_CASE_STATUSES
        and _case_overlaps_scope(
            row,
            workflow_run_id=workflow_run_id,
            task_id=task_id,
            operation_id=operation_id,
            stage_id=stage_id,
            fanout_id=fanout_id,
        )
    ]
    if inflight_cases:
        detail: dict[str, Any] = {
            "source": source,
            "recovery_case_ids": inflight_cases,
        }
        for key, value in (
            ("workflow_run_id", _clean(workflow_run_id)),
            ("task_id", _clean(task_id)),
            ("operation_id", _clean(operation_id)),
            ("stage_id", _clean(stage_id)),
            ("fanout_id", _clean(fanout_id)),
        ):
            if value:
                detail[key] = value
        return True, "active_recovery_case", detail

    return False, "", {}


def record_recovery_signal(
    event_writer: Any,
    *,
    source: str,
    reason: str,
    blocked_by: str,
    detail: Mapping[str, Any] | None = None,
    events: Iterable[ZfEvent] = (),
    fingerprint: str = "",
) -> bool:
    """Emit a deduplicated observation-only ``recovery.signal.recorded`` event."""
    signal_fp = fingerprint or f"{source}:{blocked_by}:{reason}"
    event_list = events if isinstance(events, list) else list(events)
    for event in reversed(event_list):
        if event.type in {"loop.started", "session.started", "dispatch.resumed"}:
            break
        if event.type != RECOVERY_SIGNAL_RECORDED:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if str(payload.get("fingerprint") or "") == signal_fp:
            return False

    try:
        event_writer.append(ZfEvent(
            type=RECOVERY_SIGNAL_RECORDED,
            actor="zf-runtime",
            origin="kernel",
            payload={
                "schema_version": "recovery-signal.v1",
                "source": source,
                "reason": reason,
                "blocked_by": blocked_by,
                "fingerprint": signal_fp,
                "observation_only": True,
                "detail": dict(detail or {}),
            },
        ))
        return True
    except Exception:
        return False


def filter_stall_findings_by_recovery_gate(
    state_dir: Path,
    events: Iterable[ZfEvent],
    findings: Iterable[Any],
    *,
    event_writer: Any,
) -> tuple[list[Any], bool]:
    """Filter structural stall findings per target scope against the recovery gate.

    Returns ``(admitted_findings, any_suppressed)``. Global fences block all
    findings; in-flight ``RecoveryCase`` rows block only overlapping findings so
    concurrent independent tasks/runs can still self-recover.
    """
    event_list = events if isinstance(events, list) else list(events)
    finding_list = list(findings)

    global_blocked, global_reason, global_detail = _global_fence_blocked(
        state_dir,
        event_list,
        source="stall_detector",
    )
    if global_blocked:
        record_recovery_signal(
            event_writer,
            source="stall_detector",
            reason="stall_recovery_suppressed",
            blocked_by=global_reason,
            detail=global_detail,
            events=event_list,
        )
        return [], True

    if not finding_list:
        return [], False

    case_proj = build_recovery_case_projection(event_list)
    admitted: list[Any] = []
    any_suppressed = False
    for finding in finding_list:
        finding_run = _clean(getattr(finding, "workflow_run_id", ""))
        finding_task = _clean(getattr(finding, "task_id", ""))
        finding_op = _clean(getattr(finding, "operation_id", ""))
        finding_stage = _clean(getattr(finding, "stage_id", ""))
        finding_fanout = _clean(getattr(finding, "fanout_id", ""))
        finding_fp = _clean(getattr(finding, "fingerprint", ""))
        blocked, blocked_by, detail = outer_recovery_mutation_blocked(
            state_dir,
            event_list,
            source="stall_detector",
            workflow_run_id=finding_run,
            task_id=finding_task,
            operation_id=finding_op,
            stage_id=finding_stage,
            fanout_id=finding_fanout,
            case_projection=case_proj,
        )
        if blocked:
            any_suppressed = True
            scope_key = finding_fp or ":".join(
                part for part in (finding_run, finding_task, finding_stage) if part
            )
            record_recovery_signal(
                event_writer,
                source="stall_detector",
                reason="stall_recovery_suppressed",
                blocked_by=blocked_by,
                detail={**detail, **({"finding_fingerprint": finding_fp} if finding_fp else {})},
                events=event_list,
                fingerprint=(
                    f"stall_detector:{blocked_by}:{scope_key}"
                    if scope_key
                    else f"stall_detector:{blocked_by}:stall_recovery_suppressed"
                ),
            )
        else:
            admitted.append(finding)
    return admitted, any_suppressed


def filter_stillness_report_by_recovery_gate(
    state_dir: Path,
    events: Iterable[ZfEvent],
    report: Any,
    *,
    event_writer: Any,
) -> tuple[Any | None, bool]:
    """Apply scope-aware recovery fencing to a ``StillnessReport``.

    Returns ``(filtered_report_or_none, any_suppressed)``.
    """
    event_list = events if isinstance(events, list) else list(events)
    breakpoints = list(getattr(report, "breakpoints", None) or [])
    pending_digest = _clean(getattr(report, "pending_digest", ""))
    report_reason = _clean(getattr(report, "reason", "")) or "stalled_suppressed"

    global_blocked, global_reason, global_detail = _global_fence_blocked(
        state_dir,
        event_list,
        source="stillness_auditor",
    )
    if global_blocked:
        record_recovery_signal(
            event_writer,
            source="stillness_auditor",
            reason=report_reason,
            blocked_by=global_reason,
            detail={**global_detail, "pending_digest": pending_digest},
            events=event_list,
            fingerprint=f"stillness:{global_reason}:{pending_digest}",
        )
        return None, True

    case_proj = build_recovery_case_projection(event_list)
    if not breakpoints:
        run_proj = build_run_admission_projection(event_list)
        active_runs = sorted(run_proj.active_run_ids)
        single_run = active_runs[0] if len(active_runs) == 1 else ""
        blocked, blocked_by, detail = outer_recovery_mutation_blocked(
            state_dir,
            event_list,
            source="stillness_auditor",
            workflow_run_id=single_run,
            case_projection=case_proj,
        )
        if blocked:
            record_recovery_signal(
                event_writer,
                source="stillness_auditor",
                reason=report_reason,
                blocked_by=blocked_by,
                detail={**detail, "pending_digest": pending_digest},
                events=event_list,
                fingerprint=f"stillness:{blocked_by}:{pending_digest}",
            )
            return None, True
        return report, False

    by_id = {event.id: event for event in event_list}
    aliases = run_aliases(event_list)
    allowed_bps: list[dict[str, Any]] = []
    any_suppressed = False
    for bp in breakpoints:
        event_id = _clean(bp.get("event_id")) if isinstance(bp, Mapping) else ""
        orig = by_id.get(event_id)
        payload = orig.payload if (orig is not None and isinstance(orig.payload, dict)) else {}
        bp_run = event_run_id(orig, aliases=aliases) if orig is not None else ""
        bp_task = _clean(getattr(orig, "task_id", "") if orig is not None else "") or _clean(
            payload.get("task_id") or payload.get("parent_task_id")
        )
        bp_op = _clean(payload.get("operation_id") or payload.get("workflow_operation_id"))
        bp_stage = _clean(payload.get("stage_id") or payload.get("expected_next_stage"))
        bp_fanout = _clean(payload.get("fanout_id") or payload.get("upstream_fanout_id"))
        blocked, blocked_by, detail = outer_recovery_mutation_blocked(
            state_dir,
            event_list,
            source="stillness_auditor",
            workflow_run_id=bp_run,
            task_id=bp_task,
            operation_id=bp_op,
            stage_id=bp_stage,
            fanout_id=bp_fanout,
            case_projection=case_proj,
        )
        if blocked:
            any_suppressed = True
            bp_fp = (
                f"stillness:{blocked_by}:{pending_digest}"
                if len(breakpoints) == 1
                else f"stillness:{blocked_by}:{event_id or pending_digest}"
            )
            record_recovery_signal(
                event_writer,
                source="stillness_auditor",
                reason=report_reason,
                blocked_by=blocked_by,
                detail={
                    **detail,
                    "pending_digest": pending_digest,
                    **({"breakpoint_event_id": event_id} if event_id else {}),
                },
                events=event_list,
                fingerprint=bp_fp,
            )
        else:
            allowed_bps.append(dict(bp))

    if not allowed_bps:
        return None, True
    if len(allowed_bps) == len(breakpoints):
        return report, False
    filtered_digest = hashlib.sha256(
        json.dumps(sorted(_clean(bp.get("event_id")) for bp in allowed_bps)).encode("utf-8")
    ).hexdigest()[:16]
    return replace(report, breakpoints=allowed_bps, pending_digest=filtered_digest), any_suppressed


__all__ = [
    "RECOVERY_SIGNAL_RECORDED",
    "filter_stall_findings_by_recovery_gate",
    "filter_stillness_report_by_recovery_gate",
    "outer_recovery_mutation_blocked",
    "record_recovery_signal",
]
