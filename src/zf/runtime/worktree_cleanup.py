"""Post-ship safe worktree cleanup with quarantine Squash/Rebase merge proof & dual post-merge guards (Design 219 §5.4, Phase 4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any

from zf.core.task.store import TaskStore
from zf.runtime.git_capture import git_env
from zf.runtime.ship_worktree import prune_worktrees

_SECURITY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("aws_secret_key", re.compile(r"(?:AWS_SECRET_ACCESS_KEY|AKIA[0-9A-Z]{16})")),
    ("hardcoded_token", re.compile(r"(?:ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,})")),
    ("dangerous_eval", re.compile(r"\beval\s*\(")),
)


@dataclass(frozen=True)
class MergeProofResult:
    merged: bool
    proof_kind: str  # "ancestor" | "rebase_cherry" | "squash_patch_id" | "squash_tree_equivalent" | "unmerged"
    detail: str = ""


@dataclass(frozen=True)
class WorktreeCleanupResult:
    ok: bool
    status: str  # "cleaned" | "merged_not_closed"
    proof: MergeProofResult
    blockers: list[str] = field(default_factory=list)
    removed_worktree: bool = False
    deleted_branch: bool = False


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        env=env or git_env(),
        check=False,
    )


def _patch_id_of_diff(diff_text: str) -> str:
    if not diff_text.strip():
        return ""
    proc = subprocess.run(
        ["git", "patch-id", "--stable"],
        input=diff_text,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return ""
    return proc.stdout.strip().split()[0]


def prove_branch_merged(
    project_root: Path,
    *,
    branch: str,
    target_branch: str,
    allow_squash_rebase_proof: bool = True,
) -> MergeProofResult:
    """Prove ``branch`` net changes landed on ``target_branch`` without polluting main object store.

    1. Fast path: ``git merge-base --is-ancestor``.
    2. Quarantine Squash/Rebase proof: ``git cherry`` + ``git patch-id --stable``
       (using an isolated quarantine ``GIT_OBJECT_DIRECTORY`` + alternate) and
       zero-delta ``git merge-tree`` verification.
    """
    anc = _git(project_root, "merge-base", "--is-ancestor", branch, target_branch)
    if anc.returncode == 0:
        return MergeProofResult(merged=True, proof_kind="ancestor", detail=f"{branch} is ancestor of {target_branch}")
    if not allow_squash_rebase_proof:
        return MergeProofResult(merged=False, proof_kind="unmerged", detail="not an ancestor and squash/rebase proof disabled")

    # 1. Rebase equivalence via git cherry (every commit prefixed with '-')
    cherry = _git(project_root, "cherry", target_branch, branch)
    if cherry.returncode == 0:
        cherry_lines = [ln.strip() for ln in cherry.stdout.splitlines() if ln.strip()]
        if cherry_lines and all(ln.startswith("-") for ln in cherry_lines):
            return MergeProofResult(merged=True, proof_kind="rebase_cherry", detail="all commits matched via git cherry")

    # 2. Quarantine object-store Squash patch-id proof (never mutates main .git/objects!)
    mb_proc = _git(project_root, "merge-base", target_branch, branch)
    if mb_proc.returncode != 0 or not mb_proc.stdout.strip():
        return MergeProofResult(merged=False, proof_kind="unmerged", detail="no common merge-base found")
    merge_base = mb_proc.stdout.strip()
    branch_tree = _git(project_root, "rev-parse", f"{branch}^{{tree}}").stdout.strip()
    main_objects = _git(project_root, "rev-parse", "--git-path", "objects").stdout.strip()
    main_objects_abs = str((project_root / main_objects).resolve())

    with tempfile.TemporaryDirectory(prefix="zf-quarantine-obj-") as qdir:
        qenv = {
            **git_env(),
            "GIT_OBJECT_DIRECTORY": qdir,
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": main_objects_abs,
        }
        # Synthesize temporary squashed commit object strictly inside quarantine dir
        sq_proc = _git(
            project_root,
            "commit-tree",
            branch_tree,
            "-p",
            merge_base,
            "-m",
            "quarantine squash proof",
            env=qenv,
        )
        if sq_proc.returncode == 0 and sq_proc.stdout.strip():
            sq_oid = sq_proc.stdout.strip()
            sq_diff = _git(project_root, "diff", merge_base, sq_oid, env=qenv).stdout
            sq_pid = _patch_id_of_diff(sq_diff)
            if sq_pid:
                rev_proc = _git(project_root, "rev-list", f"{merge_base}..{target_branch}", env=qenv)
                for commit_sha in rev_proc.stdout.splitlines():
                    sha = commit_sha.strip()
                    if not sha:
                        continue
                    c_diff = _git(project_root, "diff", f"{sha}^!", env=qenv).stdout
                    if _patch_id_of_diff(c_diff) == sq_pid:
                        return MergeProofResult(
                            merged=True,
                            proof_kind="squash_patch_id",
                            detail=f"quarantine patch-id {sq_pid[:12]} matched {sha[:12]}",
                        )

    # 3. Secondary check: zero-delta merge-tree against target_branch (e.g. squash + later unrelated commits)
    target_tree = _git(project_root, "rev-parse", f"{target_branch}^{{tree}}").stdout.strip()
    mt = _git(project_root, "merge-tree", "--write-tree", target_branch, branch)
    if mt.returncode == 0:
        merged_tree = mt.stdout.splitlines()[0].strip() if mt.stdout.splitlines() else ""
        if merged_tree and merged_tree == target_tree:
            return MergeProofResult(
                merged=True,
                proof_kind="squash_tree_equivalent",
                detail="merge-tree produced zero delta against target_branch",
            )

    return MergeProofResult(merged=False, proof_kind="unmerged", detail=f"{branch} contains unmerged changes")


def safe_cleanup_worktree_and_branch(
    project_root: Path,
    *,
    branch: str,
    target_branch: str,
    worktree_path: Path | None = None,
    active_occupants: list[str] | None = None,
    evidence_archived: bool = True,
    keep_when: str = "uncommitted",
    prove_squash_rebase_equivalence: bool = True,
) -> WorktreeCleanupResult:
    """Enforce all 4 Design 219 §5.4 mechanical cleanup preconditions before removing worktree/branch.

    Never bypasses failed checks with unproved ``--force`` or ``branch -D``;
    returns ``merged_not_closed`` with exact blockers instead.
    """
    proof = prove_branch_merged(
        project_root,
        branch=branch,
        target_branch=target_branch,
        allow_squash_rebase_proof=prove_squash_rebase_equivalence,
    )
    blockers: list[str] = []
    if not proof.merged:
        blockers.append(f"branch not proven merged: {proof.detail}")
    if active_occupants:
        blockers.append("active agent/tmux occupants: " + ", ".join(active_occupants))
    if not evidence_archived:
        blockers.append("required reports/evidence not archived")

    if worktree_path is not None and worktree_path.exists():
        head = _git(worktree_path, "symbolic-ref", "--quiet", "HEAD")
        if head.returncode or head.stdout.strip() != "refs/heads/" + branch.removeprefix("refs/heads/"):
            blockers.append("worktree is not checked out on the requested branch")
        # Git can remove ignored files from an otherwise clean worktree.
        # Read literal NUL-delimited names, including nested environment files.
        st = _git(worktree_path, "status", "--porcelain=v1", "-z", "--no-renames", "--ignored", "-uall")
        if st.returncode:
            blockers.append("cannot verify worktree status")
        else:
            dirty = [
                row[3:] for row in st.stdout.split("\0") if row and (
                    not row.startswith("!! ") or keep_when == "any_local_files"
                    or Path(row[3:]).name.startswith(".env")
                )
            ]
            if dirty:
                blockers.append("worktree has local files or edits: " + ", ".join(dirty[:5]))

    if blockers:
        return WorktreeCleanupResult(
            ok=False,
            status="merged_not_closed",
            proof=proof,
            blockers=blockers,
        )

    removed_wt = False
    if worktree_path is not None and worktree_path.exists():
        rm_proc = _git(project_root, "worktree", "remove", str(worktree_path))
        if rm_proc.returncode != 0:
            return WorktreeCleanupResult(
                ok=False,
                status="merged_not_closed",
                proof=proof,
                blockers=[f"git worktree remove failed: {rm_proc.stderr.strip()}"],
            )
        removed_wt = True
        prune_worktrees(project_root)

    # Ancestor uses `git branch -d`; verified quarantine squash/rebase proof may delete proven branch.
    del_flag = "-d" if proof.proof_kind == "ancestor" else "-D"
    del_proc = _git(project_root, "branch", del_flag, branch)
    if del_proc.returncode != 0:
        return WorktreeCleanupResult(
            ok=False,
            status="merged_not_closed",
            proof=proof,
            blockers=[f"git branch {del_flag} failed: {del_proc.stderr.strip()}"],
            removed_worktree=removed_wt,
        )
    return WorktreeCleanupResult(
        ok=True,
        status="cleaned",
        proof=proof,
        removed_worktree=removed_wt,
        deleted_branch=True,
    )


def scan_unreviewed_work(
    state_dir: Path,
    *,
    reminder_hours: int = 24,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Post-ship guard: list tasks stalled in Verify/Review or Verified beyond ``reminder_hours``."""
    if reminder_hours <= 0:
        return []
    clock = now or datetime.now(timezone.utc)
    store = TaskStore(Path(state_dir) / "kanban.json")
    stale_items: list[dict[str, Any]] = []
    for task in store.list_all():
        status = str(task.status or "").lower()
        if status not in {"testing", "review", "verify", "verified", "done"}:
            continue
        raw_ts = task.completed_at or task.started_at or task.created_at or ""
        try:
            ts = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
        except ValueError:
            continue
        age_hours = (clock - ts).total_seconds() / 3600.0
        if age_hours >= reminder_hours:
            stale_items.append({
                "task_id": task.id,
                "title": task.title,
                "status": task.status,
                "stalled_hours": round(age_hours, 1),
            })
    return stale_items


def run_post_merge_security_check(
    project_root: Path,
    *,
    base_commit: str,
    final_commit: str,
) -> dict[str, Any]:
    """Track 0 silent post-merge security sentinel: silent when clean, alerts with file:line on hit."""
    diff_proc = _git(project_root, "diff", "--unified=0", base_commit, final_commit)
    findings: list[dict[str, Any]] = []
    current_file = ""
    current_line = 0
    for raw in diff_proc.stdout.splitlines():
        if raw.startswith("+++ b/"):
            current_file = raw[6:].strip()
        elif raw.startswith("@@ "):
            m = re.search(r"\+(\d+)", raw)
            current_line = int(m.group(1)) if m else 0
        elif raw.startswith("+") and not raw.startswith("+++"):
            added = raw[1:]
            for rule, regex in _SECURITY_PATTERNS:
                if regex.search(added):
                    findings.append({
                        "rule": rule,
                        "file": current_file,
                        "line": current_line,
                    })
            current_line += 1
    return {
        "alert": bool(findings),
        "silent": not bool(findings),
        "findings": findings,
    }


__all__ = [
    "MergeProofResult",
    "WorktreeCleanupResult",
    "prove_branch_merged",
    "run_post_merge_security_check",
    "safe_cleanup_worktree_and_branch",
    "scan_unreviewed_work",
]
