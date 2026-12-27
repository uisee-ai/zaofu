"""Unified read-only audit and fail-closed GC for RSI worktrees, branches, and private refs."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any

from zf.core.state.atomic_io import atomic_write_text
from zf.runtime.rsi_worktree_lifecycle import (
    RSI_AUTORESEARCH_REF_PREFIX,
    RSI_LEGACY_AUTORESEARCH_BRANCH_PREFIX,
    RSI_LEGACY_REPAIR_BRANCH_PREFIX,
    RSI_REPAIR_REF_PREFIX,
    _archive_workspace_snapshot,
    _find_lease_for_worktree,
    _git_stdout,
    _pid_alive,
    _run_git,
    _sanitize_slug,
    _worktree_dirty_lines,
    delete_private_ref,
)
from zf.runtime.worktree_cleanup import MergeProofResult, prove_branch_merged


def _dir_size_bytes(path: Path) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(path, followlinks=False):
            for name in files:
                try:
                    total += (Path(root) / name).lstat().st_size
                except OSError:
                    continue
    except OSError:
        return 0
    return total


def _active_tmux_paths() -> set[str]:
    proc = subprocess.run(
        ["tmux", "list-panes", "-a", "-F", "#{pane_current_path}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return set()
    out: set[str] = set()
    for line in (proc.stdout or "").splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            out.add(str(Path(raw).resolve()))
        except OSError:
            out.add(raw)
    return out


def _is_rsi_worktree_path(path: Path, branch: str) -> bool:
    text = str(path)
    if (
        "/zf-self-repair/" in text
        or "/zaofu-autoresearch" in text
        or "/zf-rsi-slots/" in text
    ):
        return True
    if branch.startswith(RSI_LEGACY_REPAIR_BRANCH_PREFIX) or branch.startswith(
        RSI_LEGACY_AUTORESEARCH_BRANCH_PREFIX
    ):
        return True
    return False


def _parse_porcelain_worktrees(hroot: Path) -> list[dict[str, Any]]:
    proc = _run_git(hroot, "worktree", "list", "--porcelain")
    if proc.returncode != 0:
        return []
    rows: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    for line in (proc.stdout or "").splitlines():
        if not line.strip():
            if current:
                rows.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            current["path"] = value.strip()
        elif key == "HEAD":
            current["head"] = value.strip()
        elif key == "branch":
            ref = value.strip()
            current["branch_ref"] = ref
            current["branch"] = ref.removeprefix("refs/heads/")
        elif key == "detached":
            current["detached"] = True
        elif key == "prunable":
            current["prunable"] = value.strip() or "prunable"
    if current:
        rows.append(current)
    return rows


def _orphan_owned_by_repo(child: Path, hroot_common_resolved: str) -> bool:
    """Prove an unregistered orphan directory belongs to ``hroot`` via its .git pointer."""
    if not hroot_common_resolved:
        return False
    git_file = child / ".git"
    if not git_file.is_file():
        return False
    try:
        first_line = git_file.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
    except (OSError, IndexError):
        return False
    if not first_line.startswith("gitdir:"):
        return False
    raw_target = first_line.split(":", 1)[1].strip()
    if not raw_target:
        return False
    try:
        target_path = Path(raw_target)
        if not target_path.is_absolute():
            target_path = (child / target_path).resolve()
        else:
            target_path = target_path.resolve(strict=False)
        target_str = str(target_path)
    except OSError:
        return False
    return target_str == hroot_common_resolved or target_str.startswith(
        hroot_common_resolved + os.sep
    )


def _list_refs_under(hroot: Path, prefix: str) -> list[tuple[str, str]]:
    proc = _run_git(hroot, "for-each-ref", "--format=%(refname) %(objectname)", prefix)
    if proc.returncode != 0:
        return []
    rows: list[tuple[str, str]] = []
    for line in (proc.stdout or "").splitlines():
        parts = line.strip().split(" ", 1)
        if len(parts) == 2:
            rows.append((parts[0], parts[1]))
    return rows


def scan_rsi_workspaces(
    harness_root: Path,
    *,
    target_branch: str = "HEAD",
    extra_roots: tuple[Path, ...] = (),
) -> dict[str, Any]:
    """Audit all RSI worktrees, orphan dirs, legacy branches, and private refs (read-only)."""
    hroot = Path(harness_root).resolve()
    resolved_target = _git_stdout(hroot, "rev-parse", "--verify", target_branch) or "HEAD"
    tmux_paths = _active_tmux_paths()

    worktree_entries: list[dict[str, Any]] = []
    registered_paths: set[str] = set()
    checked_out_branches: set[str] = set()

    for row in _parse_porcelain_worktrees(hroot):
        wt_path = Path(str(row.get("path") or ""))
        try:
            wt_resolved = str(wt_path.resolve())
        except OSError:
            wt_resolved = str(wt_path)
        registered_paths.add(wt_resolved)
        branch = str(row.get("branch") or "")
        if branch:
            checked_out_branches.add(branch)
        if wt_resolved == str(hroot):
            continue
        if not _is_rsi_worktree_path(wt_path, branch):
            continue

        lease_path, lease = _find_lease_for_worktree(wt_path)
        owner_pid = int(lease.get("owner_pid") or 0) if lease else 0
        lease_status = str(lease.get("status") or "")
        in_tmux = any(tp == wt_resolved or tp.startswith(wt_resolved + os.sep) for tp in tmux_paths)
        active_lease = lease_status == "active" and _pid_alive(owner_pid)
        size_bytes = _dir_size_bytes(wt_path) if wt_path.exists() else 0

        if in_tmux or active_lease:
            classification = "active_protected"
            reason = "tmux_occupant" if in_tmux else f"active_lease_pid:{owner_pid}"
            dirty: list[str] = []
            proof = MergeProofResult(merged=False, proof_kind="unmerged", detail="protected")
        elif not wt_path.exists() or row.get("prunable"):
            classification = "safe_to_prune"
            reason = "prunable_missing_worktree"
            dirty = []
            proof = MergeProofResult(merged=True, proof_kind="ancestor", detail="prunable")
        else:
            dirty = _worktree_dirty_lines(wt_path)
            head_sha = str(row.get("head") or "") or _git_stdout(wt_path, "rev-parse", "HEAD")
            proof = (
                prove_branch_merged(
                    hroot,
                    branch=branch or head_sha,
                    target_branch=resolved_target,
                    allow_squash_rebase_proof=True,
                )
                if (branch or head_sha)
                else MergeProofResult(merged=False, proof_kind="unmerged", detail="missing_head")
            )
            if not dirty and proof.merged:
                classification = "safe_to_prune"
                reason = f"clean_and_merged:{proof.proof_kind}"
            elif not dirty and lease_status in {"idle", "released", "reclaimed"}:
                classification = "safe_to_prune"
                reason = f"idle_pooled_slot:{lease_status}"
            else:
                classification = "archive_then_prune"
                reasons = []
                if dirty:
                    reasons.append(f"dirty:{len(dirty)}")
                if not proof.merged:
                    reasons.append(f"unmerged:{proof.proof_kind}")
                reason = ",".join(reasons) or "unmerged"

        worktree_entries.append({
            "kind": "registered_worktree",
            "path": str(wt_path),
            "branch": branch,
            "head": str(row.get("head") or ""),
            "slot_id": str(lease.get("slot_id") or ""),
            "lease_path": str(lease_path) if lease_path else "",
            "size_bytes": size_bytes,
            "dirty_count": len(dirty),
            "merged": proof.merged,
            "proof_kind": proof.proof_kind,
            "classification": classification,
            "reason": reason,
        })

    # Detect unregistered orphan dirs inside /tmp/zf-self-repair (strictly owned
    # by ``hroot``) or caller-provided ``extra_roots``.
    hroot_common = _git_stdout(hroot, "rev-parse", "--path-format=absolute", "--git-common-dir")
    hroot_common_resolved = str(Path(hroot_common).resolve()) if hroot_common else ""
    explicit_roots = bool(extra_roots)
    if explicit_roots:
        scan_roots = list(extra_roots)
    elif os.environ.get("PYTEST_CURRENT_TEST"):
        scan_roots = []
    else:
        scan_roots = [Path(tempfile.gettempdir()) / "zf-self-repair"]
    for root_dir in scan_roots:
        if not root_dir.is_dir():
            continue
        for child in sorted(root_dir.iterdir()):
            if not child.is_dir() or child.name in {"slots", ".leases", ".locks"}:
                continue
            try:
                c_resolved = str(child.resolve())
            except OSError:
                c_resolved = str(child)
            if c_resolved in registered_paths:
                continue
            if not explicit_roots and not _orphan_owned_by_repo(child, hroot_common_resolved):
                continue
            in_tmux = any(tp == c_resolved or tp.startswith(c_resolved + os.sep) for tp in tmux_paths)
            size_bytes = _dir_size_bytes(child)
            if in_tmux:
                classification = "active_protected"
                reason = "tmux_occupant"
                dirty_count = 0
            else:
                git_marker = child / ".git"
                head = _git_stdout(child, "rev-parse", "HEAD") if git_marker.exists() else ""
                dirty = _worktree_dirty_lines(child) if head else []
                dirty_count = len(dirty)
                if not head:
                    classification = "safe_to_prune"
                    reason = "orphan_unregistered_dir_without_git_admin"
                else:
                    proof = prove_branch_merged(
                        hroot,
                        branch=head,
                        target_branch=resolved_target,
                        allow_squash_rebase_proof=True,
                    )
                    if not dirty and proof.merged:
                        classification = "safe_to_prune"
                        reason = f"orphan_clean_and_merged:{proof.proof_kind}"
                    else:
                        classification = "archive_then_prune"
                        reason = "orphan_unmerged_or_dirty"
            worktree_entries.append({
                "kind": "orphan_dir",
                "path": str(child),
                "branch": "",
                "head": "",
                "slot_id": "",
                "lease_path": "",
                "size_bytes": size_bytes,
                "dirty_count": dirty_count,
                "merged": classification == "safe_to_prune",
                "proof_kind": "orphan",
                "classification": classification,
                "reason": reason,
            })

    ref_entries: list[dict[str, Any]] = []
    for prefix, ref_kind in (
        ("refs/heads/self-repair/", "legacy_repair_branch"),
        ("refs/heads/experiment/autoresearch-", "legacy_autoresearch_branch"),
        (RSI_REPAIR_REF_PREFIX, "private_repair_ref"),
        (RSI_AUTORESEARCH_REF_PREFIX, "private_autoresearch_ref"),
    ):
        for refname, sha in _list_refs_under(hroot, prefix):
            short_branch = refname.removeprefix("refs/heads/")
            if refname.startswith("refs/heads/") and short_branch in checked_out_branches:
                continue
            proof = prove_branch_merged(
                hroot,
                branch=refname,
                target_branch=resolved_target,
                allow_squash_rebase_proof=True,
            )
            classification = "safe_to_prune" if proof.merged else "archive_then_prune"
            ref_entries.append({
                "kind": ref_kind,
                "ref": refname,
                "branch": short_branch if refname.startswith("refs/heads/") else "",
                "commit": sha,
                "merged": proof.merged,
                "proof_kind": proof.proof_kind,
                "classification": classification,
                "reason": f"merged:{proof.proof_kind}" if proof.merged else "unmerged_ref",
            })

    reclaimable_bytes = sum(
        int(row.get("size_bytes") or 0)
        for row in worktree_entries
        if row.get("classification") == "safe_to_prune"
    )
    return {
        "schema_version": "rsi-worktree-gc.v1",
        "harness_root": str(hroot),
        "target_branch": target_branch,
        "resolved_target": resolved_target,
        "worktrees": worktree_entries,
        "refs": ref_entries,
        "summary": {
            "worktrees_total": len(worktree_entries),
            "worktrees_safe_to_prune": sum(
                row["classification"] == "safe_to_prune" for row in worktree_entries
            ),
            "worktrees_archive_then_prune": sum(
                row["classification"] == "archive_then_prune" for row in worktree_entries
            ),
            "worktrees_active_protected": sum(
                row["classification"] == "active_protected" for row in worktree_entries
            ),
            "refs_total": len(ref_entries),
            "refs_safe_to_prune": sum(
                row["classification"] == "safe_to_prune" for row in ref_entries
            ),
            "refs_archive_then_prune": sum(
                row["classification"] == "archive_then_prune" for row in ref_entries
            ),
            "reclaimable_bytes": reclaimable_bytes,
        },
    }


def gc_rsi_workspaces(
    harness_root: Path,
    *,
    target_branch: str = "HEAD",
    apply: bool = False,
    archive_unmerged: bool = False,
    extra_roots: tuple[Path, ...] = (),
) -> dict[str, Any]:
    """Safely prune proven-clean RSI worktrees/refs; dry-run by default."""
    report = scan_rsi_workspaces(
        harness_root,
        target_branch=target_branch,
        extra_roots=extra_roots,
    )
    report["mode"] = "apply" if apply else "dry_run"
    report["archive_unmerged"] = bool(archive_unmerged)
    report["actions"] = []
    report["reclaimed_bytes"] = 0
    if not apply:
        return report

    hroot = Path(harness_root).resolve()
    utc_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive_root = hroot / "reports" / "worktree-archives" / f"{utc_tag}-rsi-gc"

    for row in report["worktrees"]:
        cls = row["classification"]
        wt_path = Path(row["path"])
        branch = str(row.get("branch") or "")
        kind = row["kind"]
        if cls == "active_protected":
            report["actions"].append({"target": row["path"], "action": "skipped_active", "reason": row["reason"]})
            continue
        if cls == "archive_then_prune" and not archive_unmerged:
            report["actions"].append({"target": row["path"], "action": "retained_unmerged", "reason": row["reason"]})
            continue
        archived_path = ""
        if cls == "archive_then_prune":
            archived = _archive_workspace_snapshot(
                archive_dir=archive_root,
                slug=branch or wt_path.name,
                worktree=wt_path,
                base_commit=report["resolved_target"],
                source_commit=str(row.get("head") or ""),
                reason=f"rsi_gc_archive:{row['reason']}",
            )
            if archived is None or not archived.is_file():
                report["actions"].append({"target": row["path"], "action": "retained_archive_failed", "reason": row["reason"]})
                continue
            archived_path = str(archived)
            _run_git(wt_path, "reset", "--hard", "HEAD")
            _run_git(wt_path, "clean", "-fdx")

        if kind == "orphan_dir":
            try:
                shutil.rmtree(wt_path)
                report["reclaimed_bytes"] += int(row.get("size_bytes") or 0)
                report["actions"].append({"target": row["path"], "action": "removed_orphan_dir", "archive_path": archived_path})
            except OSError as exc:
                report["actions"].append({"target": row["path"], "action": "remove_failed", "error": str(exc)})
            continue

        if wt_path.exists():
            rm = _run_git(hroot, "worktree", "remove", str(wt_path))
            if rm.returncode != 0:
                report["actions"].append({
                    "target": row["path"],
                    "action": "remove_failed",
                    "error": (rm.stderr or rm.stdout or "").strip(),
                })
                continue
        _run_git(hroot, "worktree", "prune")
        lease_p = str(row.get("lease_path") or "")
        if lease_p:
            try:
                Path(lease_p).unlink(missing_ok=True)
            except OSError:
                pass
        deleted_branch = False
        if branch:
            flag = "-d" if row.get("proof_kind") == "ancestor" else "-D"
            del_b = _run_git(hroot, "branch", flag, branch)
            deleted_branch = del_b.returncode == 0
        report["reclaimed_bytes"] += int(row.get("size_bytes") or 0)
        report["actions"].append({
            "target": row["path"],
            "action": "removed_worktree",
            "branch": branch,
            "deleted_branch": deleted_branch,
            "archive_path": archived_path,
        })

    for row in report["refs"]:
        cls = row["classification"]
        refname = str(row["ref"])
        if cls == "archive_then_prune" and not archive_unmerged:
            report["actions"].append({"target": refname, "action": "retained_unmerged_ref", "reason": row["reason"]})
            continue
        archived_path = ""
        if cls == "archive_then_prune":
            fp = _run_git(hroot, "format-patch", "--stdout", f"{report['resolved_target']}..{refname}")
            if fp.returncode == 0 and (fp.stdout or "").strip():
                archive_root.mkdir(parents=True, exist_ok=True)
                out = archive_root / f"{_sanitize_slug(refname)}.patch"
                atomic_write_text(out, fp.stdout)
                archived_path = str(out)
        if refname.startswith("refs/heads/"):
            flag = "-d" if row.get("proof_kind") == "ancestor" else "-D"
            proc = _run_git(hroot, "branch", flag, row["branch"])
            ok = proc.returncode == 0
        else:
            ok = delete_private_ref(hroot, refname)
        report["actions"].append({
            "target": refname,
            "action": "deleted_ref" if ok else "delete_ref_failed",
            "archive_path": archived_path,
        })

    _run_git(hroot, "worktree", "prune")
    return report


__all__ = [
    "gc_rsi_workspaces",
    "scan_rsi_workspaces",
]
