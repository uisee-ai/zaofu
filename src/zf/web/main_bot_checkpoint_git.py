"""Git snapshots for checkpoints and read-only review of a selected project directory."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from zf.web.agent_runtime_db import digest_json


def git_output(
    cwd: Path, *args: str, env: dict[str, str] | None = None, stdin: bytes | None = None,
) -> str:
    try:
        return git_bytes(cwd, *args, env=env, stdin=stdin).decode("utf-8").removesuffix("\n")
    except UnicodeError as exc:
        raise RuntimeError("The Git worktree could not be read safely.") from exc


def git_bytes(
    cwd: Path, *args: str, env: dict[str, str] | None = None, stdin: bytes | None = None,
) -> bytes:
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *args],
            cwd=cwd, input=stdin, capture_output=True, timeout=10, check=False,
            env={**os.environ, **(env or {})},
        )
        if result.returncode:
            raise RuntimeError("Git could not verify or restore the checkpoint. Check the selected worktree.")
        return result.stdout
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("The Git worktree could not be read safely.") from exc


def _scope(state_dir: Path, cwd: Path) -> list[str]:
    # Linked checkouts can themselves live under the main checkout's state directory.
    state = state_dir.resolve()
    if state == cwd:
        raise RuntimeError("The state directory cannot be used as a workspace.")
    paths = ["--", "."]
    if state.is_relative_to(cwd):
        paths.append(f":(exclude,literal){state.relative_to(cwd).as_posix()}")
    return paths


def _snapshot(state_dir: Path, cwd: Path, env: dict[str, str]) -> str:
    # Starting from HEAD keeps files outside the configured project subtree untouched.
    git_output(cwd, "read-tree", "HEAD", env=env)
    paths = git_output(
        cwd, "ls-files", "--cached", "--others", "--exclude-standard", "-z", *_scope(state_dir, cwd), env=env,
    )
    git_output(cwd, "update-index", "--add", "--remove", "-z", "--stdin", stdin=paths.encode(), env=env)
    return git_output(cwd, "write-tree", env=env)


def capture_workspace_tree(state_dir: Path, workdir: Path) -> str:
    """Write a tree object without changing HEAD, any ref or the real index."""
    with tempfile.TemporaryDirectory(prefix="zf-chk-idx-") as tmp:
        return _snapshot(state_dir, workdir.resolve(), {"GIT_INDEX_FILE": str(Path(tmp) / "index")})


@contextmanager
def preview_workspace_tree(state_dir: Path, workdir: Path) -> Iterator[tuple[str, dict[str, str]]]:
    """Expose a current tree only for this context, including all new blobs and index."""
    cwd = workdir.resolve()
    objects = git_output(cwd, "rev-parse", "--path-format=absolute", "--git-path", "objects")
    with tempfile.TemporaryDirectory(prefix="zf-preview-") as tmp:
        store = Path(tmp) / "objects"
        store.mkdir()
        env = {
            "GIT_INDEX_FILE": str(Path(tmp) / "index"),
            "GIT_OBJECT_DIRECTORY": str(store),
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": objects,
        }
        yield _snapshot(state_dir, cwd, env), env


def changed_paths(
    state_dir: Path, cwd: Path, *revisions: str, env: dict[str, str] | None = None,
) -> set[str]:
    names = git_output(
        cwd, "diff", "--no-ext-diff", "--no-renames", "--relative", "--name-only", "-z",
        *revisions, *_scope(state_dir, cwd), env=env,
    )
    return set(filter(None, names.split("\0")))


def file_plan(state_dir: Path, cwd: Path, snapshot: str) -> dict:
    """Restore only changed entries present at capture, never remove a later addition."""
    scope = _scope(state_dir, cwd)
    if git_output(cwd, "ls-files", "--unmerged", "-z", *scope):
        raise RuntimeError("Resolve Git conflicts before restoring files.")
    index = git_output(cwd, "ls-files", "--stage", "-z", *scope)
    staged = changed_paths(state_dir, cwd, "--cached", "HEAD")
    with preview_workspace_tree(state_dir, cwd) as (current, env):
        deleted = changed_paths(state_dir, cwd, "--diff-filter=D", snapshot, current, env=env)
        overwrite = deleted | changed_paths(state_dir, cwd, "--diff-filter=MT", snapshot, current, env=env)
        added = changed_paths(state_dir, cwd, "--diff-filter=A", snapshot, current, env=env)
        changes = changed_paths(state_dir, cwd, "HEAD", current, env=env)
    for name in overwrite:
        path = cwd / name
        if name in deleted and os.path.lexists(path):
            raise RuntimeError("An ignored or unversioned path would be overwritten.")
        # A path in the checkpoint may since have become a directory, a symlinked
        # parent or a nested checkout. Never replace a directory to recover a file.
        if (not path.is_relative_to(cwd) or ".." in path.parts or path.parent.resolve() != path.parent
                or (not path.is_symlink() and path.exists() and not path.is_file())):
            raise RuntimeError("A checkpoint path is no longer a safe file. Check for directory or symlink changes.")
        for parent in path.parents:
            if parent == cwd:
                break
            if (parent.exists() and not parent.is_dir()) or (parent / ".git").exists():
                raise RuntimeError("A checkpoint path now crosses a file or nested checkout.")
    return {
        "overwrite": sorted(overwrite),
        "preserve": sorted((changes | staged | added) - overwrite),
        "staged": sorted(staged),
        "workspace_version": digest_json([current, index]),
    }


def restore_paths(cwd: Path, snapshot: str, paths: list[str]) -> None:
    if not paths:
        return
    with tempfile.TemporaryDirectory(prefix="zf-rew-idx-") as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        git_output(cwd, "read-tree", snapshot, env=env)
        git_output(
            cwd, "checkout-index", "--force", "-z", "--stdin", env=env,
            stdin=("\0".join(paths) + "\0").encode(),
        )
