"""Multiplexed Codex App Server routing and shared-process isolation key.

Implements ZF-SPEC-007 §2 / §3 / §4.5:
- `CodexSharedServerKey` enforces strict process-sharing boundaries (binary path,
  version, launch args, account environment digest, skill root, permission boundary).
- `CodexMultiplexedRouter` isolates concurrent Codex threads/turns on a shared
  App Server by routing every notification and approval request by
  `(threadId, turnId, requestId)` so two parallel threads never cross-contaminate.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import threading
from typing import Any, Callable


@dataclass(frozen=True)
class CodexSharedServerKey:
    binary_path: str
    binary_version: str
    launch_args_digest: str
    account_env_digest: str
    skill_root: str
    permission_boundary: str

    @classmethod
    def build(
        cls,
        *,
        binary_path: str,
        binary_version: str = "",
        launch_args: tuple[str, ...] | list[str] = (),
        account_env: dict[str, str] | None = None,
        skill_root: Path | str = "",
        permission_boundary: str = "workspace_writer",
    ) -> "CodexSharedServerKey":
        # Digest only non-secret identity/endpoint keys + hash of secret presence/value.
        from zf.runtime.provider_credentials import credential_variable, selected_provider

        account_keys = {"OPENAI_BASE_URL", "OPENAI_ORG_ID", "CODEX_HOME", "OPENAI_API_KEY", "ZF_CPA_CODEX_URL"}
        home = (account_env or {}).get("CODEX_HOME")
        selected = selected_provider(Path(home) if home else None)
        account_keys.add(credential_variable(selected[1]))
        env_items = sorted(
            (str(k), hashlib.sha256(str(v).encode("utf-8")).hexdigest()[:16])
            for k, v in (account_env or {}).items()
            if k in account_keys
        )
        args_digest = hashlib.sha256(
            json.dumps(list(launch_args), ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:16]
        env_digest = hashlib.sha256(
            json.dumps([env_items, selected], ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()[:16]
        return cls(
            binary_path=str(binary_path or "").strip(),
            binary_version=str(binary_version or "").strip(),
            launch_args_digest=args_digest,
            account_env_digest=env_digest,
            skill_root=str(Path(skill_root).resolve()) if str(skill_root or "").strip() else "",
            permission_boundary=str(permission_boundary or "").strip(),
        )

    def compatible_with(self, other: "CodexSharedServerKey") -> bool:
        return self == other


NotificationHandler = Callable[[str, dict[str, Any]], None]
ApprovalHandler = Callable[[str, dict[str, Any], Any], dict[str, Any]]


@dataclass
class _ThreadRoute:
    thread_id: str
    turn_id: str
    on_notification: NotificationHandler
    on_approval: ApprovalHandler | None = None


class CodexMultiplexedRouter:
    """Routes Codex App Server JSON-RPC notifications and approvals strictly by thread/turn."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._routes: dict[str, _ThreadRoute] = {}
        self._pending_requests: dict[str, str] = {}  # request_id -> thread_id
        self._unmatched: list[dict[str, Any]] = []

    def register(
        self,
        thread_id: str,
        *,
        turn_id: str = "",
        on_notification: NotificationHandler,
        on_approval: ApprovalHandler | None = None,
    ) -> None:
        tid = str(thread_id or "").strip()
        if not tid:
            raise ValueError("thread_id is required")
        with self._lock:
            self._routes[tid] = _ThreadRoute(
                thread_id=tid,
                turn_id=str(turn_id or "").strip(),
                on_notification=on_notification,
                on_approval=on_approval,
            )

    def bind_turn(self, thread_id: str, turn_id: str) -> None:
        with self._lock:
            route = self._routes.get(str(thread_id or "").strip())
            if route is not None:
                route.turn_id = str(turn_id or "").strip()

    def unregister(self, thread_id: str) -> None:
        tid = str(thread_id or "").strip()
        with self._lock:
            self._routes.pop(tid, None)
            for req_id, owner in list(self._pending_requests.items()):
                if owner == tid:
                    self._pending_requests.pop(req_id, None)

    def dispatch_notification(self, method: str, params: dict[str, Any]) -> bool:
        tid = _extract_thread_id(params)
        turn_id = _extract_turn_id(params)
        with self._lock:
            route = self._routes.get(tid) if tid else None
            if route is None:
                self._unmatched.append({"method": method, "params": params})
                return False
            if route.turn_id and turn_id and route.turn_id != turn_id:
                self._unmatched.append({"method": method, "params": params, "reason": "turn_mismatch"})
                return False
            handler = route.on_notification
        handler(method, params)
        return True

    def dispatch_server_request(
        self,
        method: str,
        params: dict[str, Any],
        request_id: Any,
    ) -> dict[str, Any] | None:
        tid = _extract_thread_id(params)
        turn_id = _extract_turn_id(params)
        req_key = str(request_id)
        with self._lock:
            route = self._routes.get(tid) if tid else None
            if route is None:
                return None
            if route.turn_id and turn_id and route.turn_id != turn_id:
                return None
            self._pending_requests[req_key] = tid
            handler = route.on_approval
        try:
            if handler is None:
                return None
            return handler(method, params, request_id)
        finally:
            with self._lock:
                self._pending_requests.pop(req_key, None)

    def owner_for_request(self, request_id: Any) -> str:
        with self._lock:
            return self._pending_requests.get(str(request_id), "")

    @property
    def unmatched_events(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._unmatched)


def _extract_thread_id(params: dict[str, Any]) -> str:
    for key in ("threadId", "thread_id", "conversationId"):
        val = str(params.get(key) or "").strip()
        if val:
            return val
    thread = params.get("thread")
    if isinstance(thread, dict):
        return str(thread.get("id") or "").strip()
    return ""


def _extract_turn_id(params: dict[str, Any]) -> str:
    for key in ("turnId", "turn_id"):
        val = str(params.get(key) or "").strip()
        if val:
            return val
    turn = params.get("turn")
    if isinstance(turn, dict):
        return str(turn.get("id") or "").strip()
    return ""


__all__ = [
    "CodexMultiplexedRouter",
    "CodexSharedServerKey",
]
