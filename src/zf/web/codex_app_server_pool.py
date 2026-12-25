"""Persistent multiplexed Codex App Server process pool (ZF-SPEC-007 / ZF-SPEC-009).

Reuses a long-lived ``codex app-server --listen stdio://`` child process across
turns and concurrent threads sharing the same ``CodexSharedServerKey``, routing
JSON-RPC notifications and server-initiated approval requests strictly via
``CodexMultiplexedRouter`` keyed by ``(threadId, turnId, requestId)``.
"""

from __future__ import annotations

import atexit
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
from typing import Any

from zf.web.codex_rpc_mux import CodexMultiplexedRouter, CodexSharedServerKey

DEFAULT_IDLE_TTL_SECONDS = 600.0


class CodexRpcRejected(RuntimeError):
    """The provider returned a negative JSON-RPC acknowledgement."""


def codex_pool_enabled(args: list[str]) -> bool:
    """Return True when the persistent Codex App Server pool should be used."""
    raw = str(os.environ.get("ZF_CODEX_POOL_ENABLED", "auto")).strip().lower()
    if raw in {"0", "false", "off", "no"}:
        return False
    if raw in {"1", "true", "on", "yes"}:
        return True
    # Auto mode: pool real `codex` binaries (one-shot fake Python test scripts
    # often exit right after a single turn and expect fresh process semantics).
    return bool(args and Path(args[0]).name == "codex")


class PooledCodexAppServer:
    """One persistent ``codex app-server`` child process multiplexed across threads."""

    def __init__(
        self,
        *,
        key: CodexSharedServerKey,
        args: list[str],
        cwd: Path,
        env: dict[str, str] | None = None,
    ) -> None:
        self.key = key
        self.args = list(args)
        self.cwd = Path(cwd)
        self.env = dict(env) if env is not None else None
        self.router = CodexMultiplexedRouter()
        self._lock = threading.RLock()
        self._init_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._next_id = 1
        self._pending_rpc: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._stderr_parts: list[str] = []
        self._process: subprocess.Popen[str] | None = None
        self._initialized = False
        self._init_result: dict[str, Any] = {}
        self._active_handles = 0
        self.last_used_at = time.monotonic()

    @property
    def process(self) -> subprocess.Popen[str] | None:
        return self._process

    @property
    def stderr_tail(self) -> list[str]:
        return list(self._stderr_parts)

    def is_alive(self) -> bool:
        proc = self._process
        return proc is not None and proc.poll() is None

    def start(self, *, init_params: dict[str, Any], timeout_s: float = 30.0) -> dict[str, Any]:
        with self._init_lock:
            with self._lock:
                if self.is_alive() and self._initialized:
                    self.last_used_at = time.monotonic()
                    return dict(self._init_result)
                self._close_unlocked()
                self._process = subprocess.Popen(
                    self.args,
                    cwd=str(self.cwd),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    env=self.env,
                )
                threading.Thread(target=self._reader, daemon=True).start()
                threading.Thread(target=self._drain_stderr, daemon=True).start()
            try:
                init_res = self.request("initialize", init_params, timeout_s=min(timeout_s, 30.0))
                self.notify("initialized")
                with self._lock:
                    self._init_result = dict(init_res)
                    self._initialized = True
                    self.last_used_at = time.monotonic()
                return dict(init_res)
            except Exception:
                self.close()
                raise

    def acquire_handle(self) -> None:
        with self._lock:
            self._active_handles += 1
            self.last_used_at = time.monotonic()

    def release_handle(self) -> None:
        with self._lock:
            self._active_handles = max(0, self._active_handles - 1)
            self.last_used_at = time.monotonic()

    @property
    def active_handles(self) -> int:
        with self._lock:
            return self._active_handles

    def write(self, payload: dict[str, Any]) -> None:
        proc = self._process
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise RuntimeError("pooled codex app-server is not running")
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._write_lock:
            proc.stdin.write(line)
            proc.stdin.flush()

    def request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout_s: float = 60.0,
    ) -> dict[str, Any]:
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
            waiter: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
            self._pending_rpc[req_id] = waiter
        try:
            self.write({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
            deadline = time.monotonic() + max(timeout_s, 0.5)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"pooled codex request {method} timed out after {timeout_s:g}s")
                try:
                    frame = waiter.get(timeout=min(remaining, 0.5))
                except queue.Empty:
                    if not self.is_alive():
                        code = self._process.poll() if self._process is not None else -1
                        tail = "\n".join(self._stderr_parts[-12:])
                        suffix = f": {tail}" if tail else ""
                        raise RuntimeError(f"codex app-server exited with code {code}{suffix}")
                    continue
                if frame.get("__eof__"):
                    code = self._process.poll() if self._process is not None else -1
                    tail = "\n".join(self._stderr_parts[-12:])
                    suffix = f": {tail}" if tail else ""
                    raise RuntimeError(f"codex app-server exited with code {code}{suffix}")
                if "error" in frame:
                    raise CodexRpcRejected(str(frame["error"]))
                result = frame.get("result")
                return result if isinstance(result, dict) else {}
        finally:
            with self._lock:
                self._pending_rpc.pop(req_id, None)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self.write(payload)

    def _reader(self) -> None:
        proc = self._process
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                try:
                    frame = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(frame, dict):
                    continue
                has_method = bool(frame.get("method"))
                has_id = "id" in frame and frame["id"] is not None
                if has_id and not has_method:
                    req_id = frame["id"]
                    with self._lock:
                        waiter = self._pending_rpc.get(req_id)
                    if waiter is not None:
                        try:
                            waiter.put_nowait(frame)
                        except queue.Full:
                            pass
                    continue
                method = str(frame.get("method") or "")
                params = frame.get("params") if isinstance(frame.get("params"), dict) else {}
                if has_id and has_method:
                    reply = self.router.dispatch_server_request(method, params, frame["id"])
                    if reply is None:
                        # No registered route owns this request — fail closed so server does not hang.
                        try:
                            self.write({
                                "jsonrpc": "2.0",
                                "id": frame["id"],
                                "error": {"code": -32601, "message": f"no active thread route for {method}"},
                            })
                        except Exception:
                            pass
                    continue
                if has_method:
                    self.router.dispatch_notification(method, params)
        finally:
            with self._lock:
                waiters = list(self._pending_rpc.values())
            for waiter in waiters:
                try:
                    waiter.put_nowait({"__eof__": True})
                except queue.Full:
                    pass

    def _drain_stderr(self) -> None:
        proc = self._process
        if proc is None or proc.stderr is None:
            return
        for line in proc.stderr:
            self._stderr_parts.append(line.rstrip())
            self._stderr_parts = self._stderr_parts[-80:]

    def _close_unlocked(self) -> None:
        proc = self._process
        self._process = None
        self._initialized = False
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def close(self) -> None:
        with self._lock:
            self._close_unlocked()


class CodexAppServerPool:
    """Process pool reusing persistent Codex App Server instances per isolation key."""

    def __init__(self, *, idle_ttl_s: float = DEFAULT_IDLE_TTL_SECONDS) -> None:
        self._lock = threading.RLock()
        self._servers: dict[CodexSharedServerKey, PooledCodexAppServer] = {}
        self._thread_to_server: dict[str, PooledCodexAppServer] = {}
        self.idle_ttl_s = idle_ttl_s

    def acquire(
        self,
        *,
        key: CodexSharedServerKey,
        args: list[str],
        cwd: Path,
        env: dict[str, str] | None,
        init_params: dict[str, Any],
        timeout_s: float = 30.0,
    ) -> PooledCodexAppServer:
        self.reap_idle()
        with self._lock:
            server = self._servers.get(key)
            if server is None or (server.active_handles == 0 and not server.is_alive()):
                if server is not None:
                    server.close()
                server = PooledCodexAppServer(key=key, args=args, cwd=cwd, env=env)
                self._servers[key] = server
            server.acquire_handle()
        try:
            server.start(init_params=init_params, timeout_s=timeout_s)
            return server
        except Exception:
            server.release_handle()
            self.evict(key)
            raise

    def bind_thread(self, thread_id: str, server: PooledCodexAppServer) -> None:
        tid = str(thread_id or "").strip()
        if not tid:
            return
        with self._lock:
            self._thread_to_server[tid] = server

    def unbind_thread(self, thread_id: str, server: PooledCodexAppServer) -> None:
        tid = str(thread_id or "").strip()
        if not tid:
            return
        with self._lock:
            if self._thread_to_server.get(tid) is server:
                self._thread_to_server.pop(tid, None)

    def interrupt_thread(self, thread_id: str, *, turn_id: str = "") -> bool:
        """Send native ``turn/interrupt`` on one thread without killing sibling threads."""
        tid = str(thread_id or "").strip()
        if not tid:
            return False
        with self._lock:
            server = self._thread_to_server.get(tid)
        if server is None or not server.is_alive():
            return False
        params: dict[str, Any] = {"threadId": tid}
        if turn_id:
            params["turnId"] = turn_id
        try:
            server.request("turn/interrupt", params, timeout_s=5.0)
            return True
        except Exception:
            return False

    def evict(self, key: CodexSharedServerKey) -> None:
        with self._lock:
            server = self._servers.pop(key, None)
            if server is not None:
                for tid, owner in list(self._thread_to_server.items()):
                    if owner is server:
                        self._thread_to_server.pop(tid, None)
        if server is not None:
            server.close()

    def _in_use(self, server: PooledCodexAppServer) -> bool:
        """Check handle and thread ownership while holding the pool lock."""
        return bool(server.active_handles) or (server in self._thread_to_server.values() and server.is_alive())

    def release_idle_holders(self, project_root: Path, holder_pids: list[int]) -> int:
        """Detach only our idle children observed blocking this project."""
        root = project_root.resolve()
        detached = []
        with self._lock:
            for key, server in list(self._servers.items()):
                proc = server.process
                if (proc is not None and proc.pid in holder_pids and server.is_alive()
                        and not self._in_use(server)
                        and server.cwd.resolve() == root):
                    detached.append(self._servers.pop(key))
        for server in detached:
            server.close()
        return len(detached)

    def reap_idle(self, *, project_root: Path | None = None) -> int:
        """At workflow handoff, release only idle holders of the exact workspace."""
        now = time.monotonic()
        target = project_root.resolve() if project_root is not None else None
        reaped: list[PooledCodexAppServer] = []
        with self._lock:
            for key, server in list(self._servers.items()):
                if target is not None and server.cwd.resolve() != target:
                    continue
                if not self._in_use(server) and (
                    target is not None or not server.is_alive() or (now - server.last_used_at) >= self.idle_ttl_s
                ):
                    self._servers.pop(key, None)
                    reaped.append(server)
            for tid, owner in list(self._thread_to_server.items()):
                if owner in reaped:
                    self._thread_to_server.pop(tid, None)
        for server in reaped:
            server.close()
        return len(reaped)

    def shutdown_all(self) -> None:
        with self._lock:
            servers = list(self._servers.values())
            self._servers.clear()
            self._thread_to_server.clear()
        for server in servers:
            server.close()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "pooled_servers": len(self._servers),
                "alive_servers": sum(1 for s in self._servers.values() if s.is_alive()),
                "active_threads": len(self._thread_to_server),
            }


class PooledProcessProxy:
    """Thread-scoped process handle so cancelling one turn interrupts ONLY its thread."""

    def __init__(self, server: PooledCodexAppServer, get_thread_id: Any, get_turn_id: Any) -> None:
        self._server = server
        self._get_thread_id = get_thread_id
        self._get_turn_id = get_turn_id

    @property
    def steer_ready(self) -> bool:
        return bool(self._get_thread_id() and self._get_turn_id() and self._server.is_alive())

    def steer(self, message: str) -> str:
        """Only steer the turn started by this particular process handle."""
        tid, turn = self._get_thread_id(), self._get_turn_id()
        if not tid or not turn or not self._server.is_alive():
            return "unavailable"
        try:
            reply = self._server.request("turn/steer", {
                "threadId": tid,
                "expectedTurnId": turn,
                "input": [{"type": "text", "text": message}],
            }, timeout_s=10.0)
        except CodexRpcRejected:
            return "rejected"
        return "delivered" if reply.get("turnId") == turn else "unknown"

    @property
    def pid(self) -> int:
        proc = self._server.process
        return int(proc.pid) if proc is not None else 0

    def poll(self) -> int | None:
        proc = self._server.process
        return proc.poll() if proc is not None else -1

    def terminate(self) -> None:
        tid = str(self._get_thread_id() or "").strip()
        if tid:
            CODEX_APP_SERVER_POOL.interrupt_thread(tid)

    def kill(self) -> None:
        self.terminate()

    def wait(self, timeout: float | None = None) -> int:
        return 0


CODEX_APP_SERVER_POOL = CodexAppServerPool()
atexit.register(CODEX_APP_SERVER_POOL.shutdown_all)

__all__ = [
    "CODEX_APP_SERVER_POOL",
    "CodexAppServerPool",
    "PooledCodexAppServer",
    "PooledProcessProxy",
    "codex_pool_enabled",
]
