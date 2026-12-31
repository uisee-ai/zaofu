"""Idle auto-exit controller for dynamically launched ZaoFu runtimes.

When a runtime is auto-launched by `ensure_project_runtime` (or explicitly
started with `zf start --exit-on-idle`), this controller watches the canonical
Kanban store and event ledger on each watcher tick and requests a clean,
graceful shutdown once all work has reached terminal state and remained quiet
for the configured grace window.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Sequence

from zf.core.events.model import ZfEvent
from zf.core.task.store import TaskStore


DEFAULT_IDLE_EXIT_SECONDS: float = 30.0

_ACTIVE_TASK_STATUSES = frozenset({"in_progress", "ready", "review", "testing"})

_RUN_TERMINAL_EVENTS = frozenset({
    "run.goal.completed",
    "run.goal.blocked",
    "run.completed",
    "run.failed",
    "workflow.run.completed",
    "workflow.run.failed",
    "workflow.run.cancelled",
    "simulation.done",
})

_FANOUT_TERMINAL_EVENTS = frozenset({
    "task.fanout.completed",
    "task.fanout.failed",
    "task.fanout.cancelled",
})

_WORK_ACTIVITY_EVENTS = frozenset({
    "workflow.invoke.requested",
    "workflow.invoke.accepted",
    "workflow.submit.requested",
    "task.created",
    "task.dispatched",
    "task.attempt.sent",
    "task.fanout.requested",
    "run.started",
    "control.action.requested",
})


def resolve_idle_exit_config(args: Any) -> tuple[bool, float]:
    """Resolve `(enabled, idle_seconds)` from CLI flags and environment."""
    explicit_flag = bool(getattr(args, "exit_on_idle", False))
    explicit_disable = bool(getattr(args, "no_exit_on_idle", False))
    raw_env = os.environ.get("ZF_RUNTIME_EXIT_ON_IDLE", "").strip().lower()
    if explicit_disable:
        enabled = False
    elif explicit_flag:
        enabled = True
    else:
        enabled = raw_env in {"1", "true", "yes", "on"}

    raw_seconds = getattr(args, "idle_exit_seconds", None)
    if raw_seconds is None:
        env_seconds = os.environ.get("ZF_RUNTIME_IDLE_EXIT_SECONDS", "").strip()
        if env_seconds:
            try:
                raw_seconds = float(env_seconds)
            except ValueError:
                raw_seconds = DEFAULT_IDLE_EXIT_SECONDS
        else:
            raw_seconds = DEFAULT_IDLE_EXIT_SECONDS
    idle_seconds = max(0.0, float(raw_seconds))
    return enabled, idle_seconds


def _terminal_run_keys(events: Sequence[ZfEvent]) -> tuple[set[str], set[str]]:
    """Return `(terminal_run_ids, rejected_invoke_event_ids)`."""
    terminal_runs: set[str] = set()
    rejected_invokes: set[str] = set()
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        if event.type == "workflow.invoke.rejected":
            for key in (
                event.causation_id,
                payload.get("source_event_id"),
                payload.get("workflow_invoke_event_id"),
            ):
                if key:
                    rejected_invokes.add(str(key))
            for run_key in (
                payload.get("workflow_run_id"),
                payload.get("run_id"),
                event.correlation_id,
            ):
                if run_key:
                    terminal_runs.add(str(run_key))
        elif event.type in _RUN_TERMINAL_EVENTS:
            for run_key in (
                payload.get("workflow_run_id"),
                payload.get("run_id"),
                event.correlation_id,
            ):
                if run_key:
                    terminal_runs.add(str(run_key))
    return terminal_runs, rejected_invokes


def assess_runtime_idle(
    state_dir: Path,
    events: Sequence[ZfEvent],
) -> tuple[bool, str]:
    """Return `(True, '')` only when no active workflow runs, fanouts, or tasks remain."""
    terminal_runs, rejected_invokes = _terminal_run_keys(events)

    active_runs: list[str] = []
    for event in events:
        if event.type != "workflow.invoke.requested":
            continue
        if event.id in rejected_invokes:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        run_id = str(
            payload.get("workflow_run_id")
            or payload.get("run_id")
            or event.correlation_id
            or event.id
        )
        if run_id not in terminal_runs:
            active_runs.append(run_id)
    if active_runs:
        return False, f"active_workflow_runs:{','.join(sorted(set(active_runs))[:5])}"

    open_fanouts: set[str] = set()
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        key = str(
            payload.get("fanout_id")
            or payload.get("dispatch_id")
            or event.task_id
            or event.id
        )
        if event.type == "task.fanout.requested":
            open_fanouts.add(key)
        elif event.type in _FANOUT_TERMINAL_EVENTS:
            open_fanouts.discard(key)
    if open_fanouts:
        return False, f"open_fanouts:{','.join(sorted(open_fanouts)[:5])}"

    kanban_path = state_dir / "kanban.json"
    if kanban_path.exists():
        try:
            tasks = TaskStore(kanban_path).list_all()
        except Exception:
            return False, "kanban_unreadable"
        active_tasks: list[str] = []
        from zf.runtime.task_contract_authority import task_execution_binding

        for task in tasks:
            if task.status not in _ACTIVE_TASK_STATUSES:
                continue
            binding = task_execution_binding(task)
            if (
                binding.owner == "workflow"
                and binding.workflow_run_id
                and binding.workflow_run_id in terminal_runs
            ):
                continue
            feature_id = str(getattr(task.contract, "feature_id", "") or "")
            if feature_id and feature_id in terminal_runs:
                continue
            if any(
                run_key and task.id.upper().startswith(f"{run_key.upper()}-")
                for run_key in terminal_runs
            ):
                continue
            active_tasks.append(task.id)
        if active_tasks:
            return False, f"active_tasks:{','.join(active_tasks[:5])}"

    return True, ""


class IdleExitController:
    """Track sustained idle state across watcher ticks and trigger clean exit."""

    def __init__(
        self,
        *,
        state_dir: Path,
        event_log: Any,
        idle_seconds: float = DEFAULT_IDLE_EXIT_SECONDS,
        enabled: bool = True,
        initial_event_count: int = 0,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.event_log = event_log
        self.idle_seconds = max(0.0, float(idle_seconds))
        self.enabled = bool(enabled)
        self._last_event_count = max(0, int(initial_event_count))
        self._idle_since: float | None = None
        self.triggered: bool = False
        self.last_busy_reason: str = ""

    def check_tick(self, now: float) -> bool:
        """Evaluate whether the runtime has stayed idle long enough to exit."""
        if not self.enabled or self.triggered:
            return False
        try:
            events = self.event_log.read_all()
        except Exception:
            self._idle_since = None
            return False

        if len(events) > self._last_event_count:
            new_events = events[self._last_event_count :]
            self._last_event_count = len(events)
            if any(e.type in _WORK_ACTIVITY_EVENTS for e in new_events):
                self._idle_since = None
        elif len(events) < self._last_event_count:
            self._last_event_count = len(events)

        is_idle, reason = assess_runtime_idle(self.state_dir, events)
        self.last_busy_reason = reason
        if not is_idle:
            self._idle_since = None
            return False

        if self._idle_since is None:
            self._idle_since = now
            if self.idle_seconds == 0.0:
                self.triggered = True
                return True
            return False
        if (now - self._idle_since) >= self.idle_seconds:
            self.triggered = True
            return True
        return False


def finalize_idle_exit(
    *,
    state_dir: Path,
    project_root: Path,
    event_log: Any,
    transport: Any | None,
    idle_seconds: float,
) -> None:
    """Emit `loop.stopped`, shut down transport, archive sessions, clear ready marker."""
    try:
        event_log.append(ZfEvent(
            type="loop.stopped",
            actor="zf-cli",
            payload={
                "reason": "idle_exit",
                "idle_seconds": idle_seconds,
            },
        ))
    except Exception:
        pass
    if transport is not None:
        try:
            transport.shutdown()
        except Exception:
            pass
    try:
        from zf.core.state.session import SessionStore

        SessionStore(state_dir / "session.yaml").update(runtime_state="stopped")
    except Exception:
        pass
    try:
        from zf.runtime.session_archival import append_daemon_log, archive_terminal_run_sessions

        archive_terminal_run_sessions(
            state_dir,
            project_root,
            mark_residents_stopped=True,
            reason="idle_exit",
        )
        append_daemon_log(state_dir, f"zf start idle_exit completed (idle_seconds={idle_seconds})")
    except Exception:
        pass
    for rel in ("processes/runtime-ready.json", "shutdown-requested"):
        try:
            (state_dir / rel).unlink(missing_ok=True)
        except OSError:
            pass
