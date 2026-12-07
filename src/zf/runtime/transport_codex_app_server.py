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
    ) -> None:
        self.cmd = list(cmd or ["codex", "app-server", "--listen", "stdio://"])
        self.cwd = Path(cwd)
        self.env = dict(env) if env is not None else os.environ.copy()
        self.timeout_s = max(1.0, float(timeout_s))
        self.proc: subprocess.Popen[str] | None = None
        self._id = 0
        self._io_lock = threading.Lock()
        self._notifications: deque[dict[str, Any]] = deque(maxlen=2000)
        self._stderr_lines: deque[str] = deque(maxlen=200)
        self._stderr_thread: threading.Thread | None = None
        self._initialized = False

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> None:
        with self._io_lock:
            if self.is_running():
                return
            self.proc = subprocess.Popen(
                self.cmd,
                cwd=str(self.cwd),
                env=self.env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            assert self.proc.stderr is not None

            def _drain_stderr() -> None:
                assert self.proc is not None and self.proc.stderr is not None
                for line in self.proc.stderr:
                    self._stderr_lines.append(line.rstrip("\n"))

            self._stderr_thread = threading.Thread(
                target=_drain_stderr,
                name="codex-app-server-stderr",
                daemon=True,
            )
            self._stderr_thread.start()
            self._initialized = False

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
        with self._io_lock:
            if not self.is_running() or self.proc is None or self.proc.stdin is None or self.proc.stdout is None:
                raise RuntimeError(f"codex app-server not running for {method}")
            self._id += 1
            req_id = self._id
            msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                msg["params"] = params
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

            result_box: list[dict[str, Any]] = []
            err_box: list[Exception] = []

            def _read_reply() -> None:
                assert self.proc is not None and self.proc.stdout is not None
                while True:
                    line = self.proc.stdout.readline()
                    if not line:
                        err_box.append(
                            RuntimeError(
                                f"codex app-server EOF waiting for {method}; "
                                f"stderr={list(self._stderr_lines)[-5:]}"
                            )
                        )
                        return
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        obj = json.loads(stripped)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    if obj.get("id") == req_id:
                        result_box.append(obj)
                        return
                    self._notifications.append(obj)

            reader = threading.Thread(target=_read_reply, daemon=True)
            reader.start()
            reader.join(wait_s)
            if reader.is_alive():
                raise TimeoutError(f"codex app-server timeout ({wait_s}s) on {method}")
            if err_box:
                raise err_box[0]
            obj = result_box[0]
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
    ) -> None:
        self.state_dir = Path(state_dir)
        self.project_root = Path(project_root) if project_root is not None else self.state_dir.parent
        self.registry = registry
        self.timeout_s = max(1.0, float(timeout_s))
        self._explicit_codex_home = Path(codex_home) if codex_home is not None else None
        self._provider_home_scope = provider_home_scope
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
            if slot is None:
                slot = _RoleSlot(role=role, cwd=role_cwd)
                self._slots[role.instance_id] = slot
            else:
                slot.cwd = role_cwd
            existing_tid = slot.thread_id or self._stored_thread_id(role.instance_id)
            tid = ""
            if existing_tid:
                try:
                    resumed = client.request("thread/resume", {
                        "threadId": existing_tid,
                        "cwd": str(role_cwd),
                        "persistExtendedHistory": True,
                    })
                    tid = _extract_thread_id(resumed) or existing_tid
                except Exception:
                    tid = ""
            if not tid:
                started = client.request("thread/start", {
                    "cwd": str(role_cwd),
                    "persistExtendedHistory": True,
                    "approvalPolicy": "never",
                    "sandbox": "read-only" if role.role_kind == "reader" else "workspace-write",
                })
                tid = _extract_thread_id(started)
            if not tid:
                raise RuntimeError(f"codex app-server returned empty thread id for {role.instance_id}")
            slot.thread_id = tid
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
            if slot.write_owner != "kernel":
                raise TakeoverLeaseError(
                    f"role {role_name!r} is locked by {slot.write_owner!r} "
                    f"(lease_generation={slot.lease_generation}); automatic dispatch refused"
                )
            persisted_owner, persisted_gen = self._persisted_takeover_owner(role_name)
            if persisted_owner != "kernel":
                raise TakeoverLeaseError(
                    f"role {role_name!r} is locked in registry by {persisted_owner!r} "
                    f"(lease_generation={persisted_gen}); automatic dispatch refused"
                )
            client = self._ensure_client()
            params: dict[str, Any] = {
                "threadId": slot.thread_id,
                "input": [{"type": "text", "text": prompt}],
            }
            if context is not None and context.task_id:
                params["metadata"] = context.to_payload()
            res = client.request("turn/start", params)
            turn_id = str((res.get("turn") or {}).get("id") or res.get("turnId") or "")
            slot.active_turn_id = turn_id
            slot.log_lines.append(f"[turn/start] turn={turn_id} briefing={briefing_path}")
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
            if slot.write_owner != "kernel":
                raise TakeoverLeaseError(f"role {role_name!r} write lease is held by {slot.write_owner!r}")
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
            if slot.write_owner != "kernel":
                raise TakeoverLeaseError(f"role {role_name!r} already taken over by {slot.write_owner!r}")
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
            if expected_generation is not None and slot.lease_generation != expected_generation:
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
            if self._client is not None and self._client.is_running():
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

    def _persisted_takeover_owner(self, instance_id: str) -> tuple[str, int]:
        try:
            if self.registry.path.exists():
                self.registry._load()
        except Exception:
            pass
        meta = self.registry._meta.get(instance_id)
        if isinstance(meta, dict):
            lease = meta.get("takeover_lease")
            if isinstance(lease, dict):
                return str(lease.get("write_owner") or "kernel"), int(lease.get("lease_generation") or 0)
        return "kernel", 0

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
            self.registry._save()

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
            if method == "thread/tokenUsage/updated":
                self._events.append(ZfEvent(
                    type="agent.usage",
                    actor=role_name or "codex-app-server",
                    task_id=context.task_id if context else None,
                    payload={"transport": "codex-app-server", **params},
                ))
            elif method == "turn/completed":
                tid = str(params.get("threadId") or "")
                for slot in self._slots.values():
                    if slot.thread_id == tid:
                        slot.active_turn_id = ""
                self._events.append(ZfEvent(
                    type="agent.turn.completed",
                    actor=role_name or "codex-app-server",
                    task_id=context.task_id if context else None,
                    payload={"transport": "codex-app-server", **params},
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
    return CodexAppServerTransport(
        state_dir,
        registry,
        project_root=project_root,
        codex_home=codex_home,
        provider_home_scope=effective_scope,
        timeout_s=config.orchestrator.transport_timeout_s,
    )


__all__ = [
    "CodexAppServerClient",
    "CodexAppServerTransport",
    "TakeoverLeaseError",
    "make_codex_app_server_transport",
]
