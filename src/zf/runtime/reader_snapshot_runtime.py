"""Runtime lifecycle hooks for reader commit snapshots (leases, env, cancel, progress, taint)."""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from zf.core.config.schema import RoleConfig, ZfConfig
from zf.core.events.model import ZfEvent
from zf.core.state.atomic_io import atomic_write_text
from zf.runtime.reader_snapshots import (
    ReaderSnapshotLease,
    ReaderSnapshotPool,
    rebind_transport_expected_cwd,
)

_ACTIVE_SETUPS_LOCK = threading.Lock()
_ACTIVE_SETUPS: dict[str, dict[str, Any]] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def track_active_setup(
    *,
    key: str,
    run_id: str = "",
    role_instance: str = "",
    cancel_event: threading.Event | None = None,
) -> Iterator[threading.Event]:
    """Register a live setup cancel_event so run/dispatch cancellation kills its process tree."""
    event = cancel_event or threading.Event()
    with _ACTIVE_SETUPS_LOCK:
        _ACTIVE_SETUPS[key] = {
            "event": event,
            "run_id": str(run_id or ""),
            "role_instance": str(role_instance or ""),
            "started_at": _now_iso(),
        }
    try:
        yield event
    finally:
        with _ACTIVE_SETUPS_LOCK:
            current = _ACTIVE_SETUPS.get(key)
            if current is not None and current.get("event") is event:
                _ACTIVE_SETUPS.pop(key, None)


def cancel_active_setups(*, run_id: str = "", role_instance: str = "") -> int:
    """Signal all matching in-flight worktree setup commands to terminate immediately."""
    if not run_id and not role_instance:
        return 0
    cancelled = 0
    with _ACTIVE_SETUPS_LOCK:
        entries = list(_ACTIVE_SETUPS.values())
    for entry in entries:
        match_run = bool(run_id and entry.get("run_id") == run_id)
        match_role = bool(role_instance and entry.get("role_instance") == role_instance)
        if match_run or match_role:
            ev = entry.get("event")
            if isinstance(ev, threading.Event) and not ev.is_set():
                ev.set()
                cancelled += 1
    return cancelled


def _setup_progress_path(state_dir: Path) -> Path:
    return state_dir / "projections" / "workdirs-setup.json"


def read_setup_progress(state_dir: Path) -> dict[str, Any]:
    path = _setup_progress_path(state_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), dict):
            return data
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return {"schema": "workdirs-setup-progress.v1", "entries": {}}


def make_setup_progress_sink(
    state_dir: Path,
    *,
    entry_key: str,
    role_instance: str = "",
    run_id: str = "",
    commit: str = "",
) -> Callable[[dict[str, object]], None]:
    """Persist live setup stage/step progress atomically for CLI and Web read projections."""
    path = _setup_progress_path(state_dir)

    def _sink(event: dict[str, object]) -> None:
        data = read_setup_progress(state_dir)
        entries = dict(data.get("entries") or {})
        prior = dict(entries.get(entry_key) or {})
        prior.update({
            "key": entry_key,
            "role_instance": role_instance or str(prior.get("role_instance") or ""),
            "run_id": run_id or str(prior.get("run_id") or ""),
            "commit": commit or str(event.get("commit") or prior.get("commit") or ""),
            "snapshot_id": str(event.get("snapshot_id") or prior.get("snapshot_id") or ""),
            "tier": str(event.get("tier") or prior.get("tier") or ""),
            "stage": str(event.get("stage") or prior.get("stage") or ""),
            "detail": str(event.get("detail") or ""),
            "step_index": event.get("step_index", prior.get("step_index")),
            "step_total": event.get("step_total", prior.get("step_total")),
            "updated_at": _now_iso(),
        })
        entries[entry_key] = prior
        # Keep bounded latest 64 setup progress entries.
        if len(entries) > 64:
            ordered = sorted(entries.items(), key=lambda kv: str(kv[1].get("updated_at") or ""))
            entries = dict(ordered[-64:])
        atomic_write_text(
            path,
            json.dumps(
                {"schema": "workdirs-setup-progress.v1", "entries": entries},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )

    return _sink


def _role_env_file(state_dir: Path, role_instance: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in {"-", "_", "."} else "_" for ch in role_instance)
    return state_dir / "workdirs" / "snapshots" / ".role-env" / f"{safe}.json"


def persist_role_snapshot_env(
    state_dir: Path,
    role_instance: str,
    env_overrides: Mapping[str, str],
) -> Path:
    path = _role_env_file(state_dir, role_instance)
    payload = {k: str(v) for k, v in env_overrides.items() if k and v is not None}
    payload["ZF_ROLE_INSTANCE"] = role_instance
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return path


def reader_snapshot_env_assignments(state_dir: Path, role_instance: str) -> list[str]:
    """Return `KEY=VALUE` assignments for SpawnCoordinator env_prefix injection."""
    path = _role_env_file(state_dir, role_instance)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []
    if not isinstance(data, dict):
        return []
    return [f"{k}={v}" for k, v in sorted(data.items()) if k and isinstance(v, str)]


def clear_role_snapshot_env(state_dir: Path, role_instance: str) -> None:
    try:
        _role_env_file(state_dir, role_instance).unlink(missing_ok=True)
    except OSError:
        pass


def ensure_reader_transport_cwd(
    runtime: Any,
    role: RoleConfig,
    lease: ReaderSnapshotLease,
) -> tuple[bool, bool]:
    """Persist snapshot env overrides, rebind transport cwd, and respawn stale tmux panes.

    Returns (cwd_ready, respawned).
    """
    state_dir = getattr(runtime, "state_dir", None)
    if state_dir is not None:
        persist_role_snapshot_env(Path(state_dir), role.instance_id, lease.env_overrides)
    transport = getattr(runtime, "transport", None)
    ready = rebind_transport_expected_cwd(
        transport,
        role.instance_id,
        lease.project_path,
        env_overrides=lease.env_overrides,
    )
    if ready:
        return True, False

    # Live tmux pane is sitting in a stale prior snapshot directory -> terminate and respawn cleanly.
    terminate = getattr(transport, "terminate", None)
    if not callable(terminate):
        return False, False
    terminate(role.instance_id)
    get_registry = getattr(runtime, "_role_lifecycle_registry", None)
    if callable(get_registry):
        try:
            get_registry().clear(role.instance_id)
        except Exception:
            pass
    new_cwd = Path(lease.project_path)
    ensure_active = getattr(runtime, "_ensure_role_active", None)
    is_on_demand = getattr(runtime, "_role_is_on_demand", None)
    if callable(ensure_active) and (not callable(is_on_demand) or is_on_demand(role)):
        ensure_active(role, spawn_cwd=new_cwd)
        ready_after = rebind_transport_expected_cwd(
            transport,
            role.instance_id,
            lease.project_path,
            env_overrides=lease.env_overrides,
        )
        return ready_after, True
    get_coordinator = getattr(runtime, "_get_spawn_coordinator", None)
    if callable(get_coordinator):
        coord = get_coordinator()
        if coord is not None and callable(getattr(coord, "spawn", None)):
            coord.spawn(role, cwd=new_cwd)
            wait_ready = getattr(runtime, "_wait_role_ready", None)
            if callable(wait_ready):
                wait_ready(role)
            ready_after = rebind_transport_expected_cwd(
                transport,
                role.instance_id,
                lease.project_path,
                env_overrides=lease.env_overrides,
            )
            return ready_after, True
    spawn_role = getattr(runtime, "_spawn_role", None)
    if callable(spawn_role):
        try:
            spawn_role(role, cwd=new_cwd)
        except TypeError:
            spawn_role(role)
        ready_after = rebind_transport_expected_cwd(
            transport,
            role.instance_id,
            lease.project_path,
            env_overrides=lease.env_overrides,
        )
        return ready_after, True
    coordinator = getattr(runtime, "spawn_coordinator", None)
    if coordinator is not None and callable(getattr(coordinator, "spawn", None)):
        coordinator.spawn(role, cwd=new_cwd)
        ready_after = rebind_transport_expected_cwd(
            transport,
            role.instance_id,
            lease.project_path,
            env_overrides=lease.env_overrides,
        )
        return ready_after, True
    return False, False


def release_reader_snapshot_leases(
    *,
    state_dir: Path | None,
    project_root: Path | None,
    config: ZfConfig | None,
    role_instance: str = "",
    operation_id: str = "",
    child_run_id: str = "",
    run_id: str = "",
    fanout_id: str = "",
    lease_path: str = "",
    release_all_for_role: bool = False,
) -> int:
    """Release matching snapshot leases so snapshots can upgrade or be reclaimed."""
    if (
        state_dir is None
        or project_root is None
        or getattr(getattr(config, "runtime", None), "workdirs", None) is None
    ):
        return 0
    pool = ReaderSnapshotPool(state_dir=Path(state_dir), project_root=Path(project_root), config=config)
    removed = 0
    touched_roles: set[str] = {role_instance} if role_instance else set()
    op_candidates = {x for x in (operation_id, child_run_id) if x}
    if lease_path:
        lp = Path(lease_path)
        try:
            ldata = json.loads(lp.read_text(encoding="utf-8"))
            if isinstance(ldata, dict) and ldata.get("role_instance"):
                touched_roles.add(str(ldata["role_instance"]))
        except (OSError, json.JSONDecodeError):
            pass
        if pool.release_lease(lp):
            removed += 1
    if not pool.root.is_dir():
        for r in touched_roles:
            clear_role_snapshot_env(state_dir, r)
        return removed
    for bucket in ("shared", "runnable", "exclusive"):
        bucket_dir = pool.root / bucket
        if not bucket_dir.is_dir():
            continue
        for snap_dir in bucket_dir.iterdir():
            refs_dir = snap_dir / "refs"
            if not refs_dir.is_dir():
                continue
            for entry in list(refs_dir.glob("*.json")):
                try:
                    data = json.loads(entry.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(data, dict):
                    continue
                rec_op = str(data.get("operation_id") or "")
                rec_role = str(data.get("role_instance") or "")
                rec_fanout = str(data.get("fanout_id") or "")
                match_op = bool(op_candidates and rec_op in op_candidates)
                match_role_fanout = bool(
                    role_instance and fanout_id and rec_role == role_instance and rec_fanout == fanout_id
                )
                match_fanout = bool(fanout_id and not role_instance and rec_fanout == fanout_id)
                match_run = bool(
                    run_id
                    and not op_candidates
                    and not fanout_id
                    and not role_instance
                    and str(data.get("run_id") or "") == run_id
                )
                match_role = bool(
                    role_instance
                    and rec_role == role_instance
                    and (release_all_for_role or not op_candidates or not rec_op)
                )
                if match_op or match_role_fanout or match_fanout or match_run or match_role:
                    if rec_role:
                        touched_roles.add(rec_role)
                    if pool.release_lease(entry):
                        removed += 1
    if touched_roles and removed > 0:
        # Clear role snapshot env once no active leases remain for each affected role.
        active_roles = {
            str(lease.get("role_instance") or "")
            for row in pool.doctor()
            if row["active_leases"] > 0
            for lease in _read_leases(Path(row["path"]))
        }
        for r in touched_roles:
            if r and r not in active_roles:
                clear_role_snapshot_env(state_dir, r)
    return removed


def _read_leases(snap_dir: Path) -> list[dict[str, Any]]:
    refs_dir = snap_dir / "refs"
    if not refs_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for entry in refs_dir.glob("*.json"):
        try:
            data = json.loads(entry.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                out.append(data)
        except (OSError, json.JSONDecodeError):
            continue
    return out


def release_reader_snapshot_leases_for_event(runtime: Any, event: ZfEvent) -> int:
    """Automatic housekeeping hook: release leases & cancel setups on terminal/cancel events."""
    payload = event.payload if isinstance(event.payload, dict) else {}
    run_id = str(payload.get("workflow_run_id") or payload.get("trace_id") or event.correlation_id or payload.get("run_id") or "")
    child_run_id = str(payload.get("run_id") or "")
    fanout_id = str(payload.get("fanout_id") or "")
    role_instance = str(payload.get("role_instance") or payload.get("instance_id") or "")
    operation_id = str(payload.get("operation_id") or "")
    lease_path = str(payload.get("snapshot_lease_path") or "")

    if event.type in {"run.cancelled", "fanout.cancelled"}:
        cancel_active_setups(run_id=run_id, role_instance=role_instance)

    if event.type not in {
        "fanout.child.completed",
        "fanout.child.failed",
        "fanout.synth.completed",
        "fanout.cancelled",
        "fanout.timed_out",
        "run.cancelled",
        "run.failed",
        "run.goal.completed",
        "run.goal.blocked",
    }:
        return 0

    is_child_terminal = event.type in {
        "fanout.child.completed",
        "fanout.child.failed",
        "fanout.synth.completed",
    }
    is_fanout_terminal = event.type in {"fanout.cancelled", "fanout.timed_out"}
    is_run_terminal = event.type in {"run.cancelled", "run.failed", "run.goal.completed", "run.goal.blocked"}
    effective_fanout_id = fanout_id if (is_fanout_terminal or is_child_terminal) else ""
    effective_run_id = run_id if is_run_terminal else ""

    if not (role_instance or operation_id or child_run_id or lease_path or effective_fanout_id or effective_run_id):
        return 0

    return release_reader_snapshot_leases(
        state_dir=getattr(runtime, "state_dir", None),
        project_root=getattr(runtime, "project_root", None),
        config=getattr(runtime, "config", None),
        role_instance=role_instance,
        operation_id=operation_id,
        child_run_id=child_run_id if is_child_terminal else "",
        run_id=effective_run_id,
        fanout_id=effective_fanout_id,
        lease_path=lease_path,
        release_all_for_role=is_fanout_terminal or event.type == "run.cancelled",
    )


def snapshot_taint_rejection_reason(
    runtime: Any,
    *,
    workdir: str = "",
    snapshot_id: str = "",
) -> str:
    """Return a rejection reason if the reader's shared snapshot is tainted (RW-02-C)."""
    if not (workdir or snapshot_id):
        return ""
    state_dir = getattr(runtime, "state_dir", None)
    project_root = getattr(runtime, "project_root", None)
    config = getattr(runtime, "config", None)
    if (
        state_dir is None
        or project_root is None
        or getattr(getattr(config, "runtime", None), "workdirs", None) is None
    ):
        return ""
    pool = ReaderSnapshotPool(
        state_dir=Path(state_dir),
        project_root=Path(project_root),
        config=config,
    )
    if workdir and pool.is_snapshot_tainted(Path(workdir)):
        return "snapshot_tainted_requires_clean_reverify"
    if snapshot_id:
        candidate = pool.root / snapshot_id
        if pool.is_snapshot_tainted(candidate):
            return "snapshot_tainted_requires_clean_reverify"
    return ""


def checkout_fanout_reader_target(
    runtime: Any,
    role: RoleConfig,
    target_ref: str,
    *,
    fanout_id: str = "",
    run_id: str = "",
    operation_id: str = "",
) -> None:
    """Checkout or pin a fanout reader/synth role's target ref (role vs commit_snapshot)."""
    from zf.runtime.workdirs import WorkdirManager

    manager = WorkdirManager(
        state_dir=runtime.state_dir,
        project_root=runtime.project_root,
        config=runtime.config,
    )
    if getattr(runtime.config.runtime.workdirs, "reader_strategy", "role") == "commit_snapshot":
        lease = manager.pin_reader_snapshot(
            role,
            target_ref,
            operation_id=operation_id or run_id,
            run_id=run_id,
            fanout_id=fanout_id,
        )
        cwd_ready, _ = ensure_reader_transport_cwd(runtime, role, lease)
        if not cwd_ready:
            release_reader_snapshot_leases(
                state_dir=runtime.state_dir,
                project_root=runtime.project_root,
                config=runtime.config,
                role_instance=role.instance_id,
                lease_path=lease.lease_path,
            )
            raise RuntimeError(
                f"reader_cwd_rebind_failed for {role.instance_id} -> {lease.project_path}"
            )
        return
    manager.checkout_reader_ref(role, target_ref)


def inspect_reader_workdir(manager, role: RoleConfig, event: ZfEvent) -> tuple[str, bool]:
    """Check the dispatched reader path and distinguish quarantine from a role worktree reset."""
    raw_workdir = str((event.payload or {}).get("workdir") or "").strip()
    workdir_override = Path(raw_workdir) if raw_workdir else None
    is_snapshot = bool(
        workdir_override is not None
        and workdir_override.resolve(strict=False).is_relative_to(
            (manager.root / "snapshots").resolve(strict=False)
        )
    )
    status = manager.reset_reader_if_dirty(
        role,
        workdir_override=workdir_override,
        actor=str(event.actor or role.instance_id),
        operation_id=str((event.payload or {}).get("operation_id") or ""),
        trigger_event=event.type,
    )
    return status, is_snapshot


def fanout_snapshot_rejection(runtime, *payloads: Mapping[str, Any]) -> str:
    """Resolve the result's snapshot identity from the result and dispatch envelopes."""
    def first_value(key: str) -> str:
        return next((str(payload[key]) for payload in payloads if payload.get(key)), "")

    return snapshot_taint_rejection_reason(runtime, workdir=first_value("workdir"), snapshot_id=first_value("snapshot_id"))
