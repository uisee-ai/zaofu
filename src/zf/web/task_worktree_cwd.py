"""Resolve the active task worktree cwd for ZaoFu Agent task-scoped handoffs.

Project-scoped threads always run in ``project_root``. Task-scoped threads
(``scope == "task"`` with a non-empty ``task_id``) resolve the task's active
worktree from canonical runtime state (task-stage bindings, task workspaces,
or the assigned role's workdir) while strictly bounding candidate paths to
``project_root`` or ``state_dir`` and falling back cleanly to ``project_root``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class TaskHandoffCwd:
    path: Path
    source: str
    is_worktree: bool = False


def _is_within(candidate: Path, root: Path) -> bool:
    try:
        candidate.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except (OSError, ValueError):
        return False


def _validated_dir(
    raw: Any,
    *,
    project_root: Path,
    state_dir: Path,
) -> Path | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        candidate = Path(text).expanduser().resolve()
    except OSError:
        return None
    if not candidate.is_dir():
        return None
    if not (_is_within(candidate, project_root) or _is_within(candidate, state_dir)):
        return None
    return candidate


def is_in_repo_workdir(
    raw: Any,
    *,
    project_root: Path,
    state_dir: Path,
) -> bool:
    """Return True when ``raw`` points inside ``project_root`` or ``state_dir``."""
    text = str(raw or "").strip()
    if not text:
        return False
    try:
        candidate = Path(text).expanduser().resolve(strict=False)
    except OSError:
        return False
    return _is_within(candidate, project_root) or _is_within(candidate, state_dir)


def _stage_priority(stage: str) -> int:
    normalized = str(stage or "").strip().lower()
    if normalized in {"impl", "dev", "execute", "build", "work"}:
        return 3
    if normalized in {"review", "acceptance_review", "qa", "verify", "test"}:
        return 2
    return 1


def _resolve_from_bindings(
    state_dir: Path,
    project_root: Path,
    task_id: str,
) -> Path | None:
    reg_path = state_dir / "role_sessions.yaml"
    if not reg_path.is_file():
        return None
    try:
        from zf.core.state.role_sessions import RoleSessionRegistry

        registry = RoleSessionRegistry(reg_path, project_root=str(project_root))
        bindings = registry.task_stage_bindings()
    except Exception:
        return None

    resolved_root = project_root.resolve(strict=False)
    candidates: list[tuple[int, int, str, Path]] = []
    for entry in bindings.values():
        if not isinstance(entry, Mapping):
            continue
        if str(entry.get("task_id") or "").strip() != task_id:
            continue
        valid = _validated_dir(
            entry.get("cwd"),
            project_root=project_root,
            state_dir=state_dir,
        )
        if valid is None:
            continue
        is_non_root = 1 if valid != resolved_root else 0
        stage_rank = _stage_priority(str(entry.get("stage") or ""))
        updated_at = str(entry.get("updated_at") or entry.get("bound_at") or "")
        candidates.append((is_non_root, stage_rank, updated_at, valid))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return candidates[0][3]


def _task_workspace_dir_matches(dir_name: str, task_id: str) -> bool:
    if dir_name == task_id:
        return True
    prefix = f"{task_id}-"
    if not dir_name.startswith(prefix):
        return False
    suffix = dir_name[len(prefix):]
    return bool(re.fullmatch(r"[0-9a-f]{8,16}", suffix))


def _resolve_from_task_workspaces(
    state_dir: Path,
    project_root: Path,
    task_id: str,
) -> Path | None:
    tasks_root = state_dir / "workdirs" / "tasks"
    if not tasks_root.is_dir():
        return None
    matches: list[tuple[float, Path]] = []
    try:
        for project_dir in tasks_root.glob("*/*/*/project"):
            task_dir = project_dir.parent.parent
            if not _task_workspace_dir_matches(task_dir.name, task_id):
                continue
            valid = _validated_dir(
                project_dir,
                project_root=project_root,
                state_dir=state_dir,
            )
            if valid is not None:
                try:
                    mtime = valid.stat().st_mtime
                except OSError:
                    mtime = 0.0
                matches.append((mtime, valid))
    except OSError:
        return None
    if not matches:
        return None
    matches.sort(key=lambda item: item[0], reverse=True)
    return matches[0][1]


def _resolve_from_assigned_role_workdir(
    state_dir: Path,
    project_root: Path,
    task_id: str,
) -> Path | None:
    kanban_path = state_dir / "kanban.json"
    if not kanban_path.is_file():
        return None
    try:
        from zf.core.task.store import TaskStore

        task = TaskStore(kanban_path).get(task_id)
    except Exception:
        return None
    assigned_to = str(getattr(task, "assigned_to", "") or "").strip() if task is not None else ""
    if not assigned_to:
        return None
    return _validated_dir(
        state_dir / "workdirs" / assigned_to / "project",
        project_root=project_root,
        state_dir=state_dir,
    )


def resolve_task_handoff_cwd(
    *,
    state_dir: Path,
    project_root: Path,
    scope: str,
    task_id: str,
    context: Mapping[str, Any] | None = None,
) -> TaskHandoffCwd:
    """Resolve the execution cwd for a ZaoFu Agent turn."""
    resolved_root = Path(project_root).resolve(strict=False)
    cleaned_task = str(task_id or "").strip()
    if str(scope or "project") != "task" or not cleaned_task:
        return TaskHandoffCwd(path=resolved_root, source="project_root", is_worktree=False)

    if isinstance(context, Mapping):
        explicit = _validated_dir(
            context.get("workdir") or context.get("cwd"),
            project_root=resolved_root,
            state_dir=state_dir,
        )
        if explicit is not None:
            return TaskHandoffCwd(
                path=explicit,
                source="explicit_context_workdir",
                is_worktree=(explicit != resolved_root),
            )

    from_binding = _resolve_from_bindings(state_dir, resolved_root, cleaned_task)
    if from_binding is not None:
        return TaskHandoffCwd(
            path=from_binding,
            source="task_stage_binding",
            is_worktree=(from_binding != resolved_root),
        )

    from_workspace = _resolve_from_task_workspaces(state_dir, resolved_root, cleaned_task)
    if from_workspace is not None:
        return TaskHandoffCwd(
            path=from_workspace,
            source="task_workspace",
            is_worktree=(from_workspace != resolved_root),
        )

    from_assigned = _resolve_from_assigned_role_workdir(state_dir, resolved_root, cleaned_task)
    if from_assigned is not None:
        return TaskHandoffCwd(
            path=from_assigned,
            source="assigned_role_workdir",
            is_worktree=(from_assigned != resolved_root),
        )

    return TaskHandoffCwd(path=resolved_root, source="project_root_fallback", is_worktree=False)


def drift_is_in_repo_task_worktree_switch(
    *,
    scope: str,
    task_id: str,
    drift: Mapping[str, Any],
    previous_snapshot: Mapping[str, Any],
    project_root: Path,
    state_dir: Path,
) -> bool:
    """True only when a task-scoped thread moved between in-repo workdirs with no security drift."""
    if str(scope or "project") != "task" or not str(task_id or "").strip():
        return False
    items = drift.get("items")
    if not isinstance(items, list) or not items:
        return False
    changed_fields = {
        str(item.get("field") or "")
        for item in items
        if isinstance(item, Mapping)
    }
    if not changed_fields or not changed_fields.issubset({"cwd", "workspace_roots"}):
        return False
    prev_cwd = previous_snapshot.get("cwd")
    return is_in_repo_workdir(prev_cwd, project_root=project_root, state_dir=state_dir)


@dataclass(frozen=True)
class TaskNativeSessionSeed:
    provider_session_id: str
    binding_key: str
    stage: str
    cwd: str
    source: str = "role_sessions.yaml"


_HEADLESS_TO_PROVIDER = {
    "codex-headless": "codex",
    "codex": "codex",
    "claude-headless": "claude-code",
    "claude-code": "claude-code",
    "claude": "claude-code",
    "antigravity-headless": "antigravity",
    "antigravity": "antigravity",
    "agy": "antigravity",
}
_TERMINAL_TASK_STATES = frozenset({"done", "cancelled", "archived"})


def _load_project_config_optional(project_root: Path) -> Any:
    cfg_path = project_root / "zf.yaml"
    if not cfg_path.is_file():
        return None
    try:
        from zf.core.config.loader import load_config

        return load_config(cfg_path)
    except Exception:
        return None


def _task_is_safe_for_native_seed(
    *,
    state_dir: Path,
    project_root: Path,
    task_id: str,
    binding_key: str,
    role_instance: str,
) -> bool:
    """Allow native session seeding only when the task is terminal or human-taken-over."""
    kanban_path = state_dir / "kanban.json"
    if kanban_path.is_file():
        try:
            from zf.core.task.store import TaskStore

            task = TaskStore(kanban_path).get(task_id)
            if task is not None and str(getattr(task, "status", "") or "").lower() not in _TERMINAL_TASK_STATES:
                # Active task: permit only if human takeover lease is explicitly held.
                reg_path = state_dir / "role_sessions.yaml"
                if not reg_path.is_file() or not role_instance:
                    return False
                from zf.core.state.role_sessions import RoleSessionRegistry

                meta = RoleSessionRegistry(reg_path, project_root=str(project_root)).instance_meta().get(role_instance, {})
                lease = meta.get("takeover_lease") if isinstance(meta, Mapping) else {}
                owner = str((lease or {}).get("write_owner") or "kernel")
                return owner != "kernel"
        except Exception:
            return False
    # Not active in kanban.json (archived/completed) or terminal status: verify binding exists.
    reg_path = state_dir / "role_sessions.yaml"
    if not reg_path.is_file():
        return False
    try:
        from zf.core.state.role_sessions import RoleSessionRegistry

        reg = RoleSessionRegistry(reg_path, project_root=str(project_root))
        binding = reg.task_stage_bindings().get(binding_key, {}) if binding_key else {}
        if isinstance(binding, Mapping) and str(binding.get("status") or "").lower() in {"sealed", "archived"}:
            return True
        # Also allow when task is confirmed terminal in kanban.json or archived under kanban/*.json
        if kanban_path.is_file():
            from zf.core.task.store import TaskStore

            task = TaskStore(kanban_path).get(task_id)
            if task is not None and str(getattr(task, "status", "") or "").lower() in _TERMINAL_TASK_STATES:
                return True
        kanban_dir = state_dir / "kanban"
        if kanban_dir.is_dir():
            for archive_file in kanban_dir.glob("*.json"):
                if task_id in archive_file.read_text(encoding="utf-8", errors="ignore"):
                    return True
    except Exception:
        return False
    return False


def resolve_task_native_session_seed(
    *,
    state_dir: Path,
    project_root: Path,
    scope: str,
    task_id: str,
    backend: str,
    effective_cwd: Path,
    context: Mapping[str, Any] | None = None,
    config: Any = None,
) -> TaskNativeSessionSeed | None:
    """Seed a task-scoped Kanban Agent thread with the completed task's native provider session."""
    cleaned_task = str(task_id or "").strip()
    if str(scope or "project") != "task" or not cleaned_task:
        return None
    norm_provider = _HEADLESS_TO_PROVIDER.get(str(backend or "").strip().lower(), "")
    if not norm_provider:
        return None
    cfg = config if config is not None else _load_project_config_optional(project_root)
    req_stage = str((context or {}).get("stage") or "").strip().lower()
    stage_order: list[str] = []
    for cand in (req_stage, "impl", ""):
        if cand not in stage_order:
            stage_order.append(cand)
    from zf.runtime.targeted_resume import plan_targeted_resume

    resolved_eff = Path(effective_cwd).resolve(strict=False)
    for cand_stage in stage_order:
        try:
            plan = plan_targeted_resume(
                state_dir=state_dir,
                project_root=project_root,
                config=cfg,
                task_id=cleaned_task,
                stage=cand_stage,
                mode="native",
                provider_override=norm_provider,
            )
        except Exception:
            continue
        if not plan.get("ok") or plan.get("resolved_mode") != "native":
            continue
        sid = str(plan.get("provider_session_id") or "").strip()
        plan_cwd = str(plan.get("cwd") or "").strip()
        if not sid or not plan.get("native_history_found") or not plan_cwd:
            continue
        if Path(plan_cwd).resolve(strict=False) != resolved_eff:
            continue
        if not _task_is_safe_for_native_seed(
            state_dir=state_dir,
            project_root=project_root,
            task_id=cleaned_task,
            binding_key=str(plan.get("binding_key") or ""),
            role_instance=str(plan.get("role_instance") or ""),
        ):
            return None
        return TaskNativeSessionSeed(
            provider_session_id=sid,
            binding_key=str(plan.get("binding_key") or ""),
            stage=str(plan.get("stage") or cand_stage or "impl"),
            cwd=plan_cwd,
        )
    return None


@dataclass(frozen=True)
class TerminalNativeResumePlan:
    cwd: Path
    provider_args: tuple[str, ...]
    provider_session_id: str
    native_history_path: str
    binding_key: str
    stage: str


def resolve_terminal_native_resume(
    *,
    state_dir: Path,
    project_root: Path,
    config: Any,
    provider: str,
    linked_task_id: str,
    stage: str = "",
    force_takeover: bool = False,
) -> TerminalNativeResumePlan:
    """Resolve worktree cwd + native resume argv for a task-linked Web Terminal."""
    from zf.runtime.targeted_resume import plan_targeted_resume

    cfg = config if config is not None else _load_project_config_optional(project_root)
    req_stage = str(stage or "").strip().lower()
    stage_order = [req_stage] if req_stage else ["impl", ""]
    last_error = "native resume unavailable"
    for cand_stage in stage_order:
        plan = plan_targeted_resume(
            state_dir=state_dir,
            project_root=project_root,
            config=cfg,
            task_id=linked_task_id,
            stage=cand_stage,
            mode="native",
            provider_override=provider,
            force_takeover=force_takeover,
        )
        if plan.get("ok") and plan.get("resolved_mode") == "native":
            argv = [str(part) for part in (plan.get("resume_argv") or []) if str(part)]
            cwd_str = str(plan.get("cwd") or "").strip()
            sid = str(plan.get("provider_session_id") or "").strip()
            if len(argv) >= 2 and cwd_str and sid and Path(cwd_str).is_dir():
                return TerminalNativeResumePlan(
                    cwd=Path(cwd_str).resolve(strict=False),
                    provider_args=tuple(argv[1:]),
                    provider_session_id=sid,
                    native_history_path=str(plan.get("native_history_path") or ""),
                    binding_key=str(plan.get("binding_key") or ""),
                    stage=str(plan.get("stage") or cand_stage or "impl"),
                )
        last_error = str(plan.get("error") or plan.get("blocked_reason") or plan.get("fallback_reason") or last_error)
    raise ValueError(last_error)
