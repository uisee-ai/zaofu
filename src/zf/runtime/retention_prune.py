"""Safe retention GC, log rotation, and project-scoped user_shared Codex rollout pruner.

Never deletes canonical stores, append-only event logs, audit-required sidecars,
active candidates, or active/recoverable workdirs. Only prunes items explicitly
classified as `status == "eligible"` by `build_retention_inventory`, rotates
oversized runtime logs cleanly, and optionally removes stale Codex rollout files
under `~/.codex/sessions` whose `session_meta.cwd` belongs strictly to this
project's `<state_dir>/workdirs` and is not referenced by any active binding.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.retention_inventory import build_retention_inventory


DEFAULT_LOG_MAX_BYTES = 10 * 1024 * 1024  # 10 MiB
_ROTATABLE_LOGS = ("logs/runtime.jsonl", "logs/web-api-timing.jsonl", "logs/watcher.log")


def _active_codex_session_ids(state_dir: Path, project_root: Path) -> set[str]:
    reg_path = state_dir / "role_sessions.yaml"
    active: set[str] = set()
    if reg_path.is_file():
        try:
            reg = RoleSessionRegistry(reg_path, project_root)
            for b in reg.task_stage_bindings().values():
                if not isinstance(b, dict):
                    continue
                if str(b.get("status") or "").lower() in {"active", "taken_over"}:
                    sid = str(b.get("provider_session_id") or b.get("session_id") or "").strip()
                    if sid:
                        active.add(sid)
            for inst, meta in reg.instance_meta().items():
                if isinstance(meta, dict):
                    st = str(meta.get("lifecycle_state") or "active").lower()
                    if st == "active":
                        sid = str(meta.get("provider_session_id") or reg.get(inst) or "").strip()
                        if sid:
                            active.add(sid)
        except Exception:
            pass
    term_path = state_dir / "terminal-resource-registry.v1.json"
    if term_path.is_file():
        try:
            data = json.loads(term_path.read_text(encoding="utf-8"))
            for item in data.get("sessions") or []:
                if isinstance(item, dict) and str(item.get("state") or "").lower() == "active":
                    for k in ("provider_session_id", "herdr_native_id"):
                        sid = str(item.get(k) or "").strip()
                        if sid:
                            active.add(sid)
        except Exception:
            pass
    return active


def _read_rollout_meta(path: Path) -> tuple[str, str]:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            for _ in range(5):
                line = handle.readline()
                if not line:
                    break
                obj = json.loads(line)
                if isinstance(obj, dict) and obj.get("type") == "session_meta":
                    payload = obj.get("payload") or {}
                    if isinstance(payload, dict):
                        return str(payload.get("id") or "").strip(), str(payload.get("cwd") or "").strip()
    except Exception:
        pass
    return "", ""


def _path_within(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except (OSError, ValueError):
        return False


def execute_retention_prune(
    state_dir: Path,
    *,
    project_root: Path | None = None,
    workdirs_root: Path | None = None,
    apply: bool = False,
    rotate_logs: bool = False,
    log_max_bytes: int = DEFAULT_LOG_MAX_BYTES,
    prune_user_shared_codex_days: float | None = None,
    codex_home: Path | None = None,
) -> dict[str, Any]:
    """Plan or apply safe cleanup of eligible projections, oversized logs, and stale project rollouts."""
    state_path = Path(state_dir).resolve()
    proj_path = Path(project_root).resolve() if project_root is not None else state_path.parent.resolve()
    inventory = build_retention_inventory(state_path, workdirs_root=workdirs_root)

    pruned_candidates: list[dict[str, Any]] = []
    reclaimed_bytes = 0
    for item in inventory.get("candidates") or []:
        if not isinstance(item, dict) or item.get("status") != "eligible":
            continue
        rel = str(item.get("path") or "").strip()
        if not rel or rel.endswith("/**"):
            continue
        target = (state_path / rel).resolve(strict=False)
        if not _path_within(target, state_path) or not target.exists():
            continue
        size = int(item.get("bytes") or 0)
        entry = {"path": rel, "bytes": size, "applied": False}
        if apply:
            try:
                if target.is_dir() and not target.is_symlink():
                    shutil.rmtree(target)
                else:
                    target.unlink(missing_ok=True)
                entry["applied"] = True
                reclaimed_bytes += size
            except OSError as exc:
                entry["error"] = str(exc)
        pruned_candidates.append(entry)

    rotated_logs: list[dict[str, Any]] = []
    if rotate_logs:
        for rel in _ROTATABLE_LOGS:
            log_path = state_path / rel
            if not log_path.is_file():
                continue
            size = log_path.stat().st_size
            if size < max(1, int(log_max_bytes)):
                continue
            backup = log_path.with_name(f"{log_path.name}.1")
            entry = {"path": rel, "bytes": size, "backup": backup.name, "applied": False}
            if apply:
                try:
                    shutil.copy2(log_path, backup)
                    log_path.write_text("", encoding="utf-8")
                    entry["applied"] = True
                except OSError as exc:
                    entry["error"] = str(exc)
            rotated_logs.append(entry)

    pruned_codex_rollouts: list[dict[str, Any]] = []
    if prune_user_shared_codex_days is not None:
        cutoff = time.time() - max(0.0, float(prune_user_shared_codex_days)) * 86400.0
        effective_codex_home = (
            Path(codex_home).expanduser().resolve()
            if codex_home is not None
            else Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")).expanduser().resolve()
        )
        sessions_root = effective_codex_home / "sessions"
        project_workdirs = Path(workdirs_root).resolve() if workdirs_root is not None else (state_path / "workdirs").resolve()
        active_sids = _active_codex_session_ids(state_path, proj_path)
        if sessions_root.is_dir():
            for rollout in sorted(sessions_root.rglob("rollout-*.jsonl")):
                if not rollout.is_file():
                    continue
                try:
                    st = rollout.stat()
                except OSError:
                    continue
                if st.st_mtime > cutoff:
                    continue
                sid, cwd_str = _read_rollout_meta(rollout)
                if not cwd_str or not _path_within(Path(cwd_str), project_workdirs):
                    continue
                if sid and sid in active_sids:
                    continue
                entry = {
                    "path": str(rollout),
                    "session_id": sid,
                    "cwd": cwd_str,
                    "bytes": st.st_size,
                    "applied": False,
                }
                if apply:
                    try:
                        rollout.unlink(missing_ok=True)
                        entry["applied"] = True
                        reclaimed_bytes += st.st_size
                    except OSError as exc:
                        entry["error"] = str(exc)
                pruned_codex_rollouts.append(entry)

    return {
        "schema_version": "runtime-retention-prune.v1",
        "mode": "apply" if apply else "dry-run",
        "state_dir": str(state_path),
        "inventory_status": inventory.get("status", "unknown"),
        "pruned_candidates": pruned_candidates,
        "rotated_logs": rotated_logs,
        "pruned_codex_rollouts": pruned_codex_rollouts,
        "reclaimed_bytes": reclaimed_bytes,
    }


__all__ = [
    "DEFAULT_LOG_MAX_BYTES",
    "execute_retention_prune",
]
