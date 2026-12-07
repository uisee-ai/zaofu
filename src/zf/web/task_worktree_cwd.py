"""Resolve the active task worktree cwd for ZaoFu Agent task-scoped handoffs.

Project-scoped threads always run in ``project_root``. Task-scoped threads
(``scope == "task"`` with a non-empty ``task_id``) resolve the task's active
worktree from canonical runtime state (task-stage bindings, task workspaces,
or the assigned role's workdir) while strictly bounding candidate paths to
``project_root`` or ``state_dir`` and falling back cleanly to ``project_root``.
"""

from __future__ import annotations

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
        for project_dir in tasks_root.glob(f"*/{task_id}/*/project"):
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
