"""Per-turn hidden Git ref checkpoints, safe dual-mode rewind, and workspace diff/file queries (ZF-SPEC-008 MB9)."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import subprocess
import uuid
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from zf.core.state.locks import FileLock
from zf.runtime.environment_usage import environment_lock_path
from zf.web.agent_runtime_db import connect, database_path, digest_json, dumps, loads, transaction, utc_now
from zf.web.agent_turn_contract import TURN_ACTIVE_STATES
from zf.web.chat_checkout import CheckoutError, checkout_catalog, resolve_checkout
from zf.web.main_bot_checkpoint_git import (
    capture_workspace_tree,
    changed_paths,
    file_plan,
    git_output,
    preview_workspace_tree,
    restore_paths,
)
from zf.web.main_bot_threads import _reset_native_sessions_for_thread
from zf.web.main_bot_file_preview import (
    HTML, MAX_MEDIA, MEDIA, PreviewFiles, current_bytes, media_url, output_files,
)
from zf.web.terminal_registry import TerminalRegistry

_CHECKPOINT_REF_PREFIX = "refs/zf-checkpoints"
_CAPTURE_TIMEOUT_S = 5.0
_MAX_DIFF_BYTES = 120_000
_MAX_FILE_PREVIEW_BYTES = 200_000


def _ensure_checkpoint_table(conn: sqlite3.Connection) -> None:
    # executescript implicitly commits the caller's write transaction.
    conn.execute("""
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
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS main_bot_checkpoint_checkout (
          checkpoint_id TEXT PRIMARY KEY, checkout_id TEXT NOT NULL
        )""")
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_main_bot_checkpoint_thread
          ON main_bot_checkpoint(project_id, thread_id, created_at)
        """)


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
    checkpoint_id = f"chk_{uuid.uuid4().hex[:12]}"
    git_ref = f"{_CHECKPOINT_REF_PREFIX}/{_slug(thread_id)}/{_slug(turn_id)}-{checkpoint_id}"
    try:
        catalog = checkout_catalog(cwd)
        selected = next((row for row in catalog["worktrees"] if row["id"] == catalog["default_id"]), None)
        if not selected or (checkout_id and selected["id"] != checkout_id):
            return None
        checkout_id = selected["id"]
        head_sha = selected["head"]
        tree_sha = capture_workspace_tree(state_dir, cwd)
        changed_files = sorted(changed_paths(state_dir, cwd, head_sha, tree_sha))
        if resolve_checkout(cwd, checkout_id, expected_head=head_sha) != cwd:
            return None
        git_output(cwd, "update-ref", git_ref, tree_sha)
    except (CheckoutError, RuntimeError):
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
        conn.execute("INSERT INTO main_bot_checkpoint_checkout VALUES (?, ?)", (checkpoint_id, checkout_id))
    return {
        "checkpoint_id": checkpoint_id,
        "project_id": project_id,
        "checkout_id": checkout_id,
        "branch": selected["branch"],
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
            SELECT * FROM main_bot_checkpoint LEFT JOIN main_bot_checkpoint_checkout USING(checkpoint_id)
            WHERE project_id = ? AND thread_id = ?
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (project_id, thread_id, max(1, min(int(limit), 200))),
        ).fetchall()
        return [
            {
                "checkpoint_id": str(r["checkpoint_id"]),
                "project_id": str(r["project_id"]),
                "checkout_id": str(r["checkout_id"] or ""),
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


def _check_writers(
    conn: sqlite3.Connection, state_dir: Path, root: Path, row: sqlite3.Row, target: Path, trees: list[dict],
    *, locks: ExitStack | None,
) -> None:
    # All project aliases use this project's runtime DB. Check every active writer,
    # including the thread being rewound. Never infer identity from a thread name.
    placeholders = ",".join("?" for _ in TURN_ACTIVE_STATES)
    active = conn.execute(
        f"""
        SELECT t.thread_id, t.request_json, t.permission_profile, c.workdir, b.checkout_id
        FROM webchat_turn t
        LEFT JOIN main_bot_checkpoint c ON c.project_id=t.project_id AND c.thread_id=t.thread_id
            AND c.turn_id=t.turn_id AND c.message_id=t.input_message_id AND c.message_id!=''
        LEFT JOIN main_bot_checkpoint_checkout b USING(checkpoint_id)
        WHERE t.state IN ({placeholders})
        """, sorted(TURN_ACTIVE_STATES),
    )
    for turn in active:
        if turn["thread_id"] == row["thread_id"]:
            raise RuntimeError("Wait for the active turn in this thread to finish.")
        if turn["permission_profile"] == "read_only":
            continue
        request = loads(turn["request_json"], {})
        payload = request.get("payload") if isinstance(request, dict) else None
        if not isinstance(payload, dict) or payload.get("scope", "project") != "project":
            raise RuntimeError("Cannot verify the active writer's worktree.")
        selected = payload.get("checkout_id")
        if not selected and turn["workdir"] == str(root) and request.get("project_root") == str(root):
            selected = turn["checkout_id"]
        if not selected or (turn["checkout_id"] and turn["checkout_id"] != selected):
            raise RuntimeError("Cannot verify the active writer's worktree.")
        active_path = resolve_checkout(root, selected)
        if active_path == target or (turn["workdir"] and turn["workdir"] != str(active_path)):
            raise RuntimeError("An active writer shares this workspace or its worktree changed.")

    registry = TerminalRegistry(state_dir, project_id=row["project_id"], project_root=root)
    if locks is not None:
        registry_state = locks.enter_context(registry.locked_snapshot(timeout_seconds=0))
    elif registry.path.exists():
        registry_state = registry.read()
    else:
        return
    known = {tree["path"]: tree["id"] for tree in trees}
    for session in registry_state["sessions"]:
        if not isinstance(session, dict) or not session.get("state"):
            raise RuntimeError("Cannot verify terminal worktree identity.")
        if session["state"] != "active":
            continue
        key = known.get(str(session.get("project_root") or ""))
        if not key or resolve_checkout(root, key) == target:
            raise RuntimeError("An active terminal uses this workspace or its worktree is unknown.")


def _rewind_plan(
    conn: sqlite3.Connection, state_dir: Path, root: Path, row: sqlite3.Row, checkout_id: str, boundary: str,
    *, locks: ExitStack | None,
) -> dict[str, Any]:
    try:
        catalog = checkout_catalog(root)
        selected_id = checkout_id or catalog["default_id"]
        if (not selected_id or row["checkout_id"] != selected_id or not row["head_sha"]
                or not row["workdir"] or not row["tree_sha"]):
            raise RuntimeError("Select the checkpoint's original worktree and branch to restore its files.")
        target = resolve_checkout(root, selected_id, expected_head=row["head_sha"])
        if str(target) != row["workdir"]:
            raise RuntimeError("The original worktree is unavailable.")
        if locks is not None:
            # Services and independent checks hold a shared lease on this exact
            # worktree. Do not lock dependencies shared with other checkouts.
            try:
                locks.enter_context(FileLock(environment_lock_path(target), timeout_seconds=0))
            except TimeoutError as exc:
                raise RuntimeError("The worktree is in use. Stop its service or wait for checks to finish.") from exc
        _check_writers(conn, state_dir, root, row, target, catalog["worktrees"], locks=locks)
        if (not row["git_ref"].startswith(_CHECKPOINT_REF_PREFIX + "/")
                or git_output(target, "rev-parse", "--verify", row["git_ref"]) != row["tree_sha"]):
            raise RuntimeError("The checkpoint snapshot has changed.")
        files = file_plan(state_dir, target, row["tree_sha"])
        branch = git_output(target, "rev-parse", "--abbrev-ref", "HEAD")
        if resolve_checkout(root, selected_id, expected_head=row["head_sha"]) != target:
            raise RuntimeError("The worktree changed during preview.")
    except (OSError, ValueError) as exc:
        raise RuntimeError("Cannot verify the original branch or active worktree. Refresh and try again.") from exc
    visible = conn.execute(
        "SELECT message_id FROM webchat_message WHERE project_id=? AND thread_id=? AND created_at>=? "
        "AND hidden=0 ORDER BY created_at, message_id",
        (row["project_id"], row["thread_id"], boundary),
    ).fetchall()
    return {
        "checkpoint_id": row["checkpoint_id"],
        "checkout_id": selected_id,
        "branch": branch,
        "head_sha": row["head_sha"],
        "messages": len(visible),
        "preview_version": digest_json([dict(row), files, [m["message_id"] for m in visible]]),
        **files,
    }


def rewind_to_checkpoint(
    state_dir: Path,
    project_root: Path,
    *,
    project_id: str,
    thread_id: str,
    checkpoint_id: str,
    restore_files: bool = False,
    checkout_id: str = "",
    preview_only: bool = False,
    preview_version: str = "",
) -> dict[str, Any]:
    """Check, then apply a versioned preview under the same lock used to claim turns."""
    with ExitStack() as stack:
        if preview_only:
            path = database_path(state_dir).resolve()
            if not path.is_file():
                raise KeyError(checkpoint_id)
            conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            stack.callback(conn.close)
            conn.execute("BEGIN")
        else:
            conn = stack.enter_context(transaction(state_dir))
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_checkpoint'").fetchone():
            raise KeyError(checkpoint_id)
        row = conn.execute(
            "SELECT * FROM main_bot_checkpoint LEFT JOIN main_bot_checkpoint_checkout USING(checkpoint_id) "
            "WHERE checkpoint_id = ? AND project_id = ? AND thread_id = ?",
            (checkpoint_id, project_id, thread_id),
        ).fetchone()
        if row is None:
            raise KeyError(checkpoint_id)
        # The user message is persisted before automatic capture. Manual snapshots
        # have no bound message and use the capture timestamp as their boundary.
        message = conn.execute(
            "SELECT created_at FROM webchat_message WHERE project_id=? AND thread_id=? AND message_id=?",
            (project_id, thread_id, row["message_id"]),
        ).fetchone()
        boundary = message["created_at"] if message else row["created_at"]
        if restore_files or preview_only:
            plan = _rewind_plan(
                conn, state_dir, project_root.resolve(), row, checkout_id, boundary,
                locks=None if preview_only else stack,
            )
            if preview_only:
                return plan
            if not preview_version or preview_version != plan["preview_version"]:
                raise RuntimeError("The worktree or conversation changed. Refresh the file preview before restoring.")
            restore_paths(Path(row["workdir"]), row["tree_sha"], plan["overwrite"])
        elif conn.execute(
            "SELECT 1 FROM webchat_turn WHERE thread_id=? AND state IN ("
            + ",".join("?" for _ in TURN_ACTIVE_STATES) + ")",
            [thread_id, *sorted(TURN_ACTIVE_STATES)],
        ).fetchone():
            raise RuntimeError("Wait for the active turn in this thread to finish.")

        cur = conn.execute(
            "UPDATE webchat_message SET hidden=1 WHERE project_id=? AND thread_id=? AND created_at>=? AND hidden=0",
            (project_id, thread_id, boundary),
        )
        hidden_count = int(cur.rowcount or 0)
        reset_backends = _reset_native_sessions_for_thread(state_dir, project_root, thread_id=thread_id)
    return {
        "ok": True,
        "checkpoint_id": checkpoint_id,
        "thread_id": thread_id,
        "restore_files": restore_files,
        "files_restored": restore_files,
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


def list_workspace_files(
    project_root: Path, *, query: str = "", limit: int = 80, state_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Include bounded renderable build outputs alongside the Git file set."""
    cwd = Path(project_root).resolve()
    state = state_dir.resolve() if state_dir else None
    excluded = state if state and state.is_relative_to(cwd) else None
    if excluded == cwd:
        return []
    paths = ["--", "."]
    if excluded:
        paths.append(":(exclude,literal)" + excluded.relative_to(cwd).as_posix())
    res = _git(cwd, "ls-files", "-z", "--cached", "--others", "--exclude-standard", *paths, timeout=5.0)
    if res.returncode == 0:
        candidates = [name for name in res.stdout.split("\0") if name]
    else:
        candidates = []
        for p in cwd.rglob("*"):
            if excluded and p.is_relative_to(excluded):
                continue
            if any(part.startswith(".") or part in {"node_modules", "__pycache__", "dist"} for part in p.relative_to(cwd).parts):
                continue
            if p.is_file():
                candidates.append(str(p.relative_to(cwd)))
            if len(candidates) >= 2000:
                break
    candidates = list(dict.fromkeys([*sorted(output_files(cwd, state)), *candidates]))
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


def read_workspace_file(project_root: Path, relative_path: str, *, state_dir: Path | None = None) -> dict[str, Any]:
    """Safely read a workspace file inside project_root for Right File Surface preview."""
    root = Path(project_root).resolve()
    candidate = (root / str(relative_path or "").lstrip("/")).resolve()
    state = state_dir.resolve() if state_dir else None
    if (not candidate.is_relative_to(root) or not candidate.is_file()
            or (state and state.is_relative_to(root) and candidate.is_relative_to(state))
            or ".git" in candidate.relative_to(root).parts):
        raise FileNotFoundError(f"workspace file not found: {relative_path}")
    path = candidate.relative_to(root).as_posix()
    if path.lower().endswith(HTML + MEDIA) or relative_path.lower().endswith(HTML + MEDIA):
        media = path.lower().endswith(MEDIA)
        try:
            raw, size = current_bytes(root, state, relative_path, MAX_MEDIA if media else _MAX_FILE_PREVIEW_BYTES)
        except (ValueError, OSError) as exc:
            raise FileNotFoundError("Preview file unavailable") from exc
        if media:
            try:
                preview = {"media": media_url(path, raw)}
            except ValueError:
                preview = {"error": "media"}
            return {"path": path, "size_bytes": size, "content": "", "truncated": size > MAX_MEDIA,
                    "line_count": 0, "preview": preview}
    else:
        with candidate.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            raw = stream.read(_MAX_FILE_PREVIEW_BYTES + 1)
    truncated = len(raw) > _MAX_FILE_PREVIEW_BYTES
    text = raw[:_MAX_FILE_PREVIEW_BYTES].decode("utf-8", errors="replace")
    # Bind the exact bytes even on HTTP workbenches that lack Web Crypto.
    versions = []
    if not truncated and candidate.suffix.lower() in (".htm", ".html") and text.encode() == raw:
        obj = f"blob {len(raw)}\0".encode() + raw
        versions = [hashlib.sha1(obj, usedforsecurity=False).hexdigest(), hashlib.sha256(obj).hexdigest()]
    page = PreviewFiles(root, state).page(path, text) if versions else {}
    return {
        **({"preview": page} if page else {}),
        "preview_blobs": versions,
        "path": str(candidate.relative_to(root)),
        "size_bytes": size,
        "truncated": truncated,
        "content": text,
        "line_count": text.count("\n") + (1 if text else 0),
    }


__all__ = [
    "capture_turn_checkpoint",
    "capture_workspace_tree",
    "preview_workspace_tree",
    "list_thread_checkpoints",
    "list_workspace_files",
    "read_workspace_file",
    "rewind_to_checkpoint",
    "workspace_git_diff",
]
