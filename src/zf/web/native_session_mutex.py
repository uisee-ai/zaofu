"""Cross-entry write mutex for shared native provider sessions.

Prevents concurrent writes to the exact same native provider session ID
(for example a Codex rollout UUID) across Kanban Agent (headless app-server
`thread/resume`) and Web Terminal (`codex resume`). Uses OS `flock` lockfiles
under `<state_dir>/locks/*.lock` (which automatically release on crash and
classify as `runtime_coordination` in retention inventory) combined with live
`terminal-resource-registry.v1.json` inspection.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


@dataclass(frozen=True)
class NativeSessionConflict:
    owner: str
    holder_id: str
    provider_session_id: str
    detail: str


def _lock_path(state_dir: Path, provider_session_id: str) -> Path:
    digest = hashlib.sha256(provider_session_id.strip().encode("utf-8")).hexdigest()[:20]
    return Path(state_dir) / "locks" / f"native-session-{digest}.lock"


def active_terminal_using_native_session(
    state_dir: Path,
    provider_session_id: str,
    *,
    exclude_slot: str = "",
    exclude_session_id: str = "",
) -> dict[str, Any] | None:
    """Return the active Web Terminal record holding ``provider_session_id``, if any."""
    sid = str(provider_session_id or "").strip()
    if not sid:
        return None
    reg_path = Path(state_dir) / "terminal-resource-registry.v1.json"
    if not reg_path.is_file():
        return None
    try:
        data = json.loads(reg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    sessions = data.get("sessions")
    if not isinstance(sessions, list):
        return None
    for item in sessions:
        if not isinstance(item, dict):
            continue
        if str(item.get("state") or "").strip().lower() != "active":
            continue
        if exclude_slot and str(item.get("slot") or "").strip() == exclude_slot:
            continue
        if exclude_session_id and str(item.get("session_id") or "").strip() == exclude_session_id:
            continue
        term_sids = {
            str(item.get("provider_session_id") or "").strip(),
            str(item.get("herdr_native_id") or "").strip(),
        }
        if sid in term_sids:
            return dict(item)
    return None


def probe_kanban_agent_native_session_lock(
    state_dir: Path,
    provider_session_id: str,
) -> NativeSessionConflict | None:
    """Return a conflict when Kanban Agent currently holds an in-flight turn lock."""
    sid = str(provider_session_id or "").strip()
    if not sid:
        return None
    path = _lock_path(state_dir, sid)
    if not path.exists():
        return None
    try:
        fd = os.open(str(path), os.O_RDWR)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            holder = ""
            try:
                raw = path.read_text(encoding="utf-8", errors="ignore").strip()
                payload = json.loads(raw) if raw else {}
                if isinstance(payload, dict):
                    holder = str(payload.get("thread_id") or payload.get("holder_id") or "")
            except Exception:
                holder = ""
            return NativeSessionConflict(
                owner="kanban_agent",
                holder_id=holder or "active-turn",
                provider_session_id=sid,
                detail=(
                    f"native session {sid[:12]} is currently in use by an active "
                    f"Kanban Agent turn ({holder or 'in-flight'}); wait for the turn to finish"
                ),
            )
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


def check_kanban_agent_native_session_conflict(
    state_dir: Path,
    provider_session_id: str,
) -> NativeSessionConflict | None:
    """Check whether an active Web Terminal holds ``provider_session_id``."""
    sid = str(provider_session_id or "").strip()
    if not sid:
        return None
    active_term = active_terminal_using_native_session(state_dir, sid)
    if active_term is not None:
        term_id = str(active_term.get("session_id") or active_term.get("slot") or "terminal")
        return NativeSessionConflict(
            owner="web_terminal",
            holder_id=term_id,
            provider_session_id=sid,
            detail=(
                f"native session {sid[:12]} is currently attached to active Web Terminal "
                f"{term_id!r}; stop the terminal first or start a fresh Kanban Agent session"
            ),
        )
    return None


@contextmanager
def acquire_kanban_agent_native_session_lock(
    state_dir: Path,
    provider_session_id: str,
    *,
    thread_id: str = "",
    backend: str = "",
) -> Iterator[None]:
    """Acquire an OS-level exclusive non-blocking lock while Kanban Agent runs a native turn."""
    sid = str(provider_session_id or "").strip()
    if not sid:
        yield
        return
    term_conflict = check_kanban_agent_native_session_conflict(state_dir, sid)
    if term_conflict is not None:
        raise NativeSessionInUseError(term_conflict)

    path = _lock_path(state_dir, sid)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise NativeSessionInUseError(
                NativeSessionConflict(
                    owner="kanban_agent",
                    holder_id=thread_id or "active-turn",
                    provider_session_id=sid,
                    detail=(
                        f"native session {sid[:12]} is currently locked by another active "
                        "Kanban Agent turn; retry after that turn completes"
                    ),
                )
            ) from exc
        meta = json.dumps(
            {
                "owner": "kanban_agent",
                "thread_id": thread_id,
                "backend": backend,
                "provider_session_id": sid,
                "pid": os.getpid(),
                "acquired_at": datetime.now(timezone.utc).isoformat(),
            },
            ensure_ascii=False,
        )
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, meta.encode("utf-8"))
        try:
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        os.close(fd)


class NativeSessionInUseError(RuntimeError):
    """Raised when a native provider session is actively held by another entry point."""

    def __init__(self, conflict: NativeSessionConflict) -> None:
        super().__init__(conflict.detail)
        self.conflict = conflict


__all__ = [
    "NativeSessionConflict",
    "NativeSessionInUseError",
    "acquire_kanban_agent_native_session_lock",
    "active_terminal_using_native_session",
    "check_kanban_agent_native_session_conflict",
    "probe_kanban_agent_native_session_lock",
]
