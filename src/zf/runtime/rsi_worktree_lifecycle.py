"""Unified RSI worktree lifecycle, detached private refs, slot pooling, and safe GC.

Addresses branch/worktree proliferation across ``self-repair`` and ``autoresearch``:
1. Phase 1: Fail-closed test isolation guard against host ZaoFu repo pollution,
   plus safe terminal workspace reclamation (failed/no_commit, applied+proven
   merged via ``worktree_cleanup.prove_branch_merged``, and discarded after
   archive proof).
2. Phase 2: Detached worktrees by default with lazy private Git refs under
   ``refs/zaofu/repairs/*`` and ``refs/zaofu/autoresearch/*`` materialized only
   when commits ahead of baseline actually exist (zero ``refs/heads/`` noise).
3. Phase 3: Bounded reusable detached worktree slot pool (``max_slots=2`` by
   default, external ``.leases/`` metadata so worktree ``git status`` stays
   clean) and fail-closed RSI audit/GC across worktrees, branches, and refs.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Callable, Mapping

from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import FileLock
from zf.runtime.worktree_cleanup import (
    MergeProofResult,
    prove_branch_merged,
    safe_cleanup_worktree_and_branch,
)

RSI_REPAIR_REF_PREFIX = "refs/zaofu/repairs/"
RSI_AUTORESEARCH_REF_PREFIX = "refs/zaofu/autoresearch/"
RSI_LEGACY_REPAIR_BRANCH_PREFIX = "self-repair/"
RSI_LEGACY_AUTORESEARCH_BRANCH_PREFIX = "experiment/autoresearch-"
DEFAULT_RSI_MAX_SLOTS = 2
_ALLOWED_WORKSPACE_MODES = frozenset({"slot_pool", "detached", "legacy_branch"})
_LEASE_SCHEMA = "rsi-worktree-lease.v1"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pid_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _sanitize_slug(raw: str, *, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(raw or "").strip()).strip("-.")
    return cleaned[:96] or fallback


def repair_private_ref_name(branch_or_slug: str) -> str:
    """Map a logical self-repair branch id to its private Git ref."""
    raw = str(branch_or_slug or "").strip()
    if raw.startswith(RSI_REPAIR_REF_PREFIX):
        return raw
    if raw.startswith("refs/heads/"):
        raw = raw[len("refs/heads/"):]
    if raw.startswith(RSI_LEGACY_REPAIR_BRANCH_PREFIX):
        raw = raw[len(RSI_LEGACY_REPAIR_BRANCH_PREFIX):]
    return f"{RSI_REPAIR_REF_PREFIX}{_sanitize_slug(raw, fallback='repair')}"


def autoresearch_private_ref_name(run_id: str) -> str:
    """Return the private Git ref for an autoresearch run with candidate commits."""
    raw = str(run_id or "").strip()
    if raw.startswith(RSI_AUTORESEARCH_REF_PREFIX):
        return raw
    return f"{RSI_AUTORESEARCH_REF_PREFIX}{_sanitize_slug(raw, fallback='run')}"


def is_valid_repair_ref(ref_or_branch: str) -> bool:
    value = str(ref_or_branch or "").strip()
    return value.startswith(RSI_LEGACY_REPAIR_BRANCH_PREFIX) or value.startswith(
        RSI_REPAIR_REF_PREFIX
    )


def effective_self_repair_workspace_mode(env: Mapping[str, str] | None = None) -> str:
    src = os.environ if env is None else env
    raw = str(src.get("ZF_SELF_REPAIR_WORKSPACE_MODE") or "").strip().lower()
    if raw in _ALLOWED_WORKSPACE_MODES:
        return raw
    return "slot_pool"


def effective_rsi_max_slots(env: Mapping[str, str] | None = None) -> int:
    src = os.environ if env is None else env
    raw = str(src.get("ZF_RSI_MAX_SLOTS") or "").strip()
    if not raw:
        return DEFAULT_RSI_MAX_SLOTS
    try:
        parsed = int(raw)
    except ValueError:
        return DEFAULT_RSI_MAX_SLOTS
    return max(1, min(8, parsed))


def assert_safe_harness_target(
    hroot: Path,
    *,
    state_dir: Path | None = None,
    runner: Callable[..., Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> None:
    """Block pytest runs from accidentally creating real git worktrees in the live ZaoFu repo."""
    src = os.environ if env is None else env
    if not src.get("PYTEST_CURRENT_TEST"):
        return
    if runner is not None and getattr(runner, "__module__", "") != "subprocess":
        # Caller explicitly mocked subprocess.run; no real git worktree mutation occurs.
        return
    allow = str(src.get("ZF_ALLOW_HOST_HARNESS_IN_TESTS") or "").strip().lower()
    if allow in {"1", "true", "yes", "on"}:
        return
    try:
        import zf

        live_package_repo = Path(zf.__file__).resolve().parents[2]
        target_root = Path(hroot).resolve()
    except (OSError, RuntimeError, IndexError):
        return
    if target_root != live_package_repo:
        return
    if state_dir is not None:
        try:
            state_resolved = str(Path(state_dir).resolve())
        except (OSError, RuntimeError):
            state_resolved = str(state_dir)
    else:
        state_resolved = ""
    raise ValueError(
        "refusing to create self-repair worktree in live host ZaoFu repository "
        f"({target_root}) during pytest (state_dir={state_resolved or 'unset'}); "
        "pass an isolated temporary git repository as root/tmp_root or patch harness_root"
    )


def _run_git(
    cwd: Path,
    *args: str,
    runner: Callable[..., Any] = subprocess.run,
) -> subprocess.CompletedProcess[str]:
    return runner(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _git_stdout(
    cwd: Path,
    *args: str,
    runner: Callable[..., Any] = subprocess.run,
) -> str:
    proc = _run_git(cwd, *args, runner=runner)
    if proc.returncode != 0 or not isinstance(proc.stdout, str):
        return ""
    return proc.stdout.strip()


def materialize_private_ref(
    harness_root: Path,
    *,
    ref_name: str,
    commit: str,
    runner: Callable[..., Any] = subprocess.run,
) -> bool:
    """Pin ``commit`` under a private ``refs/zaofu/...`` ref without polluting ``refs/heads/``."""
    target_ref = str(ref_name or "").strip()
    sha = str(commit or "").strip()
    if not sha or not (
        target_ref.startswith(RSI_REPAIR_REF_PREFIX)
        or target_ref.startswith(RSI_AUTORESEARCH_REF_PREFIX)
    ):
        return False
    proc = _run_git(harness_root, "update-ref", target_ref, sha, runner=runner)
    return proc.returncode == 0


def delete_private_ref(
    harness_root: Path,
    ref_name: str,
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> bool:
    target_ref = str(ref_name or "").strip()
    if not (
        target_ref.startswith(RSI_REPAIR_REF_PREFIX)
        or target_ref.startswith(RSI_AUTORESEARCH_REF_PREFIX)
    ):
        return False
    proc = _run_git(harness_root, "update-ref", "-d", target_ref, runner=runner)
    return proc.returncode == 0


def resolve_ref_commit(
    harness_root: Path,
    ref_name: str,
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> str:
    ref = str(ref_name or "").strip()
    if not ref:
        return ""
    return _git_stdout(harness_root, "rev-parse", "--verify", "--quiet", ref, runner=runner)


def _pool_root(base_root: Path, harness_root: Path) -> Path:
    repo_tag = hashlib.sha256(str(Path(harness_root).resolve()).encode("utf-8")).hexdigest()[:12]
    return Path(base_root) / "zf-self-repair" / "slots" / repo_tag


def _lease_path(pool_root: Path, slot_id: str) -> Path:
    return pool_root / ".leases" / f"{slot_id}.json"


def _read_lease(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_lease(path: Path, payload: dict[str, Any]) -> None:
    atomic_write_text(
        path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )


def _is_git_worktree_dir(path: Path, runner: Callable[..., Any] = subprocess.run) -> bool:
    if not path.is_dir() or not (path / ".git").exists():
        return False
    top = _git_stdout(path, "rev-parse", "--show-toplevel", runner=runner)
    try:
        return bool(top) and Path(top).resolve() == path.resolve()
    except OSError:
        return False


def _worktree_dirty_lines(path: Path, runner: Callable[..., Any] = subprocess.run) -> list[str]:
    proc = _run_git(
        path,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
        runner=runner,
    )
    if proc.returncode != 0:
        return ["<git-status-failed>"]
    return [line for line in (proc.stdout or "").splitlines() if line.strip()]


def _reset_detached_worktree_to_base(
    worktree: Path,
    *,
    target_ref: str,
    runner: Callable[..., Any] = subprocess.run,
) -> tuple[bool, str]:
    """Reset a reusable detached slot cleanly to ``target_ref`` while preserving valid external dep symlinks."""
    preserved_symlink: tuple[Path, str] | None = None
    web_nm = worktree / "web" / "node_modules"
    if web_nm.is_symlink():
        try:
            target = os.readlink(web_nm)
            if target and Path(target).is_dir():
                preserved_symlink = (web_nm, target)
                web_nm.unlink()
        except OSError:
            preserved_symlink = None

    checkout = _run_git(worktree, "checkout", "--detach", "--force", target_ref, runner=runner)
    if checkout.returncode != 0:
        return False, (checkout.stderr or checkout.stdout or "git checkout failed").strip()
    reset = _run_git(worktree, "reset", "--hard", target_ref, runner=runner)
    if reset.returncode != 0:
        return False, (reset.stderr or reset.stdout or "git reset failed").strip()
    clean = _run_git(worktree, "clean", "-fdx", runner=runner)
    if clean.returncode != 0:
        return False, (clean.stderr or clean.stdout or "git clean failed").strip()

    if preserved_symlink is not None:
        link_path, target = preserved_symlink
        try:
            link_path.parent.mkdir(parents=True, exist_ok=True)
            if not link_path.exists() and not link_path.is_symlink():
                link_path.symlink_to(target)
        except OSError:
            pass
    return True, ""


def _slot_is_reusable(
    slot_dir: Path,
    lease: dict[str, Any],
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> bool:
    status = str(lease.get("status") or "idle")
    if status in {"idle", "released", "reclaimed", ""}:
        if not slot_dir.exists():
            return True
        if not _is_git_worktree_dir(slot_dir, runner=runner):
            return False
        return not _worktree_dirty_lines(slot_dir, runner=runner)
    # Active lease: never reuse while its owner process is alive or slot is still
    # holding an un-reclaimed candidate commit/diff.
    return False


def acquire_self_repair_workspace(
    hroot: Path,
    *,
    base_root: Path,
    branch: str,
    base_commit: str,
    contract_digest: str,
    candidate_id: str,
    state_dir: Path,
    mode: str | None = None,
    max_slots: int | None = None,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Acquire an isolated self-repair worktree without polluting ``refs/heads/`` by default."""
    selected_mode = mode if mode in _ALLOWED_WORKSPACE_MODES else effective_self_repair_workspace_mode()
    slots_cap = effective_rsi_max_slots() if max_slots is None else max(1, int(max_slots))
    repair_ref = repair_private_ref_name(branch)
    target_rev = str(base_commit or "HEAD").strip() or "HEAD"

    if selected_mode == "legacy_branch":
        worktree = Path(base_root) / "zf-self-repair" / branch.replace("/", "_")
        worktree.parent.mkdir(parents=True, exist_ok=True)
        proc = runner(
            ["git", "-C", str(hroot), "worktree", "add", "-b", branch, str(worktree), "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            return {
                "ok": False,
                "stderr": proc.stderr or "",
                "worktree": worktree,
                "workspace_mode": "legacy_branch",
                "repair_ref": repair_ref,
                "slot_id": "",
            }
        return {
            "ok": True,
            "worktree": worktree,
            "workspace_mode": "legacy_branch",
            "repair_ref": repair_ref,
            "slot_id": "",
            "reused_slot": False,
        }

    if selected_mode == "slot_pool":
        proot = _pool_root(base_root, hroot)
        proot.mkdir(parents=True, exist_ok=True)
        lock_file = proot / ".locks" / "pool.lock"
        with FileLock(lock_file, timeout_seconds=60.0):
            for idx in range(slots_cap):
                slot_id = f"slot-{idx}"
                slot_dir = proot / slot_id
                lpath = _lease_path(proot, slot_id)
                lease = _read_lease(lpath)
                if not _slot_is_reusable(slot_dir, lease, runner=runner):
                    continue
                reused = False
                if slot_dir.exists() and _is_git_worktree_dir(slot_dir, runner=runner):
                    ok, err = _reset_detached_worktree_to_base(
                        slot_dir,
                        target_ref=target_rev,
                        runner=runner,
                    )
                    if not ok:
                        continue
                    reused = True
                else:
                    if slot_dir.exists():
                        continue
                    proc = runner(
                        [
                            "git", "-C", str(hroot), "worktree", "add",
                            "--detach", str(slot_dir), "HEAD",
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if proc.returncode != 0:
                        return {
                            "ok": False,
                            "stderr": proc.stderr or "",
                            "worktree": slot_dir,
                            "workspace_mode": "slot_pool",
                            "repair_ref": repair_ref,
                            "slot_id": slot_id,
                        }
                _write_lease(
                    lpath,
                    {
                        "schema_version": _LEASE_SCHEMA,
                        "status": "active",
                        "kind": "self_repair",
                        "slot_id": slot_id,
                        "worktree": str(slot_dir),
                        "harness_root": str(Path(hroot).resolve()),
                        "branch": branch,
                        "repair_ref": repair_ref,
                        "base_commit": base_commit,
                        "contract_digest": contract_digest,
                        "candidate_id": candidate_id,
                        "state_dir": str(Path(state_dir).resolve()),
                        "owner_pid": os.getpid(),
                        "acquired_at": _now_iso(),
                    },
                )
                return {
                    "ok": True,
                    "worktree": slot_dir,
                    "workspace_mode": "slot_pool",
                    "repair_ref": repair_ref,
                    "slot_id": slot_id,
                    "lease_path": str(lpath),
                    "reused_slot": reused,
                }
        # All bounded pool slots are currently leased by active/retained repairs;
        # overflow cleanly into an ephemeral detached worktree so concurrent
        # repairs never collide or overwrite each other.

    worktree = Path(base_root) / "zf-self-repair" / branch.replace("/", "_")
    worktree.parent.mkdir(parents=True, exist_ok=True)
    proc = runner(
        ["git", "-C", str(hroot), "worktree", "add", "--detach", str(worktree), "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "stderr": proc.stderr or "",
            "worktree": worktree,
            "workspace_mode": "detached",
            "repair_ref": repair_ref,
            "slot_id": "",
        }
    ephemeral_lease = Path(base_root) / "zf-self-repair" / ".leases" / f"{branch.replace('/', '_')}.json"
    _write_lease(
        ephemeral_lease,
        {
            "schema_version": _LEASE_SCHEMA,
            "status": "active",
            "kind": "self_repair_ephemeral",
            "slot_id": "",
            "worktree": str(worktree),
            "harness_root": str(Path(hroot).resolve()),
            "branch": branch,
            "repair_ref": repair_ref,
            "base_commit": base_commit,
            "contract_digest": contract_digest,
            "candidate_id": candidate_id,
            "state_dir": str(Path(state_dir).resolve()),
            "owner_pid": os.getpid(),
            "acquired_at": _now_iso(),
        },
    )
    return {
        "ok": True,
        "worktree": worktree,
        "workspace_mode": "detached",
        "repair_ref": repair_ref,
        "slot_id": "",
        "lease_path": str(ephemeral_lease),
        "reused_slot": False,
    }


def _archive_workspace_snapshot(
    *,
    archive_dir: Path,
    slug: str,
    worktree: Path,
    base_commit: str,
    source_commit: str,
    reason: str,
    runner: Callable[..., Any] = subprocess.run,
) -> Path | None:
    """Persist uncommitted diffs and/or an unmerged commit patch before reclamation."""
    sections: list[str] = []
    if source_commit and base_commit and source_commit != base_commit:
        fp = _run_git(worktree, "format-patch", "--stdout", f"{base_commit}..{source_commit}", runner=runner)
        if fp.returncode == 0 and (fp.stdout or "").strip():
            sections.append("# === COMMIT PATCH ===\n" + fp.stdout)
    diff = _run_git(worktree, "diff", "HEAD", runner=runner)
    if diff.returncode == 0 and (diff.stdout or "").strip():
        sections.append("# === UNCOMMITTED DIFF ===\n" + diff.stdout)
    untracked = _run_git(worktree, "ls-files", "--others", "--exclude-standard", runner=runner)
    untracked_files = [ln.strip() for ln in (untracked.stdout or "").splitlines() if ln.strip()]
    if untracked_files:
        untracked_lines = ["# === UNTRACKED FILES ==="]
        for rel in untracked_files[:50]:
            untracked_lines.append(f"- {rel}")
        sections.append("\n".join(untracked_lines) + "\n")
    if not sections:
        return None
    archive_dir.mkdir(parents=True, exist_ok=True)
    out_path = archive_dir / f"{_sanitize_slug(slug, fallback='repair')}.patch"
    header = (
        f"# archived_at: {_now_iso()}\n"
        f"# reason: {reason}\n"
        f"# worktree: {worktree}\n"
        f"# base_commit: {base_commit}\n"
        f"# source_commit: {source_commit}\n\n"
    )
    atomic_write_text(out_path, header + "\n".join(sections))
    return out_path


def _find_lease_for_worktree(worktree: Path) -> tuple[Path | None, dict[str, Any]]:
    resolved = str(Path(worktree).resolve())
    candidates: list[Path] = []
    parent = Path(worktree).parent
    if (parent / ".leases").is_dir():
        candidates.extend(sorted((parent / ".leases").glob("*.json")))
    if (parent.parent / ".leases").is_dir():
        candidates.extend(sorted((parent.parent / ".leases").glob("*.json")))
    for path in candidates:
        lease = _read_lease(path)
        if str(lease.get("worktree") or "") == resolved or str(lease.get("worktree") or "") == str(worktree):
            return path, lease
    return None, {}


def _prove_commit_landed(
    hroot: Path,
    *,
    commit_or_ref: str,
    target_branch: str,
    runner: Callable[..., Any] = subprocess.run,
) -> MergeProofResult:
    ref = str(commit_or_ref or "").strip()
    if not ref:
        return MergeProofResult(merged=False, proof_kind="unmerged", detail="empty commit/ref")
    if runner is subprocess.run:
        return prove_branch_merged(
            hroot,
            branch=ref,
            target_branch=target_branch,
            allow_squash_rebase_proof=True,
        )
    anc = _run_git(hroot, "merge-base", "--is-ancestor", ref, target_branch, runner=runner)
    if anc.returncode == 0:
        return MergeProofResult(merged=True, proof_kind="ancestor", detail="ancestor")
    return MergeProofResult(merged=False, proof_kind="unmerged", detail="not proven merged")


def _release_slot_or_remove_worktree(
    hroot: Path,
    *,
    worktree: Path,
    base_commit: str,
    slot_id: str,
    lease_path: Path | None,
    lease: dict[str, Any],
    runner: Callable[..., Any] = subprocess.run,
) -> tuple[str, list[str]]:
    """Return a pooled slot to idle or remove a standalone worktree cleanly."""
    effective_slot = slot_id or str(lease.get("slot_id") or "")
    if effective_slot:
        proot = worktree.parent
        lock_file = proot / ".locks" / "pool.lock"
        with FileLock(lock_file, timeout_seconds=60.0):
            target_rev = str(base_commit or "HEAD").strip() or "HEAD"
            if not _git_stdout(hroot, "rev-parse", "--verify", "--quiet", target_rev, runner=runner):
                target_rev = "HEAD"
            ok, err = _reset_detached_worktree_to_base(
                worktree,
                target_ref=target_rev,
                runner=runner,
            )
            if not ok:
                return "retained", [f"slot reset failed: {err}"]
            lpath = lease_path or _lease_path(proot, effective_slot)
            _write_lease(
                lpath,
                {
                    **lease,
                    "schema_version": _LEASE_SCHEMA,
                    "status": "idle",
                    "slot_id": effective_slot,
                    "worktree": str(worktree),
                    "harness_root": str(Path(hroot).resolve()),
                    "released_at": _now_iso(),
                },
            )
            return "slot_released", []

    rm = _run_git(hroot, "worktree", "remove", str(worktree), runner=runner)
    if rm.returncode != 0:
        return "retained", [f"git worktree remove failed: {(rm.stderr or rm.stdout or '').strip()}"]
    _run_git(hroot, "worktree", "prune", runner=runner)
    if lease_path is not None:
        try:
            lease_path.unlink(missing_ok=True)
        except OSError:
            pass
    return "cleaned", []


def reclaim_self_repair_workspace(
    *,
    harness_root: Path,
    worktree: Path,
    outcome: str,
    state_dir: Path | None = None,
    branch: str = "",
    repair_ref: str = "",
    base_commit: str = "",
    source_commit: str = "",
    target_branch: str = "HEAD",
    slot_id: str = "",
    reason: str = "",
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Safely reclaim a terminal self-repair worktree/slot and clean its ref/branch.

    Supported terminal ``outcome`` values:
    - ``failed`` / ``no_commit`` / ``cancelled`` / ``blocked``: archive any
      uncommitted delta to ``state_dir`` first, then release slot or remove
      worktree; never deletes unmerged commits silently.
    - ``applied``: requires mechanical merge/cherry-pick proof via
      ``prove_branch_merged`` before releasing slot / removing worktree and
      deleting private ref or legacy branch.
    - ``discarded``: archives the discarded commit patch into ``state_dir``
      first, then releases slot / removes worktree and deletes obsolete ref/branch.
    """
    hroot = Path(harness_root).resolve()
    wt = Path(worktree)
    effective_ref = repair_ref or (repair_private_ref_name(branch) if branch else "")
    lease_path, lease = _find_lease_for_worktree(wt) if wt.exists() else (None, {})
    effective_slot = slot_id or str(lease.get("slot_id") or "")
    result: dict[str, Any] = {
        "schema_version": "rsi-worktree-reclaim.v1",
        "outcome": outcome,
        "worktree": str(wt),
        "branch": branch,
        "repair_ref": effective_ref,
        "slot_id": effective_slot,
        "status": "retained",
        "reason": reason or outcome,
        "archive_path": "",
        "deleted_ref": False,
        "deleted_branch": False,
        "blockers": [],
    }
    if not wt.exists():
        # Still clean up dangling private ref / merged branch when proven.
        if outcome == "applied" and effective_ref:
            commit_ref = source_commit or resolve_ref_commit(hroot, effective_ref, runner=runner)
            proof = _prove_commit_landed(hroot, commit_or_ref=commit_ref, target_branch=target_branch, runner=runner)
            if proof.merged:
                result["deleted_ref"] = delete_private_ref(hroot, effective_ref, runner=runner)
        elif outcome in {"failed", "no_commit", "cancelled", "discarded"} and effective_ref:
            if outcome == "discarded" or not resolve_ref_commit(hroot, effective_ref, runner=runner):
                result["deleted_ref"] = delete_private_ref(hroot, effective_ref, runner=runner)
        result["status"] = "missing"
        return result

    if not _is_git_worktree_dir(wt, runner=runner):
        result["blockers"] = ["target is not a valid git worktree"]
        return result

    wt_head = _git_stdout(wt, "rev-parse", "HEAD", runner=runner)
    effective_commit = source_commit or wt_head
    ahead_count = 0
    if base_commit and wt_head and wt_head != base_commit:
        ahead_raw = _git_stdout(wt, "rev-list", "--count", "HEAD", f"^{base_commit}", runner=runner)
        try:
            ahead_count = int(ahead_raw or "0")
        except ValueError:
            ahead_count = 0

    if outcome in {"failed", "no_commit", "cancelled", "blocked"}:
        if ahead_count > 0:
            # Never silently discard an unmerged commit on a failure path; pin
            # its private ref so it stays inspectable and mark retained.
            if effective_ref:
                materialize_private_ref(hroot, ref_name=effective_ref, commit=wt_head, runner=runner)
            result["blockers"] = [f"worktree has {ahead_count} unmerged commit(s) ahead of base"]
            return result
        dirty = _worktree_dirty_lines(wt, runner=runner)
        if dirty:
            if state_dir is None:
                result["blockers"] = ["dirty worktree requires state_dir to archive patch before reclaim"]
                return result
            archived = _archive_workspace_snapshot(
                archive_dir=Path(state_dir) / "artifacts" / "self-repair" / "reclaimed",
                slug=f"{branch or effective_slot or wt.name}-{outcome}",
                worktree=wt,
                base_commit=base_commit,
                source_commit="",
                reason=reason or outcome,
                runner=runner,
            )
            if archived is None or not archived.is_file():
                result["blockers"] = ["failed to archive dirty worktree delta before reclaim"]
                return result
            result["archive_path"] = str(archived)
            # Clean working tree so non-forced git worktree remove / slot reset succeeds cleanly.
            _run_git(wt, "reset", "--hard", "HEAD", runner=runner)
            _run_git(wt, "clean", "-fdx", runner=runner)

        status, blockers = _release_slot_or_remove_worktree(
            hroot,
            worktree=wt,
            base_commit=base_commit,
            slot_id=effective_slot,
            lease_path=lease_path,
            lease=lease,
            runner=runner,
        )
        result["status"] = status
        result["blockers"] = blockers
        if status in {"cleaned", "slot_released"}:
            if effective_ref:
                result["deleted_ref"] = delete_private_ref(hroot, effective_ref, runner=runner)
            if branch and branch.startswith(RSI_LEGACY_REPAIR_BRANCH_PREFIX):
                del_b = _run_git(hroot, "branch", "-d", branch, runner=runner)
                result["deleted_branch"] = del_b.returncode == 0
        return result

    if outcome == "applied":
        dirty = _worktree_dirty_lines(wt, runner=runner)
        if dirty:
            result["blockers"] = ["applied repair worktree has unexpected local edits"]
            return result
        proof_ref = effective_commit or effective_ref or branch
        proof = _prove_commit_landed(
            hroot,
            commit_or_ref=proof_ref,
            target_branch=target_branch,
            runner=runner,
        )
        result["merge_proof"] = {
            "merged": proof.merged,
            "proof_kind": proof.proof_kind,
            "detail": proof.detail,
        }
        if not proof.merged:
            result["blockers"] = [f"repair commit not proven merged: {proof.detail}"]
            return result

        current_branch = _git_stdout(wt, "branch", "--show-current", runner=runner)
        if current_branch and not effective_slot and runner is subprocess.run:
            cleaned = safe_cleanup_worktree_and_branch(
                hroot,
                branch=current_branch,
                target_branch=target_branch,
                worktree_path=wt,
                evidence_archived=True,
                prove_squash_rebase_equivalence=True,
            )
            result["status"] = "cleaned" if cleaned.ok else "retained"
            result["deleted_branch"] = cleaned.deleted_branch
            result["blockers"] = list(cleaned.blockers)
            if cleaned.ok and effective_ref:
                result["deleted_ref"] = delete_private_ref(hroot, effective_ref, runner=runner)
            return result

        status, blockers = _release_slot_or_remove_worktree(
            hroot,
            worktree=wt,
            base_commit=base_commit,
            slot_id=effective_slot,
            lease_path=lease_path,
            lease=lease,
            runner=runner,
        )
        result["status"] = status
        result["blockers"] = blockers
        if status in {"cleaned", "slot_released"}:
            if effective_ref:
                result["deleted_ref"] = delete_private_ref(hroot, effective_ref, runner=runner)
            if branch and branch.startswith(RSI_LEGACY_REPAIR_BRANCH_PREFIX):
                flag = "-d" if proof.proof_kind == "ancestor" else "-D"
                del_b = _run_git(hroot, "branch", flag, branch, runner=runner)
                result["deleted_branch"] = del_b.returncode == 0
        return result

    if outcome == "discarded":
        if state_dir is None:
            result["blockers"] = ["discarded repair requires state_dir to archive patch before reclaim"]
            return result
        archived = _archive_workspace_snapshot(
            archive_dir=Path(state_dir) / "artifacts" / "self-repair" / "discarded",
            slug=f"{branch or effective_slot or wt.name}-discarded",
            worktree=wt,
            base_commit=base_commit,
            source_commit=effective_commit,
            reason=reason or "repair_closeout_discarded",
            runner=runner,
        )
        if (ahead_count > 0 or _worktree_dirty_lines(wt, runner=runner)) and (
            archived is None or not archived.is_file()
        ):
            result["blockers"] = ["failed to archive discarded repair patch"]
            return result
        if archived is not None:
            result["archive_path"] = str(archived)
        _run_git(wt, "reset", "--hard", "HEAD", runner=runner)
        _run_git(wt, "clean", "-fdx", runner=runner)
        status, blockers = _release_slot_or_remove_worktree(
            hroot,
            worktree=wt,
            base_commit=base_commit,
            slot_id=effective_slot,
            lease_path=lease_path,
            lease=lease,
            runner=runner,
        )
        result["status"] = status
        result["blockers"] = blockers
        if status in {"cleaned", "slot_released"}:
            if effective_ref:
                result["deleted_ref"] = delete_private_ref(hroot, effective_ref, runner=runner)
            if branch and branch.startswith(RSI_LEGACY_REPAIR_BRANCH_PREFIX):
                del_b = _run_git(hroot, "branch", "-D", branch, runner=runner)
                result["deleted_branch"] = del_b.returncode == 0
        return result

    result["blockers"] = [f"unsupported reclaim outcome: {outcome}"]
    return result


__all__ = [
    "DEFAULT_RSI_MAX_SLOTS",
    "RSI_AUTORESEARCH_REF_PREFIX",
    "RSI_LEGACY_AUTORESEARCH_BRANCH_PREFIX",
    "RSI_LEGACY_REPAIR_BRANCH_PREFIX",
    "RSI_REPAIR_REF_PREFIX",
    "acquire_self_repair_workspace",
    "assert_safe_harness_target",
    "autoresearch_private_ref_name",
    "delete_private_ref",
    "effective_rsi_max_slots",
    "effective_self_repair_workspace_mode",
    "is_valid_repair_ref",
    "materialize_private_ref",
    "reclaim_self_repair_workspace",
    "repair_private_ref_name",
    "resolve_ref_commit",
]
