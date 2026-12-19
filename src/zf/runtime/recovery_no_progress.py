"""All-action outcome-level no-progress circuit breaker.

Extends the original ``workflow.resume.applied``-only breaker so repeated
recovery redrives across Run Manager actions and controlled action attempts
(``candidate-rework-apply``, ``child-rebuild``, ``worker-lifecycle-recover``,
``fanout-aggregate-rebuild``, ``workflow-batch-resume``, ``task-requeue``,
``repair-closeout-*``) cannot loop indefinitely when zero forward milestones
are observed.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from zf.core.events.model import ZfEvent

# Forward milestones proving the workflow state actually advanced.
OUTCOME_PROGRESS_EVENTS: frozenset[str] = frozenset({
    "dev.build.done",
    "workflow.child.completed",
    "fanout.child.completed",
    "review.approved",
    "verify.passed",
    "candidate.verify.passed",
    "judge.passed",
    "static_gate.passed",
    "task.done",
})

# Recovery / redrive action names tracked by the no-progress breaker.
REDRIVE_NO_PROGRESS_ACTIONS: frozenset[str] = frozenset({
    "candidate-rework-apply",
    "child-rebuild",
    "worker-lifecycle-recover",
    "fanout-aggregate-rebuild",
    "workflow-batch-resume",
    "task-requeue",
    "repair-closeout-apply",
    "repair-closeout-validate",
})

_RECOVERY_RECEIPT_EVENTS: frozenset[str] = frozenset({
    "workflow.resume.applied",
    "run.manager.action.applied",
    "runtime.action.attempt.completed",
})


def run_action_scope(action: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    """Extract stable scope identifiers for matching recovery attempts and milestones."""
    scope: list[tuple[str, str]] = []
    for key in (
        "task_id",
        "workflow_run_id",
        "run_id",
        "pdd_id",
        "feature_id",
        "fanout_id",
        "child_id",
        "trace_id",
    ):
        value = str(action.get(key) or "").strip()
        if value:
            scope.append((key, value))
    return tuple(scope)


def event_matches_run_action_scope(
    event: ZfEvent,
    scope: tuple[tuple[str, str], ...],
) -> bool:
    """Return True when ``event`` belongs to the same task/run/fanout scope."""
    payload = event.payload if isinstance(event.payload, dict) else {}
    matched = False
    for key, expected in scope:
        actual = str(payload.get(key) or "")
        if key == "task_id":
            actual = str(event.task_id or actual)
            if payload.get(key) and str(payload[key]) != expected:
                return False
        elif key == "workflow_run_id":
            actual = actual or str(payload.get("run_id") or event.correlation_id or "")
        elif key == "child_id":
            actual = actual or str(payload.get("fanout_child_id") or "")
        if key in {"task_id", "workflow_run_id", "child_id"} and not actual:
            return False
        if actual:
            if actual != expected:
                return False
            matched = True
    return matched


def _matches_action_key(
    event: ZfEvent,
    *,
    safe_action: str,
    action_name: str,
) -> bool:
    payload = event.payload if isinstance(event.payload, dict) else {}
    ev_safe = str(payload.get("safe_resume_action") or "").strip()
    ev_action = str(payload.get("action") or "").strip()
    if event.type == "workflow.resume.applied":
        return bool(safe_action) and ev_safe == safe_action
    if event.type == "run.manager.action.applied":
        if action_name and ev_action == action_name:
            return True
        return bool(safe_action) and ev_safe == safe_action
    if event.type == "runtime.action.attempt.completed":
        if ev_action not in REDRIVE_NO_PROGRESS_ACTIONS:
            return False
        return bool(action_name) and ev_action == action_name
    return False


def outcome_no_progress_break(
    events: list[ZfEvent],
    action: Mapping[str, Any],
    *,
    threshold: int = 3,
) -> str:
    """Break repeated recovery actions across all redrive types with zero progress.

    Receipts emitted in the same causal chain (for example,
    ``workflow.resume.applied`` followed by its wrapping
    ``run.manager.action.applied``) are collapsed into a single attempt so
    each recovery execution is counted exactly once.
    """
    scope = run_action_scope(action)
    safe_action = str(action.get("safe_resume_action") or "").strip()
    action_name = str(action.get("action") or "").strip()
    if not scope or (not safe_action and not action_name):
        return ""

    applied_indices: list[int] = []
    counted_ids: set[str] = set()
    counted_causations: set[str] = set()

    for idx, event in enumerate(events):
        if event.type not in _RECOVERY_RECEIPT_EVENTS:
            continue
        if not _matches_action_key(
            event,
            safe_action=safe_action,
            action_name=action_name,
        ):
            continue
        if not event_matches_run_action_scope(event, scope):
            continue
        causation = str(getattr(event, "causation_id", "") or "").strip()
        if causation and (causation in counted_ids or causation in counted_causations):
            if event.id:
                counted_ids.add(event.id)
            continue
        applied_indices.append(idx)
        if event.id:
            counted_ids.add(event.id)
        if causation:
            counted_causations.add(causation)

    if len(applied_indices) < max(1, threshold):
        return ""

    window_start = applied_indices[-threshold]
    for event in events[window_start + 1:]:
        if event.type not in OUTCOME_PROGRESS_EVENTS:
            continue
        if event_matches_run_action_scope(event, scope):
            return ""

    scope_text = ",".join(f"{key}={value}" for key, value in scope)
    label = (
        f"safe_resume_action {safe_action!r}"
        if safe_action
        else f"recovery_action {action_name!r}"
    )
    if action_name and safe_action and action_name != safe_action:
        label = f"safe_resume_action {safe_action!r} ({action_name})"
    return (
        f"{label} applied {len(applied_indices)} times "
        f"for {scope_text} without progress"
    )


__all__ = [
    "OUTCOME_PROGRESS_EVENTS",
    "REDRIVE_NO_PROGRESS_ACTIONS",
    "event_matches_run_action_scope",
    "outcome_no_progress_break",
    "run_action_scope",
]
