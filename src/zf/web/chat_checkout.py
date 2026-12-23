"""Git checkout identity for project chat. The browser supplies an ID, never a cwd."""

from __future__ import annotations

import hashlib
import os
import re
import socket
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from zf.core.state.locks import FileLock


class CheckoutError(ValueError):
    pass


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(cwd), *args], capture_output=True, text=True,
            errors="surrogateescape", timeout=60, check=False, env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckoutError("Git is unavailable or timed out.") from exc


def _required(cwd: Path, *args: str) -> str:
    result = _git(cwd, *args)
    if result.returncode:
        raise CheckoutError(result.stderr.strip() or "Git operation failed.")
    return result.stdout


@dataclass(frozen=True)
class Checkout:
    id: str
    path: str
    name: str
    branch: str
    head: str


def worktree_records(root: Path) -> list[str]:
    """Read porcelain records with NUL field separators on both supported Git formats."""
    result = _git(root, "worktree", "list", "--porcelain", "-z")
    if not result.returncode:
        return result.stdout.split("\0\0")
    # Git 2.34 has line-delimited porcelain only. Do not retry repository errors.
    if result.returncode != 129 or "unknown switch `z'" not in result.stderr:
        raise CheckoutError(result.stderr.strip() or "Git operation failed.")
    raw = _required(root, "worktree", "list", "--porcelain")
    return [record.replace("\n", "\0") for record in raw.split("\n\n")]


def _worktrees(root: Path) -> list[Checkout]:
    top = _git(root, "rev-parse", "--show-toplevel")
    if top.returncode:
        if "not a git repository" in top.stderr.lower():
            return []
        raise CheckoutError(top.stderr.strip())
    prefix = root.resolve().relative_to(Path(top.stdout.rstrip("\n")).resolve())
    records = worktree_records(root)
    rows = []
    for record in records:
        fields = {}
        for field in record.split("\0"):
            name, _, value = field.partition(" ")
            fields[name] = value
        if "worktree" not in fields or "bare" in fields or "prunable" in fields:
            continue
        base = Path(fields["worktree"])
        cwd = base / prefix
        if not (base / ".git").exists() or not cwd.is_dir() or cwd.resolve() != cwd:
            continue
        ref = fields.get("branch", "")
        head = fields.get("HEAD", "")
        key = hashlib.sha256(os.fsencode(cwd) + b"\0" + os.fsencode(ref or head)).hexdigest()
        rows.append(Checkout(key, str(cwd), base.name, ref.removeprefix("refs/heads/"), head))
    return rows


def checkout_catalog(root: Path) -> dict:
    trees = _worktrees(root)
    branches = _required(root, "for-each-ref", "--format=%(refname)", "refs/heads/") if trees else ""
    return {
        "host": socket.gethostname().split(".")[0],
        "worktrees": [{**asdict(tree), "linked": (Path(tree.path) / ".git").is_file()} for tree in trees],
        "default_id": next((tree.id for tree in trees if tree.path == str(root.resolve())), ""),
        "branches": [ref.removeprefix("refs/heads/") for ref in branches.splitlines()],
    }


def resolve_checkout(root: Path, checkout_id: str, *, expected_head: str = "") -> Path:
    if not checkout_id:
        return root
    for tree in _worktrees(root):
        if tree.id != checkout_id:
            continue
        if expected_head and tree.head != expected_head:
            raise CheckoutError("The worker checkout revision changed. Refresh the report.")
        cwd = Path(tree.path)
        # A linked directory can have been replaced on disk since Git registered it.
        def common(path: Path) -> Path:
            return Path(_required(path, "rev-parse", "--path-format=absolute", "--git-common-dir").rstrip("\n")).resolve()
        if common(cwd) != common(root):
            break
        branch = _git(cwd, "symbolic-ref", "--quiet", "HEAD").stdout.rstrip("\n").removeprefix("refs/heads/")
        if branch == tree.branch and (branch or _required(cwd, "rev-parse", "HEAD").strip() == tree.head):
            return cwd
    raise CheckoutError("The selected worktree or branch changed. Select a checkout again.")


def select_branch(root: Path, state_dir: Path, *, source: str, branch: str, create: bool,
                  start_oid: str = "") -> str:
    """Reuse a checked-out local branch or materialize a separate linked worktree."""
    if start_oid and (not create or not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", start_oid)):
        raise CheckoutError("Invalid base commit.")
    if not source or not branch or branch.startswith("-") or "\0" in branch:
        raise CheckoutError("Choose a worktree and a valid local branch name.")
    check = _git(root, "check-ref-format", "--branch", branch)
    if check.returncode or check.stdout.rstrip("\n") != branch:
        raise CheckoutError("Invalid local branch name.")
    with FileLock(state_dir / "chat-worktrees.lock"):
        cwd = resolve_checkout(root, source)
        trees = _worktrees(root)
        existing = next((tree for tree in trees if tree.branch == branch), None)
        if existing and not create:
            resolve_checkout(root, existing.id)
            return existing.id
        exists = _git(root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0
        if create and (exists or existing):
            raise CheckoutError("This local branch already exists.")
        if not create and not exists:
            raise CheckoutError("This local branch no longer exists.")
        prefix = _required(cwd, "rev-parse", "--show-prefix").rstrip("\n/")
        if prefix:
            start = (start_oid or "HEAD") if create else f"refs/heads/{branch}"
            kind = _git(cwd, "cat-file", "-t", f"{start}:{prefix}")
            if kind.returncode or kind.stdout.strip() != "tree":
                raise CheckoutError("The project directory is missing in that branch.")
        # Use a stable, server-owned destination that supports retries.
        parent = state_dir.resolve() / "chat-worktrees"
        if parent.is_symlink():
            raise CheckoutError("Invalid checkout directory.")
        parent.mkdir(exist_ok=True)
        key = hashlib.sha256(os.fsencode(root.resolve()) + b"\0" + os.fsencode(branch)).hexdigest()[:20]
        label = re.sub(r"[^A-Za-z0-9_-]", "-", branch)[:48].strip("-") or "branch"
        dest = parent / f"{label}-{key[:10]}"
        args = ["-b", branch, "--", str(dest), start_oid or "HEAD"] if create else ["--", str(dest), branch]
        _required(cwd, "-c", "core.hooksPath=/dev/null", "worktree", "add", *args)
        selected = next((tree for tree in _worktrees(root) if tree.branch == branch), None)
        if selected is None:
            raise CheckoutError("The project directory is missing in that checkout.")
        return selected.id
