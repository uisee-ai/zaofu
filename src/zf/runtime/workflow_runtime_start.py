"""Start one project runtime after an authorized Workflow submission."""

from __future__ import annotations

import fcntl
import json
import os
import shlex
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

from zf.core.config.loader import ConfigError, load_config
from zf.core.config.schema import ZfConfig
from zf.core.events import EventWriter, ZfEvent
from zf.core.events.factory import event_log_from_project
from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import locked_path
from zf.runtime.cli_command import default_zf_cli_cmd
from zf.runtime.environment_resources import register_with_recovery, source_resource_paths
from zf.runtime.environment_usage import EnvironmentResourceBusy
from zf.runtime.workflow_delivery_replay import workflow_invoke_visibility


_POLL_INITIAL_SECONDS = 0.1
_POLL_MAX_SECONDS = 0.5
_POLL_BACKOFF_FACTOR = 1.5


def _poll_intervals() -> Iterator[float]:
    """Geometric backoff for readiness polling (0.1s -> 0.5s)."""
    interval = _POLL_INITIAL_SECONDS
    while True:
        yield interval
        interval = min(interval * _POLL_BACKOFF_FACTOR, _POLL_MAX_SECONDS)


def ensure_minimal_runtime_state(
    project_root: Path,
    state_dir: Path,
    *,
    config: ZfConfig | None = None,
) -> dict[str, Any]:
    """Idempotently create the minimum runtime state skeleton before launch.

    Allows any demand surface (CLI, Web, Feishu, agent) to trigger a workflow
    in a configured project without requiring a prior manual `zf init`.
    Never overwrites existing canonical files or mutates project source files.
    """
    project_root = Path(project_root).resolve()
    state_dir = Path(state_dir).resolve()
    created: list[str] = []
    for directory in (
        state_dir,
        state_dir / "processes",
        state_dir / "logs",
        state_dir / "instructions",
    ):
        if not directory.exists():
            directory.mkdir(parents=True, exist_ok=True)
            created.append(str(directory.relative_to(state_dir)) if directory != state_dir else ".")

    events_path = state_dir / "events.jsonl"
    if not events_path.exists():
        events_path.touch()
        created.append("events.jsonl")

    session_path = state_dir / "session.yaml"
    if not session_path.exists():
        from zf.core.state.session import SessionStore

        SessionStore(session_path).create(project_root=str(project_root))
        created.append("session.yaml")

    kanban_path = state_dir / "kanban.json"
    if not kanban_path.exists():
        atomic_write_text(kanban_path, "[]\n")
        created.append("kanban.json")

    return {"state_dir": str(state_dir), "created": created}


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _process_identity(pid: int) -> str:
    if pid <= 1:
        return ""
    try:
        os.kill(pid, 0)
        stat = Path(f"/proc/{pid}/stat")
        if stat.exists():
            fields = stat.read_text().rsplit(")", 1)[1].split()
            return "" if fields[0] == "Z" else fields[19]
        return str(pid)
    except (OSError, ValueError, IndexError):
        return ""


def _loop_owned(state_dir: Path) -> bool:
    try:
        with (state_dir / "loop.lock").open("r") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle, fcntl.LOCK_UN)
    except OSError:
        pass
    return False


def _runtime_owner(state_dir: Path) -> dict[str, Any]:
    guard = _read(state_dir / "processes" / "watcher.pid.json")
    try:
        pid = int(guard.get("owner_pid") or 0)
    except (TypeError, ValueError):
        return {}
    return guard if _process_identity(pid) and _loop_owned(state_dir) else {}


def has_live_watcher(state_dir: Path) -> bool:
    """A watcher holding the project loop lock owns normal fanout dispatch."""
    return bool(_runtime_owner(state_dir))


def mark_runtime_ready(state_dir: Path, *, config: ZfConfig | None = None) -> None:
    """Publish readiness for this watcher epoch, after startup catch-up."""
    guard = _read(state_dir / "processes" / "watcher.pid.json")
    if guard.get("owner_pid") != os.getpid() or not guard.get("epoch"):
        return
    from zf.runtime.workflow_config_consumer import consumer_policy_digest
    policy = ({"execution_policy_digest": consumer_policy_digest(config),
               "tmux_session": config.session.tmux_session} if config is not None else {})
    atomic_write_text(
        state_dir / "processes" / "runtime-ready.json",
        json.dumps({"owner_pid": os.getpid(), "epoch": guard["epoch"], **policy}) + "\n",
    )
    # Idle shutdown removes runtime-ready.json. Retain the successful handoff
    # so a restarted Web process never mistakes a normal stop for a failed start.
    path = state_dir / "processes" / "workflow-runtime-start.json"
    with locked_path(path):
        record = _read(path)
        if (record.get("pid") == os.getpid() and record.get("start_event_id")
                and record.get("process_identity") == _process_identity(os.getpid())):
            atomic_write_text(path, json.dumps({**record, "ready": True}) + "\n")


def _ready_owner(state_dir: Path) -> int:
    guard = _runtime_owner(state_dir)
    if not guard:
        return 0
    ready = _read(state_dir / "processes" / "runtime-ready.json")
    if ready.get("owner_pid") == guard["owner_pid"] and ready.get("epoch") == guard.get("epoch"):
        return int(guard["owner_pid"])
    # A runtime started by an older installed version has no ready marker.
    # Its loop.started occurrence must belong to the current guard epoch.
    if not ready:
        from zf.core.events import EventLog

        for event in reversed(EventLog(state_dir / "events.jsonl").read_all()):
            if event.type == "loop.started" and event.ts >= str(guard.get("started_at") or "~"):
                return int(guard["owner_pid"])
    return 0


def _resolve_exit_on_idle(explicit: bool | None) -> bool:
    if explicit is not None:
        return bool(explicit)
    raw = os.environ.get("ZF_RUNTIME_EXIT_ON_IDLE", "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    return True


def _awaiting_start(events: list[ZfEvent], start: ZfEvent) -> bool:
    latest = next((event for event in reversed(events) if event.actor == "kernel"
                   and event.causation_id == start.causation_id
                   and event.type in {"runtime.start.requested", "runtime.start.failed"}), None)
    return bool(latest and latest.id == start.id and workflow_invoke_visibility(
        events, source_event_id=start.causation_id or "",
    )["status"] == "pending_consumer")


def orphaned_start_event_id(state_dir: Path, start: ZfEvent | None, events: list[ZfEvent]) -> str:
    """Offer read-only recovery if Web exited before observing its child."""
    if not start or start.type != "runtime.start.requested" or start.actor != "kernel":
        return ""
    record = _read(state_dir / "processes" / "workflow-runtime-start.json")
    pid, launcher = record.get("pid"), record.get("launcher_pid")
    if (record.get("start_event_id") != start.id or record.get("ready")
            or type(pid) is not int or pid != start.payload.get("pid") or type(launcher) is not int
            or not record.get("process_identity") or not record.get("launcher_identity")
            or _process_identity(launcher) == record["launcher_identity"]
            or _process_identity(pid) == record["process_identity"] or _runtime_owner(state_dir)):
        return ""
    return start.id if _awaiting_start(events, start) else ""


def _monitor_start(child: subprocess.Popen, start: ZfEvent, state_dir: Path, config: ZfConfig | None) -> None:
    """Continue the launcher's own readiness check after the HTTP wait budget."""
    path = state_dir / "processes" / "workflow-runtime-start.json"
    for delay in _poll_intervals():
        code = child.poll()
        if code is not None:
            break
        if _ready_owner(state_dir) or _read(path).get("start_event_id") != start.id:
            return
        time.sleep(delay)
    # A retry of the same invocation owns a different launch. Serialize the
    # receipt with that retry and recheck readiness after observing the exit.
    with locked_path(path):
        record = _read(path)
        if record.get("start_event_id") != start.id or record.get("ready") or _runtime_owner(state_dir):
            return
        with closing(event_log_from_project(state_dir, config=config)) as log:
            if not _awaiting_start(log.read_all(), start):
                return
            reason = f"project runtime exited before readiness (exit_code={code}); inspect {start.payload['log_ref']}"
            EventWriter(log).emit("runtime.start.failed", actor="kernel", causation_id=start.causation_id,
                                  payload={**start.payload, "start_event_id": start.id,
                                           "status": "failed", "exit_code": code, "reason": reason})


def ensure_project_runtime(
    *, project_root: Path, state_dir: Path, writer: EventWriter,
    causation_id: str = "", timeout_seconds: float = 30.0,
    exit_on_idle: bool | None = None,
    idle_exit_seconds: float | None = None,
    config: ZfConfig | None = None,
) -> dict[str, Any]:
    """Reuse a live watcher or launch zf start, with bounded readiness waiting.

    The launch record is a process projection. The CLI retains ownership of
    loop.lock, worker startup, preflight, catch-up, and all runtime state.
    """
    project_root, state_dir = project_root.resolve(), state_dir.resolve()
    processes = state_dir / "processes"
    record_path = processes / "workflow-runtime-start.json"
    log_path = state_dir / "logs" / "workflow-runtime-start.log"
    child: subprocess.Popen | None = None
    launched = False
    pid = 0
    auto_exit = _resolve_exit_on_idle(exit_on_idle)
    details: dict[str, Any] = {}
    try:
        with locked_path(record_path, timeout_seconds=5.0):
            owner = _ready_owner(state_dir)
            if owner:
                return {"ok": True, "status": "running", "pid": owner, "launched": False}
            guard = _runtime_owner(state_dir)
            record = _read(record_path)
            saved_pid = int(record.get("pid") or 0)
            if guard:
                pid = int(guard["owner_pid"])
            elif record.get("process_identity") and _process_identity(saved_pid) == record["process_identity"]:
                pid = saved_pid
            else:
                # Declare dependencies while the initiating Web process still
                # owns the launch. Once detached it can look like a competing
                # workspace holder. Keep the normal exclusive lock and checks.
                config_path = project_root / "zf.yaml"
                if config_path.is_file():
                    original = config_path.read_bytes()
                    workdirs = load_config(config_path).runtime.workdirs
                    if workdirs.enabled:
                        retries = register_with_recovery(
                            project_root, source_resource_paths(workdirs), timeout_seconds=timeout_seconds,
                        )
                        if config_path.read_bytes() != original:
                            raise ValueError("project configuration changed during environment registration")
                        if retries:
                            details["environment_retries"] = retries
                            if guard := _runtime_owner(state_dir):
                                owner = _ready_owner(state_dir)
                                return {"ok": bool(owner), "status": "running" if owner else "starting",
                                        "pid": int(guard["owner_pid"]), "launched": False, **details}
                ensure_minimal_runtime_state(project_root, state_dir)
                log_path.parent.mkdir(parents=True, exist_ok=True)
                child_env = {
                    **{key: value for key, value in os.environ.items() if key not in {
                        "ZF_WORKFLOW_ACTION_TOKEN", "ZF_WEB_ACTION_TOKEN", "ZF_WEB_PASSCODE",
                        "ZF_WEB_TRUSTED_SESSION", "ZF_TMUX_SESSION",
                    }},
                    "ZF_PROJECT_ROOT": str(project_root),
                    "ZF_STATE_DIR": str(state_dir),
                    "ZF_CLI_CMD": default_zf_cli_cmd(),
                    "ZF_RUNTIME_EXIT_ON_IDLE": "1" if auto_exit else "0",
                }
                if idle_exit_seconds is not None:
                    child_env["ZF_RUNTIME_IDLE_EXIT_SECONDS"] = str(idle_exit_seconds)
                fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(fd, "ab") as output:
                    child = subprocess.Popen(
                        [*shlex.split(default_zf_cli_cmd()), "start"],
                        cwd=project_root, stdin=subprocess.DEVNULL,
                        stdout=output, stderr=subprocess.STDOUT, start_new_session=True,
                        env=child_env,
                    )
                pid, launched = child.pid, True
                start = ZfEvent(type="runtime.start.requested", actor="kernel", causation_id=causation_id or None,
                                payload={**details, "pid": pid, "project_root": str(project_root),
                                         "log_ref": str(log_path), "exit_on_idle": auto_exit})
                atomic_write_text(record_path, json.dumps({
                    **start.payload, "process_identity": _process_identity(pid), "start_event_id": start.id,
                    "launcher_pid": os.getpid(), "launcher_identity": _process_identity(os.getpid()),
                }) + "\n")
                writer.append(start)
        deadline = time.monotonic() + timeout_seconds
        intervals = _poll_intervals()
        while True:
            owner = _ready_owner(state_dir)
            if owner:
                return {**details, "ok": True, "status": "running", "pid": owner,
                        "launched": launched, "log_ref": str(log_path)}
            code = child.poll() if child is not None else None
            if code is not None or not _process_identity(pid):
                if code is not None:
                    details["exit_code"] = code
                reason = f"project runtime exited before readiness (exit_code={code}); inspect {log_path}"
                status = "failed"
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if child is not None and causation_id:
                    threading.Thread(target=_monitor_start, args=(child, start, state_dir, config),
                                     name=f"workflow-start-{pid}", daemon=True).start()
                return {**details, "ok": False, "status": "starting", "pid": pid,
                        "launched": launched, "log_ref": str(log_path),
                        "reason": "project runtime is still starting; follow runtime readiness and Workflow events"}
            time.sleep(min(next(intervals), remaining))
    except (ConfigError, OSError, ValueError, TimeoutError) as exc:
        reason, status = f"could not start project runtime: {exc}", "failed"
        if isinstance(exc, EnvironmentResourceBusy):
            details.update(failure_class="environment_resource_busy", **exc.diagnostics)
    writer.emit("runtime.start.failed", actor="kernel", causation_id=causation_id or None,
                payload={**details, "pid": pid, "status": status, "reason": reason,
                         "project_root": str(project_root), "log_ref": str(log_path)})
    return {**details, "ok": False, "status": status, "pid": pid, "launched": launched,
            "reason": reason, "log_ref": str(log_path)}


def ensure_submitted_workflow_runtime(
    result: dict[str, Any],
    *,
    config_path: Path,
    config: ZfConfig | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Keep accepted requests retryable when their runtime cannot start."""
    if result.get("status") == "STOP" or result.get("ok") is False or result.get("runtime_start"):
        return result
    config_path = config_path.resolve()
    config = config or load_config(config_path)
    state_dir = (config_path.parent / config.project.state_dir).resolve()
    ensure_minimal_runtime_state(config_path.parent, state_dir, config=config)
    writer = EventWriter(event_log_from_project(state_dir, config=config))
    try:
        runtime_kwargs: dict[str, Any] = {
            "project_root": config_path.parent,
            "config": config,
            "state_dir": state_dir,
            "writer": writer,
            "causation_id": str(result.get("workflow_invoke_event_id") or result.get("event_id") or ""),
        }
        if timeout_seconds is not None:
            runtime_kwargs["timeout_seconds"] = timeout_seconds
        runtime = ensure_project_runtime(**runtime_kwargs)
    finally:
        writer.event_log.close()
    if runtime["ok"]:
        return {**result, "runtime_start": runtime,
                "next_action": "project runtime is ready; follow Workflow dispatch and execution events"}
    if runtime["status"] == "starting":
        return {**result, "_status_code": 202, "runtime_start": runtime,
                "next_action": "project runtime is starting; follow Workflow dispatch and execution events"}
    blocker = {"severity": "STOP", "kind": "workflow_runtime_start_failed",
               "message": runtime["reason"], "log_ref": runtime["log_ref"]}
    return {**result, "ok": False, "status": "STOP", "_status_code": 503,
            "runtime_start": runtime, "reason": runtime["reason"],
            "next_action": "fix runtime startup and retry this proposal; the accepted request is preserved",
            "blockers": [*result.get("blockers", []), blocker]}
