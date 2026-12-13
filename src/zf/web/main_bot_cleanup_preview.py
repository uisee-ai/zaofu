"""Read-only worktree inventory. No cleanup, stop, stale lease removal or branch changes."""

from __future__ import annotations

import fcntl
import hashlib
import json
import re
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from typing import Any

from zf.core.events.factory import event_log_from_project
from zf.core.state.task_attempts import TaskAttemptStore, _current_rows
from zf.core.task.store import TaskStore
from zf.runtime.environment_exec import resource_holders
from zf.runtime.environment_usage import environment_lock_path
from zf.runtime.workflow_operation import TERMINAL_OPERATION_STATUSES, reduce_workflow_operations
from zf.runtime.workspace_retention import workspace_retention_reason
from zf.runtime.worktree_cleanup import prove_branch_merged
from zf.web.agent_runtime_db import database_path, loads
from zf.web.agent_turn_contract import TURN_ACTIVE_STATES, TURN_CLAIMABLE_STATES
from zf.web.chat_checkout import checkout_catalog, resolve_checkout
from zf.web.main_bot_checkpoint_git import git_output
from zf.web.terminal_registry import TerminalRegistry

_UNCERTAIN = (OSError, ValueError, TypeError, RuntimeError, KeyError, AttributeError,
              sqlite3.Error, subprocess.SubprocessError)


def _processes(cwd: Path) -> list[str]:
    lock = environment_lock_path(cwd)
    if lock.exists():
        if lock.is_symlink() or not lock.is_file():
            raise ValueError("Unknown lock identity")
        with lock.open("rb") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return ["environment lock"]
    # Registered holder reconciliation can unlink stale receipts. Never reconcile during preview.
    if any(Path(str(lock) + ".holders").glob("*.json")):
        return ["provider lease"]
    if Path("/proc/self/stat").exists():
        holders = resource_holders({"workspace": str(cwd), "bindings": {}, "locks": []})
        return [f"PID {p['pid']}" for p in holders]
    result = subprocess.run(["lsof", "-nP", "-Fp", "+D", str(cwd)], capture_output=True, text=True,
                            timeout=8, check=False)
    pids = re.findall(r"^p(\d+)$", result.stdout, re.M)
    if result.stderr or result.returncode not in (0, 1) or (not result.returncode and not pids):
        raise RuntimeError("Cannot verify occupancy")
    return [f"PID {pid}" for pid in pids]


def _owners(ctx: Any, project_id: str, by_id: dict[str, str]) -> dict[str, list[str]]:
    root, state = ctx.project_root.resolve(), ctx.state_dir
    by_path: dict[str, list[str]] = {path: [] for path in by_id.values()}

    def record(path: str, label: str) -> None:
        canonical = str((root / path).resolve()) if path else ""
        if canonical not in by_path:
            raise ValueError("Unknown owner")
        by_path[canonical].append(label)

    events = event_log_from_project(state, config=ctx.config).read_all()
    dispatches = {}
    syncs = {}
    for event in events:
        if event.type == "event.malformed":
            raise ValueError("Incomplete event history")
        if event.origin != "kernel":
            continue
        key = (event.task_id, event.payload.get("dispatch_id"))
        if event.type == "workdir.writer_synced":
            syncs[key] = event.payload
        if event.type == "task.dispatched":
            binding = event.payload
            sync = syncs.get(key) or {}
            dispatches[key] = binding.get("workdir") or (
                sync.get("project_path") if sync.get("instance_id") == binding.get("assignee") else ""
            )
    inventory = state / "kanban.json"
    raw = json.loads(inventory.read_text())
    if (not isinstance(raw, list)
            or any(not isinstance(task, dict) or not task.get("id") or not task.get("status") for task in raw)):
        raise ValueError("Unknown task state")
    for task in TaskStore(inventory).list_all():
        if task.status in {"done", "cancelled"}:
            continue
        if not task.active_dispatch_id and task.status != "in_progress" and not task.assigned_to:
            continue
        record(dispatches.get((task.id, task.active_dispatch_id)) or "", f"{task.id} {task.assigned_to or ''}")
    # Use the atomic on-disk snapshots. Locking accessors can create lock files on a cold project.
    attempts = TaskAttemptStore(state / "task_attempts.json")
    for attempt in _current_rows(attempts._load_unlocked()):
        if attempt.get("status") in {"prepared", "delivering", "sent"}:
            key = (attempt["task_id"], attempt["dispatch_id"])
            record(dispatches.get(key) or "", str(attempt["attempt_id"]))
    for operation in reduce_workflow_operations(events).values():
        if operation["status"] not in TERMINAL_OPERATION_STATUSES:
            key = (operation["task_id"], operation["dispatch_id"])
            record(dispatches.get(key) or "", operation["operation_id"])
    registry = TerminalRegistry(state, project_id=project_id, project_root=root)
    for session in registry._read_unlocked()["sessions"]:
        if session["state"] == "active":
            record(session["project_root"], "terminal")
    db = database_path(state)
    if db.exists():
        # SQLite can create -wal/-shm during an ordinary read-only open. A dormant database
        # needs no WAL recovery. With a pending WAL, require its existing shared index.
        wal = Path(str(db) + "-wal")
        pending = wal.exists() and wal.stat().st_size > 0
        if pending and not Path(str(db) + "-shm").is_file():
            raise ValueError("Cannot inspect pending transactions without changing the database")
        uri = db.as_uri() + ("?mode=ro" if pending else "?mode=ro&immutable=1")
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as conn:
            for tid, raw, status in conn.execute("SELECT thread_id, request_json, state FROM webchat_turn"):
                if status in TURN_ACTIVE_STATES | TURN_CLAIMABLE_STATES:
                    key = loads(raw, {})["payload"]["checkout_id"]
                    record(by_id.get(key, ""), tid)
    return by_path


def _merged(root: Path, source: str, target: str) -> bool:
    return bool(target and source and prove_branch_merged(
        root, branch=source, target_branch=target, allow_squash_rebase_proof=False,
    ).merged)


def _archive(root: Path, tree: dict, target: str) -> str:
    """Require a manifest for this exact checkout, branch and HEAD, and check every file digest."""
    archive = root / "reports/worktree-archives"
    if archive != archive.resolve() or not archive.is_dir():
        return ""
    for batch in archive.iterdir():
        if batch.is_symlink() or not batch.is_dir():
            continue
        path = batch / "manifest.json"
        try:
            if path != path.resolve() or not path.is_file() or path.stat().st_size > 1_048_576:
                continue
            body = json.loads(path.read_text())
            if (body["source_worktree"] != tree["path"] or body["source_head"] != tree["head"]
                    or body["branch"] != tree["branch"] or not isinstance(body["files"], list)):
                continue
            merge = body["merge_sha"]
            if (not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", merge)
                    or not _merged(root, tree["head"], merge) or not _merged(root, merge, target)):
                continue
            recorded = set()
            for item in body["files"]:
                file = path.parent / item["path"]
                if (not file.is_relative_to(path.parent) or file != file.resolve()
                        or not file.is_file() or file in recorded or file == path):
                    raise ValueError("Unsafe or duplicate archive path")
                with file.open("rb") as stream:
                    actual = hashlib.file_digest(stream, "sha256").hexdigest()
                if item["sha256"].removeprefix("sha256:") != actual:
                    raise ValueError("Archive file changed")
                recorded.add(file)
            if any(p.is_symlink() or p.is_file() and p != path and p not in recorded
                   for p in path.parent.rglob("*")):
                continue
            return str(path.relative_to(root))
        except _UNCERTAIN:
            continue
    return ""


def cleanup_preview(ctx: Any, project_id: str) -> dict:
    root = ctx.project_root.resolve()
    try:
        trees = checkout_catalog(root)["worktrees"]
        records = git_output(root, "worktree", "list", "--porcelain", "-z").split("\0\0")
        locked = {r.split("\0")[0].removeprefix("worktree ") for r in records if "\0locked" in r}
    except _UNCERTAIN:
        return {"worktrees": [], "unavailable": True}
    if not trees:
        return {"worktrees": [], "unavailable": True}
    config = getattr(getattr(ctx.config, "runtime", None), "git", None)
    branch = getattr(config, "ship_target_branch", "") or trees[0]["branch"]
    try:
        target = git_output(root, "rev-parse", "--verify", f"refs/heads/{branch}")
    except RuntimeError:
        target = ""
    try:
        owners = _owners(ctx, project_id, {t["id"]: t["path"] for t in trees})
    except _UNCERTAIN:
        owners = {}
    for index, tree in enumerate(trees):
        reasons = []
        path = tree["path"]
        tree.update(reasons=reasons, changes=[], owners=owners.get(path, []), processes=[],
                    merged=False, archive="", candidate=False)
        if index == 0 or path == str(root) or tree["branch"] == branch:
            reasons.append("protected")
        if path in locked:
            reasons.append("locked")
        if not tree["branch"] or not tree["head"]:
            reasons.append("identity")
        if path not in owners:
            reasons.append("occupancy")
        elif owners[path]:
            reasons.append("active")
        try:
            cwd = resolve_checkout(root, tree["id"], expected_head=tree["head"])
            if git_output(cwd, "rev-parse", "--show-toplevel") != path:
                reasons.append("identity")
                continue
            tree["merged"] = _merged(root, tree["head"], target)
            if not tree["merged"]:
                reasons.append("unmerged")
            if "protected" in reasons:
                continue
            changes = git_output(cwd, "status", "--porcelain=v1", "-z", "--no-renames",
                                 "--untracked-files=all", "--ignore-submodules=none")
            if changes:
                reasons.append("changes")
                tree["changes"] = list(filter(None, changes.split("\0")))[:100]
            if workspace_retention_reason(cwd):
                reasons.append("ignored")
            tree["archive"] = _archive(root, tree, target)
            if not tree["archive"]:
                reasons.append("archive")
            tree["processes"] = _processes(cwd)
            if tree["processes"]:
                reasons.append("processes")
        except _UNCERTAIN:
            reasons.append("unavailable")
        tree["candidate"] = not reasons
    return {"worktrees": trees, "target_branch": branch, "target_head": target}
