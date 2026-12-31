"""Batch 4.1 liveness guards: fast startup no-ACK recovery and long-running tool protection.

Separates two fundamentally different failure modes that previously shared the
single 300s `stuck_threshold_seconds` timer:
1. Cold-start prompt swallow (0 worker signals since dispatch): detected at
   45-60s via `dispatch_seed` age, checked against live pane output, gently
   nudged once, and respawned early if still dead (~60-100s instead of 314s).
2. In-flight long commands (>300s build/test/tool call after turn start):
   exempted from false `worker.stuck` when an unpaired PreToolUse hook is open
   or an active child process holds the task workspace.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from zf.core.events.model import ZfEvent

STARTUP_DISPATCH_SEED_SOURCES = frozenset({
    "task.dispatched",
    "fanout.child.dispatched",
})
STARTUP_ACK_DEFAULT_TIMEOUT_S = 60.0
STARTUP_NUDGE_RECHECK_S = 30.0
IN_FLIGHT_TOOL_GRACE_MAX_S = 1800.0

_PRE_TOOL_EVENTS = frozenset({
    "codex.hook.pre_tool_use",
    "claude.hook.pre_tool_use",
})
_TOOL_OR_TURN_CLOSE_EVENTS = frozenset({
    "codex.hook.post_tool_use",
    "claude.hook.post_tool_use",
    "codex.hook.stop",
    "claude.hook.stop",
    "claude.hook.stop_failure",
    "provider.turn.closed",
    "worker.respawned",
    "worker.recycled",
    "task.dispatched",
    "fanout.child.dispatched",
    "role.lifecycle.suspended",
    "dev.build.done",
    "task.pipeline.verify.completed",
})
_WORKER_ACK_EVENTS = frozenset({
    "codex.hook.session_start",
    "codex.hook.user_prompt_submit",
    "codex.hook.pre_tool_use",
    "codex.hook.post_tool_use",
    "claude.hook.pre_tool_use",
    "claude.hook.post_tool_use",
    "agent.text",
    "agent.thinking",
    "agent.tool.use",
    "agent.usage",
    "artifact.input.observed",
    "worker.evidence.recorded",
    "worker.heartbeat",
    "worker.runtime.observed",
    "dev.progress",
})
_ACTIVE_PANE_MARKERS = (
    "esc to interrupt",
    "working (",
    "thinking",
    "running ",
    "ran ",
    "explored ",
    "⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏",
)


def _parse_iso(ts: Any) -> datetime | None:
    if not isinstance(ts, str) or not ts:
        return None
    text = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def has_unpaired_tool_call(
    events: Iterable[ZfEvent],
    instance_id: str,
    *,
    now: datetime | None = None,
    max_age_s: float = IN_FLIGHT_TOOL_GRACE_MAX_S,
) -> tuple[bool, dict[str, Any]]:
    """Return True if the actor's latest lifecycle event is an open PreToolUse."""
    check_now = now or datetime.now(timezone.utc)
    for event in reversed(list(events)):
        actor = str(getattr(event, "actor", "") or "")
        etype = str(getattr(event, "type", "") or "")
        payload = event.payload if isinstance(event.payload, dict) else {}
        if etype in {"task.dispatched", "fanout.child.dispatched"}:
            target = str(
                payload.get("assignee")
                or payload.get("role_instance")
                or payload.get("instance_id")
                or ""
            )
            if target == instance_id:
                return False, {}
            continue
        if actor != instance_id:
            continue
        if etype in _TOOL_OR_TURN_CLOSE_EVENTS:
            return False, {}
        if etype in _PRE_TOOL_EVENTS:
            dt = _parse_iso(getattr(event, "ts", ""))
            age_s = (check_now - dt).total_seconds() if dt is not None else 0.0
            if age_s <= max_age_s:
                return True, {
                    "tool_name": str(payload.get("tool_name") or ""),
                    "age_s": round(max(0.0, age_s), 1),
                    "event_id": str(getattr(event, "id", "") or ""),
                }
            return False, {}
    return False, {}


def has_active_workspace_process(orchestrator: Any, role: Any) -> tuple[bool, str]:
    """Return True when live child processes (e.g. pytest/cargo/make) hold the role's workspace."""
    cfg = getattr(orchestrator, "config", None)
    if cfg is None or not getattr(getattr(getattr(cfg, "runtime", None), "workdirs", None), "enabled", False):
        return False, ""
    try:
        workspace = None
        finder = getattr(orchestrator, "_active_task_pipeline_spawn_cwd", None)
        if callable(finder):
            workspace = finder(role)
        if workspace is None:
            from zf.runtime.workdirs import WorkdirManager

            plan = WorkdirManager(
                state_dir=orchestrator.state_dir,
                project_root=orchestrator.project_root,
                config=cfg,
            ).plan(role)
            workspace = Path(plan.project_path) if plan.enabled else None
        if workspace is None or not Path(workspace).exists():
            return False, ""
        from zf.runtime.environment_usage import assert_workspace_idle

        try:
            assert_workspace_idle(Path(workspace))
            return False, ""
        except RuntimeError as exc:
            return True, f"workspace_process_active: {exc}"
    except Exception:
        return False, ""


def should_exempt_stuck_for_active_work(
    orchestrator: Any,
    registry: Any,
    instance_id: str,
    role: Any,
    *,
    events: Iterable[ZfEvent] | None = None,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Protect in-flight long tool calls and live workspace child processes from false worker.stuck."""
    event_list = list(events) if events is not None else list(orchestrator.event_log.read_all())
    in_tool, tool_meta = has_unpaired_tool_call(event_list, instance_id, now=now)
    if in_tool:
        _refresh_guard_heartbeat(registry, instance_id, source="in_flight_tool_guard")
        tool_name = tool_meta.get("tool_name") or "tool"
        return True, f"unpaired_pre_tool_use:{tool_name}:{tool_meta.get('age_s', 0)}s"

    proc_active, proc_detail = has_active_workspace_process(orchestrator, role)
    if proc_active:
        _refresh_guard_heartbeat(registry, instance_id, source="active_workspace_process_guard")
        return True, proc_detail

    if getattr(role, "backend", "") == "antigravity":
        agy_active, agy_detail = has_active_antigravity_progress(
            orchestrator,
            instance_id,
            role,
            events=event_list,
            now=now,
        )
        if agy_active:
            _refresh_guard_heartbeat(registry, instance_id, source="antigravity_active_session_guard")
            return True, agy_detail
    return False, ""


_ANTIGRAVITY_PROGRESS_EVENTS = frozenset({
    "artifact.input.observed",
    "worker.evidence.recorded",
    "agent.usage",
})


def has_active_antigravity_progress(
    orchestrator: Any,
    instance_id: str,
    role: Any,
    *,
    events: list[ZfEvent],
    now: datetime | None = None,
    max_dispatch_grace_s: float = IN_FLIGHT_TOOL_GRACE_MAX_S,
) -> tuple[bool, str]:
    """Protect active Antigravity workers via verified progress events or transcript activity."""
    check_now = now or datetime.now(timezone.utc)
    cfg_liveness = getattr(getattr(getattr(orchestrator, "config", None), "runtime", None), "liveness", None)
    default_threshold = float(getattr(cfg_liveness, "stuck_threshold_seconds", 600.0) or 600.0)
    threshold_s = float(getattr(role, "stuck_threshold_seconds", None) or default_threshold)
    dispatch_dt: datetime | None = None
    for event in reversed(events):
        etype = str(getattr(event, "type", "") or "")
        payload = event.payload if isinstance(event.payload, dict) else {}
        if etype in {"task.dispatched", "fanout.child.dispatched"}:
            target = str(
                payload.get("assignee")
                or payload.get("role_instance")
                or payload.get("instance_id")
                or ""
            )
            if target == instance_id:
                dispatch_dt = _parse_iso(getattr(event, "ts", ""))
                break
        if str(getattr(event, "actor", "") or "") != instance_id:
            continue
        if etype in _TOOL_OR_TURN_CLOSE_EVENTS:
            return False, ""
        if etype in _ANTIGRAVITY_PROGRESS_EVENTS:
            dt = _parse_iso(getattr(event, "ts", ""))
            if dt is not None:
                age_s = max(0.0, (check_now - dt).total_seconds())
                if age_s <= threshold_s:
                    return True, f"antigravity_progress:{etype}:{round(age_s, 1)}s"
    if dispatch_dt is not None:
        since_dispatch_s = max(0.0, (check_now - dispatch_dt).total_seconds())
        if since_dispatch_s > max_dispatch_grace_s:
            return False, ""
    state_dir = getattr(orchestrator, "state_dir", None)
    if state_dir is None:
        return False, ""
    try:
        from zf.core.state.role_sessions import RoleSessionRegistry
        from zf.runtime.antigravity_session_reader import antigravity_transcript_mtime_age_s

        reg = RoleSessionRegistry(
            Path(state_dir) / "role_sessions.yaml",
            project_root=str(getattr(orchestrator, "project_root", "")),
        )
        sid = str(reg.get_native_session_id(instance_id) or reg.get(instance_id) or "")
        cached_path = reg.get_path(instance_id)
        if not sid and cached_path is None:
            return False, ""
        age_s = antigravity_transcript_mtime_age_s(
            sid,
            cached_path=cached_path,
            now_epoch=check_now.timestamp(),
        )
        if age_s is not None and age_s <= threshold_s:
            return True, f"antigravity_transcript_active:{round(age_s, 1)}s"
    except Exception:
        return False, ""
    return False, ""


def pane_shows_active_execution(pane_text: str) -> bool:
    """Detect live Codex/Claude TUI activity from the tail of a tmux pane."""
    if not pane_text:
        return False
    tail_lines = [line.strip().lower() for line in pane_text.splitlines()[-12:] if line.strip()]
    joined = "\n".join(tail_lines)
    return any(marker in joined for marker in _ACTIVE_PANE_MARKERS)


def _has_worker_activity_since_dispatch(
    events: list[ZfEvent],
    instance_id: str,
) -> tuple[bool, bool, str]:
    """Return (has_worker_ack, has_spawn_warning, dispatch_id) since latest dispatch."""
    dispatch_idx = -1
    dispatch_id = ""
    for idx in range(len(events) - 1, -1, -1):
        ev = events[idx]
        if ev.type not in {"task.dispatched", "fanout.child.dispatched"}:
            continue
        payload = ev.payload if isinstance(ev.payload, dict) else {}
        target = str(
            payload.get("assignee")
            or payload.get("role_instance")
            or payload.get("instance_id")
            or ""
        )
        if target == instance_id:
            dispatch_idx = idx
            dispatch_id = str(payload.get("dispatch_id") or ev.id or "")
            break
    if dispatch_idx < 0:
        return False, False, ""
    has_ack = False
    has_spawn_warning = False
    for ev in events[dispatch_idx + 1 :]:
        payload = ev.payload if isinstance(ev.payload, dict) else {}
        if ev.type == "worker.spawn_warning" and str(payload.get("instance_id") or "") == instance_id:
            has_spawn_warning = True
        if ev.actor == instance_id and ev.type in _WORKER_ACK_EVENTS:
            has_ack = True
    return has_ack, has_spawn_warning, dispatch_id


def dead_startup_basis(runtime: Any, role: Any, task: Any, child: dict[str, Any] | None, basis: str) -> str:
    from zf.runtime.provider_exit_evidence import active_provider_exit_confirmed

    if active_provider_exit_confirmed(runtime, role):
        return "registered_provider_exited_workspace_idle"
    if basis.startswith("dispatch_seed_age="):
        if task is None and child and unacknowledged_fanout_timeout(runtime, role, child):
            return "fanout_startup_timeout_workspace_idle"
        if unacknowledged_pipeline_timeout(runtime, role, task):
            return "pipeline_startup_timeout_workspace_idle"
    return ""


def unacknowledged_fanout_timeout(runtime: Any, role: Any, child: dict[str, Any]) -> bool:
    """Require an unanswered dispatch, corroborating timeout and idle reader workspace."""
    if role.backend != "codex" or not runtime.config.runtime.workdirs.enabled:
        return False
    instance = role.instance_id
    signal = None
    try:
        for event in reversed(runtime.event_log.read_all()):
            data = event.payload
            if event.actor == instance and event.type in _WORKER_ACK_EVENTS:
                # Cumulative disk telemetry may belong to a previous reader.
                if not (event.type == "agent.usage" and event.origin == "kernel"
                        and data.get("capture_phase") == "lifecycle_poll"
                        and data.get("source") == "disk_reader" and not data.get("task_id")):
                    return False
            if instance not in (data.get("instance_id"), data.get("role_instance"), data.get("assignee")):
                continue
            if event.type in {"worker.respawned", "worker.restarted", "worker.recycled", "worker.recovery.injected"}:
                return False
            if event.type == "worker.spawn_warning" and event.actor == "zf-cli" and (
                data.get("code") == "codex_observe_timeout" and data.get("backend") == "codex"
            ):
                signal = (event, 30)
            if (event.type == "worker.probe.silent" and event.origin == "kernel"
                    and data.get("source") == "heartbeat_sweep"
                    and float(data.get("heartbeat_age_s") or 0) >= STARTUP_ACK_DEFAULT_TIMEOUT_S):
                signal = (event, STARTUP_ACK_DEFAULT_TIMEOUT_S)
            if event.type not in STARTUP_DISPATCH_SEED_SOURCES:
                continue
            if (not signal or event.type != "fanout.child.dispatched" or event.origin != "kernel"
                    or event.id != child.get("event_id") or not child.get("run_id")
                    or data.get("dispatch_id") != child["run_id"]):
                return False
            start, end = _parse_iso(event.ts), _parse_iso(signal[0].ts)
            if not start or not end or (end - start).total_seconds() < signal[1]:
                return False
            from zf.runtime.environment_usage import assert_workspace_idle
            from zf.runtime.workdirs import WorkdirManager

            plan = WorkdirManager(state_dir=runtime.state_dir, project_root=runtime.project_root,
                                  config=runtime.config).plan(role)
            if not plan.enabled or not plan.project_path or not Path(plan.project_path).is_dir():
                return False
            assert_workspace_idle(Path(plan.project_path))
            return True
    except (RuntimeError, OSError, ValueError, TypeError):
        return False
    return False


def unacknowledged_pipeline_timeout(runtime: Any, role: Any, task: Any) -> bool:
    """Corroborate a dead startup with the current dispatch and an idle workspace."""
    if not task or not task.active_dispatch_id or role.backend != "codex":
        return False
    instance = role.instance_id
    try:
        events = runtime.event_log.read_all()
        warning = None
        for event in reversed(events):
            payload = event.payload
            if event.actor == instance and event.type in _WORKER_ACK_EVENTS:
                return False
            if instance not in (payload.get("instance_id"), payload.get("role_instance"), payload.get("assignee")):
                continue
            if event.type in {"worker.respawned", "worker.restarted", "worker.recycled"}:
                return False
            if event.type == "worker.spawn_warning" and event.actor == "zf-cli" and (
                payload.get("code") == "codex_observe_timeout" and payload.get("backend") == "codex"
            ):
                warning = event
            if event.type in STARTUP_DISPATCH_SEED_SOURCES:
                if (not warning or event.type != "task.dispatched" or event.origin != "kernel"
                        or event.task_id != task.id or not payload.get("task_pipeline_stage")
                        or payload.get("dispatch_id") != task.active_dispatch_id):
                    return False
                start = _parse_iso(event.ts)
                end = _parse_iso(warning.ts)
                if not start or not end or (end - start).total_seconds() < 30:
                    return False
                workspace = runtime._active_task_pipeline_spawn_cwd(role)
                if not workspace or not Path(workspace).is_dir():
                    return False
                from zf.runtime.environment_usage import assert_workspace_idle

                assert_workspace_idle(Path(workspace))
                return True
    except (RuntimeError, OSError, ValueError, TypeError):
        return False
    return False


def _refresh_guard_heartbeat(registry: Any, instance_id: str, *, source: str) -> None:
    try:
        _, payload = registry.get_last_heartbeat(instance_id)
        updated = dict(payload) if isinstance(payload, dict) else {"instance_id": instance_id}
        updated["state"] = updated.get("state") or "busy"
        updated["source"] = source
        registry.record_heartbeat(instance_id, updated)
    except Exception:
        pass


def handle_startup_no_ack(
    orchestrator: Any,
    registry: Any,
    instance_id: str,
    *,
    age_s: float,
    now_mono: float,
    events: Iterable[ZfEvent] | None = None,
) -> str:
    """Recover cold-start swallowed prompts early without ever touching running tasks."""
    role = orchestrator._find_role_by_instance(instance_id)
    if role is None:
        return "skip_unknown_role"

    event_list = list(events) if events is not None else list(orchestrator.event_log.read_all())
    has_ack, has_spawn_warning, dispatch_id = _has_worker_activity_since_dispatch(event_list, instance_id)
    if has_ack:
        _refresh_guard_heartbeat(registry, instance_id, source="startup_ack_verified")
        return "skip_already_active"

    proc_active, _ = has_active_workspace_process(orchestrator, role)
    if proc_active:
        _refresh_guard_heartbeat(registry, instance_id, source="active_workspace_process_guard")
        return "skip_already_active"

    # Inspect tmux pane before taking any recovery action so visibly working TUIs are untouched
    transport = getattr(orchestrator, "transport", None)
    if transport is not None and hasattr(transport, "capture_log"):
        try:
            tail = transport.capture_log(role.instance_id, lines=20) or ""
            if pane_shows_active_execution(str(tail)):
                _refresh_guard_heartbeat(registry, instance_id, source="startup_pane_active")
                return "skip_pane_active"
        except Exception:
            pass

    nudges: dict[tuple[str, str], float] = getattr(orchestrator, "_startup_ack_nudges", None)
    if nudges is None:
        nudges = {}
        orchestrator._startup_ack_nudges = nudges
    nudge_key = (instance_id, dispatch_id or "current")
    prior_nudge_at = nudges.get(nudge_key)

    # First pass (unless spawn_warning already proved Codex failed to bind): gently send Enter
    if prior_nudge_at is None and not has_spawn_warning:
        nudged = False
        if transport is not None:
            for method_name in ("send_enter", "nudge_enter"):
                fn = getattr(transport, method_name, None)
                if callable(fn):
                    try:
                        fn(role.instance_id)
                        nudged = True
                        break
                    except Exception:
                        pass
            tmux_sess = getattr(transport, "tmux", None)
            if not nudged and tmux_sess is not None and hasattr(tmux_sess, "send_keys"):
                try:
                    tmux_sess.send_keys(role.instance_id, "", enter=True)
                    nudged = True
                except Exception:
                    pass
            if not nudged and hasattr(transport, "send_keys"):
                try:
                    transport.send_keys(role.instance_id, "Enter")
                    nudged = True
                except Exception:
                    pass
        nudges[nudge_key] = now_mono
        if nudged:
            return "nudged"

    # Second pass after recheck grace (or immediate when spawn_warning already fired): early respawn
    if prior_nudge_at is not None and not has_spawn_warning and (now_mono - prior_nudge_at) < STARTUP_NUDGE_RECHECK_S:
        return "cooldown"

    nudges.pop(nudge_key, None)
    orchestrator._report_stuck_worker(
        role,
        source="heartbeat_sweep_startup_no_ack",
        heartbeat_age_s=age_s,
        reason=(
            f"startup no-ACK after {round(age_s, 1)}s (0 worker signals since dispatch; "
            f"spawn_warning={has_spawn_warning})"
        ),
    )
    return "respawned"
