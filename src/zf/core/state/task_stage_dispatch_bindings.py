"""Dispatch-level task-stage session binding helpers for RoleSessionRegistry."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from zf.core.state.role_sessions import RoleSessionRegistry


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def resolve_dispatch_effective_cwd(
    *,
    state_dir: Path,
    project_root: str | Path,
    config: Any,
    role: Any,
    registry: RoleSessionRegistry,
    spawn_cwd: Path | str | None = None,
) -> Path:
    """Resolve the active execution cwd for a dispatched role (explicit workspace first)."""
    resolved_root = Path(project_root).resolve(strict=False)
    if spawn_cwd is not None and Path(spawn_cwd).is_dir():
        spawn_path = Path(spawn_cwd)
        if spawn_path.resolve(strict=False) != resolved_root:
            return spawn_path
    meta = registry.instance_meta().get(role.instance_id, {})
    active_ws = str(meta.get("active_task_workspace") or "").strip()
    if active_ws and Path(active_ws).is_dir():
        return Path(active_ws)
    if spawn_cwd is not None and Path(spawn_cwd).is_dir():
        return Path(spawn_cwd)
    try:
        from zf.runtime.workdirs import WorkdirManager

        mgr = WorkdirManager(
            state_dir=state_dir,
            project_root=project_root,
            config=config,
        )
        return mgr.effective_project_path(role)
    except Exception:
        wt_candidate = Path(state_dir) / "workdirs" / role.instance_id / "project"
        if wt_candidate.is_dir():
            return wt_candidate
        return Path(project_root)


def record_dispatch_task_stage_binding(
    registry: RoleSessionRegistry,
    *,
    workflow_run_id: str,
    task_id: str,
    stage: str,
    role_instance: str,
    backend: str = "",
    cwd: str | Path = "",
    rework_affinity_id: str = "r0",
    display_title: str = "",
) -> dict[str, Any]:
    """Record/update a durable task-stage binding on kernel dispatch without wiping live slot state."""
    run_id = str(workflow_run_id or "manual").strip() or "manual"
    tid = str(task_id or "").strip()
    stg = str(stage or "impl").strip().lower() or "impl"
    inst = str(role_instance or "").strip()
    aff = str(rework_affinity_id or "r0").strip() or "r0"
    if not tid or not inst:
        raise ValueError("task_id and role_instance are required")
    binding_key = f"{run_id}:{tid}:{stg}"
    cwd_str = str(Path(cwd).expanduser()) if cwd else ""
    with registry._locked():
        if registry.path.exists():
            registry._load()
        meta = registry._meta.setdefault(inst, {})
        active_key = str(meta.get("active_task_stage_binding_key") or "").strip()
        active_binding = registry._task_stage_bindings.get(active_key) if active_key else None
        if (
            isinstance(active_binding, dict)
            and str(active_binding.get("status") or "") != "archived"
            and str(active_binding.get("task_id") or "") == tid
            and str(active_binding.get("current_role_instance") or "") == inst
            and (
                active_key.startswith("task-stage-")
                or not str(active_binding.get("stage") or "").strip()
                or str(active_binding.get("stage") or "").strip().lower() == stg
            )
            and (
                not str(active_binding.get("workflow_run_id") or "").strip()
                or run_id == "manual"
                or str(active_binding.get("workflow_run_id") or "").strip() == run_id
            )
        ):
            binding_key = active_key
        live_sid = str(meta.get("provider_session_id") or registry._entries.get(inst) or "").strip()
        live_path = str(meta.get("session_path") or "").strip()
        effective_backend = str(backend or meta.get("backend") or "").strip()
        existing = registry._task_stage_bindings.get(binding_key)
        now = _now_iso()
        if existing is None or str(existing.get("status") or "") == "archived":
            binding: dict[str, Any] = {
                "schema_version": "task-stage-session-binding.v1",
                "binding_key": binding_key,
                "workflow_run_id": run_id,
                "task_id": tid,
                "stage": stg,
                "rework_affinity_id": aff,
                "backend": effective_backend,
                "provider": effective_backend,
                "current_role_instance": inst,
                "bound_role_instance": inst,
                "session_id": live_sid,
                "provider_session_id": live_sid,
                "session_path": live_path,
                "rollout_path": live_path,
                "provider_session_observed": bool(live_sid),
                "cwd": cwd_str or str(meta.get("active_task_workspace") or meta.get("cwd") or registry.project_root),
                "binding_source": "kernel_dispatch",
                "display_title": str(display_title or ""),
                "status": "active",
                "created_at": now,
                "updated_at": now,
            }
        else:
            binding = dict(existing)
            binding["current_role_instance"] = inst
            binding["bound_role_instance"] = inst
            if effective_backend:
                binding["backend"] = effective_backend
                binding["provider"] = effective_backend
            if cwd_str:
                binding["cwd"] = cwd_str
            if display_title:
                binding["display_title"] = display_title
            if live_sid:
                binding["session_id"] = live_sid
                binding["provider_session_id"] = live_sid
                binding["provider_session_observed"] = True
            if live_path:
                binding["session_path"] = live_path
                binding["rollout_path"] = live_path
            binding["status"] = "active"
            binding["updated_at"] = now
        registry._task_stage_bindings[binding_key] = binding
        meta["active_task_stage_binding_key"] = binding_key
        if effective_backend:
            meta["backend"] = effective_backend
        if cwd_str:
            meta["cwd"] = cwd_str
        registry._save()
        return dict(binding)


def seal_task_stage_bindings_for_task(registry: RoleSessionRegistry, task_id: str) -> int:
    """Seal all active task-stage bindings belonging to a completed/cancelled task."""
    tid = str(task_id or "").strip()
    if not tid:
        return 0
    sealed_count = 0
    with registry._locked():
        if registry.path.exists():
            registry._load()
        now = _now_iso()
        for key, binding in list(registry._task_stage_bindings.items()):
            if not isinstance(binding, dict) or str(binding.get("task_id") or "") != tid:
                continue
            if str(binding.get("status") or "") == "active":
                binding["status"] = "sealed"
                binding["sealed_at"] = now
                binding["updated_at"] = now
                registry._task_stage_bindings[key] = binding
                sealed_count += 1
        if sealed_count:
            registry._save()
    return sealed_count
