"""Per-turn hidden Git ref checkpoints, safe dual-mode rewind, and workspace diff/file queries (ZF-SPEC-008 MB9)."""

from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from zf.web.agent_runtime_db import connect, dumps, loads, transaction, utc_now
from zf.web.agent_turn_contract import TURN_ACTIVE_STATES
from zf.web.main_bot_threads import _reset_native_sessions_for_thread

_CHECKPOINT_REF_PREFIX = "refs/zf-checkpoints"
_CAPTURE_TIMEOUT_S = 5.0
_MAX_DIFF_BYTES = 120_000
_MAX_FILE_PREVIEW_BYTES = 200_000


def _ensure_checkpoint_table(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS main_bot_checkpoint (
          checkpoint_id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          thread_id TEXT NOT NULL,
          turn_id TEXT NOT NULL,
          message_id TEXT NOT NULL DEFAULT '',
          prompt_preview TEXT NOT NULL DEFAULT '',
          git_ref TEXT NOT NULL DEFAULT '',
          tree_sha TEXT NOT NULL DEFAULT '',
          head_sha TEXT NOT NULL DEFAULT '',
          workdir TEXT NOT NULL DEFAULT '',
          files_json TEXT NOT NULL DEFAULT '[]',
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS main_bot_checkpoint_checkout (
          checkpoint_id TEXT PRIMARY KEY, checkout_id TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_main_bot_checkpoint_thread
          ON main_bot_checkpoint(project_id, thread_id, created_at);
        """
    )


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None, timeout: float = _CAPTURE_TIMEOUT_S) -> subprocess.CompletedProcess[str]:
    merged_env = dict(os.environ)
    if env:
        merged_env.update(env)
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        env=merged_env,
        check=False,
    )


def _slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "main")).strip("-")[:48] or "main"


def capture_turn_checkpoint(
    state_dir: Path,
    workdir: Path,
    *,
    project_id: str,
    thread_id: str,
    turn_id: str,
    message_id: str = "",
    prompt_preview: str = "",
    checkout_id: str = "",
) -> dict[str, Any] | None:
    """Capture workspace tree into a hidden Git ref without mutating user branches or index."""
    cwd = Path(workdir).resolve()
    if not cwd.is_dir():
        return None
    top = _git(cwd, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        return None
    head = _git(cwd, "rev-parse", "--verify", "HEAD")
    head_sha = head.stdout.strip() if head.returncode == 0 else ""

    checkpoint_id = f"chk_{uuid.uuid4().hex[:12]}"
    git_ref = f"{_CHECKPOINT_REF_PREFIX}/{_slug(thread_id)}/{_slug(turn_id or checkpoint_id)}"
    tree_sha = ""
    changed_files: list[str] = []

    status = _git(cwd, "status", "--porcelain")
    if status.returncode == 0:
        for line in status.stdout.splitlines():
            if len(line) >= 4:
                changed_files.append(line[3:].strip())

    # Use a temporary index file so the user's real Git index is never touched.
    with tempfile.TemporaryDirectory(prefix="zf-chk-idx-") as tmp:
        tmp_index = str(Path(tmp) / "index")
        env = {"GIT_INDEX_FILE": tmp_index}
        if head_sha:
            _git(cwd, "read-tree", head_sha, env=env)
        add = _git(cwd, "add", "-A", env=env)
        if add.returncode == 0:
            wt = _git(cwd, "write-tree", env=env)
            if wt.returncode == 0:
                tree_sha = wt.stdout.strip()
        if tree_sha:
            _git(cwd, "update-ref", git_ref, tree_sha)

    if not tree_sha:
        return None
    now = utc_now()
    with transaction(state_dir) as conn:
        _ensure_checkpoint_table(conn)
        conn.execute(
            """
            INSERT INTO main_bot_checkpoint (
              checkpoint_id, project_id, thread_id, turn_id, message_id, prompt_preview,
              git_ref, tree_sha, head_sha, workdir, files_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                checkpoint_id,
                project_id,
                thread_id,
                turn_id,
                message_id,
                str(prompt_preview or "")[:240],
                git_ref,
                tree_sha,
                head_sha,
                str(cwd),
                dumps(changed_files[:100]),
                now,
            ),
        )
        if checkout_id:
            conn.execute("INSERT INTO main_bot_checkpoint_checkout VALUES (?, ?)", (checkpoint_id, checkout_id))
    return {
        "checkpoint_id": checkpoint_id,
        "thread_id": thread_id,
        "turn_id": turn_id,
        "message_id": message_id,
        "prompt_preview": str(prompt_preview or "")[:240],
        "git_ref": git_ref,
        "tree_sha": tree_sha,
        "head_sha": head_sha,
        "workdir": str(cwd),
        "files": changed_files[:100],
        "created_at": now,
    }


def list_thread_checkpoints(state_dir: Path, *, project_id: str, thread_id: str, limit: int = 40) -> list[dict[str, Any]]:
    conn = connect(state_dir)
    try:
        _ensure_checkpoint_table(conn)
        rows = conn.execute(
            """
            SELECT * FROM main_bot_checkpoint
            WHERE project_id = ? AND thread_id = ?
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (project_id, thread_id, max(1, min(int(limit), 200))),
        ).fetchall()
        return [
            {
                "checkpoint_id": str(r["checkpoint_id"]),
                "thread_id": str(r["thread_id"]),
                "turn_id": str(r["turn_id"]),
                "message_id": str(r["message_id"]),
                "prompt_preview": str(r["prompt_preview"]),
                "git_ref": str(r["git_ref"]),
                "tree_sha": str(r["tree_sha"]),
                "head_sha": str(r["head_sha"]),
                "workdir": str(r["workdir"]),
                "files": loads(r["files_json"], []),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]
    finally:
        conn.close()


def rewind_to_checkpoint(
    state_dir: Path,
    project_root: Path,
    *,
    project_id: str,
    thread_id: str,
    checkpoint_id: str,
    restore_files: bool = False,
    checkout_id: str = "",
) -> dict[str, Any]:
    """Safely rewind conversation and optionally restore workspace files from a hidden Git ref."""
    conn = connect(state_dir)
    try:
        _ensure_checkpoint_table(conn)
        row = conn.execute(
            "SELECT * FROM main_bot_checkpoint WHERE checkpoint_id = ? AND project_id = ? AND thread_id = ?",
            (checkpoint_id, project_id, thread_id),
        ).fetchone()
        if row is None:
            raise KeyError(f"checkpoint not found: {checkpoint_id}")
        if restore_files:
            from zf.web.chat_checkout import resolve_checkout, CheckoutError

            binding = conn.execute("SELECT checkout_id FROM main_bot_checkpoint_checkout WHERE checkpoint_id = ?",
                                   (checkpoint_id,)).fetchone()
            try:
                target = resolve_checkout(project_root, checkout_id)
            except CheckoutError as exc:
                raise RuntimeError(str(exc)) from exc
            if ((binding and binding["checkout_id"] != checkout_id)
                    or target.resolve() != Path(row["workdir"] or project_root).resolve()):
                raise RuntimeError("Select the checkpoint's original worktree and branch to restore its files.")
        # Check restore isolation fence: refuse file restore if any other thread has an active turn!
        placeholders = ",".join("?" for _ in TURN_ACTIVE_STATES)
        active_other = conn.execute(
            f"SELECT thread_id FROM webchat_turn WHERE project_id = ? AND thread_id != ? AND state IN ({placeholders}) LIMIT 1",
            [project_id, thread_id, *sorted(TURN_ACTIVE_STATES)],
        ).fetchone()
    finally:
        conn.close()

    if restore_files and active_other is not None:
        raise RuntimeError(
            f"workspace file rewind blocked: another active thread ({active_other['thread_id']}) shares this workspace"
        )

    files_restored = False
    if restore_files:
        tree_sha = str(row["tree_sha"] or "").strip()
        workdir = Path(str(row["workdir"] or project_root)).resolve()
        if not tree_sha:
            raise RuntimeError("checkpoint has no recorded git tree snapshot")
        with tempfile.TemporaryDirectory(prefix="zf-rew-idx-") as tmp:
            env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
            read_res = _git(workdir, "read-tree", tree_sha, env=env)
            if read_res.returncode != 0:
                raise RuntimeError(f"checkpoint tree unavailable: {read_res.stderr.strip()[:200]}")
            co = _git(workdir, "checkout-index", "-a", "-f", env=env)
            if co.returncode != 0:
                raise RuntimeError(f"failed to restore files: {co.stderr.strip()[:200]}")
        files_restored = True

    # Hide messages created at/after the checkpoint timestamp so the user can edit & re-send cleanly.
    created_at = str(row["created_at"])
    hidden_count = 0
    with transaction(state_dir) as conn:
        cur = conn.execute(
            "UPDATE webchat_message SET hidden = 1 WHERE project_id = ? AND thread_id = ? AND created_at >= ?",
            (project_id, thread_id, created_at),
        )
        hidden_count = int(cur.rowcount or 0)

    reset_backends = _reset_native_sessions_for_thread(state_dir, project_root, thread_id=thread_id)
    return {
        "ok": True,
        "checkpoint_id": checkpoint_id,
        "thread_id": thread_id,
        "restore_files": restore_files,
        "files_restored": files_restored,
        "hidden_messages": hidden_count,
        "reset_backends": reset_backends,
        "restored_prompt": str(row["prompt_preview"] or ""),
    }


def workspace_git_diff(project_root: Path, *, base_ref: str = "", exclude_prefixes: tuple[str, ...] = (".zf/",)) -> dict[str, Any]:
    """Return structured branch status, per-file +/- counts, and bounded unified diff."""
    cwd = Path(project_root).resolve()
    branch_res = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ""
    head_res = _git(cwd, "rev-parse", "--short", "HEAD")
    head_short = head_res.stdout.strip() if head_res.returncode == 0 else ""

    files: list[dict[str, Any]] = []
    numstat_args = ["diff", "--numstat", base_ref] if base_ref else ["diff", "--numstat", "HEAD"]
    ns = _git(cwd, *numstat_args)
    stat_map: dict[str, tuple[int, int]] = {}
    if ns.returncode == 0:
        for line in ns.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) == 3:
                adds = int(parts[0]) if parts[0].isdigit() else 0
                dels = int(parts[1]) if parts[1].isdigit() else 0
                stat_map[parts[2].strip()] = (adds, dels)

    porcelain = _git(cwd, "status", "--porcelain")
    seen: set[str] = set()
    if porcelain.returncode == 0:
        for line in porcelain.stdout.splitlines():
            if len(line) < 4:
                continue
            code = line[:2].strip() or "M"
            fpath = line[3:].strip()
            if any(fpath == p.rstrip("/") or fpath.startswith(p) for p in exclude_prefixes):
                continue
            seen.add(fpath)
            adds, dels = stat_map.get(fpath, (0, 0))
            files.append({"path": fpath, "status": code, "additions": adds, "deletions": dels})
    for fpath, (adds, dels) in stat_map.items():
        if fpath not in seen:
            files.append({"path": fpath, "status": "M", "additions": adds, "deletions": dels})

    diff_args = ["diff", "--no-color", base_ref] if base_ref else ["diff", "--no-color", "HEAD"]
    diff_res = _git(cwd, *diff_args, timeout=8.0)
    raw_diff = diff_res.stdout if diff_res.returncode == 0 else ""
    truncated = len(raw_diff.encode("utf-8", errors="ignore")) > _MAX_DIFF_BYTES
    if truncated:
        raw_diff = raw_diff[:_MAX_DIFF_BYTES] + "\n... [diff truncated]\n"

    total_add = sum(int(f["additions"]) for f in files)
    total_del = sum(int(f["deletions"]) for f in files)
    return {
        "branch": branch,
        "head": head_short,
        "base_ref": base_ref or "HEAD",
        "files": files[:200],
        "file_count": len(files),
        "additions": total_add,
        "deletions": total_del,
        "diff": raw_diff,
        "truncated": truncated,
    }


def list_workspace_files(project_root: Path, *, query: str = "", limit: int = 80) -> list[dict[str, Any]]:
    """Fast file listing for `@file` autocomplete and Right File Explorer (respects .gitignore)."""
    cwd = Path(project_root).resolve()
    res = _git(cwd, "ls-files", "--cached", "--others", "--exclude-standard", timeout=5.0)
    if res.returncode == 0:
        candidates = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    else:
        candidates = []
        for p in cwd.rglob("*"):
            if any(part.startswith(".") or part in {"node_modules", "__pycache__", "dist"} for part in p.relative_to(cwd).parts):
                continue
            if p.is_file():
                candidates.append(str(p.relative_to(cwd)))
            if len(candidates) >= 2000:
                break
    needle = str(query or "").strip().lower()
    if needle:
        scored = [
            (0 if Path(c).name.lower().startswith(needle) else (1 if needle in Path(c).name.lower() else 2), len(c), c)
            for c in candidates
            if needle in c.lower()
        ]
        scored.sort()
        matched = [item[2] for item in scored[:limit]]
    else:
        matched = candidates[:limit]
    return [{"path": m, "name": Path(m).name} for m in matched]


def read_workspace_file(project_root: Path, relative_path: str) -> dict[str, Any]:
    """Safely read a workspace file inside project_root for Right File Surface preview."""
    root = Path(project_root).resolve()
    candidate = (root / str(relative_path or "").lstrip("/")).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise FileNotFoundError(f"workspace file not found: {relative_path}")
    raw = candidate.read_bytes()
    truncated = len(raw) > _MAX_FILE_PREVIEW_BYTES
    text = raw[:_MAX_FILE_PREVIEW_BYTES].decode("utf-8", errors="replace")
    return {
        "path": str(candidate.relative_to(root)),
        "size_bytes": len(raw),
        "truncated": truncated,
        "content": text,
        "line_count": text.count("\n") + (1 if text else 0),
    }


__all__ = [
    "capture_turn_checkpoint",
    "list_thread_checkpoints",
    "list_workspace_files",
    "read_workspace_file",
    "rewind_to_checkpoint",
    "workspace_git_diff",
]
