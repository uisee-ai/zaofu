"""Exclusive per-task takeover/handback write lease (Design 219 §4.6A).

Supports both local terminal takeover (``mode="local"``) and Agent-session
borrowing (``mode="main_bot"``). Fail-closed (409 conflict) on concurrent
takeover, mismatched token, or expired lease so background workers and
humans/Agent sessions never dual-write the same task branch/worktree.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from zf.core.events import EventWriter, ZfEvent
from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import locked_path


class TakeoverLeaseConflict(RuntimeError):
    """Raised when a lease cannot be acquired or handed back (HTTP 409)."""


def _lease_path(state_dir: Path, task_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in str(task_id))
    return Path(state_dir) / "locks" / "takeover-leases" / f"{safe}.json"


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _is_active(record: dict[str, Any] | None, *, now: datetime) -> bool:
    if not record or not record.get("active"):
        return False
    exp = _parse_iso(str(record.get("expires_at") or ""))
    return exp is not None and exp > now


def active_takeover_lease(
    state_dir: Path,
    task_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Return active non-expired write lease for ``task_id``, or None."""
    path = _lease_path(state_dir, task_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    clock = now or datetime.now(timezone.utc)
    return data if _is_active(data, now=clock) else None


def acquire_takeover_lease(
    state_dir: Path,
    *,
    task_id: str,
    holder: str,
    mode: str = "local",
    base_commit: str = "",
    branch: str = "",
    ttl_seconds: int = 7200,
    writer: EventWriter | None = None,
    causation_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Atomically acquire an exclusive write lease for ``task_id`` or fail-closed."""
    if mode not in {"local", "main_bot"}:
        raise ValueError(f"unsupported takeover mode: {mode!r}")
    path = _lease_path(state_dir, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    clock = now or datetime.now(timezone.utc)

    with locked_path(path):
        if path.exists():
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                existing = None
            if _is_active(existing, now=clock):
                raise TakeoverLeaseConflict(
                    f"task {task_id} already has active takeover lease held by "
                    f"{existing.get('holder')} (expires {existing.get('expires_at')})"
                )

        lease_id = f"lease-{uuid.uuid4().hex[:12]}"
        expires_at = (clock + timedelta(seconds=max(60, int(ttl_seconds)))).isoformat()
        suggested_branch = branch or f"fix/{task_id}"
        suggested_cmd = (
            f"git worktree add ../wt-{task_id} {suggested_branch}"
            if mode == "local"
            else ""
        )
        record = {
            "active": True,
            "task_id": task_id,
            "lease_id": lease_id,
            "holder": holder,
            "mode": mode,
            "base_commit": base_commit,
            "branch": suggested_branch,
            "worker_suspended": True,
            "suggested_worktree_command": suggested_cmd,
            "acquired_at": clock.isoformat(),
            "expires_at": expires_at,
        }
        atomic_write_text(path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")

    if writer is not None:
        writer.append(
            ZfEvent(
                type="task.takeover.acquired",
                origin="kernel",
                actor=holder,
                task_id=task_id,
                causation_id=causation_id,
                payload={
                    "task_id": task_id,
                    "lease_id": lease_id,
                    "holder": holder,
                    "mode": mode,
                    "base_commit": base_commit,
                    "worker_suspended": True,
                    "expires_at": expires_at,
                },
            )
        )
    return record


def handback_takeover_lease(
    state_dir: Path,
    *,
    task_id: str,
    lease_id: str,
    holder: str,
    base_commit: str,
    head_commit: str,
    pr_url: str = "",
    verification_note: str = "",
    project_root: Path | None = None,
    writer: EventWriter | None = None,
    causation_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate lease token & commit ancestry, release write lease, and return to Verify->Landing."""
    path = _lease_path(state_dir, task_id)
    clock = now or datetime.now(timezone.utc)

    with locked_path(path):
        if not path.exists():
            raise TakeoverLeaseConflict(f"no takeover lease exists for task {task_id}")
        existing = json.loads(path.read_text(encoding="utf-8"))
        if not _is_active(existing, now=clock):
            raise TakeoverLeaseConflict(f"takeover lease for task {task_id} is expired or inactive")
        if str(existing.get("lease_id") or "") != lease_id:
            raise TakeoverLeaseConflict("lease_id mismatch (fail-closed)")
        if holder and str(existing.get("holder") or "") != holder:
            raise TakeoverLeaseConflict("lease holder mismatch (fail-closed)")

        if project_root and base_commit and head_commit and base_commit != head_commit:
            anc = subprocess.run(
                ["git", "-C", str(project_root), "merge-base", "--is-ancestor", base_commit, head_commit],
                capture_output=True,
                text=True,
                check=False,
            )
            if anc.returncode != 0:
                raise TakeoverLeaseConflict(
                    f"head_commit {head_commit[:12]} is not a descendant of base_commit {base_commit[:12]}"
                )

        released = {
            **existing,
            "active": False,
            "handed_back_at": clock.isoformat(),
            "head_commit": head_commit,
            "pr_url": pr_url,
            "verification_note": verification_note,
            "next_stage": "verify_and_land",
        }
        atomic_write_text(path, json.dumps(released, ensure_ascii=False, indent=2) + "\n")

    if writer is not None:
        writer.append(
            ZfEvent(
                type="task.takeover.handed_back",
                origin="kernel",
                actor=holder or str(existing.get("holder") or "operator"),
                task_id=task_id,
                causation_id=causation_id,
                payload={
                    "task_id": task_id,
                    "lease_id": lease_id,
                    "base_commit": base_commit,
                    "head_commit": head_commit,
                    "pr_url": pr_url,
                    "verification_note": verification_note,
                    "human_takeover": True,
                    "next_stage": "verify_and_land",
                },
            )
        )
    return released


__all__ = [
    "TakeoverLeaseConflict",
    "acquire_takeover_lease",
    "active_takeover_lease",
    "handback_takeover_lease",
]
