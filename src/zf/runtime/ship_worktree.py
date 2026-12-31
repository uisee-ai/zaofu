"""Isolated ``<state_dir>/ship-worktree/`` landing, CAS ref advance, worktree hardening, Aging & Speculative Batch Merge (Design 219 §5.1, §5.3B, §5.5)."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any

from zf.core.events import EventWriter, ZfEvent
from zf.core.state.locks import locked_path
from zf.runtime.git_capture import git_env
from zf.runtime.ship_conflict_classifier import (
    ConflictClassification,
    classify_conflict,
    preflight_merge_tree_check,
)


@dataclass
class IsolatedShipOutcome:
    ok: bool
    status: str  # "completed" | "conflict" | "blocked"
    final_commit: str = ""
    original_head: str = ""
    target_branch: str = ""
    conflict_classification: ConflictClassification | None = None
    blockers: list[str] = field(default_factory=list)
    cas_advanced: bool = False


@dataclass
class LandingQueueEntry:
    task_id: str
    candidate_ref: str
    priority: int = 2  # 0=P0 hotfix, 1=P1 bugfix/small feat, 2=P2 PRD
    drift_retests: int = 0
    base_commit: str = ""
    strategy: str = "merge"


def _run_git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        env=env or git_env(),
        check=False,
    )


def prune_worktrees(project_root: Path) -> None:
    """Self-healing ``git worktree prune`` called before creation and after cleanup."""
    _run_git(project_root, "worktree", "prune")


def serialized_fetch(state_dir: Path, project_root: Path, *, remote: str = "origin") -> subprocess.CompletedProcess[str]:
    """Serialize ``git fetch --prune`` behind a state-dir lock to avoid remote-tracking ref races."""
    lock_file = Path(state_dir) / "locks" / "git-fetch.lock"
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with locked_path(lock_file):
        return _run_git(project_root, "fetch", "--prune", remote)


def _is_safe_relative(rel: str) -> bool:
    p = Path(rel)
    return bool(rel.strip()) and not p.is_absolute() and ".." not in p.parts


def _is_gitignored_and_untracked(project_root: Path, rel: str) -> bool:
    tracked = _run_git(project_root, "ls-files", "--error-unmatch", "--", rel)
    if tracked.returncode == 0:
        return False
    ignored = _run_git(project_root, "check-ignore", "-q", "--", rel)
    return ignored.returncode == 0


def bootstrap_worktree(
    project_root: Path,
    worktree_path: Path,
    *,
    shared_directories: list[str] | None = None,
    copy_gitignored_files: list[str] | None = None,
) -> dict[str, list[str]]:
    """Materialize gitignored shared directories (symlink) and literal config files (copy).

    Strictly refuses tracked files, missing source paths, or traversal outside repo.
    """
    linked: list[str] = []
    copied: list[str] = []
    skipped: list[str] = []

    for rel in shared_directories or []:
        if not _is_safe_relative(rel):
            skipped.append(rel)
            continue
        src = project_root / rel
        dst = worktree_path / rel
        if not src.exists() or not src.is_dir() or dst.exists() or dst.is_symlink():
            skipped.append(rel)
            continue
        if not _is_gitignored_and_untracked(project_root, rel):
            skipped.append(rel)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(src, dst, target_is_directory=True)
        linked.append(rel)

    for rel in copy_gitignored_files or []:
        if not _is_safe_relative(rel) or any(ch in rel for ch in "*?["):
            skipped.append(rel)
            continue
        src = project_root / rel
        dst = worktree_path / rel
        if not src.exists() or not src.is_file() or dst.exists():
            skipped.append(rel)
            continue
        if not _is_gitignored_and_untracked(project_root, rel):
            skipped.append(rel)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append(rel)

    return {"linked": linked, "copied": copied, "skipped": skipped}


def _prepare_ship_worktree(project_root: Path, state_dir: Path, base_sha: str) -> Path:
    wt = Path(state_dir) / "ship-worktree"
    prune_worktrees(project_root)
    if wt.exists():
        _run_git(project_root, "worktree", "remove", "--force", str(wt))
        if wt.exists():
            shutil.rmtree(wt, ignore_errors=True)
    prune_worktrees(project_root)
    wt.parent.mkdir(parents=True, exist_ok=True)
    add_proc = _run_git(project_root, "worktree", "add", "--detach", str(wt), base_sha)
    if add_proc.returncode != 0:
        raise RuntimeError(f"failed to create isolated ship-worktree: {add_proc.stderr.strip()}")
    return wt


def _cleanup_ship_worktree(project_root: Path, wt: Path) -> None:
    _run_git(project_root, "worktree", "remove", "--force", str(wt))
    if wt.exists():
        shutil.rmtree(wt, ignore_errors=True)
    prune_worktrees(project_root)


def _apply_ref_in_worktree(wt: Path, ref: str, *, strategy: str = "merge") -> tuple[bool, list[str], str]:
    if strategy == "cherry-pick":
        proc = _run_git(wt, "cherry-pick", ref)
    elif strategy == "squash":
        proc = _run_git(wt, "merge", "--squash", ref)
        if proc.returncode == 0:
            proc = _run_git(wt, "commit", "-m", f"feat: squash-land {ref}")
    elif strategy == "ff-only":
        proc = _run_git(wt, "merge", "--ff-only", ref)
    else:
        proc = _run_git(wt, "merge", "--no-ff", ref, "-m", f"feat: land {ref}")

    if proc.returncode == 0:
        return True, [], ""

    unmerged = _run_git(wt, "diff", "--name-only", "--diff-filter=U")
    conflict_files = [ln.strip() for ln in unmerged.stdout.splitlines() if ln.strip()]
    _run_git(wt, "merge", "--abort")
    _run_git(wt, "cherry-pick", "--abort")
    return False, conflict_files, (proc.stderr or proc.stdout).strip()


SHIP_FINAL_GATE_TIMEOUT_S = 600


def snapshot_untracked_paths(project_root: Path) -> set[str]:
    proc = _run_git(project_root, "ls-files", "--others", "--exclude-standard", "-z")
    if proc.returncode != 0:
        return set()
    return {p for p in proc.stdout.split("\0") if p}


def cleanup_new_untracked_paths(
    project_root: Path,
    state_dir: Path,
    pre_untracked: set[str] | None,
) -> None:
    """Remove only untracked files created during a failed in-place ship, preserving user files."""
    if pre_untracked is None:
        return
    try:
        state_rel = state_dir.resolve().relative_to(project_root.resolve()).as_posix()
    except (OSError, ValueError):
        state_rel = ""
    current = snapshot_untracked_paths(project_root)
    for rel in sorted(current - pre_untracked, reverse=True):
        if state_rel and (rel == state_rel or rel.startswith(state_rel + "/")):
            continue
        target = project_root / rel
        try:
            if target.is_file() or target.is_symlink():
                target.unlink(missing_ok=True)
        except OSError:
            pass


def _run_final_gate_in_worktree(wt: Path, final_command: str, *, timeout_s: int = SHIP_FINAL_GATE_TIMEOUT_S) -> str:
    cmd = str(final_command or "").strip()
    if not cmd:
        return ""
    try:
        proc = subprocess.run(cmd, cwd=wt, shell=True, capture_output=True, text=True, check=False, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return f"ship_final_command timed out after {timeout_s}s"
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[:400]
        return f"ship_final_command failed (rc={proc.returncode}): {detail}"
    dirty = _run_git(wt, "status", "--porcelain")
    dirty_tracked = [
        ln[3:].strip()
        for ln in dirty.stdout.splitlines()
        if ln and not ln.startswith("?? ")
    ]
    if dirty_tracked:
        return "final gate left dirty files: " + ", ".join(dirty_tracked)
    return ""


def exact_delivery_current(project: Path, receipt: dict, target: str, branch: str = "") -> bool:
    """Check the live destination as well as both commit IDs in a prior receipt."""
    name = receipt.get("target_branch")
    if (not name or (branch and branch != name) or not target or receipt.get("final_commit") != target
            or receipt.get("source_commit") != target):
        return False
    proc = _run_git(project, "rev-parse", "--verify", f"refs/heads/{name}")
    return proc.returncode == 0 and proc.stdout.strip() == target


def ship_in_isolated_worktree(
    project_root: Path,
    state_dir: Path,
    *,
    target_branch: str,
    target_ref: str,
    strategy: str = "merge",
    final_command: str = "",
    final_tag: str = "",
    high_risk_globs: list[str] | None = None,
) -> IsolatedShipOutcome:
    """Merge/land ``target_ref`` into ``target_branch`` inside ``<state_dir>/ship-worktree/`` and CAS-advance ref.

    Never touches ``project_root`` checkout or index, allowing dirty user worktrees.
    """
    head_proc = _run_git(project_root, "rev-parse", f"refs/heads/{target_branch}")
    if head_proc.returncode != 0:
        return IsolatedShipOutcome(
            ok=False,
            status="blocked",
            target_branch=target_branch,
            blockers=[f"target branch refs/heads/{target_branch} not found"],
        )
    expected_old_head = head_proc.stdout.strip()
    wt = _prepare_ship_worktree(project_root, state_dir, expected_old_head)
    try:
        applied, conflict_files, err_text = _apply_ref_in_worktree(wt, target_ref, strategy=strategy)
        if not applied:
            classification = classify_conflict(conflict_files, high_risk_globs=high_risk_globs)
            return IsolatedShipOutcome(
                ok=False,
                status="conflict",
                original_head=expected_old_head,
                target_branch=target_branch,
                conflict_classification=classification,
                blockers=[err_text or "merge conflict"],
            )

        gate_err = _run_final_gate_in_worktree(wt, final_command)
        if gate_err:
            return IsolatedShipOutcome(
                ok=False,
                status="blocked",
                original_head=expected_old_head,
                target_branch=target_branch,
                blockers=[gate_err],
            )

        new_head = _run_git(wt, "rev-parse", "HEAD").stdout.strip()
        if strategy == "ff-only" and new_head != _run_git(project_root, "rev-parse", "--verify", target_ref).stdout.strip():
            return IsolatedShipOutcome(ok=False, status="blocked", original_head=expected_old_head,
                                       target_branch=target_branch, blockers=["fast-forward did not reach the verified head"])
        # Atomic CAS ref advance: fails if another writer advanced target_branch concurrently!
        cas = _run_git(
            project_root,
            "update-ref",
            f"refs/heads/{target_branch}",
            new_head,
            expected_old_head,
        )
        if cas.returncode != 0:
            return IsolatedShipOutcome(
                ok=False,
                status="blocked",
                original_head=expected_old_head,
                target_branch=target_branch,
                blockers=[f"CAS ref drift on refs/heads/{target_branch}: {cas.stderr.strip()}"],
            )
        if final_tag:
            _run_git(project_root, "tag", final_tag, new_head)
        return IsolatedShipOutcome(
            ok=True,
            status="completed",
            final_commit=new_head,
            original_head=expected_old_head,
            target_branch=target_branch,
            cas_advanced=True,
        )
    finally:
        _cleanup_ship_worktree(project_root, wt)


class LandingQueueScheduler:
    """Design 219 §5.3B Aging anti-starvation & optional Speculative Batch Merge with bisect."""

    def __init__(self, *, max_drift_retests: int = 3, batch_max_size: int = 4) -> None:
        self.max_drift_retests = max(1, int(max_drift_retests))
        self.batch_max_size = max(1, int(batch_max_size))

    def record_drift_retest(
        self,
        entry: LandingQueueEntry,
        *,
        event_writer: EventWriter | None = None,
    ) -> bool:
        """Increment drift retest counter and promote to P0 head upon reaching threshold."""
        entry.drift_retests += 1
        if entry.drift_retests >= self.max_drift_retests and entry.priority > 0:
            old_prio = entry.priority
            entry.priority = 0
            if event_writer is not None:
                event_writer.append(
                    ZfEvent(
                        type="ship.queue.promoted_aging",
                        origin="kernel",
                        actor="ship-service",
                        task_id=entry.task_id or None,
                        payload={
                            "task_id": entry.task_id,
                            "candidate_ref": entry.candidate_ref,
                            "drift_retests": entry.drift_retests,
                            "old_priority": old_prio,
                            "new_priority": 0,
                        },
                    )
                )
            return True
        return False

    def order_queue(self, entries: list[LandingQueueEntry]) -> list[LandingQueueEntry]:
        """Sort queue by priority ascending (P0 first), preserving FIFO order within priority."""
        return [e for _, e in sorted(enumerate(entries), key=lambda pair: (pair[1].priority, pair[0]))]

    def speculative_batch_land(
        self,
        project_root: Path,
        state_dir: Path,
        *,
        target_branch: str,
        entries: list[LandingQueueEntry],
        final_command: str = "",
    ) -> dict[str, Any]:
        """Land up to ``batch_max_size`` conflict-free candidates in one gate run; bisect on failure."""
        ordered = self.order_queue(entries)[: self.batch_max_size]
        landed: list[str] = []
        failed: list[dict[str, str]] = []
        gate_runs = 0

        def _try_group(group: list[LandingQueueEntry]) -> None:
            nonlocal gate_runs
            if not group:
                return
            head_proc = _run_git(project_root, "rev-parse", f"refs/heads/{target_branch}")
            if head_proc.returncode != 0:
                for item in group:
                    failed.append({"task_id": item.task_id, "reason": "target branch missing"})
                return
            expected_old = head_proc.stdout.strip()

            # Pre-filter conflict-free subset against current target_branch
            compatible: list[LandingQueueEntry] = []
            for item in group:
                pf = preflight_merge_tree_check(project_root, target_branch, item.candidate_ref)
                if pf.has_conflict:
                    failed.append({
                        "task_id": item.task_id,
                        "reason": "preflight conflict: " + ", ".join(pf.conflict_files),
                    })
                else:
                    compatible.append(item)
            if not compatible:
                return

            wt = _prepare_ship_worktree(project_root, state_dir, expected_old)
            merge_ok = True
            merge_err = ""
            try:
                for item in compatible:
                    ok, cfiles, err = _apply_ref_in_worktree(wt, item.candidate_ref, strategy=item.strategy)
                    if not ok:
                        merge_ok = False
                        merge_err = f"batch conflict on {item.task_id}: {', '.join(cfiles) or err}"
                        break
                if merge_ok:
                    gate_runs += 1
                    gate_err = _run_final_gate_in_worktree(wt, final_command)
                    if not gate_err:
                        new_head = _run_git(wt, "rev-parse", "HEAD").stdout.strip()
                        cas = _run_git(
                            project_root,
                            "update-ref",
                            f"refs/heads/{target_branch}",
                            new_head,
                            expected_old,
                        )
                        if cas.returncode == 0:
                            landed.extend(item.task_id for item in compatible)
                            return
                        gate_err = f"CAS advance failed: {cas.stderr.strip()}"
                    merge_ok = False
                    merge_err = gate_err
            finally:
                _cleanup_ship_worktree(project_root, wt)

            if not merge_ok:
                if len(compatible) == 1:
                    failed.append({"task_id": compatible[0].task_id, "reason": merge_err})
                    return
                mid = len(compatible) // 2
                _try_group(compatible[:mid])
                _try_group(compatible[mid:])

        _try_group(ordered)
        return {
            "ok": len(landed) > 0 and len(failed) == 0,
            "landed_task_ids": landed,
            "failed": failed,
            "gate_runs": gate_runs,
        }


__all__ = [
    "IsolatedShipOutcome",
    "LandingQueueEntry",
    "LandingQueueScheduler",
    "bootstrap_worktree",
    "prune_worktrees",
    "serialized_fetch",
    "ship_in_isolated_worktree",
]
