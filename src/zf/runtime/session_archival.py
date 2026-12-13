"""Terminal run and graceful-stop session archival for role_sessions.yaml."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def archive_terminal_run_sessions(
    state_dir: Path,
    project_root: Path,
    *,
    workflow_run_id: str = "",
    mark_residents_stopped: bool = False,
    reason: str = "run_completed",
) -> int:
    """Archive active fanout/task stage bindings when a run ends or the daemon stops.

    Preserves `provider_session_id` and `cwd` so completed sessions remain
    natively resumable while ensuring Session Catalog `active` only reflects
    genuinely live work.
    """
    from zf.core.state.role_sessions import RoleSessionRegistry

    rs_path = Path(state_dir) / "role_sessions.yaml"
    if not rs_path.exists():
        return 0
    registry = RoleSessionRegistry(rs_path, project_root=str(project_root))
    target_run = str(workflow_run_id or "").strip()
    now_iso = datetime.now(timezone.utc).isoformat()
    changed = 0
    with registry._locked():
        for binding in registry._task_stage_bindings.values():
            if not isinstance(binding, dict):
                continue
            status = str(binding.get("status") or "active").strip().lower()
            if status != "active":
                continue
            b_run = str(binding.get("workflow_run_id") or "").strip()
            if target_run and b_run and b_run != target_run:
                continue
            binding["status"] = "archived"
            binding.setdefault("archived_at", now_iso)
            binding["archived_reason"] = reason
            binding["updated_at"] = now_iso
            changed += 1
        if mark_residents_stopped:
            for meta in registry._meta.values():
                if not isinstance(meta, dict):
                    continue
                cur = str(meta.get("lifecycle_state") or "").strip().lower()
                if cur not in {"suspended", "dormant", "stopped"}:
                    meta["lifecycle_state"] = "stopped"
                    meta["lifecycle_stopped_at"] = now_iso
                    changed += 1
        if changed:
            registry._save()
    return changed


def intake_uses_state_dir(config: Any, payload: dict[str, Any]) -> bool:
    """Keep v5 approved-PRD intake artifacts inside project.state_dir (zero source-tree pollution)."""
    if bool(payload.get("intake_in_state_dir")):
        return True
    meta = getattr(getattr(config, "workflow", None), "flow_metadata", None)
    return isinstance(meta, dict) and str(meta.get("prd_readiness") or "").strip().lower() == "approved"


def append_daemon_log(state_dir: Path, line: str) -> None:
    """Append one timestamped daemon lifecycle line under `<state_dir>/logs/watcher.log`."""
    try:
        logs_dir = Path(state_dir) / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).isoformat()
        with (logs_dir / "watcher.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {line}\n")
    except Exception:
        pass


def was_intentionally_rotated_fresh(meta: Any) -> bool:
    """Return True when the role's prior session was intentionally archived/rotated
    for fresh cross-task context rather than lost unexpectedly."""
    if not isinstance(meta, dict):
        return False
    archived_at = str(meta.get("task_stage_binding_archived_at") or "").strip()
    if not archived_at:
        return False
    spawned_at = str(meta.get("spawned_at") or "").strip()
    suspended_at = str(meta.get("lifecycle_suspended_at") or "").strip()
    if spawned_at and archived_at < spawned_at:
        return False
    if suspended_at and archived_at < suspended_at:
        return False
    return True
