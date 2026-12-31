"""Bounded parallel pre-activation and phase-timed batch dispatch for reader fanouts.

Multi-lane reader fanouts (e.g. 8-lane candidate verification) previously ran
``_dispatch_reader_fanout_child`` strictly serially: lane ``i+1`` could not even
start booting its on-demand provider TUI until lane ``i`` finished its entire
10-15s ``wait_ready`` poll, stalling the EventWatcher loop for 200+ seconds and
cascading into watcher lag warnings.

This module separates bounded concurrent read-only readiness polling from
serialized kernel state mutations:
1. Main thread (serial): run context-boundary rotation, cwd alignment, skill
   materialization, instruction rendering, and ``spawn_coordinator.spawn`` for
   every eligible on-demand lane that needs physical activation.
2. Bounded worker pool: run read-only ``_wait_role_ready(role)`` concurrently
   across launched panes (no kernel/registry/EventWriter mutations in threads).
3. Main thread (serial): finalize each lane's lifecycle state (``ready`` +
   ``worker.recycled`` on success; scoped terminate + ``activation.failed`` on
   failure without affecting healthy sibling lanes).
4. Main thread (serial): invoke ``_dispatch_reader_fanout_child`` in original
   child order so every healthy lane hits the already-active fast path, while
   recording per-phase latency telemetry to a read-only projection.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
from typing import Any

from zf.core.config.schema import RoleConfig
from zf.core.events.model import ZfEvent
from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import FileLock
from zf.runtime.reader_fanout_recovery_snapshot import event_log_snapshot_token
from zf.runtime.transport import (
    transport_error_diagnostics,
    transport_readiness_error,
)

DEFAULT_MAX_PARALLEL_READY = 8
_INACTIVE_LIFECYCLE_STATES = frozenset({"dormant", "suspended", "activating", "resuming"})
_TIMING_SCHEMA = "fanout-dispatch-timing.v1"
_MAX_TIMING_ENTRIES = 32


@dataclass
class _PrewarmLaunch:
    child: Any
    role: RoleConfig
    run_id: str
    task_id: str | None
    previous: str
    transition: str
    started_epoch: float
    intentional_fresh_rotation: bool
    launch_was_resume: bool
    context_rotation: dict[str, Any] = field(default_factory=dict)


def _iso_from_epoch(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _runtime_supports_batch_prewarm(runtime: Any) -> bool:
    required = (
        "_role_is_on_demand",
        "_role_lifecycle_meta",
        "_role_lifecycle_registry",
        "_prepare_reader_fanout_context",
        "_get_spawn_coordinator",
        "_wait_role_ready",
        "_set_worker_state",
        "_emit_role_lifecycle_event",
        "_role_spawn_cwd",
        "_materialize_role_skills_raw",
        "_write_on_demand_role_instructions",
        "_latest_role_launch_is_resume",
        "transport",
        "state_dir",
        "event_writer",
    )
    if not all(hasattr(runtime, attr) for attr in required):
        return False
    # If a unit test monkeypatched `_dispatch_reader_fanout_child` directly on
    # the instance dict, skip prewarm so stub callers preserve exact semantics.
    inst_dict = getattr(runtime, "__dict__", {})
    if "_dispatch_reader_fanout_child" in inst_dict:
        return False
    return True


def _release_stale_busy_projection(runtime: Any, role: RoleConfig) -> str:
    state = getattr(runtime, "_last_worker_state", {}).get(role.instance_id, "idle")
    if state != "busy":
        return state
    active_task_id = str(
        getattr(runtime, "_last_worker_task_id", {}).get(role.instance_id, "") or ""
    )
    task_store = getattr(runtime, "task_store", None)
    active_task = task_store.get(active_task_id) if (active_task_id and task_store) else None
    if active_task is not None and active_task.status in {"done", "cancelled", "superseded"}:
        runtime._set_worker_state(
            role.instance_id,
            "idle",
            reason="terminal canonical task released stale busy projection",
            force=True,
        )
        return "idle"
    checker = getattr(runtime, "_reader_fanout_busy_projection_is_stale", None)
    if role.role_kind == "reader" and callable(checker) and checker(role.instance_id):
        runtime._set_worker_state(
            role.instance_id,
            "idle",
            reason="terminal reader fanout released stale busy projection",
            force=True,
        )
        return "idle"
    return state


def _now_epoch(runtime: Any) -> float:
    fn = getattr(runtime, "_now", None)
    return float(fn()) if callable(fn) else time.time()


def _record_activation_failure(
    runtime: Any,
    *,
    role: RoleConfig,
    task_id: str | None,
    previous: str,
    transition: str,
    launch_was_resume: bool,
    exc: Exception,
) -> None:
    try:
        runtime.transport.terminate(role.instance_id)
    except Exception:
        pass
    registry = runtime._role_lifecycle_registry()
    if role.backend == "codex" and launch_was_resume:
        registry.clear(role.instance_id)
        runtime._emit_role_lifecycle_event(
            "role.lifecycle.continuity.downgraded",
            role,
            task_id=task_id,
            payload={
                "reason": "codex_resume_readiness_failed",
                "previous_state": previous,
                "fallback": "fresh_provider_session",
            },
        )
    registry.update_instance_meta(
        role.instance_id,
        lifecycle_state=previous,
        lifecycle_transition_at=_iso_from_epoch(_now_epoch(runtime)),
        lifecycle_last_error=str(exc)[:500],
    )
    runtime._set_worker_state(
        role.instance_id,
        previous,
        reason=f"on-demand provider activation failed: {exc}",
        force=True,
    )
    runtime._emit_role_lifecycle_event(
        "role.lifecycle.activation.failed",
        role,
        task_id=task_id,
        payload={
            "from": transition,
            "to": previous,
            "reason": str(exc)[:500],
            **transport_error_diagnostics(exc),
        },
    )


def _launch_on_demand_role_without_wait(
    runtime: Any,
    *,
    child: Any,
    role: RoleConfig,
    run_id: str,
    task_id: str | None,
    context_rotation: dict[str, Any],
) -> tuple[_PrewarmLaunch | None, str]:
    """Start one on-demand provider pane on the kernel thread without blocking on wait_ready."""
    initial_meta = runtime._role_lifecycle_meta(role)
    try:
        if (
            runtime.transport.is_alive(role.instance_id)
            and str(initial_meta.get("lifecycle_state") or "") == "active"
        ):
            runtime._mark_role_lifecycle_active(role)
            return None, ""
    except Exception:
        pass

    lock_name = re.sub(r"[^A-Za-z0-9_.-]+", "-", role.instance_id)
    lock_path = runtime.state_dir / "locks" / "role-lifecycle" / f"{lock_name}.activation"
    with FileLock(lock_path, timeout_seconds=180.0):
        locked_meta = runtime._role_lifecycle_meta(role)
        try:
            if runtime.transport.is_alive(role.instance_id):
                # Already alive but not yet marked active: let the parallel
                # readiness phase verify readiness rather than spawning twice.
                started = _now_epoch(runtime)
                prev = str(locked_meta.get("lifecycle_state") or "suspended")
                return (
                    _PrewarmLaunch(
                        child=child,
                        role=role,
                        run_id=run_id,
                        task_id=task_id,
                        previous=prev,
                        transition="resuming",
                        started_epoch=started,
                        intentional_fresh_rotation=False,
                        launch_was_resume=True,
                        context_rotation=context_rotation,
                    ),
                    "",
                )
        except Exception:
            if str(locked_meta.get("lifecycle_state") or "") == "active":
                return None, "transport_liveness_probe_failed"

        from zf.runtime.session_archival import was_intentionally_rotated_fresh

        registry = runtime._role_lifecycle_registry()
        meta = registry.instance_meta().get(role.instance_id, {})
        intentional_fresh_rotation = was_intentionally_rotated_fresh(meta)
        previous = str(meta.get("lifecycle_state") or "dormant")
        if previous not in _INACTIVE_LIFECYCLE_STATES:
            previous = "suspended" if meta.get("spawned_at") else "dormant"
        transition = (
            "resuming"
            if previous == "suspended" and not intentional_fresh_rotation
            else "activating"
        )
        started = _now_epoch(runtime)
        registry.update_instance_meta(
            role.instance_id,
            lifecycle_state=transition,
            lifecycle_previous_state=previous,
            lifecycle_transition_at=_iso_from_epoch(started),
            lifecycle_activation_task_id=str(task_id or ""),
        )
        runtime._set_worker_state(
            role.instance_id,
            transition,
            reason="on-demand provider activation started",
            force=True,
        )
        runtime._emit_role_lifecycle_event(
            "role.lifecycle.activation.started",
            role,
            task_id=task_id,
            payload={
                "from": previous,
                "to": transition,
                "preserve_session": role.lifecycle.preserve_session,
                "preserve_workdir": role.lifecycle.preserve_workdir,
            },
        )
        launch_was_resume = False
        try:
            effective_spawn_cwd = runtime._role_spawn_cwd(
                role,
                source="on_demand_activation",
            )
            materialized = runtime._materialize_role_skills_raw(
                role=role,
                task_id=task_id,
                execution_project_root=effective_spawn_cwd,
                execution_runtime_root=None,
            )
            if materialized:
                cache = getattr(runtime, "_activation_skill_provenance", None)
                if cache is None:
                    cache = {}
                    runtime._activation_skill_provenance = cache
                cache[(role.instance_id, str(task_id or ""))] = materialized
            runtime._write_on_demand_role_instructions(
                role,
                task_id=task_id,
                skill_entries=materialized,
                completion_via_briefing=False,
            )
            runtime._get_spawn_coordinator().spawn(role, cwd=effective_spawn_cwd)
            launch_was_resume = runtime._latest_role_launch_is_resume(role.instance_id)
        except Exception as exc:  # noqa: BLE001
            _record_activation_failure(
                runtime,
                role=role,
                task_id=task_id,
                previous=previous,
                transition=transition,
                launch_was_resume=launch_was_resume,
                exc=exc,
            )
            return None, str(exc)

        return (
            _PrewarmLaunch(
                child=child,
                role=role,
                run_id=run_id,
                task_id=task_id,
                previous=previous,
                transition=transition,
                started_epoch=started,
                intentional_fresh_rotation=intentional_fresh_rotation,
                launch_was_resume=launch_was_resume,
                context_rotation=context_rotation,
            ),
            "",
        )


def _finalize_prewarm_ready(
    runtime: Any,
    entry: _PrewarmLaunch,
    *,
    context: Any,
) -> None:
    now = _now_epoch(runtime)
    registry = runtime._role_lifecycle_registry()
    registry.update_instance_meta(
        entry.role.instance_id,
        lifecycle_state="active",
        lifecycle_transition_at=_iso_from_epoch(now),
        lifecycle_active_at=_iso_from_epoch(now),
        lifecycle_last_error="",
    )
    registry.record_heartbeat(entry.role.instance_id, {
        "instance_id": entry.role.instance_id,
        "state": "idle",
        "current_task_id": "",
        "last_action_ts": _iso_from_epoch(now),
        "source": "role.lifecycle.ready",
    })
    runtime._set_worker_state(
        entry.role.instance_id,
        "idle",
        reason="on-demand provider ready",
        force=True,
    )
    is_resume = runtime._latest_role_launch_is_resume(entry.role.instance_id)
    if (
        entry.previous == "suspended"
        and not is_resume
        and not entry.intentional_fresh_rotation
    ):
        runtime._emit_role_lifecycle_event(
            "role.lifecycle.continuity.downgraded",
            entry.role,
            task_id=entry.task_id,
            payload={
                "reason": "provider_session_resume_not_proven",
                "previous_state": entry.previous,
            },
        )
    runtime._emit_role_lifecycle_event(
        "role.lifecycle.ready",
        entry.role,
        task_id=entry.task_id,
        payload={
            "from": entry.transition,
            "to": "active",
            "is_resume": is_resume,
            "startup_seconds": round(max(0.0, now - entry.started_epoch), 3),
        },
    )
    if entry.context_rotation:
        observed_session = registry.get(entry.role.instance_id)
        runtime.event_writer.append(ZfEvent(
            type="worker.recycled",
            actor=entry.role.instance_id,
            task_id=entry.task_id,
            payload={
                "role": entry.role.name,
                "instance_id": entry.role.instance_id,
                "backend": entry.role.backend,
                **entry.context_rotation,
                "new_session": (
                    str(observed_session)
                    if observed_session
                    else entry.context_rotation.get("new_session", "")
                ),
            },
            correlation_id=context.trace_id or None,
        ))
        getattr(runtime, "_instance_state", {})[entry.role.instance_id] = "healthy"


def _persist_batch_timing(state_dir: Path, timing: dict[str, Any]) -> None:
    try:
        path = state_dir / "projections" / "fanout-dispatch-timing.json"
        entries: list[dict[str, Any]] = []
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("batches"), list):
                entries = [row for row in raw["batches"] if isinstance(row, dict)]
        entries.append(timing)
        if len(entries) > _MAX_TIMING_ENTRIES:
            entries = entries[-_MAX_TIMING_ENTRIES:]
        atomic_write_text(
            path,
            json.dumps(
                {"schema": _TIMING_SCHEMA, "batches": entries},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )
    except Exception:
        pass


def dispatch_reader_fanout_batch(
    runtime: Any,
    *,
    context: Any,
    children: list[tuple[Any, RoleConfig]],
    aggregate: Any,
    causation_id: str,
    prepared_dispatches: dict[str, dict[str, Any]] | None = None,
    max_parallel_ready: int = DEFAULT_MAX_PARALLEL_READY,
    track_log_mutation: bool = False,
) -> tuple[bool, dict[str, Any]]:
    """Prewarm multi-lane on-demand reader roles concurrently, then dispatch serially.

    Returns ``(any_dispatched_or_mutated, timing_summary)``.
    """
    t_batch_start = time.monotonic()
    prepared_map = dict(prepared_dispatches or {})
    launched: list[_PrewarmLaunch] = []
    failed_activations: dict[str, str] = {}
    context_rotations = 0

    t_spawn_start = time.monotonic()
    if len(children) > 1 and _runtime_supports_batch_prewarm(runtime):
        from zf.runtime.orchestrator_agent_pre_impl_revision import revision_child_dispatch_allowed
        from zf.runtime.reader_workspace_sync import ensure_reader_cwd_aligned

        seen_roles: set[str] = set()
        for child, role in children:
            if role.instance_id in seen_roles:
                continue
            seen_roles.add(role.instance_id)
            if not runtime._role_is_on_demand(role):
                continue
            prep = prepared_map.get(child.child_id) or {}
            if prep.get("skip"):
                continue
            prepared_call = prep.get("prepared_call")
            if prepared_call is not None and (
                getattr(prepared_call, "replay_hit", False)
                or not getattr(prepared_call, "should_dispatch", True)
                or str(getattr(prepared_call, "ensure_status", "requested") or "") != "requested"
            ):
                continue
            if not revision_child_dispatch_allowed(runtime, context, child, role):
                continue
            run_id = f"run-{context.fanout_id}-{child.child_id}"
            task_id = str((child.payload or {}).get("task_id") or "") or None
            state = _release_stale_busy_projection(runtime, role)
            context_ready, context_rotation = runtime._prepare_reader_fanout_context(
                role=role,
                task_id=str(task_id or "").strip(),
                trace_id=str(context.trace_id or "").strip(),
                state=state,
                provider_session_replaced=False,
                dispatch_id=run_id,
            )
            if not context_ready:
                continue
            if context_rotation:
                context_rotations += 1
            cwd_aligned, _cwd_defer = ensure_reader_cwd_aligned(
                runtime,
                role,
                task_id=task_id,
                stage_id=context.stage_id,
            )
            if not cwd_aligned:
                continue
            entry, err = _launch_on_demand_role_without_wait(
                runtime,
                child=child,
                role=role,
                run_id=run_id,
                task_id=task_id,
                context_rotation=context_rotation,
            )
            if err:
                failed_activations[role.instance_id] = err
            elif entry is not None:
                launched.append(entry)
    prewarm_spawn_ms = round((time.monotonic() - t_spawn_start) * 1000.0, 1)

    t_ready_start = time.monotonic()
    wait_outcomes: list[tuple[_PrewarmLaunch, bool, Exception | None]] = []
    if launched:
        workers = max(1, min(int(max_parallel_ready or DEFAULT_MAX_PARALLEL_READY), len(launched)))

        def _wait_one(item: _PrewarmLaunch) -> tuple[_PrewarmLaunch, bool, Exception | None]:
            try:
                return item, bool(runtime._wait_role_ready(item.role)), None
            except Exception as exc:  # noqa: BLE001
                return item, False, exc

        if workers == 1:
            wait_outcomes = [_wait_one(item) for item in launched]
        else:
            with ThreadPoolExecutor(
                max_workers=workers,
                thread_name_prefix="zf-fanout-ready",
            ) as pool:
                futures = [pool.submit(_wait_one, item) for item in launched]
                wait_outcomes = [future.result() for future in futures]
    prewarm_ready_wait_ms = round((time.monotonic() - t_ready_start) * 1000.0, 1)

    t_finalize_start = time.monotonic()
    for entry, ready, exc in wait_outcomes:
        if ready and exc is None:
            _finalize_prewarm_ready(runtime, entry, context=context)
        else:
            err_obj = exc or transport_readiness_error(
                runtime.transport,
                entry.role.instance_id,
                backend=entry.role.backend,
            )
            _record_activation_failure(
                runtime,
                role=entry.role,
                task_id=entry.task_id,
                previous=entry.previous,
                transition=entry.transition,
                launch_was_resume=entry.launch_was_resume,
                exc=err_obj,
            )
            failed_activations[entry.role.instance_id] = str(err_obj)
    prewarm_finalize_ms = round((time.monotonic() - t_finalize_start) * 1000.0, 1)

    t_send_start = time.monotonic()
    any_mutated = False
    first_child_latency_ms: float | None = None
    last_child_latency_ms: float | None = None
    for child, role in children:
        run_id = f"run-{context.fanout_id}-{child.child_id}"
        if role.instance_id in failed_activations:
            if hasattr(runtime, "_emit_fanout_dispatch_deferred_once"):
                runtime._emit_fanout_dispatch_deferred_once(
                    fanout_id=context.fanout_id,
                    trace_id=context.trace_id,
                    stage_id=context.stage_id,
                    child_id=child.child_id,
                    run_id=run_id,
                    role_instance=role.instance_id,
                    prompt_kind="fanout_child",
                    reason=f"role_activation_failed:{failed_activations[role.instance_id]}",
                    state=getattr(runtime, "_last_worker_state", {}).get(role.instance_id, "dormant"),
                    alive=False,
                    dispatchable=False,
                    causation_id=causation_id,
                )
            continue
        before = event_log_snapshot_token(runtime.event_log) if track_log_mutation else None
        dispatched = runtime._dispatch_reader_fanout_child(
            context=context,
            child=child,
            role=role,
            aggregate=aggregate,
            causation_id=causation_id,
            prepared_dispatch=prepared_map.get(child.child_id),
        )
        if dispatched:
            elapsed_ms = round((time.monotonic() - t_batch_start) * 1000.0, 1)
            if first_child_latency_ms is None:
                first_child_latency_ms = elapsed_ms
            last_child_latency_ms = elapsed_ms
        if track_log_mutation:
            any_mutated = any_mutated or (event_log_snapshot_token(runtime.event_log) != before)
        else:
            any_mutated = any_mutated or bool(dispatched)

    dispatch_send_ms = round((time.monotonic() - t_send_start) * 1000.0, 1)
    total_ms = round((time.monotonic() - t_batch_start) * 1000.0, 1)
    timing = {
        "recorded_at": _iso_from_epoch(_now_epoch(runtime)),
        "fanout_id": str(getattr(context, "fanout_id", "") or ""),
        "stage_id": str(getattr(context, "stage_id", "") or ""),
        "children_total": len(children),
        "roles_prewarmed": len(launched),
        "roles_failed": len(failed_activations),
        "context_rotations": context_rotations,
        "prewarm_spawn_ms": prewarm_spawn_ms,
        "prewarm_ready_wait_ms": prewarm_ready_wait_ms,
        "prewarm_finalize_ms": prewarm_finalize_ms,
        "dispatch_send_ms": dispatch_send_ms,
        "first_child_latency_ms": first_child_latency_ms,
        "last_child_latency_ms": last_child_latency_ms,
        "total_ms": total_ms,
        "max_parallel_ready": int(max_parallel_ready or DEFAULT_MAX_PARALLEL_READY),
    }
    try:
        runtime._last_fanout_dispatch_timing = timing
    except Exception:
        pass
    state_dir = getattr(runtime, "state_dir", None)
    if state_dir is not None and len(children) > 1:
        _persist_batch_timing(Path(state_dir), timing)
    return any_mutated, timing


__all__ = [
    "DEFAULT_MAX_PARALLEL_READY",
    "dispatch_reader_fanout_batch",
]
