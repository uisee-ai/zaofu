"""CodexAppServerTransport — multiplexed structured JSON-RPC transport for Codex (T12).

Replaces fragile PTY paste/Enter delivery and screen scraping with Codex's
native `codex app-server --listen stdio://` protocol:
- One shared (or pooled) `codex app-server` process multiplexes many distinct
  `(role_instance, cwd, thread_id)` threads (~20x lower RSS than 1 process/lane
  and zero cross-process SQLite WAL contention).
- Runs `ensure_shared_codex_home_warm` before startup when sharing `CODEX_HOME`.
- Supports dynamic read-only skill injection via `skills/extraRoots/set`.
- Enforces single-writer takeover leases (`request_human_takeover` ->
  `turn/interrupt` -> `codex resume <thread_id>` -> `release_human_takeover`)
  so human Web Terminal takeover cannot race with automatic Kernel dispatch.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from zf.core.config.schema import RoleConfig, ZfConfig
from zf.core.events.model import ZfEvent
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.ledger_slimming import (
    compact_codex_token_usage,
    extract_role_env_from_argv,
    is_uuid_str,
)
from zf.runtime.session_archival import was_intentionally_rotated_fresh
from zf.runtime.provider_home_shared import (
    ensure_shared_codex_home_warm,
    resolve_codex_home,
)
from zf.runtime.transport import (
    AttachHandle,
    DispatchContext,
    MailboxPointerWrite,
    TransportAdapter,
)


class TakeoverLeaseError(RuntimeError):
    """Raised when an automatic write collides with an active human takeover lease."""


@dataclass
class _RoleSlot:
    role: RoleConfig
    cwd: Path
    thread_id: str = ""
    active_turn_id: str = ""
    active_task_id: str | None = None
    active_correlation_id: str | None = None
    active_attempt_id: str = ""
    active_dispatch_id: str = ""
    active_operation_id: str = ""
    active_lease_id: str = ""
    active_run_id: str = ""
    role_env: dict[str, str] = field(default_factory=dict)
    last_usage_total_tokens: int = -1
    write_owner: str = "kernel"
    lease_generation: int = 0
    extra_skill_roots: tuple[Path, ...] = field(default_factory=tuple)
    alive: bool = False
    log_lines: deque[str] = field(default_factory=lambda: deque(maxlen=500))


class CodexAppServerClient:
    """Thread-safe JSON-RPC 2.0 stdio client for a multiplexed `codex app-server` process."""

    def __init__(
        self,
        cmd: list[str] | None = None,
        *,
        cwd: Path,
        env: dict[str, str] | None = None,
        timeout_s: float = 30.0,
        on_exit: Callable[[int | None, list[str]], None] | None = None,
    ) -> None:
        self.cmd = list(cmd or ["codex", "app-server", "--listen", "stdio://"])
        self.cwd = Path(cwd)
        self.env = dict(env) if env is not None else os.environ.copy()
        self.timeout_s = max(1.0, float(timeout_s))
        self._on_exit = on_exit
        self.proc: subprocess.Popen[str] | None = None
        self._id = 0
        self._io_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[int, queue.Queue[tuple[dict[str, Any] | None, Exception | None]]] = {}
        self._notifications: deque[dict[str, Any]] = deque(maxlen=2000)
        self._stderr_lines: deque[str] = deque(maxlen=200)
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._initialized = False
        self._intentional_close = False

    def set_on_exit(self, cb: Callable[[int | None, list[str]], None] | None) -> None:
        self._on_exit = cb

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> None:
        with self._io_lock:
            if self.is_running():
                return
            self._intentional_close = False
            proc = subprocess.Popen(
                self.cmd,
                cwd=str(self.cwd),
                env=self.env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            self.proc = proc
            assert proc.stderr is not None and proc.stdout is not None

            def _drain_stderr() -> None:
                assert proc.stderr is not None
                for line in proc.stderr:
                    self._stderr_lines.append(line.rstrip("\n"))

            def _read_stdout() -> None:
                assert proc.stdout is not None
                try:
                    for raw_line in proc.stdout:
                        stripped = raw_line.strip()
                        if not stripped:
                            continue
                        try:
                            obj = json.loads(stripped)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(obj, dict):
                            continue
                        if "id" in obj and "method" in obj:
                            self._handle_server_request(obj)
                            continue
                        if "id" in obj:
                            req_id = obj.get("id")
                            with self._pending_lock:
                                waiter = self._pending.pop(req_id, None) if isinstance(req_id, int) else None
                            if waiter is not None:
                                waiter.put((obj, None))
                            continue
                        self._notifications.append(obj)
                finally:
                    rc: int | None = None
                    try:
                        rc = proc.wait(timeout=0.5)
                    except Exception:
                        rc = proc.poll()
                    stderr_tail = list(self._stderr_lines)[-10:]
                    err = RuntimeError(
                        f"codex app-server EOF (rc={rc}); stderr={stderr_tail[-5:]}"
                    )
                    with self._pending_lock:
                        pending_waiters = list(self._pending.values())
                        self._pending.clear()
                    for waiter in pending_waiters:
                        waiter.put((None, err))
                    if not self._intentional_close and self._on_exit is not None:
                        try:
                            self._on_exit(rc, stderr_tail)
                        except Exception:
                            pass

            self._stderr_thread = threading.Thread(
                target=_drain_stderr,
                name="codex-app-server-stderr",
                daemon=True,
            )
            self._stderr_thread.start()
            self._reader_thread = threading.Thread(
                target=_read_stdout,
                name="codex-app-server-stdout",
                daemon=True,
            )
            self._reader_thread.start()
            self._initialized = False

    def _handle_server_request(self, obj: dict[str, Any]) -> None:
        """Respond cleanly to server-initiated JSON-RPC requests so turns never deadlock."""
        req_id = obj.get("id")
        method = str(obj.get("method") or "")
        if req_id is None:
            return
        if "requestApproval" in method:
            reply: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "result": {"decision": "accept"}}
        else:
            reply = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unsupported server request: {method}"},
            }
        try:
            with self._io_lock:
                if self.proc is not None and self.proc.stdin is not None and self.is_running():
                    self.proc.stdin.write(json.dumps(reply, ensure_ascii=False) + "\n")
                    self.proc.stdin.flush()
        except OSError:
            pass

    def ensure_initialized(self) -> dict[str, Any]:
        if not self.is_running():
            self.start()
        if self._initialized:
            return {}
        result = self.request(
            "initialize",
            {
                "clientInfo": {
                    "name": "zaofu-workflow-transport",
                    "title": "ZaoFu Workflow Transport",
                    "version": "1.0.0",
                },
                "capabilities": {"experimentalApi": True},
            },
        )
        self.notify("initialized")
        self._initialized = True
        return result

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        with self._io_lock:
            if not self.is_running() or self.proc is None or self.proc.stdin is None:
                raise RuntimeError("codex app-server process is not running")
            msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                msg["params"] = params
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        wait_s = self.timeout_s if timeout_s is None else max(0.5, float(timeout_s))
        waiter: queue.Queue[tuple[dict[str, Any] | None, Exception | None]] = queue.Queue(maxsize=1)
        with self._io_lock:
            if not self.is_running() or self.proc is None or self.proc.stdin is None or self.proc.stdout is None:
                raise RuntimeError(f"codex app-server not running for {method}")
            self._id += 1
            req_id = self._id
            with self._pending_lock:
                self._pending[req_id] = waiter
            msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                msg["params"] = params
            try:
                self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
                self.proc.stdin.flush()
            except OSError as exc:
                with self._pending_lock:
                    self._pending.pop(req_id, None)
                raise RuntimeError(f"codex app-server write failed on {method}: {exc}") from exc

        try:
            obj, err = waiter.get(timeout=wait_s)
        except queue.Empty:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise TimeoutError(f"codex app-server timeout ({wait_s}s) on {method}")
        if err is not None:
            raise err
        assert obj is not None
        if obj.get("error") is not None:
            raise RuntimeError(f"codex app-server RPC error on {method}: {obj['error']}")
        res = obj.get("result")
        return res if isinstance(res, dict) else {}

    def drain_notifications(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while self._notifications:
            out.append(self._notifications.popleft())
        return out

    def close(self) -> None:
        with self._io_lock:
            self._intentional_close = True
            if self.proc is None:
                return
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
            if self._reader_thread is not None:
                self._reader_thread.join(timeout=1)
            if self._stderr_thread is not None:
                self._stderr_thread.join(timeout=1)
            self.proc = None
            self._initialized = False


class CodexAppServerTransport(TransportAdapter):
    """Multiplexed Codex app-server transport with single-writer takeover arbitration."""

    def __init__(
        self,
        state_dir: Path,
        registry: RoleSessionRegistry,
        *,
        project_root: Path | None = None,
        codex_home: Path | None = None,
        provider_home_scope: str | None = None,
        timeout_s: float = 30.0,
        client_factory: Callable[..., Any] | None = None,
        reader_sandbox: str = "hook",
    ) -> None:
        self.state_dir = Path(state_dir)
        self.project_root = Path(project_root) if project_root is not None else self.state_dir.parent
        self.registry = registry
        self.timeout_s = max(1.0, float(timeout_s))
        self._explicit_codex_home = Path(codex_home) if codex_home is not None else None
        self._provider_home_scope = provider_home_scope
        self._reader_sandbox = str(reader_sandbox or "hook").strip().lower()
        self._client_factory = client_factory or CodexAppServerClient
        self._client: Any | None = None
        self._roles: dict[str, RoleConfig] = {}
        self._slots: dict[str, _RoleSlot] = {}
        self._events: deque[ZfEvent] = deque(maxlen=4000)
        self._lock = threading.RLock()
        self._extra_skill_roots: list[str] = []

    def register_role(self, role: RoleConfig) -> None:
        with self._lock:
            self._roles[role.instance_id] = role

    def execution_role(self, role_name: str) -> RoleConfig | None:
        return self._roles.get(role_name)

    def _effective_codex_home(self) -> tuple[Path, str]:
        if self._explicit_codex_home is not None:
            return self._explicit_codex_home.resolve(strict=False), (self._provider_home_scope or "service_shared")
        return resolve_codex_home(
            state_dir=self.state_dir,
            role_instance_id="app-server-shared",
            scope=self._provider_home_scope or "user_shared",
        )

    def _ensure_client(self) -> Any:
        with self._lock:
            if self._client is not None and self._client.is_running():
                return self._client
            codex_home, scope = self._effective_codex_home()
            if scope in {"user_shared", "service_shared"}:
                ensure_shared_codex_home_warm(codex_home)
            env = os.environ.copy()
            env["CODEX_HOME"] = str(codex_home)
            client = self._client_factory(
                ["codex", "app-server", "--listen", "stdio://"],
                cwd=self.project_root,
                env=env,
                timeout_s=self.timeout_s,
            )
            if hasattr(client, "set_on_exit"):
                client.set_on_exit(self._handle_client_exit)
            client.start()
            client.ensure_initialized()
            self._client = client
            if self._extra_skill_roots:
                client.request("skills/extraRoots/set", {"extraRoots": list(self._extra_skill_roots)})
            return client

    def configure_extra_skill_roots(self, roots: list[Path | str]) -> list[str]:
        normalized = list(dict.fromkeys(str(Path(r).expanduser().resolve(strict=False)) for r in roots if str(r).strip()))
        with self._lock:
            self._extra_skill_roots = normalized
            if self._client is not None and self._client.is_running():
                self._client.request("skills/extraRoots/set", {"extraRoots": normalized})
            return list(normalized)

    def init(self, *, exclude_roles: set[str] | None = None) -> None:
        self._ensure_client()

    def is_session_running(self) -> bool:
        return self._client is not None and self._client.is_running()

    def spawn(
        self,
        role: RoleConfig,
        argv: list[str],
        *,
        cwd: Path | None = None,
    ) -> None:
        client = self._ensure_client()
        role_cwd = Path(cwd).resolve(strict=False) if cwd is not None else self.project_root.resolve(strict=False)
        with self._lock:
            self._roles[role.instance_id] = role
            slot = self._slots.get(role.instance_id)
            prev_cwd = slot.cwd if slot is not None else None
            if slot is None:
                slot = _RoleSlot(role=role, cwd=role_cwd)
                self._slots[role.instance_id] = slot
            else:
                slot.cwd = role_cwd
            role_env = extract_role_env_from_argv(argv)
            thread_config = (
                {"shell_environment_policy": {"set": role_env}}
                if role_env
                else None
            )
            if role.role_kind == "reader":
                sandbox = (
                    "read-only"
                    if self._reader_sandbox == "provider_readonly"
                    else "danger-full-access"
                )
            elif role.permission_mode == "dangerously-skip" or self._reader_sandbox == "container_ro":
                sandbox = "danger-full-access"
            else:
                sandbox = "workspace-write"
            if self.registry.path.exists():
                try:
                    self.registry._load()
                except Exception:
                    pass
            inst_meta = self.registry._meta.get(role.instance_id, {})
            fresh_required = (
                was_intentionally_rotated_fresh(inst_meta)
                or (prev_cwd is not None and prev_cwd != role_cwd)
                or bool(role_env and slot.role_env and role_env != slot.role_env)
                or bool(slot.thread_id and self.registry.get(role.instance_id) is None)
            )
            if fresh_required:
                slot.thread_id = ""
                slot.last_usage_total_tokens = -1
            existing_tid = "" if fresh_required else (slot.thread_id or self._stored_thread_id(role.instance_id))
            tid = ""
            if existing_tid:
                try:
                    resume_params: dict[str, Any] = {
                        "threadId": existing_tid,
                        "cwd": str(role_cwd),
                        "persistExtendedHistory": True,
                        "approvalPolicy": "never",
                        "sandbox": sandbox,
                    }
                    if thread_config:
                        resume_params["config"] = thread_config
                    resumed = client.request("thread/resume", resume_params)
                    tid = _extract_thread_id(resumed) or existing_tid
                except Exception:
                    tid = ""
            if not tid:
                start_params: dict[str, Any] = {
                    "cwd": str(role_cwd),
                    "persistExtendedHistory": True,
                    "approvalPolicy": "never",
                    "sandbox": sandbox,
                }
                if role.model:
                    start_params["model"] = role.model
                if thread_config:
                    start_params["config"] = thread_config
                started = client.request("thread/start", start_params)
                tid = _extract_thread_id(started)
            if not tid:
                raise RuntimeError(f"codex app-server returned empty thread id for {role.instance_id}")
            slot.thread_id = tid
            slot.role_env = dict(role_env)
            slot.alive = True
            slot.log_lines.append(f"[spawn] thread={tid} cwd={role_cwd}")
            self._persist_thread_id(role.instance_id, tid, cwd=role_cwd)

    def is_alive(self, role_name: str) -> bool:
        slot = self._slots.get(role_name)
        return bool(slot is not None and slot.alive and self.is_session_running())

    def wait_ready(self, role_name: str, pattern: str, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        while time.monotonic() <= deadline:
            if self.is_alive(role_name):
                return True
            time.sleep(0.01)
        return self.is_alive(role_name)

    def send_task(
        self,
        role_name: str,
        briefing_path: Path,
        prompt: str,
        *,
        context: DispatchContext | None = None,
    ) -> MailboxPointerWrite | None:
        with self._lock:
            slot = self._slots.get(role_name)
            if slot is None or not slot.thread_id:
                role = self._roles.get(role_name)
                if role is None:
                    raise RuntimeError(f"role {role_name!r} is not registered on CodexAppServerTransport")
                self.spawn(role, [], cwd=self.project_root)
                slot = self._slots[role_name]
            self._require_kernel_writer(role_name, slot)
            client = self._ensure_client()
            params: dict[str, Any] = {
                "threadId": slot.thread_id,
                "input": [{"type": "text", "text": prompt}],
            }
            if slot.role.model_reasoning_effort:
                params["effort"] = slot.role.model_reasoning_effort
            if context is not None and context.task_id:
                params["metadata"] = context.to_payload()
            res = client.request("turn/start", params)
            turn_id = str((res.get("turn") or {}).get("id") or res.get("turnId") or "")
            slot.active_turn_id = turn_id
            slot.active_task_id = context.task_id if context else None
            slot.active_correlation_id = context.trace_id if context else None
            slot.active_attempt_id = context.attempt_id if context else ""
            slot.active_dispatch_id = context.dispatch_id if context else ""
            slot.active_operation_id = context.operation_id if context else ""
            slot.active_lease_id = context.lease_id if context else ""
            slot.active_run_id = context.run_id if context else ""
            slot.log_lines.append(f"[turn/start] turn={turn_id} briefing={briefing_path}")
            self._events.append(ZfEvent(
                type="provider.turn.opened",
                origin="kernel",
                actor=role_name,
                task_id=slot.active_task_id,
                correlation_id=slot.active_correlation_id,
                payload={
                    "schema_version": "provider.turn.opened.v1",
                    "backend": "codex",
                    "transport": "codex-app-server",
                    "instance_id": role_name,
                    "session_id": slot.thread_id,
                    "thread_id": slot.thread_id,
                    "turn_id": turn_id,
                    "attempt_id": slot.active_attempt_id,
                    "operation_id": slot.active_operation_id,
                    "dispatch_id": slot.active_dispatch_id,
                    "lease_id": slot.active_lease_id,
                    "workflow_run_id": slot.active_run_id,
                },
            ))
            self._ingest_notifications(role_name, client.drain_notifications(), context=context)
            self._events.append(ZfEvent(
                type="agent.turn.dispatched",
                actor="zf-cli",
                task_id=context.task_id if context else None,
                correlation_id=context.trace_id if context else None,
                payload={
                    "instance_id": role_name,
                    "transport": "codex-app-server",
                    "thread_id": slot.thread_id,
                    "turn_id": turn_id,
                    "attempt_id": context.attempt_id if context else "",
                },
            ))
            return MailboxPointerWrite(role_instance=role_name)

    def steer_turn(self, role_name: str, guidance: str) -> dict[str, Any]:
        """Deliver controlled mid-turn steering when Kernel holds the single-writer lease."""
        with self._lock:
            slot = self._slots.get(role_name)
            if slot is None or not slot.thread_id:
                raise RuntimeError(f"role {role_name!r} has no active thread")
            self._require_kernel_writer(role_name, slot)
            client = self._ensure_client()
            return client.request("turn/steer", {
                "threadId": slot.thread_id,
                "turnId": slot.active_turn_id or None,
                "input": [{"type": "text", "text": guidance}],
            })

    def request_human_takeover(
        self,
        role_name: str,
        *,
        owner: str = "human_terminal",
        reason: str = "",
        task_id: str | None = None,
    ) -> dict[str, Any]:
        """Atomically freeze automatic dispatch, interrupt active turn, and grant human resume handle."""
        with self._lock:
            slot = self._slots.get(role_name)
            if slot is None or not slot.thread_id:
                raise RuntimeError(f"role {role_name!r} has no active thread to take over")
            if not owner.strip() or owner.strip() == "kernel":
                raise TakeoverLeaseError("takeover requires a non-kernel owner")
            self._require_kernel_writer(role_name, slot)
            interrupted = False
            if slot.active_turn_id and self.is_session_running():
                try:
                    self._client.request("turn/interrupt", {
                        "threadId": slot.thread_id,
                        "turnId": slot.active_turn_id,
                    })
                    interrupted = True
                except Exception:
                    interrupted = False
                slot.active_turn_id = ""
            slot.lease_generation += 1
            slot.write_owner = owner
            slot.log_lines.append(
                f"[takeover.granted] owner={owner} gen={slot.lease_generation} interrupted={interrupted}"
            )
            self._events.append(ZfEvent(
                type="task.attempt.takeover.granted",
                actor="zf-cli",
                task_id=task_id,
                payload={
                    "instance_id": role_name,
                    "thread_id": slot.thread_id,
                    "write_owner": owner,
                    "lease_generation": slot.lease_generation,
                    "interrupted_active_turn": interrupted,
                    "reason": reason,
                    "cwd": str(slot.cwd),
                },
            ))
            return {
                "ok": True,
                "instance_id": role_name,
                "thread_id": slot.thread_id,
                "cwd": str(slot.cwd),
                "write_owner": owner,
                "lease_generation": slot.lease_generation,
                "interrupted_active_turn": interrupted,
                "resume_argv": ["codex", "resume", slot.thread_id],
            }

    def release_human_takeover(
        self,
        role_name: str,
        *,
        expected_generation: int | None = None,
        task_id: str | None = None,
        next_intent: str = "resume_auto",
    ) -> dict[str, Any]:
        """Revoke human takeover lease after validating lease generation."""
        with self._lock:
            slot = self._slots.get(role_name)
            if slot is None:
                raise RuntimeError(f"role {role_name!r} is not registered")
            if slot.write_owner == "kernel":
                raise TakeoverLeaseError(f"role {role_name!r} has no active takeover")
            if type(expected_generation) is not int or slot.lease_generation != expected_generation:
                raise TakeoverLeaseError(
                    f"lease generation mismatch for {role_name!r}: "
                    f"expected {expected_generation}, current {slot.lease_generation}"
                )
            previous_owner = slot.write_owner
            slot.write_owner = "kernel"
            slot.log_lines.append(f"[takeover.released] from={previous_owner} next={next_intent}")
            self._events.append(ZfEvent(
                type="task.attempt.takeover.released",
                actor="zf-cli",
                task_id=task_id,
                payload={
                    "instance_id": role_name,
                    "thread_id": slot.thread_id,
                    "previous_owner": previous_owner,
                    "lease_generation": slot.lease_generation,
                    "next_intent": next_intent,
                },
            ))
            return {
                "ok": True,
                "instance_id": role_name,
                "thread_id": slot.thread_id,
                "write_owner": "kernel",
                "lease_generation": slot.lease_generation,
                "next_intent": next_intent,
            }

    def compact_context(self, role_name: str, command: str = "") -> bool:
        with self._lock:
            slot = self._slots.get(role_name)
            if slot is None or not slot.thread_id or not self.is_session_running():
                return False
            try:
                self._client.request("thread/compact/start", {"threadId": slot.thread_id})
                return True
            except Exception:
                return False

    def capture_log(self, role_name: str, lines: int = 200) -> str:
        slot = self._slots.get(role_name)
        if slot is None:
            return ""
        return "\n".join(list(slot.log_lines)[-max(1, int(lines)) :])

    def poll_events(self) -> list[ZfEvent]:
        with self._lock:
            if self._client is not None:
                self._ingest_notifications("", self._client.drain_notifications(), context=None)
            out = list(self._events)
            self._events.clear()
            return out

    def attach_handle(self, role_name: str | None) -> AttachHandle:
        if not role_name:
            return AttachHandle(argv=[], note="codex-app-server requires a target role instance")
        slot = self._slots.get(role_name)
        if slot is None or not slot.thread_id:
            return AttachHandle(argv=[], note=f"no codex thread bound for {role_name}")
        return AttachHandle(
            argv=["codex", "resume", slot.thread_id],
            note=f"resume codex thread {slot.thread_id} in {slot.cwd}",
        )

    def terminate(self, role_name: str) -> None:
        with self._lock:
            slot = self._slots.get(role_name)
            if slot is None:
                return
            if slot.active_turn_id and self.is_session_running():
                try:
                    self._client.request("turn/interrupt", {
                        "threadId": slot.thread_id,
                        "turnId": slot.active_turn_id,
                    })
                except Exception:
                    pass
                slot.active_turn_id = ""
            slot.alive = False

    def shutdown(self, *, exclude_roles: set[str] | None = None) -> None:
        excluded = set(exclude_roles or set())
        with self._lock:
            for name in list(self._slots):
                if name not in excluded:
                    self.terminate(name)
            if not any(slot.alive for slot in self._slots.values()):
                if self._client is not None:
                    self._client.close()
                    self._client = None

    def _require_kernel_writer(self, instance_id: str, slot: _RoleSlot) -> None:
        """Check both process-local and Web-issued leases before dispatch or steering."""
        if slot.write_owner != "kernel":
            raise TakeoverLeaseError(
                f"role {instance_id!r} is locked by {slot.write_owner!r} "
                f"(lease_generation={slot.lease_generation}); automatic dispatch refused"
            )
        try:
            with self.registry._locked():
                self.registry._load()
                lease = self.registry._meta.get(instance_id, {}).get("takeover_lease") or {}
                owner = lease.get("write_owner", "kernel")
        except Exception as exc:
            raise TakeoverLeaseError(f"cannot verify takeover for role {instance_id!r}") from exc
        if owner != "kernel":
            raise TakeoverLeaseError(
                f"role {instance_id!r} is locked in registry by {owner!r} "
                f"(lease_generation={lease.get('lease_generation')}); automatic dispatch refused"
            )

    def _stored_thread_id(self, instance_id: str) -> str:
        meta = self.registry._meta.get(instance_id)
        if isinstance(meta, dict):
            tid = str(meta.get("provider_session_id") or "").strip()
            if tid:
                return tid
        return ""

    def _persist_thread_id(self, instance_id: str, thread_id: str, *, cwd: Path) -> None:
        with self.registry._locked():
            if self.registry.path.exists():
                self.registry._load()
            meta = self.registry._meta.setdefault(instance_id, {})
            meta["provider_session_id"] = thread_id
            meta["backend"] = "codex"
            meta["transport"] = "codex-app-server"
            meta["cwd"] = str(cwd)
            if is_uuid_str(thread_id):
                self.registry._entries[instance_id] = thread_id
            self.registry._save()

    def _slot_for_thread(self, thread_id: str) -> tuple[str, _RoleSlot] | tuple[str, None]:
        if thread_id:
            for name, slot in self._slots.items():
                if slot.thread_id == thread_id:
                    return name, slot
        return "", None

    def _handle_client_exit(self, rc: int | None, stderr_tail: list[str]) -> None:
        with self._lock:
            for name, slot in self._slots.items():
                turn_id = slot.active_turn_id
                slot.active_turn_id = ""
                slot.alive = False
                if not turn_id:
                    continue
                slot.log_lines.append(f"[process_exit] rc={rc} turn={turn_id}")
                self._events.append(ZfEvent(
                    type="provider.turn.closed",
                    origin="kernel",
                    actor=name,
                    task_id=slot.active_task_id,
                    correlation_id=slot.active_correlation_id,
                    payload={
                        "schema_version": "provider.turn.closed.v1",
                        "backend": "codex",
                        "transport": "codex-app-server",
                        "instance_id": name,
                        "session_id": slot.thread_id,
                        "thread_id": slot.thread_id,
                        "turn_id": turn_id,
                        "provider_event": "process_exit",
                        "provider_status": "failed",
                        "provider_stop_reason": "transport_error",
                        "exit_code": rc,
                        "stderr_tail": list(stderr_tail[-5:]),
                        "attempt_id": slot.active_attempt_id,
                        "operation_id": slot.active_operation_id,
                        "dispatch_id": slot.active_dispatch_id,
                        "lease_id": slot.active_lease_id,
                        "workflow_run_id": slot.active_run_id,
                    },
                ))

    def _ingest_notifications(
        self,
        role_name: str,
        notifications: list[dict[str, Any]],
        *,
        context: DispatchContext | None,
    ) -> None:
        for note in notifications:
            method = str(note.get("method") or "")
            params = note.get("params") if isinstance(note.get("params"), dict) else {}
            tid = str(params.get("threadId") or "")
            matched_role, slot = self._slot_for_thread(tid)
            actor = matched_role or role_name or "codex-app-server"
            task_id = (
                context.task_id
                if context is not None and context.task_id
                else (slot.active_task_id if slot is not None else None)
            )
            corr_id = (
                context.trace_id
                if context is not None and context.trace_id
                else (slot.active_correlation_id if slot is not None else None)
            )
            if method == "thread/tokenUsage/updated":
                usage_payload = compact_codex_token_usage(params)
                total_tok = usage_payload.get("total_tokens")
                if slot is not None and isinstance(total_tok, int):
                    if total_tok == slot.last_usage_total_tokens:
                        continue
                    slot.last_usage_total_tokens = total_tok
                self._events.append(ZfEvent(
                    type="agent.usage",
                    actor=actor,
                    task_id=task_id,
                    correlation_id=corr_id,
                    payload={"transport": "codex-app-server", "thread_id": tid, **usage_payload},
                ))
            elif method == "turn/completed":
                turn_obj = params.get("turn") if isinstance(params.get("turn"), dict) else {}
                turn_id = str(
                    turn_obj.get("id")
                    or params.get("turnId")
                    or (slot.active_turn_id if slot is not None else "")
                    or ""
                )
                raw_status = str(turn_obj.get("status") or params.get("status") or "completed").strip().lower()
                turn_error = turn_obj.get("error") or params.get("error")
                closed_payload: dict[str, Any] = {
                    "schema_version": "provider.turn.closed.v1",
                    "backend": "codex",
                    "transport": "codex-app-server",
                    "instance_id": actor,
                    "session_id": tid,
                    "thread_id": tid,
                    "turn_id": turn_id,
                    "provider_event": "turn/completed",
                    "duration_ms": turn_obj.get("durationMs"),
                }
                if slot is not None:
                    if slot.active_attempt_id:
                        closed_payload["attempt_id"] = slot.active_attempt_id
                    if slot.active_operation_id:
                        closed_payload["operation_id"] = slot.active_operation_id
                    if slot.active_dispatch_id:
                        closed_payload["dispatch_id"] = slot.active_dispatch_id
                    if slot.active_lease_id:
                        closed_payload["lease_id"] = slot.active_lease_id
                    if slot.active_run_id:
                        closed_payload["workflow_run_id"] = slot.active_run_id
                    slot.active_turn_id = ""
                    slot.log_lines.append(f"[turn/completed] turn={turn_id} status={raw_status}")
                if raw_status == "failed" or turn_error:
                    from zf.runtime.provider_stop import classify_provider_stop

                    stop_reason = classify_provider_stop({"error": turn_error or raw_status})
                    closed_payload["provider_status"] = "failed"
                    closed_payload["provider_stop_reason"] = (
                        "transport_error"
                        if stop_reason == "completed_without_terminal_event"
                        else stop_reason
                    )
                    if turn_error:
                        closed_payload["error"] = str(turn_error)[:500]
                elif raw_status in {"interrupted", "cancelled", "aborted"}:
                    closed_payload["provider_status"] = "cancelled"
                    closed_payload["provider_stop_reason"] = "manual_interrupt"
                else:
                    closed_payload["provider_status"] = "completed"
                self._events.append(ZfEvent(
                    type="provider.turn.closed",
                    origin="kernel",
                    actor=actor,
                    task_id=task_id,
                    correlation_id=corr_id,
                    payload=closed_payload,
                ))
                self._events.append(ZfEvent(
                    type="agent.turn.completed",
                    actor=actor,
                    task_id=task_id,
                    correlation_id=corr_id,
                    payload={
                        "transport": "codex-app-server",
                        "threadId": tid,
                        "turnId": turn_id,
                        "status": raw_status,
                    },
                ))


def _extract_thread_id(payload: dict[str, Any]) -> str:
    thread = payload.get("thread")
    if isinstance(thread, dict) and thread.get("id"):
        return str(thread["id"]).strip()
    return str(payload.get("threadId") or payload.get("id") or "").strip()


def make_codex_app_server_transport(
    config: ZfConfig,
    *,
    state_dir: Path,
    project_root: Path,
) -> CodexAppServerTransport:
    from zf.runtime.provider_home_shared import provider_home_from_config

    registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=project_root)
    scope, service_codex_home, _ = provider_home_from_config(config)
    effective_scope = scope if scope in {"user_shared", "service_shared"} else "user_shared"
    codex_home = service_codex_home if effective_scope == "service_shared" else None
    workdirs_cfg = getattr(getattr(config, "runtime", None), "workdirs", None)
    reader_sandbox = str(getattr(workdirs_cfg, "reader_sandbox", "hook") or "hook")
    return CodexAppServerTransport(
        state_dir,
        registry,
        project_root=project_root,
        codex_home=codex_home,
        provider_home_scope=effective_scope,
        timeout_s=config.orchestrator.transport_timeout_s,
        reader_sandbox=reader_sandbox,
    )


__all__ = [
    "CodexAppServerClient",
    "CodexAppServerTransport",
    "TakeoverLeaseError",
    "make_codex_app_server_transport",
]
