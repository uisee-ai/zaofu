"""Create a local L1 handoff without modifying the checkout or its index."""

from __future__ import annotations

import hashlib
import subprocess
import uuid
from pathlib import Path
from typing import Any

from zf.core.state.atomic_io import atomic_write_text


def _git(root: Path, *args: str, expect: int = 0) -> bytes:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=30)
    if result.returncode != expect:
        raise ValueError("Could not capture the requested Git handoff")
    return result.stdout


def capture_l1_snapshot(
    state_dir: Path, root: Path, checkout: Path, *, thread_id: str, include_untracked: Any,
) -> dict[str, Any]:
    """Only copy explicitly named new files. Everything else stays in place."""
    worktree = checkout.resolve(strict=True)
    known = _git(root, "worktree", "list", "--porcelain", "-z").split(b"\0\0")
    if not any(row.split(b"\0", 1)[0] == b"worktree " + bytes(worktree) for row in known):
        raise ValueError("Handoff requires a registered project worktree")
    base = _git(worktree, "rev-parse", "--verify", "HEAD").decode().strip()
    paths = ["--", "."]
    state = state_dir.resolve()
    if worktree == state:
        raise ValueError("Cannot export a runtime state directory")
    if state.is_relative_to(worktree):
        paths.append(":(exclude,literal)" + state.relative_to(worktree).as_posix())

    def files(*args: str) -> set[str]:
        names = _git(worktree, *args, "-z", *paths).decode().split("\0")
        return set(filter(None, names))

    tracked = files("diff", "--no-ext-diff", "--name-only", "--no-renames", base)
    drafts = files("ls-files", "--others", "--exclude-standard")
    if not isinstance(include_untracked, list) or not all(isinstance(s, str) for s in include_untracked):
        raise ValueError("include_untracked must be a list of project-relative file names")
    selected = set(include_untracked)
    if not selected.issubset(drafts):
        raise ValueError("Only non-ignored untracked files can be selected")
    flags = ("--no-ext-diff", "--no-textconv", "--binary", "--no-renames", "--src-prefix=a/", "--dst-prefix=b/")
    chunks = [_git(worktree, "diff", *flags, base, *paths)]
    for name in sorted(selected):
        path = worktree / name
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("Selected drafts must be regular files without symlinks")
        chunks.append(_git(worktree, "diff", "--no-index", *flags, "--", "/dev/null", name, expect=1))

    patch = b"".join(chunks)
    if _git(worktree, "rev-parse", "HEAD").decode().strip() != base:
        raise ValueError("Checkout moved during handoff")
    key = hashlib.sha256(thread_id.encode()).hexdigest()[:16] + "-" + uuid.uuid4().hex
    ref = "refs/zf/l1-handoff/" + key
    patch_ref = ""
    if patch:
        path = state / "handoffs" / "l1-patches" / (key + ".patch")
        # A Git patch may contain non-UTF-8 text. Preserve the exact diff bytes.
        atomic_write_text(path, patch.decode("latin-1"), encoding="latin-1")
        patch_ref = path.relative_to(state).as_posix()
    _git(worktree, "update-ref", ref, base, "")
    return {
        "base_commit": base,
        "dirty_files": sorted(tracked | drafts),
        "unpatched_files": sorted(drafts - selected),
        "handoff_snapshot_ref": ref,
        "patch_ref": patch_ref,
        "patch_sha256": hashlib.sha256(patch).hexdigest() if patch else "",
    }
