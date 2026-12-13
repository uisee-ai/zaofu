"""Adaptive sync/async wait helper for `zf workflow run --apply --wait`.

Mirrors Antigravity's `WaitMsBeforeAsync` ergonomics on top of ZaoFu's durable
`events.jsonl` ledger:
- Fast workflows that complete within the wait budget return their terminal
  status, recorded phases, and return digest synchronously in the same command.
- Long-running workflows return cleanly with `status="running", timed_out=True`
  once the wait budget elapses while continuing in the background runtime.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from zf.core.config.schema import ZfConfig
from zf.core.events.factory import event_log_from_project
from zf.core.events.model import ZfEvent


_SUCCESS_TERMINAL_EVENTS = frozenset({
    "run.goal.completed",
    "run.completed",
    "workflow.run.completed",
    "workflow.program.returned",
})

_FAILURE_TERMINAL_EVENTS = frozenset({
    "run.goal.blocked",
    "run.failed",
    "workflow.run.failed",
    "workflow.run.cancelled",
    "workflow.invoke.rejected",
    "workflow.program.blocked",
    "human.escalate",
})


def _poll_intervals() -> Iterator[float]:
    interval = 0.15
    while True:
        yield interval
        interval = min(interval * 1.4, 0.5)


def _event_matches_run(
    event: ZfEvent,
    *,
    run_ids: set[str],
    invoke_event_id: str,
) -> bool:
    payload = event.payload if isinstance(event.payload, dict) else {}
    if invoke_event_id:
        for ref in (
            event.causation_id,
            payload.get("source_event_id"),
            payload.get("workflow_invoke_event_id"),
        ):
            if ref and str(ref) == invoke_event_id:
                return True
    if not run_ids:
        return False
    for candidate in (
        event.correlation_id,
        payload.get("workflow_run_id"),
        payload.get("run_id"),
        payload.get("request_id"),
    ):
        if candidate and str(candidate) in run_ids:
            return True
    if event.type == "human.escalate":
        task_candidates = [
            str(event.task_id or "").strip().lower(),
            str(payload.get("task_id") or "").strip().lower(),
        ]
        reason_lower = str(payload.get("reason") or "").lower()
        for rid in run_ids:
            rid_lower = rid.lower()
            if any(
                tid == rid_lower or tid.startswith(f"{rid_lower}-")
                for tid in task_candidates
                if tid
            ):
                return True
            if len(rid_lower) >= 8 and rid_lower in reason_lower:
                return True
    return False


def _terminal_status_for(event_type: str) -> str:
    if event_type in _SUCCESS_TERMINAL_EVENTS:
        return "completed"
    if event_type == "workflow.invoke.rejected":
        return "rejected"
    if event_type in {"run.goal.blocked", "workflow.program.blocked", "human.escalate"}:
        return "blocked"
    return "failed"


def wait_for_workflow_run(
    *,
    state_dir: Path,
    config: ZfConfig | None = None,
    workflow_run_id: str = "",
    request_id: str = "",
    workflow_invoke_event_id: str = "",
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    """Wait up to `timeout_seconds` for a submitted workflow run to settle."""
    run_ids = {x for x in (str(workflow_run_id or "").strip(), str(request_id or "").strip()) if x}
    invoke_id = str(workflow_invoke_event_id or "").strip()
    started = time.monotonic()
    deadline = started + max(0.0, float(timeout_seconds))
    intervals = _poll_intervals()

    log = event_log_from_project(state_dir, config=config)
    try:
        while True:
            events = log.read_all()
            matched = [
                e for e in events
                if _event_matches_run(e, run_ids=run_ids, invoke_event_id=invoke_id)
            ]
            phases: list[str] = []
            for event in matched:
                payload = event.payload if isinstance(event.payload, dict) else {}
                phase = str(payload.get("program_phase") or payload.get("phase") or "").strip()
                if phase and (not phases or phases[-1] != phase):
                    phases.append(phase)

            terminal = next(
                (
                    e for e in reversed(matched)
                    if e.type in _SUCCESS_TERMINAL_EVENTS or e.type in _FAILURE_TERMINAL_EVENTS
                ),
                None,
            )
            elapsed = round(time.monotonic() - started, 3)
            if terminal is not None:
                payload = terminal.payload if isinstance(terminal.payload, dict) else {}
                status = _terminal_status_for(terminal.type)
                result: dict[str, Any] = {
                    "status": status,
                    "timed_out": False,
                    "elapsed_seconds": elapsed,
                    "terminal_event_type": terminal.type,
                    "terminal_event_id": terminal.id,
                    "phases": phases,
                }
                if payload.get("return_digest"):
                    result["return_digest"] = str(payload["return_digest"])
                if payload.get("reason"):
                    result["reason"] = str(payload["reason"])
                return result

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                latest = matched[-1] if matched else None
                return {
                    "status": "running",
                    "timed_out": True,
                    "elapsed_seconds": elapsed,
                    "latest_event_type": latest.type if latest is not None else "",
                    "phases": phases,
                }
            time.sleep(min(next(intervals), remaining))
    finally:
        log.close()
