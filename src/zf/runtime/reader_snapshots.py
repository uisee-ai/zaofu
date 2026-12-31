"""Commit-keyed shared read-only worktree snapshot pool (ZF-SPEC-005)."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import subprocess
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from zf.core.config.schema import RoleConfig, ZfConfig
from zf.core.safety import PathGuard, assert_owned_workdir, write_workdir_owner_marker
from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import locked_path
from zf.runtime.setup_execution import (
    evaluate_setup_trust,
    heal_empty_worktree_shell,
    non_interactive_git_env,
    run_teardown_hook,
)
from zf.runtime.workspace_retention import workspace_retention_reason
from zf.runtime.worktree_env import provision_worktree_env, run_project_setup

SNAPSHOT_SCHEMA_VERSION = "reader-snapshot.v1"
_PLAN_AUTHORING_READER_ROLES = frozenset({
    "planner",
    "plan-author",
    "prd-author",
    "task-map-synth",
})
_PURE_READ_ROLE_NAMES = frozenset({
    "arch",
    "architect",
    "research",
    "researcher",
    "planner",
    "plan-author",
    "plan-reviewer",
    "plan-critic",
    "prd-author",
    "prd-critic",
    "task-map-synth",
    "run-manager",
    "orchestrator",
})


class ReaderSnapshotError(RuntimeError):
    """Base error for reader snapshot provisioning and binding."""


class SetupApprovalRequiredError(ReaderSnapshotError):
    """Raised when an untrusted or unapproved setup script blocks runnable prep."""

    def __init__(self, reason: str, *, digest: str) -> None:
        super().__init__(reason)
        self.digest = digest
        self.failure_class = "setup_script_approval_required"


@dataclass(frozen=True)
class ReaderSnapshotLease:
    snapshot_id: str
    snapshot_dir: str
    project_path: str
    commit: str
    tier: str  # source_only | runnable
    status: str
    exclusive: bool
    reused: bool
    upgraded: bool
    shell_healed: bool
    scratch_dir: str
    env_overrides: dict[str, str]
    lease_path: str
    untrusted_source: bool = False


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _op_digest(operation_id: str, role_instance: str) -> str:
    seed = f"{operation_id}|{role_instance}" if operation_id else role_instance
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def _read_meta(snapshot_dir: Path) -> dict[str, Any]:
    try:
        data = json.loads((snapshot_dir / "meta.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _write_meta(snapshot_dir: Path, payload: dict[str, Any]) -> None:
    atomic_write_text(
        snapshot_dir / "meta.json",
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
    )


def _active_leases(snapshot_dir: Path) -> list[dict[str, Any]]:
    refs_dir = snapshot_dir / "refs"
    if not refs_dir.is_dir():
        return []
    leases: list[dict[str, Any]] = []
    for entry in sorted(refs_dir.glob("*.json")):
        try:
            data = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            data.setdefault("lease_path", str(entry))
            leases.append(data)
    return leases


def _scratch_env_overrides(scratch_dir: Path) -> dict[str, str]:
    cache_root = scratch_dir / "caches"
    pytest_cache = cache_root / "pytest"
    ruff_cache = cache_root / "ruff"
    mypy_cache = cache_root / "mypy"
    tmp_dir = scratch_dir / "tmp"
    for folder in (pytest_cache, ruff_cache, mypy_cache, tmp_dir):
        folder.mkdir(parents=True, exist_ok=True)
    return {
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": str(tmp_dir),
        "COVERAGE_FILE": str(cache_root / ".coverage"),
        "RUFF_CACHE_DIR": str(ruff_cache),
        "MYPY_CACHE_DIR": str(mypy_cache),
        "PYTEST_ADDOPTS": f"-o cache_dir={pytest_cache}",
        "ZF_READER_SCRATCH_DIR": str(scratch_dir),
    }


def resolve_reader_tier(
    role: RoleConfig,
    *,
    requested_tier: str = "",
    requires_runnable: bool = False,
) -> str:
    """Resolve effective reader snapshot tier: source_only | runnable | exclusive."""
    explicit = str(requested_tier or "").strip().lower()
    if explicit in {"source_only", "runnable", "exclusive"}:
        return explicit
    configured = str(getattr(role, "reader_workspace_tier", "auto") or "auto").strip().lower()
    if configured in {"source_only", "runnable", "exclusive"}:
        return configured
    if requires_runnable:
        return "runnable"
    base_name = str(role.name or role.instance_id or "").strip().lower()
    if base_name in _PURE_READ_ROLE_NAMES or base_name.startswith(("research", "plan-", "prd-")) or base_name.endswith("-scan"):
        return "source_only"
    return "runnable"


class ReaderSnapshotPool:
    """Manage immutable commit-keyed shared/exclusive read-only worktree snapshots."""

    def __init__(
        self,
        *,
        state_dir: Path,
        project_root: Path,
        config: ZfConfig,
    ) -> None:
        self.state_dir = state_dir.resolve(strict=False)
        self.project_root = project_root.resolve(strict=False)
        self.config = config
        raw_root = Path(config.runtime.workdirs.root)
        if raw_root.is_absolute():
            workdirs_root = raw_root
        elif raw_root.parts and raw_root.parts[0] == ".zf":
            workdirs_root = self.state_dir.joinpath(*raw_root.parts[1:])
        else:
            workdirs_root = self.project_root / raw_root
        self.root = workdirs_root / "snapshots"
        PathGuard.assert_under(self.root, self.state_dir)

    @staticmethod
    def _git(cwd: Path, *args: str) -> str:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            env=non_interactive_git_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip()
            raise ReaderSnapshotError(f"git {' '.join(args)} failed in {cwd}: {detail}")
        return result.stdout

    def resolve_commit(self, target_ref: str) -> str:
        ref = str(target_ref or "HEAD").strip() or "HEAD"
        candidates = [ref] if (ref == "HEAD" or ref.startswith("refs/")) else [f"refs/heads/{ref}", ref]
        last_err = ""
        for candidate in candidates:
            try:
                return self._git(self.project_root, "rev-parse", f"{candidate}^{{commit}}").strip()
            except ReaderSnapshotError as exc:
                last_err = str(exc)
        raise ReaderSnapshotError(f"cannot resolve commit for {ref!r}: {last_err}")

    def _select_slot(
        self,
        *,
        commit: str,
        tier: str,
        operation_id: str,
        role_instance: str,
    ) -> tuple[Path, str, bool]:
        """Return (snapshot_dir, effective_tier, exclusive) respecting taint & bypass rules."""
        short = commit[:16]
        if tier == "exclusive":
            op_key = _op_digest(operation_id or f"ex-{_now_iso()}", role_instance)
            return self.root / "exclusive" / f"{short}-{op_key}", "runnable", True
        role_base = str(role_instance or "").strip().lower()
        if tier == "source_only" and role_base in _PLAN_AUTHORING_READER_ROLES:
            op_key = _op_digest(operation_id or f"plan-{_now_iso()}", role_instance)
            return self.root / "exclusive" / f"{short}-{op_key}", "source_only", True

        base_shared = self.root / "shared" / short
        shared_slot = self._latest_non_tainted_slot(self.root / "shared", short)

        if tier == "source_only":
            return shared_slot, "source_only", False

        # tier == "runnable":
        meta = _read_meta(shared_slot)
        if meta.get("status") == "ready" and meta.get("tier") == "runnable":
            return shared_slot, "runnable", False
        if meta.get("status") == "ready" and meta.get("tier") == "source_only":
            if not _active_leases(shared_slot):
                return shared_slot, "runnable", False
            # RW-01-D: active readers hold source_only -> bypass to runnable slot without blocking.
            runnable_slot = self._latest_non_tainted_slot(self.root / "runnable", short)
            return runnable_slot, "runnable", False
        if shared_slot == base_shared and not shared_slot.exists():
            return shared_slot, "runnable", False
        return shared_slot, "runnable", False

    def _latest_non_tainted_slot(self, bucket: Path, short: str) -> Path:
        primary = bucket / short
        meta = _read_meta(primary)
        if meta.get("status") != "tainted":
            return primary
        rev = 2
        while True:
            candidate = bucket / f"{short}-r{rev}"
            c_meta = _read_meta(candidate)
            if not candidate.exists() or c_meta.get("status") != "tainted":
                return candidate
            rev += 1

    def acquire(
        self,
        role: RoleConfig,
        target_ref: str,
        *,
        requested_tier: str = "",
        requires_runnable: bool = False,
        operation_id: str = "",
        run_id: str = "",
        fanout_id: str = "",
        untrusted_source: bool = False,
        cancel_event: threading.Event | None = None,
        on_progress: Callable[[dict[str, object]], None] | None = None,
    ) -> ReaderSnapshotLease:
        """Acquire a lease on an immutable commit snapshot (singleflight-safe)."""
        commit = self.resolve_commit(target_ref)
        tier_req = resolve_reader_tier(
            role,
            requested_tier=requested_tier,
            requires_runnable=requires_runnable,
        )
        snapshot_dir, effective_tier, exclusive = self._select_slot(
            commit=commit,
            tier=tier_req,
            operation_id=operation_id,
            role_instance=role.instance_id or role.name,
        )
        snapshot_dir.parent.mkdir(parents=True, exist_ok=True)
        lock_file = snapshot_dir.parent / f".{snapshot_dir.name}.prepare.lock"

        reused = False
        upgraded = False
        shell_healed = False

        with locked_path(lock_file, timeout_seconds=600.0):
            # Re-check under the singleflight lock in case a concurrent preparer finished
            # or a reader tainted/occupied the slot while we waited.
            meta = _read_meta(snapshot_dir)
            if meta.get("status") == "tainted":
                snapshot_dir, effective_tier, exclusive = self._select_slot(
                    commit=commit,
                    tier=tier_req,
                    operation_id=operation_id,
                    role_instance=role.instance_id or role.name,
                )
                meta = _read_meta(snapshot_dir)

            project_path = snapshot_dir / "project"
            can_reuse = (
                meta.get("status") == "ready"
                and meta.get("commit") == commit
                and (project_path / ".git").exists()
                and (
                    meta.get("tier") == effective_tier
                    or (meta.get("tier") == "runnable" and effective_tier == "source_only")
                )
            )
            if can_reuse:
                head = self._git(project_path, "rev-parse", "HEAD").strip()
                if head == commit:
                    reused = True
                    effective_tier = str(meta.get("tier") or effective_tier)
                else:
                    can_reuse = False

            if not can_reuse:
                was_source_only = (
                    meta.get("status") == "ready"
                    and meta.get("tier") == "source_only"
                    and meta.get("commit") == commit
                    and effective_tier == "runnable"
                    and (project_path / ".git").exists()
                )
                if was_source_only and _active_leases(snapshot_dir):
                    # Active source_only readers appeared before we acquired lock -> bypass!
                    snapshot_dir = self._latest_non_tainted_slot(self.root / "runnable", commit[:16])
                    project_path = snapshot_dir / "project"
                    meta = _read_meta(snapshot_dir)
                    was_source_only = False

                upgraded = was_source_only
                shell_healed = self._prepare_slot_locked(
                    snapshot_dir=snapshot_dir,
                    project_path=project_path,
                    commit=commit,
                    effective_tier=effective_tier,
                    exclusive=exclusive,
                    upgrading=was_source_only,
                    previous_meta=meta,
                    untrusted_source=untrusted_source,
                    cancel_event=cancel_event,
                    on_progress=on_progress,
                )

            # Register lease while still inside the lock so GC/upgrade observes it atomically.
            role_id = role.instance_id or role.name
            op_key = _op_digest(operation_id or f"lease-{role_id}", role_id)
            refs_dir = snapshot_dir / "refs"
            refs_dir.mkdir(parents=True, exist_ok=True)
            lease_path = refs_dir / f"{op_key}.json"
            scratch_dir = self.state_dir / "tmp" / "reader-ops" / op_key
            scratch_dir.mkdir(parents=True, exist_ok=True)
            env_overrides = _scratch_env_overrides(scratch_dir)
            lease_record = {
                "snapshot_id": snapshot_dir.relative_to(self.root).as_posix(),
                "role_instance": role_id,
                "operation_id": operation_id,
                "run_id": run_id,
                "fanout_id": fanout_id,
                "commit": commit,
                "tier": effective_tier,
                "pid": os.getpid(),
                "acquired_at": _now_iso(),
                "scratch_dir": str(scratch_dir),
            }
            atomic_write_text(lease_path, json.dumps(lease_record, ensure_ascii=False, indent=2) + "\n")
            current_meta = _read_meta(snapshot_dir)
            if current_meta:
                roles_seen = sorted(set(current_meta.get("roles") or []) | {role_id})
                current_meta["roles"] = roles_seen
                current_meta["updated_at"] = _now_iso()
                _write_meta(snapshot_dir, current_meta)

        return ReaderSnapshotLease(
            snapshot_id=snapshot_dir.relative_to(self.root).as_posix(),
            snapshot_dir=str(snapshot_dir),
            project_path=str(project_path),
            commit=commit,
            tier=effective_tier,
            status="ready",
            exclusive=exclusive,
            reused=reused,
            upgraded=upgraded,
            shell_healed=shell_healed,
            scratch_dir=str(scratch_dir),
            env_overrides=env_overrides,
            lease_path=str(lease_path),
            untrusted_source=untrusted_source,
        )

    def _prepare_slot_locked(
        self,
        *,
        snapshot_dir: Path,
        project_path: Path,
        commit: str,
        effective_tier: str,
        exclusive: bool,
        upgrading: bool,
        previous_meta: dict[str, Any],
        untrusted_source: bool,
        cancel_event: threading.Event | None,
        on_progress: Callable[[dict[str, object]], None] | None,
    ) -> bool:
        snapshot_id = snapshot_dir.relative_to(self.root).as_posix()
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        write_workdir_owner_marker(
            snapshot_dir,
            project_name=self.config.project.name,
            instance_id=f"snapshot:{snapshot_id}",
            project_root=self.project_root,
            created_by="zf-reader-snapshot-pool",
        )
        # RW-02-E: an interrupted "preparing" slot is never trusted; rebuild cleanly.
        interrupted = previous_meta.get("status") == "preparing"
        shell_healed = False
        if project_path.exists() and not (project_path / ".git").exists():
            shell_healed = heal_empty_worktree_shell(
                project_path,
                extra_known_caches=self.config.runtime.workdirs.provision_paths,
            )

        _write_meta(snapshot_dir, {
            "schema": SNAPSHOT_SCHEMA_VERSION,
            "snapshot_id": snapshot_id,
            "commit": commit,
            "tier": effective_tier,
            "exclusive": exclusive,
            "status": "preparing",
            "untrusted_source": untrusted_source,
            "updated_at": _now_iso(),
            "created_at": previous_meta.get("created_at") or _now_iso(),
        })

        def _emit(stage: str, detail: str = "") -> None:
            if on_progress is not None:
                try:
                    on_progress({
                        "snapshot_id": snapshot_id,
                        "commit": commit,
                        "tier": effective_tier,
                        "stage": stage,
                        "detail": detail,
                    })
                except Exception:
                    pass

        try:
            if not upgrading or interrupted or not (project_path / ".git").exists():
                _emit("git_checkout", commit[:12])
                if (project_path / ".git").exists():
                    self._git(project_path, "reset", "--hard", "HEAD")
                    self._git(project_path, "clean", "-fd")
                    self._git(project_path, "checkout", "--detach", commit)
                else:
                    self._git(self.project_root, "worktree", "prune")
                    self._git(
                        self.project_root,
                        "worktree",
                        "add",
                        "--detach",
                        str(project_path),
                        commit,
                    )
            head = self._git(project_path, "rev-parse", "HEAD").strip()
            if head != commit:
                raise ReaderSnapshotError(
                    f"snapshot HEAD {head[:12]} != target commit {commit[:12]}"
                )

            if effective_tier == "runnable":
                # RW-06: enforce setup script trust / approval gate before execution.
                trust = evaluate_setup_trust(
                    self.state_dir,
                    self.config.project.setup_script,
                    untrusted_source=untrusted_source,
                    policy=getattr(self.config.project, "setup_trust_policy", "trust"),
                    local_setup_script=getattr(self.config.project, "local_setup_script", ""),
                )
                if not trust.allowed:
                    _write_meta(snapshot_dir, {
                        "schema": SNAPSHOT_SCHEMA_VERSION,
                        "snapshot_id": snapshot_id,
                        "commit": commit,
                        "tier": effective_tier,
                        "exclusive": exclusive,
                        "status": "approval_required",
                        "untrusted_source": untrusted_source,
                        "pending_setup_digest": trust.digest,
                        "reason": trust.reason,
                        "updated_at": _now_iso(),
                        "created_at": previous_meta.get("created_at") or _now_iso(),
                    })
                    raise SetupApprovalRequiredError(trust.reason, digest=trust.digest)

                _emit("env_provision", "provisioning dependencies")
                provision_worktree_env(
                    project_path,
                    self.project_root,
                    self.config.runtime.workdirs.provision_paths,
                    bootstrap_uv_dev=True,
                    copy_paths=getattr(self.config.runtime.workdirs, "copy_paths", []),
                    python_extras=getattr(self.config.project, "python_setup_extras", ["dev"]),
                    state_dir=self.state_dir,
                    workspace_kind="commit_snapshot",
                    target_ref=commit,
                    cancel_event=cancel_event,
                )
                effective_script = trust.effective_script
                setup_steps = (
                    [effective_script]
                    if trust.used_local_override
                    else (getattr(self.config.project, "setup_steps", []) or ([effective_script] if effective_script else []))
                )
                if setup_steps:
                    _emit("project_setup", f"{len(setup_steps)} step(s)")
                    result = run_project_setup(
                        project_path,
                        effective_script,
                        marker_dir=snapshot_dir,
                        setup_inputs=getattr(self.config.project, "setup_inputs", []),
                        required_paths=self.config.runtime.workdirs.required_paths,
                        setup_scope=self.config.project.setup_scope,
                        project_root=self.project_root,
                        state_dir=self.state_dir,
                        workspace_kind="commit_snapshot",
                        target_ref=commit,
                        setup_steps=setup_steps,
                        cancel_event=cancel_event,
                        on_progress=on_progress,
                    )
                    if not result.ok:
                        if result.enospc:
                            self._cleanup_partial_env_on_enospc(project_path)
                        from zf.runtime.required_environment import raise_reader_setup_error

                        raise_reader_setup_error(project_path, result)
                from zf.runtime.required_environment import require_workspace_environment

                require_workspace_environment(
                    project_path,
                    self.config.runtime.workdirs.required_paths,
                    qualified_setup=bool(setup_steps),
                    bootstrap_uv_dev=True,
                    python_extras=getattr(self.config.project, "python_setup_extras", ["dev"]),
                )

            _write_meta(snapshot_dir, {
                "schema": SNAPSHOT_SCHEMA_VERSION,
                "snapshot_id": snapshot_id,
                "commit": commit,
                "tier": effective_tier,
                "exclusive": exclusive,
                "status": "ready",
                "untrusted_source": untrusted_source,
                "shell_healed": shell_healed,
                "updated_at": _now_iso(),
                "created_at": previous_meta.get("created_at") or _now_iso(),
            })
            _emit("ready", commit[:12])
            return shell_healed
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                self._cleanup_partial_env_on_enospc(project_path)
            raise

    @staticmethod
    def _cleanup_partial_env_on_enospc(project_path: Path) -> None:
        """Remove partial heavyweight env directories after ENOSPC so disk recovers."""
        for rel in (".venv", "node_modules"):
            target = project_path / rel
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target, ignore_errors=True)

    def release_lease(self, lease: ReaderSnapshotLease | Path) -> bool:
        path = Path(lease.lease_path) if isinstance(lease, ReaderSnapshotLease) else Path(lease)
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False

    def active_lease_for_role(self, role_instance: str) -> ReaderSnapshotLease | None:
        """Return the most recent ready active snapshot lease held by role_instance, if any."""
        if not role_instance or not self.root.is_dir():
            return None
        matches: list[tuple[str, Path, dict[str, Any], dict[str, Any]]] = []
        for bucket in ("shared", "runnable", "exclusive"):
            bucket_dir = self.root / bucket
            if not bucket_dir.is_dir():
                continue
            for snap_dir in bucket_dir.iterdir():
                meta = _read_meta(snap_dir)
                if meta.get("status") != "ready" or not (snap_dir / "project" / ".git").exists():
                    continue
                for rec in _active_leases(snap_dir):
                    if str(rec.get("role_instance") or "") == role_instance:
                        matches.append((str(rec.get("acquired_at") or ""), snap_dir, meta, rec))
        if not matches:
            return None
        matches.sort(key=lambda item: item[0], reverse=True)
        _, snap_dir, meta, rec = matches[0]
        scratch_dir = Path(str(rec.get("scratch_dir") or self.state_dir / "tmp" / "reader-ops" / role_instance))
        return ReaderSnapshotLease(
            snapshot_id=str(rec.get("snapshot_id") or snap_dir.relative_to(self.root).as_posix()),
            snapshot_dir=str(snap_dir),
            project_path=str(snap_dir / "project"),
            commit=str(rec.get("commit") or meta.get("commit") or ""),
            tier=str(rec.get("tier") or meta.get("tier") or "source_only"),
            status="ready",
            exclusive=bool(meta.get("exclusive", False)),
            reused=True,
            upgraded=False,
            shell_healed=False,
            scratch_dir=str(scratch_dir),
            env_overrides=_scratch_env_overrides(scratch_dir),
            lease_path=str(rec.get("lease_path") or ""),
            untrusted_source=bool(meta.get("untrusted_source", False)),
        )

    def find_snapshot_dir(self, path: Path) -> Path | None:
        resolved = path.resolve(strict=False)
        root = self.root.resolve(strict=False)
        if not resolved.is_relative_to(root):
            return None
        rel = resolved.relative_to(root)
        if len(rel.parts) < 2:
            return None
        return root / rel.parts[0] / rel.parts[1]

    def is_snapshot_tainted(self, path: Path) -> bool:
        snap_dir = self.find_snapshot_dir(path)
        if snap_dir is None:
            return False
        return _read_meta(snap_dir).get("status") == "tainted"

    def check_and_quarantine_if_dirty(
        self,
        path: Path,
        *,
        actor: str = "",
        operation_id: str = "",
        trigger_event: str = "",
    ) -> dict[str, Any]:
        """Detect protected-source mutations on a snapshot and mark it tainted without resetting active siblings."""
        from zf.runtime.workdirs import WorkdirManager

        snap_dir = self.find_snapshot_dir(path)
        if snap_dir is None:
            return {"dirty": False, "tainted": False, "status": ""}
        project_path = snap_dir / "project"
        if not (project_path / ".git").exists():
            return {"dirty": False, "tainted": False, "status": ""}
        manager = WorkdirManager(
            state_dir=self.state_dir,
            project_root=self.project_root,
            config=self.config,
        )
        raw_status = self._git(project_path, "status", "--porcelain", "-uall")
        reportable = manager._reader_reportable_status(project_path, raw_status)
        meta = _read_meta(snap_dir)
        if meta.get("exclusive"):
            filtered = [
                line for line in reportable.splitlines()
                if not (
                    line.startswith("?? ")
                    and line[3:].strip().startswith(("docs/plans/", "artifacts/plan/"))
                )
            ]
            reportable = "\n".join(filtered)
        if not reportable.strip():
            return {"dirty": False, "tainted": self.is_snapshot_tainted(snap_dir), "status": ""}

        classification = manager.classify_reader_status(reportable)
        meta.update({
            "status": "tainted",
            "tainted_at": _now_iso(),
            "tainted_by": actor,
            "tainted_operation_id": operation_id,
            "tainted_trigger": trigger_event,
            "tainted_status": reportable,
            "tainted_classification": classification,
            "updated_at": _now_iso(),
        })
        _write_meta(snap_dir, meta)
        return {
            "dirty": True,
            "tainted": True,
            "reset": False,
            "snapshot_id": meta.get("snapshot_id", ""),
            "status": reportable,
            **classification,
        }

    def _iter_snapshot_dirs(self) -> list[Path]:
        if not self.root.is_dir():
            return []
        found: list[Path] = []
        for bucket in ("shared", "runnable", "exclusive"):
            bucket_dir = self.root / bucket
            if not bucket_dir.is_dir():
                continue
            for entry in sorted(bucket_dir.iterdir()):
                if entry.is_dir() and not entry.name.startswith("."):
                    found.append(entry)
        return found

    def doctor(self, *, mailbox_held_roles: set[str] | None = None) -> list[dict[str, Any]]:
        """Inspect all commit snapshots and report health, active leases, and reclaimability."""
        held_roles = mailbox_held_roles or set()
        rows: list[dict[str, Any]] = []
        for snap_dir in self._iter_snapshot_dirs():
            meta = _read_meta(snap_dir)
            leases = _active_leases(snap_dir)
            project_path = snap_dir / "project"
            issues: list[str] = []
            try:
                assert_owned_workdir(snap_dir, state_dir=self.state_dir)
            except Exception as exc:
                issues.append(str(exc))
            status = str(meta.get("status") or "unknown")
            if status == "tainted":
                issues.append("snapshot is tainted by source mutation")
            elif status == "preparing":
                issues.append("interrupted preparing snapshot")
            elif status == "approval_required":
                issues.append("waiting for setup script approval")
            if not (project_path / ".git").exists():
                issues.append("missing git worktree link")
            elif status == "ready":
                try:
                    head = self._git(project_path, "rev-parse", "HEAD").strip()
                    if meta.get("commit") and head != meta.get("commit"):
                        issues.append(f"HEAD {head[:12]} != expected {str(meta['commit'])[:12]}")
                except ReaderSnapshotError as exc:
                    issues.append(str(exc))
            retention = ""
            if leases:
                retention = f"active leases ({len(leases)})"
            elif any(str(role_name) in held_roles for role_name in (meta.get("roles") or [])):
                retention = "held by open durable mailbox obligation"
            elif (project_path / ".git").exists():
                retention = workspace_retention_reason(
                    project_path,
                    provision_paths=self.config.runtime.workdirs.provision_paths,
                )
            rows.append({
                "snapshot_id": meta.get("snapshot_id") or snap_dir.relative_to(self.root).as_posix(),
                "path": str(snap_dir),
                "commit": str(meta.get("commit") or ""),
                "tier": str(meta.get("tier") or ""),
                "status": status,
                "exclusive": bool(meta.get("exclusive", False)),
                "active_leases": len(leases),
                "issues": issues,
                "retention_reason": retention,
                "reclaimable": not leases and not retention,
                "updated_at": str(meta.get("updated_at") or ""),
            })
        return rows

    def clean(
        self,
        *,
        dry_run: bool = False,
        include_idle: bool = True,
        max_retained: int | None = None,
        mailbox_held_roles: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Safely reclaim unheld tainted, interrupted preparing, and excess idle snapshots."""
        limit = (
            self.config.runtime.workdirs.snapshot_max_retained
            if max_retained is None
            else max(0, int(max_retained))
        )
        rows = self.doctor(mailbox_held_roles=mailbox_held_roles)
        idle_ready = sorted(
            [r for r in rows if r["status"] == "ready" and r["active_leases"] == 0],
            key=lambda r: str(r.get("updated_at") or ""),
            reverse=True,
        )
        keep_ids = {r["snapshot_id"] for r in idle_ready[:limit]} if not include_idle else set()
        results: list[dict[str, Any]] = []
        teardown_script = str(getattr(self.config.project, "teardown_script", "") or "").strip()
        teardown_timeout = float(getattr(self.config.project, "teardown_timeout_seconds", 60) or 60)

        for row in rows:
            snap_dir = Path(row["path"])
            status = row["status"]
            should_consider = status in {"tainted", "preparing", "approval_required", "unknown"} or (
                status == "ready" and row["snapshot_id"] not in keep_ids
            )
            if not should_consider:
                continue
            if row["active_leases"] > 0 or row["retention_reason"]:
                results.append({
                    "snapshot_id": row["snapshot_id"],
                    "action": "retained",
                    "reason": row["retention_reason"] or "active leases",
                })
                continue
            if dry_run:
                results.append({
                    "snapshot_id": row["snapshot_id"],
                    "action": "would_remove",
                    "status": status,
                })
                continue
            project_path = snap_dir / "project"
            if teardown_script and project_path.is_dir():
                td = run_teardown_hook(
                    project_path,
                    teardown_script,
                    project_root=self.project_root,
                    state_dir=self.state_dir,
                    workspace_kind="commit_snapshot",
                    target_ref=row["commit"],
                    timeout_s=teardown_timeout,
                )
                if not td.ok:
                    results.append({
                        "snapshot_id": row["snapshot_id"],
                        "action": "retained",
                        "reason": f"teardown hook failed: {td.output}",
                    })
                    continue
            if (project_path / ".git").exists():
                try:
                    self._git(self.project_root, "worktree", "remove", "--force", str(project_path))
                except ReaderSnapshotError:
                    shutil.rmtree(project_path, ignore_errors=True)
                    try:
                        self._git(self.project_root, "worktree", "prune")
                    except ReaderSnapshotError:
                        pass
            shutil.rmtree(snap_dir, ignore_errors=True)
            results.append({
                "snapshot_id": row["snapshot_id"],
                "action": "removed",
                "status": status,
            })
        return results


def open_mailbox_held_roles(state_dir: Path) -> set[str]:
    """Return role instance IDs with unconsumed durable mailbox obligations."""
    from zf.core.events.log import EventLog
    from zf.runtime.call_result_envelope import canonical_json_sha256 as digest

    events_path = state_dir / "events.jsonl"
    if not events_path.is_file():
        return set()
    try:
        events = EventLog(events_path).read_all()
    except OSError:
        return set()
    accepted: dict[str, dict[str, Any]] = {}
    acked: set[tuple[str, str]] = set()
    disposed: set[tuple[str, str]] = set()
    closed_questions: set[str] = set()
    for ev in events:
        if ev.origin != "kernel":
            continue
        p = ev.payload or {}
        if ev.type == "workflow.mailbox.accepted" and p.get("message_key"):
            accepted[str(p["message_key"])] = p
        elif ev.type == "workflow.mailbox.acknowledged":
            for item in p.get("items") or ():
                if isinstance(item, dict) and item.get("message_key") and item.get("recipient") is not None:
                    acked.add((str(item["message_key"]), digest(item["recipient"])))
        elif ev.type == "workflow.mailbox.disposition" and p.get("status") in {"cancelled", "timed_out"}:
            if p.get("message_key") and p.get("recipient_digest"):
                disposed.add((str(p["message_key"]), str(p["recipient_digest"])))
        elif ev.type == "workflow.mailbox.question" and p.get("action") in {"answer", "cancel"}:
            if p.get("message_key"):
                closed_questions.add(str(p["message_key"]))
    held: set[str] = set()
    for key, msg in accepted.items():
        if key in closed_questions:
            continue
        for addr in msg.get("recipients") or ():
            if not isinstance(addr, dict):
                continue
            pair = (key, digest(addr))
            if pair in acked or pair in disposed:
                continue
            for field in ("actor", "role_instance", "role", "owner"):
                val = str(addr.get(field) or "").strip()
                if val:
                    held.add(val)
    return held


def rebind_transport_expected_cwd(
    transport: Any,
    role_name: str,
    new_cwd: Path | str,
    *,
    env_overrides: dict[str, str] | None = None,
) -> bool:
    """Rebind role expected cwd across commit snapshots (RW-03-C).

    - StreamJson/headless transports update per-dispatch cwd, inject snapshot env overrides,
      and drop stale session reuse when the snapshot path changes.
    - Tmux transports update expected cwd and return False if a live pane sits in an old dir.
    """
    if transport is None:
        return True
    router = getattr(transport, "for_role", None)
    if callable(router):
        try:
            transport = router(role_name)
        except Exception:
            return True
    target = Path(new_cwd).resolve(strict=False)
    cwd_map = getattr(transport, "_cwd_by_role", None)
    if isinstance(cwd_map, dict):
        previous = cwd_map.get(role_name)
        cwd_map[role_name] = target
        env_map = getattr(transport, "_env_by_role", None)
        if isinstance(env_map, dict) and env_overrides:
            merged = dict(env_map.get(role_name) or {})
            merged.update(env_overrides)
            merged["ZF_ROLE_INSTANCE"] = role_name
            env_map[role_name] = merged
        session_used = getattr(transport, "_session_used", None)
        if (
            isinstance(session_used, set)
            and previous is not None
            and Path(previous).resolve(strict=False) != target
        ):
            session_used.discard(role_name)
        return True
    expected_map = getattr(transport, "_expected_cwds", None)
    if isinstance(expected_map, dict):
        expected_map[role_name] = target
        tmux = getattr(transport, "tmux", None)
        if getattr(tmux, "dry_run", False) or not getattr(transport, "is_alive", lambda _: False)(role_name):
            return True
        pane_path = str(getattr(transport, "pane_current_path", lambda _: "")(role_name) or "").strip()
        if not pane_path:
            return False
        return Path(pane_path).resolve(strict=False) == target
    return True
