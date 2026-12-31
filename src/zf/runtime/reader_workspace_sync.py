"""Reader workspace cwd alignment and runtime workdir briefing rendering.

Keeps live reader processes aligned with ``WorkdirManager.effective_project_path``
across zero-checkout Judge, Candidate Verify worktree reuse, and idle-writer
worktree reuse, and renders explicit workdir metadata into dispatched briefings.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from zf.core.config.schema import RoleConfig, ZfConfig
from zf.core.events import ZfEvent
from zf.runtime.workdirs import WorkdirManager


def _observed_live_cwd(runtime: Any, role: RoleConfig) -> Path | None:
    """Return the live process's observed cwd if known, else None."""
    transport = getattr(runtime, "transport", None)
    if transport is not None:
        snapshot_fn = getattr(transport, "lifecycle_snapshot", None)
        if callable(snapshot_fn):
            try:
                snapshot = snapshot_fn(role.instance_id)
                raw = str(getattr(snapshot, "current_path", "") or "").strip()
                if raw:
                    return Path(raw).resolve(strict=False)
            except Exception:
                pass
    try:
        coordinator = runtime._get_spawn_coordinator()
        spawn_map = getattr(coordinator, "_spawn_cwd", None)
        if isinstance(spawn_map, dict) and spawn_map.get(role.instance_id):
            return Path(spawn_map[role.instance_id]).resolve(strict=False)
    except Exception:
        pass
    try:
        registry = runtime._role_lifecycle_registry()
        meta = registry.instance_meta().get(role.instance_id, {})
        raw = str(meta.get("cwd") or "").strip()
        if raw:
            return Path(raw).resolve(strict=False)
    except Exception:
        pass
    return None


def _live_reader_busy_blockers(
    runtime: Any,
    role: RoleConfig,
    *,
    task_id: str | None = None,
) -> list[str]:
    blockers: list[str] = []
    state = str(getattr(runtime, "_last_worker_state", {}).get(role.instance_id, "idle") or "idle")
    if state in {"busy", "blocked_human", "pending_recycle", "recycling", "respawning"}:
        blockers.append(f"worker_state:{state}")
    active_turn_fn = getattr(runtime, "_active_provider_turn", None)
    if callable(active_turn_fn):
        try:
            if active_turn_fn(role.instance_id):
                blockers.append("provider_turn_active")
        except Exception:
            pass
    active_child_fn = getattr(runtime, "_active_fanout_child_for_instance", None)
    if callable(active_child_fn):
        try:
            if active_child_fn(role.instance_id) is not None:
                blockers.append("fanout_child_active")
        except Exception:
            pass
    active_task_fn = getattr(runtime, "_active_task_for_instance", None)
    if callable(active_task_fn):
        try:
            active_task = active_task_fn(role.instance_id)
            if active_task is not None and str(getattr(active_task, "id", "") or "") != str(task_id or ""):
                blockers.append(f"task_active:{active_task.id}")
        except Exception:
            pass
    return blockers


def ensure_reader_cwd_aligned(
    runtime: Any,
    role: RoleConfig,
    *,
    task_id: str | None = None,
    stage_id: str = "",
) -> tuple[bool, str]:
    """Ensure a live reader process matches ``effective_project_path(role)``.

    Returns ``(True, "")`` when already aligned or inactive, ``(True, "realigned")``
    after safely recycling an idle drifted reader, and ``(False, defer_reason)``
    when the reader is busy or cannot be terminated cleanly (fail-closed).
    """
    config = getattr(runtime, "config", None)
    state_dir = getattr(runtime, "state_dir", None)
    project_root = getattr(runtime, "project_root", None)
    transport = getattr(runtime, "transport", None)
    if config is None or state_dir is None or project_root is None or transport is None:
        return True, ""

    manager = WorkdirManager(state_dir=state_dir, project_root=project_root, config=config)
    plan = manager.plan(role)
    if not plan.enabled or plan.mode != "worktree" or plan.role_kind != "reader":
        return True, ""

    expected_cwd = manager.effective_project_path(role).resolve(strict=False)
    try:
        alive = bool(transport.is_alive(role.instance_id))
    except Exception:
        return True, ""
    if not alive:
        return True, ""

    observed_cwd = _observed_live_cwd(runtime, role)
    if observed_cwd is None or observed_cwd == expected_cwd:
        return True, ""

    blockers = _live_reader_busy_blockers(runtime, role, task_id=task_id)
    if blockers:
        reason = "reader_cwd_drift_waiting_for_settlement:" + ",".join(blockers)
        try:
            runtime.event_writer.append(ZfEvent(
                type="worker.drift.detected",
                actor="zf-cli",
                task_id=task_id,
                payload={
                    "role": role.name,
                    "instance_id": role.instance_id,
                    "stage_id": stage_id,
                    "observed_cwd": str(observed_cwd),
                    "expected_cwd": str(expected_cwd),
                    "reason": reason,
                    "deferred": True,
                    "blockers": blockers,
                },
            ))
        except Exception:
            pass
        return False, reason

    try:
        runtime.event_writer.append(ZfEvent(
            type="worker.recycling",
            actor="zf-cli",
            task_id=task_id,
            payload={
                "role": role.name,
                "instance_id": role.instance_id,
                "stage_id": stage_id,
                "reason": "reader_workdir_cwd_drift",
                "previous_cwd": str(observed_cwd),
                "expected_cwd": str(expected_cwd),
                "lifecycle_mode": role.lifecycle.mode,
            },
        ))
    except Exception:
        pass

    on_demand = bool(getattr(runtime, "_role_is_on_demand", lambda _r: False)(role))
    try:
        if on_demand and hasattr(runtime, "_suspend_role"):
            suspended = runtime._suspend_role(role, now=runtime._now())
            if suspended is False:
                return False, "reader_cwd_realign_suspend_deferred"
        else:
            transport.terminate(role.instance_id)
        if transport.is_alive(role.instance_id):
            return False, "reader_cwd_realign_terminate_failed"
    except Exception as exc:  # noqa: BLE001
        return False, f"reader_cwd_realign_terminate_failed:{str(exc)[:200]}"

    try:
        registry = runtime._role_lifecycle_registry()
        registry.update_instance_meta(role.instance_id, cwd=str(expected_cwd))
    except Exception:
        pass

    if not on_demand:
        try:
            if not expected_cwd.exists():
                return False, f"reader_cwd_realign_target_missing:{expected_cwd}"
            runtime._get_spawn_coordinator().spawn(role, cwd=expected_cwd)
            wait_ready = getattr(runtime, "_wait_role_ready", None)
            if callable(wait_ready) and not wait_ready(role):
                return False, "reader_cwd_realign_not_ready"
            set_state = getattr(runtime, "_set_worker_state", None)
            if callable(set_state):
                set_state(
                    role.instance_id,
                    "idle",
                    reason="eager reader realigned to updated workspace cwd",
                    force=True,
                )
        except Exception as exc:  # noqa: BLE001
            return False, f"reader_cwd_realign_respawn_failed:{str(exc)[:200]}"

    try:
        runtime.event_writer.append(ZfEvent(
            type="worker.recycled",
            actor="zf-cli",
            task_id=task_id,
            payload={
                "role": role.name,
                "instance_id": role.instance_id,
                "stage_id": stage_id,
                "reason": "reader_workdir_cwd_drift",
                "previous_cwd": str(observed_cwd),
                "expected_cwd": str(expected_cwd),
                "lifecycle_mode": role.lifecycle.mode,
            },
        ))
    except Exception:
        pass
    return True, "realigned"


def reader_evidence_project_root(
    *,
    state_dir: Path,
    project_root: Path,
    config: ZfConfig | None,
    role: RoleConfig,
) -> Path:
    try:
        if config is not None:
            manager = WorkdirManager(state_dir=state_dir, project_root=project_root, config=config)
            project_path = manager.effective_project_path(role)
            if project_path.exists() and (project_path / ".git").exists():
                return project_path
    except Exception:
        pass
    return Path(project_root)


def prepare_reader_for_task_dispatch(
    runtime: Any,
    task: Any,
    role: RoleConfig,
    *,
    is_writer: bool,
) -> tuple[bool, str | None]:
    """Checkout reader target ref and align live reader cwd before activation."""
    if is_writer:
        return True, None
    target_ref = runtime._checkout_reader_target_ref(role, task.id)
    cwd_ok, defer_reason = ensure_reader_cwd_aligned(runtime, role, task_id=task.id)
    if not cwd_ok:
        runtime._emit_dispatch_skipped(
            task=task,
            role=role,
            reason=defer_reason or "reader_cwd_drift_deferred",
        )
        return False, target_ref
    return True, target_ref


def _reader_workdir_snapshot(
    state_dir: Path,
    project_root: Path,
    config: ZfConfig | None,
    role: RoleConfig,
) -> dict[str, Any]:
    if config is None:
        return {}
    try:
        manager = WorkdirManager(state_dir=state_dir, project_root=project_root, config=config)
        plan = manager.plan(role)
        if not plan.enabled or plan.mode != "worktree":
            return {}
        meta: dict[str, Any] = {}
        meta_path = Path(plan.workdir) / "meta.json"
        if meta_path.is_file():
            try:
                loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    meta = loaded
            except (OSError, json.JSONDecodeError):
                meta = {}
        effective = manager.effective_project_path(role)
        reused_path = str(meta.get("reused_workspace_path") or "").strip()
        policy = str(meta.get("checkout_policy") or plan.checkout_policy or "").strip()
        if not policy:
            if reused_path:
                policy = "reused_workspace"
            elif meta.get("git_worktree_created") is False:
                policy = "zero_checkout_reader"
            else:
                policy = "isolated_worktree"
        return {
            "role_kind": plan.role_kind,
            "workdir_path": str(effective),
            "checkout_policy": policy,
            "reused_workspace": bool(reused_path),
            "zero_checkout": meta.get("git_worktree_created") is False and not reused_path,
            "source_commit": str(meta.get("source_commit") or "").strip(),
        }
    except Exception:
        return {}


def render_runtime_workdir_briefing_section(
    *,
    state_dir: Path,
    project_root: Path,
    config: ZfConfig | None,
    role: RoleConfig,
    target_ref: str = "",
    source_commit: str = "",
) -> str:
    """Render the ``## Runtime Workdir`` briefing section with exact path + policy."""
    info = _reader_workdir_snapshot(state_dir, project_root, config, role)
    if not target_ref and not (info and info.get("role_kind") == "reader"):
        return ""
    effective_commit = str(source_commit or info.get("source_commit") or "").strip()
    lines = ["", "", "## Runtime Workdir"]
    if info.get("workdir_path"):
        lines.append(f"- workdir_path: `{info['workdir_path']}`")
    if info.get("checkout_policy"):
        lines.append(f"- checkout_policy: `{info['checkout_policy']}`")
    if info.get("reused_workspace"):
        lines.append("- reused_workspace: `true`")
    if target_ref:
        lines.append(f"- target_ref: `{target_ref}`")
    if effective_commit:
        lines.append(f"- source_commit: `{effective_commit}`")
    lines.append("- This reader role must not modify project source files.")
    return "\n".join(lines) + "\n"


def fanout_reader_workdir_briefing_lines(
    *,
    state_dir: Path,
    project_root: Path,
    config: ZfConfig | None,
    role: RoleConfig,
    target_ref: str = "",
    target_commit: str = "",
) -> list[str]:
    """Compact runtime workdir line for fanout reader briefings (budget-safe)."""
    from zf.runtime.reader_evidence_environment import reader_environment_guidance

    lines = reader_environment_guidance(role, config)
    info = _reader_workdir_snapshot(state_dir, project_root, config, role)
    if info:
        reused_tag = ", reused_workspace=true" if info.get("reused_workspace") else ""
        lines.append(f"Runtime workdir: `{info['workdir_path']}` (`{info['checkout_policy']}`{reused_tag})")
    return lines
