"""Recovery signal unification gate for outer auditors (AC-06).

Outer periodic auditors (``stall_detector``, ``stillness_auditor``,
``goal_idle_driver``) must not race an in-flight ``RecoveryCase`` or violate
a ``dispatch.paused`` / terminal-run fence by issuing competing redrives or
rescans. When a fence is active, outer auditors degrade to read-only
observation by recording a deduplicated ``recovery.signal.recorded`` event.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from zf.core.events.model import ZfEvent
from zf.runtime.pause_lifecycle import is_dispatch_paused
from zf.runtime.recovery_case import build_recovery_case_projection
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.terminal_events import latest_quiescent_run_terminal

RECOVERY_SIGNAL_RECORDED = "recovery.signal.recorded"

_INFLIGHT_RECOVERY_CASE_STATUSES = frozenset({
    "action_planned",
    "diagnosing",
    "verifying",
})


def outer_recovery_mutation_blocked(
    state_dir: Path,
    events: Iterable[ZfEvent],
    *,
    source: str,
) -> tuple[bool, str, dict[str, Any]]:
    """Return ``(blocked, reason, detail)`` for an outer recovery auditor."""
    event_list = list(events)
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
    if run_proj.runs and not run_proj.active_run_ids:
        terminal_ids = sorted(
            entry.run_id for entry in run_proj.runs.values() if entry.terminal
        )
        return True, "run_blocked_or_terminal", {
            "source": source,
            "terminal_run_ids": terminal_ids,
        }

    case_proj = build_recovery_case_projection(event_list)
    inflight_cases = [
        str(row.get("recovery_case_id") or "")
        for row in (case_proj.get("cases") or [])
        if isinstance(row, Mapping)
        and str(row.get("status") or "") in _INFLIGHT_RECOVERY_CASE_STATUSES
    ]
    if inflight_cases:
        return True, "active_recovery_case", {
            "source": source,
            "recovery_case_ids": inflight_cases,
        }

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
    for event in reversed(list(events)):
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


__all__ = [
    "RECOVERY_SIGNAL_RECORDED",
    "outer_recovery_mutation_blocked",
    "record_recovery_signal",
]
