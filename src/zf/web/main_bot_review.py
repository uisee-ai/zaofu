"""Review an exact pair of Git trees. Browser inputs never select a Git revision or pathspec."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from pathlib import Path
from typing import Any

from zf.runtime.checkout_service import service_output
from zf.web.agent_runtime_db import connect, transaction
from zf.web.chat_checkout import CheckoutError, resolve_checkout
from zf.web.main_bot_checkpoint_git import (
    _scope,
    capture_workspace_tree,
    git_output,
    preview_workspace_tree,
)
from zf.web.main_bot_review_checks import available_tests, review_checks
from zf.web.main_bot_file_preview import (
    HTML, MARKDOWN, MAX_MEDIA, MEDIA, PreviewFiles, media_url, output_files, output_path,
)

_MAX_DIFF_BYTES = 120_000
_AFTER_REFS = "refs/zf-turn-results"
_STALE = "Review version changed. Refresh the diff and reselect the lines."


def workspace_version(state_dir: Path, workdir: Path) -> str:
    """Capture a persistent tree for a user-authorized operation."""
    return capture_workspace_tree(state_dir, workdir)


def finish_turn_review(state_dir: Path, checkpoint: dict[str, Any]) -> None:
    """Freeze the end before a queued turn can start. Never synthesize a missing end from live files."""
    try:
        cwd = resolve_checkout(checkpoint["project_root"], checkpoint["checkout_id"])
        if cwd.resolve() != checkpoint["workdir"]:
            return
        tree = workspace_version(state_dir, cwd)
        head = git_output(cwd, "rev-parse", "HEAD")
        resolve_checkout(checkpoint["project_root"], checkpoint["checkout_id"], expected_head=head)
        git_output(cwd, "update-ref", f"{_AFTER_REFS}/{checkpoint['checkpoint_id']}", tree, "")
        # The ref retains the object. Its recorded ID, not the mutable ref, selects the result.
        with transaction(state_dir) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS main_bot_turn_result (
                checkpoint_id TEXT PRIMARY KEY REFERENCES main_bot_checkpoint(checkpoint_id),
                target_tree TEXT NOT NULL, target_head TEXT NOT NULL
            )""")
            if not any(r[1] == "branch" for r in conn.execute("PRAGMA table_info(main_bot_turn_result)")):
                conn.execute("ALTER TABLE main_bot_turn_result ADD COLUMN branch TEXT NOT NULL DEFAULT ''")
            branch = git_output(cwd, "branch", "--show-current")
            conn.execute("INSERT INTO main_bot_turn_result VALUES (?,?,?,?)",
                         (checkpoint["checkpoint_id"], tree, head, branch))
    except (CheckoutError, RuntimeError, OSError, sqlite3.Error):
        # Missing snapshots omit the turn from review without changing the provider outcome.
        logging.getLogger(__name__).warning("Could not capture the end of %s", checkpoint["checkpoint_id"])


def _turns(
    state_dir: Path, cwd: Path, *, project_id: str, thread_id: str, checkout_id: str,
) -> list[dict[str, str]]:
    conn = connect(state_dir)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_turn_result'").fetchone():
            return []
        rows = conn.execute(
            """
            SELECT checkpoint_id, turn_id, prompt_preview, created_at, tree_sha, target_tree, target_head
            FROM main_bot_checkpoint
            JOIN main_bot_checkpoint_checkout USING(checkpoint_id)
            JOIN main_bot_turn_result USING(checkpoint_id)
            WHERE project_id=? AND thread_id=? AND checkout_id=? AND workdir=?
            ORDER BY created_at DESC LIMIT 200
            """, (project_id, thread_id, checkout_id, str(cwd)),
        ).fetchall()
    finally:
        conn.close()
    # A question/answer may resume one durable turn through several attempts.
    turns: dict[str, dict[str, str]] = {}
    for row in rows:
        turn = turns.setdefault(row["turn_id"], {
            "turn_id": row["turn_id"], "target_tree": row["target_tree"], "target_head": row["target_head"],
        })
        turn.update(checkpoint_id=row["checkpoint_id"], base_tree=row["tree_sha"],
                    title=service_output(row["prompt_preview"]), created_at=row["created_at"])
    return list(turns.values())


def review_diff(
    state_dir: Path, workdir: Path, *, base_tree: str, target_tree: str,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """The same ordered, non-renamed file set drives both counts and line anchors."""
    if not all(re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", sha) for sha in (base_tree, target_tree)):
        raise ValueError("Expected complete Git tree IDs.")
    cwd = workdir.resolve()
    flags = ["diff", "--relative", "--no-renames", "--no-color", "--no-ext-diff", "--no-textconv"]
    refs = [base_tree, target_tree, *_scope(state_dir, cwd)]
    stats = git_output(cwd, *flags, "--numstat", "-z", *refs, env=env)
    files = []
    for record in filter(None, stats.split("\0")):
        added, deleted, path = record.split("\t", 2)
        files.append({"path": path, "additions": int(added) if added.isdigit() else 0,
                      "deletions": int(deleted) if deleted.isdigit() else 0, "binary": added == "-"})
    # Bind preview buttons to regular files in this exact review, including temporary trees.
    pages = {f["path"]: f for f in files[:200] if f["path"].lower().endswith(MEDIA)
             or (not f["binary"] and f["path"].lower().endswith(HTML + MARKDOWN))}
    if pages:
        listing = git_output(cwd, "ls-tree", "-z", target_tree, "--",
                             *[":(literal)" + name for name in pages], env=env)
        for entry in filter(None, listing.split("\0")):
            info, name = entry.split("\t", 1)
            mode, kind, blob = info.split()
            if mode in ("100644", "100755") and kind == "blob" and name in pages:
                pages[name]["preview_blob"] = blob
    raw = git_output(cwd, *flags, "--unified=3", *refs, env=env)
    # Preserve hunk positions even when a multiline secret is masked.
    raw = re.sub(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        lambda m: "\n".join((line[:1] if i else "") + "[REDACTED_PRIVATE_KEY]"
                            for i, line in enumerate(m[0].split("\n"))),
        raw, flags=re.DOTALL,
    )
    encoded = "\n".join(
        line[:1] + service_output(line[1:]) if line[:1] in ("+", "-", " ") else service_output(line)
        for line in raw.split("\n")
    ).encode()
    truncated = len(encoded) > _MAX_DIFF_BYTES
    if truncated:
        encoded = encoded[:_MAX_DIFF_BYTES].rpartition(b"\n")[0]
    return {
        "base_tree": base_tree, "target_tree": target_tree,
        "branch": git_output(cwd, "rev-parse", "--abbrev-ref", "HEAD"),
        "head": git_output(cwd, "rev-parse", "HEAD"),
        "files": files[:200], "file_count": len(files),
        "additions": sum(f["additions"] for f in files),
        "deletions": sum(f["deletions"] for f in files),
        "diff": encoded.decode(), "truncated": truncated or len(files) > 200,
    }


def review_rows(diff: dict[str, Any]) -> list[dict[str, Any]]:
    """Resolve paths from Git's NUL-delimited stats, including spaces and deleted files."""
    rows = []
    files = iter(diff["files"])
    path = ""
    in_hunk = False
    old = new = 0
    for line in diff["diff"].split("\n"):
        if line.startswith("diff --git "):
            file = next(files, None)
            if not file:
                break
            path = file["path"]
            in_hunk = False
            rows.append({"kind": "header", "file": path, "text": path})
        elif path and (match := re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)):
            old, new = map(int, match.groups())
            in_hunk = True
            rows.append({"kind": "hunk", "file": path, "text": line})
        elif in_hunk and line and line[0] in "+- ":
            kind = {"+": "add", "-": "del", " ": "context"}[line[0]]
            rows.append({"kind": kind, "file": path, "text": line,
                         "side": "old" if kind == "del" else "new",
                         "lineNumber": old if kind == "del" else new})
            old += kind != "add"
            new += kind != "del"
    return rows


def _turn_change_counts(state_dir: Path, cwd: Path, turns: list[dict[str, str]]) -> dict[str, dict[str, Any]]:
    """Count frozen tree pairs in one Git invocation, independent of later workspace edits."""
    pairs = dict.fromkeys(
        f"{row['base_tree']} {row['target_tree']}" for row in turns
        if row["base_tree"] != row["target_tree"]
        and all(re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", row[k]) for k in ("base_tree", "target_tree"))
    )
    if not pairs:
        return {}
    try:
        raw = git_output(
            cwd, "diff-tree", "-r", "--relative", "--no-renames", "--no-color", "--no-ext-diff",
            "--no-textconv", "--numstat", "-z", "--stdin", *_scope(state_dir, cwd),
            stdin=("\n".join(pairs) + "\n").encode(),
        )
    except RuntimeError:
        # Missing history must not prevent a review of the current working tree.
        return {}
    result: dict[str, dict[str, Any]] = {}
    counts = None
    # Each pair has an LF header, followed by NUL-delimited numstat rows. File names may contain LF.
    for record in raw.split("\0"):
        while record and record.partition("\n")[0] in pairs:
            pair, _, record = record.partition("\n")
            counts = result[pair] = {"files": 0, "additions": 0, "deletions": 0}
        if not record:
            continue
        values = record.split("\t", 2)
        if counts is None or len(values) != 3:
            return {}
        added, deleted, path = values
        counts["files"] += 1
        if added.isdigit() and deleted.isdigit():
            counts["additions"] += int(added)
            counts["deletions"] += int(deleted)
            if not int(added):
                continue
        if path.lower().endswith(HTML + MARKDOWN + MEDIA):
            # Hints select an entry only. The reader verifies the exact tree and blob on open.
            if path.lower().endswith(HTML):
                key = "build" if output_path(path) else "page"
            else:
                key = "document" if path.lower().endswith(MARKDOWN) else "media"
            counts[key] = path if key not in counts else ""
    for summary in result.values():
        hints = [summary.pop(key, "") for key in ("build", "page", "document", "media")]
        if choice := next(filter(None, hints), None):
            summary["preview_path"] = choice
    return result


def _review_source(cwd: Path, tree: str, path: str, env: dict[str, str]) -> dict[str, str] | None:
    """Read only a regular file selected by the scoped diff. Never follow a Git symlink."""
    entry = git_output(cwd, "ls-tree", "-lz", tree, "--", ":(literal)" + path, env=env)
    if not entry:
        return None
    info, _, name = entry.removesuffix("\0").partition("\t")
    mode, kind, blob, size = info.split()
    if name != path or mode not in ("100644", "100755") or kind != "blob" or int(size) > 200_000:
        return None
    # --batch adds a record terminator, preserving even a missing final newline
    # when git_output removes that terminator.
    try:
        record = git_output(cwd, "cat-file", "--batch", env=env, stdin=(blob + "\n").encode())
    except RuntimeError:
        return None
    header, _, text = record.partition("\n")
    if header != f"{blob} blob {size}" or len(text.encode()) != int(size) or "\0" in text:
        return None
    if "PRIVATE KEY-----" in text or service_output(text) != text:
        return None
    return {"blob": blob, "content": text}


def review_view(
    state_dir: Path, cwd: Path, *, project_id: str, thread_id: str, checkout_id: str,
    checkpoint_id: str = "", check_id: str = "", include_drift: bool = False, file_path: str = "",
) -> dict[str, Any]:
    turns = _turns(state_dir, cwd, project_id=project_id, thread_id=thread_id, checkout_id=checkout_id)
    counts = _turn_change_counts(state_dir, cwd, turns)
    summaries = [{**turn, "changes": counts.get(f"{turn['base_tree']} {turn['target_tree']}")} for turn in turns]
    with preview_workspace_tree(state_dir, cwd) as (tree, env):
        head = git_output(cwd, "rev-parse", "HEAD")
        checks = review_checks(
            state_dir, project_id=project_id, thread_id=thread_id, checkout_id=checkout_id, tree=tree, head=head,
        )
        base, target = git_output(cwd, "rev-parse", f"{head}^{{tree}}"), tree
        target_head = head
        if checkpoint_id:
            turn = next((t for t in turns if t["checkpoint_id"] == checkpoint_id), None)
            if not turn or check_id:
                raise ValueError("This turn is unavailable for the current thread and worktree.")
            base, target, target_head = turn["base_tree"], turn["target_tree"], turn["target_head"]
        elif check_id:
            passed = next((c for c in checks if c["id"] == check_id and c["previous_failure_id"]), None)
            failed = next((c for c in checks if passed and c["id"] == passed["previous_failure_id"]), None)
            if not failed or not passed:
                raise ValueError("No matching failure and independent rerun.")
            base, target, target_head = failed["tree"], passed["tree"], passed["head"]
        diff = review_diff(state_dir, cwd, base_tree=base, target_tree=target, env=env)
        if head != diff["head"]:
            raise RuntimeError(_STALE)
        if include_drift and (tree != target or head != target_head):
            names = git_output(
                cwd, "diff", "--relative", "--no-renames", "--no-ext-diff", "--no-textconv",
                "--name-only", "-z", target, tree, *_scope(state_dir, cwd), env=env,
            ).split("\0")[:-1]
            diff["drift"] = {"paths": [service_output(p) for p in names[:12]],
                             "total": len(names), "head_changed": head != target_head}
        diff["rows"] = review_rows(diff)
        del diff["diff"]
        if file_path and not any(part.startswith(".") for part in file_path.split("/")):
            match = next((f for f in diff["files"] if f["path"] == file_path), None)
            files = PreviewFiles(cwd, state_dir, target, env)
            if not match and output_path(file_path) and file_path in output_files(cwd, state_dir.resolve()):
                diff["current_output"] = file_path
            elif match and file_path.lower().endswith(MEDIA) and match.get("preview_blob"):
                try:
                    data, blob = files.read(file_path, MAX_MEDIA)
                    diff["file_preview"] = {"path": file_path, "blob": blob, "media": media_url(file_path, data)}
                except (ValueError, OSError, RuntimeError):
                    diff["file_preview"] = {"path": file_path, "blob": match["preview_blob"], "error": "media"}
            elif match and not match["binary"]:
                after = _review_source(cwd, target, match["path"], env)
                diff["file_versions"] = {
                    "path": match["path"],
                    "before": _review_source(cwd, base, match["path"], env),
                    "after": after,
                }
                if after and file_path.lower().endswith(HTML):
                    prepared = files.page(file_path, after["content"])
                    if prepared:
                        diff["file_preview"] = {"path": file_path, "blob": after["blob"], **prepared}
        return {
            **diff, "turns": summaries, "workspace_tree": tree, "checkout_id": checkout_id,
            "checkpoint_id": checkpoint_id, "check_id": check_id, "stale": tree != target or head != target_head,
            "checks": checks, "tests": available_tests(state_dir, cwd, tree, env),
        }


def validate_review_notes(
    state_dir: Path, cwd: Path, *, project_id: str, thread_id: str, checkout_id: str, notes: Any, message: str,
) -> None:
    """Reproject the exact selection at dispatch, including notes already attached to a draft."""
    if not checkout_id or not isinstance(notes, list) or not 1 <= len(notes) <= 32:
        raise ValueError(_STALE)
    views: dict[tuple[str, str], dict] = {}
    for note in notes:
        if (not isinstance(note, dict) or note.get("projectId") != project_id
                or note.get("threadId") != thread_id or note.get("checkoutId") != checkout_id):
            raise ValueError(_STALE)
        if not isinstance(note.get("note"), str) or not note["note"].strip():
            raise ValueError("A repair request is required.")
        key = str(note.get("checkpointId") or ""), str(note.get("checkId") or "")
        if key not in views:
            view = review_view(
                state_dir, cwd, project_id=project_id, thread_id=thread_id,
                checkout_id=checkout_id, checkpoint_id=key[0], check_id=key[1],
            )
            views[key] = view
        view = views[key]
        if (view["stale"] or view["base_tree"] != note.get("baseTree")
                or view["target_tree"] != note.get("targetTree") or view["head"] != note.get("head")
                or not any(
                    row.get("side") and row["side"] == note.get("side") and row["file"] == note.get("file")
                    and row["lineNumber"] == note.get("lineNumber") and row["text"] == note.get("lineText")
                    for row in view["rows"]
                )):
            raise ValueError(_STALE)
        excerpt = (
            f"- {note['file']} ({note['side']}:{note['lineNumber']}) {note['baseTree']} → {note['targetTree']}\n"
            f"  Selected diff line: {json.dumps(note['lineText'], ensure_ascii=False)}\n  Request: {note['note']}"
        )
        if excerpt not in message:
            raise ValueError("The repair request changed. Reattach the review notes.")
