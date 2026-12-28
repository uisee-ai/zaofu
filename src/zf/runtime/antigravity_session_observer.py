"""Read-only Antigravity CLI (`agy`) conversation observer and history probe."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from zf.core.state.role_sessions import RoleSessionRegistry

# Patchable in tests via monkeypatch.
ANTIGRAVITY_CLI_HOME = Path.home() / ".gemini" / "antigravity-cli"
ANTIGRAVITY_SUMMARIES_DB = ANTIGRAVITY_CLI_HOME / "conversation_summaries.db"


def parse_iso_epoch(raw_ts: str) -> float:
    text = str(raw_ts or "").strip()
    if not text:
        return 0.0
    normalized = text.replace(" ", "T")
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    if "." in normalized:
        head, tail = normalized.split(".", 1)
        tz_pos = max(tail.find("+"), tail.find("-"))
        if tz_pos != -1:
            frac, tz = tail[:tz_pos], tail[tz_pos:]
            normalized = f"{head}.{frac[:6]}{tz}"
        else:
            normalized = f"{head}.{tail[:6]}"
    try:
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return 0.0


def _matches_workspace(raw_uris: str, cwd: Path) -> bool:
    try:
        uris = json.loads(raw_uris or "[]")
    except (json.JSONDecodeError, TypeError):
        uris = [raw_uris]
    plain = cwd.as_posix().rstrip("/")
    canonical = {plain, f"file://{plain}", cwd.as_uri().rstrip("/")}
    return isinstance(uris, list) and any(
        isinstance(uri, str) and uri.rstrip("/") in canonical for uri in uris
    )


def _unidentified_peer(
    registry: RoleSessionRegistry, instance_id: str, cwd: Path, *, suspended_before: float = 0,
) -> bool:
    """A shared project directory alone cannot identify an unbound resident."""
    return any(
        peer != instance_id and meta.get("backend") == "antigravity" and meta.get("spawned_at")
        and (meta.get("session_id_synthetic") or not registry.get_native_session_id(peer))
        and Path(meta.get("cwd") or registry.project_root).resolve() == cwd
        and not (meta.get("lifecycle_state") == "suspended"
                 and 0 < parse_iso_epoch(meta.get("lifecycle_suspended_at", "")) < suspended_before)
        for peer, meta in registry._meta.items()
    )


def _initial_input(session_dir: Path) -> tuple[float, list[str]]:
    try:
        with (session_dir / ".system_generated/logs/transcript.jsonl").open("rb") as stream:
            first = json.loads(stream.readline(256 * 1024))
    except (OSError, ValueError):
        return 0, []
    if not isinstance(first, dict) or first.get("type") != "USER_INPUT":
        return 0, []
    return parse_iso_epoch(first.get("created_at", "")), str(first.get("content", "")).split()


def _matches_dispatch(
    session_dir: Path, instructions: Path, since_ts: float, *, briefing_path: Path | None = None,
) -> bool:
    """A prior worker's conversation may be flushed after the next worker starts."""
    # USER_INPUT times have second precision, unlike the summaries index.
    created, words = _initial_input(session_dir)
    return (created >= int(since_ts) > 0
            and str(instructions) in words
            and (briefing_path is None or f"{briefing_path}." in words))


def _owns_cached_fanout(registry: RoleSessionRegistry, instance_id: str, sid: str, brain: Path) -> bool:
    """A sibling may still be waiting for its first input when this reader resumes."""
    meta = registry._meta.get(instance_id, {})
    if (meta.get("provider_session_id") != sid or Path(sid).name != sid or sid == ".."
            or any(peer != instance_id and value == sid for peer, value in registry.all_native_sessions().items())):
        return False
    state = registry.path.parent
    created, words = _initial_input(brain / sid)
    if not 0 < created <= parse_iso_epoch(meta.get("observed_at", "")):
        return False
    if str(state / "instructions" / f"{instance_id}.md") not in words:
        return False
    briefings = [Path(word[:-1]) for word in words
                 if word.startswith(str(state / "briefings") + "/") and word.endswith(".md.")]
    return (len(briefings) == 1 and briefings[0].parent == state / "briefings"
            and briefings[0].name.startswith(f"{instance_id}-fanout-") and briefings[0].is_file())


def query_newest_antigravity_conversation(
    *,
    target_cwd: Path,
    since_ts: float,
    db_path: Path,
    excluded_session_ids: set[str] | None = None,
    matches_session: Callable[[str], bool] | None = None,
) -> str | None:
    if not db_path.is_file():
        return None
    excluded = excluded_session_ids or set()
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        try:
            rows = conn.execute(
                "SELECT conversation_id, workspace_uris, last_modified_time "
                "FROM conversation_summaries"
            )
            found = None
            for conv_id, raw_uris, raw_ts in rows:
                sid = str(conv_id or "").strip()
                if not sid or sid in excluded or "/" in sid or "\\" in sid or ".." in sid:
                    continue
                if not _matches_workspace(raw_uris, target_cwd):
                    continue
                if since_ts > 0 and parse_iso_epoch(raw_ts) < since_ts:
                    continue
                if matches_session is not None and not matches_session(sid):
                    continue
                if found is not None and found != sid:
                    return None
                found = sid
            return found
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def antigravity_session_exists(
    registry: RoleSessionRegistry,
    instance_id: str,
    session_id: str,
    *,
    cwd: Path | None = None,
    cli_home: Path | None = None,
    db_path: Path | None = None,
) -> bool:
    sid = str(session_id or "").strip()
    if not sid:
        return False
    summaries_db = db_path or ANTIGRAVITY_SUMMARIES_DB
    if cwd is not None and registry._meta.get(instance_id, {}).get("observed_from") == "observer":
        # A cached path can point to the shared index. Check the actual row
        # before attaching a new process to an observed conversation.
        if not summaries_db.is_file():
            return False
        if _unidentified_peer(registry, instance_id, cwd) and not _owns_cached_fanout(
            registry, instance_id, sid, (cli_home or summaries_db.parent) / "brain",
        ):
            return False
        try:
            conn = sqlite3.connect(f"file:{summaries_db}?mode=ro", uri=True, timeout=2.0)
            try:
                row = conn.execute(
                    "SELECT workspace_uris FROM conversation_summaries WHERE conversation_id = ?", (sid,)
                ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            return False
        return bool(row and _matches_workspace(row[0], cwd))
    cached_path = registry.get_path(instance_id)
    if cached_path is not None and cached_path.exists():
        return True
    home = cli_home or ANTIGRAVITY_CLI_HOME
    if (home / "brain" / sid).exists():
        return True
    if summaries_db.is_file():
        try:
            conn = sqlite3.connect(f"file:{summaries_db}?mode=ro", uri=True, timeout=2.0)
            try:
                row = conn.execute(
                    "SELECT 1 FROM conversation_summaries WHERE conversation_id = ? LIMIT 1",
                    (sid,),
                ).fetchone()
                return row is not None
            finally:
                conn.close()
        except sqlite3.Error:
            return False
    return False


def observe_antigravity_session(
    registry: RoleSessionRegistry,
    instance_id: str,
    *,
    cwd: Path | str | None = None,
    since_ts: float = 0.0,
    max_wait_seconds: float = 5.0,
    db_path: Path | None = None,
    brain_root: Path | None = None,
    briefing_path: Path | None = None,
) -> tuple[str, Path] | None:
    target_cwd = (
        Path(cwd).expanduser().resolve()
        if cwd
        else Path(registry.project_root).expanduser().resolve()
    )
    summaries_db = db_path or ANTIGRAVITY_SUMMARIES_DB
    brain_dir = brain_root or (summaries_db.parent / "brain")
    instructions = registry.path.parent / "instructions" / f"{instance_id}.md"
    if briefing_path is not None and since_ts <= 0:
        return None

    def matches_fanout(sid: str) -> bool:
        return _matches_dispatch(brain_dir / sid, instructions, since_ts, briefing_path=briefing_path)

    def session_epoch() -> tuple:
        meta = registry._meta.get(instance_id, {})
        return (meta.get("spawned_at"), meta.get("cleared_at"), meta.get("task_stage_binding_archived_at"))

    initial_epoch = session_epoch()
    deadline = time.monotonic() + max_wait_seconds
    while True:
        excluded = {sid for meta in registry._meta.values() for sid in meta.get("retired_session_ids", [])}
        if briefing_path is None and _unidentified_peer(registry, instance_id, target_cwd, suspended_before=since_ts):
            return None
        excluded.update(sid for peer, sid in registry.all_native_sessions().items() if peer != instance_id)
        found = query_newest_antigravity_conversation(
            target_cwd=target_cwd,
            since_ts=since_ts,
            db_path=summaries_db,
            excluded_session_ids=excluded,
            matches_session=matches_fanout if briefing_path is not None else None,
        )
        if found is not None:
            session_dir = brain_dir / found
            shared = briefing_path is None and _unidentified_peer(registry, instance_id, target_cwd)
            handoff = since_ts if shared and _matches_dispatch(session_dir, instructions, since_ts) else 0

            def still_eligible() -> bool:
                meta = registry._meta.get(instance_id, {})
                return (not registry.get_native_session_id(instance_id)
                        and session_epoch() == initial_epoch
                        and meta.get("backend", "antigravity") == "antigravity"
                        and meta.get("lifecycle_state") != "suspended"
                        and (briefing_path is not None or not _unidentified_peer(
                            registry, instance_id, target_cwd, suspended_before=handoff,
                        ))
                        and not any(found in m.get("retired_session_ids", []) for m in registry._meta.values()))

            if registry.bind_provider_session(
                instance_id,
                found,
                backend="antigravity",
                session_path=session_dir if session_dir.exists() else summaries_db,
                observed_from="observer",
                observation_guard=still_eligible,
            ):
                return found, session_dir
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.2)


def resolve_antigravity_respawn(
    registry: RoleSessionRegistry,
    instance_id: str,
    *,
    cwd: Path,
) -> tuple[bool, str | None]:
    """Return (is_respawn, session_id) for an Antigravity worker spawn."""
    cached = registry.get_native_session_id(instance_id)
    synthetic = registry._meta.get(instance_id, {}).get("session_id_synthetic")
    if cached and not synthetic and antigravity_session_exists(registry, instance_id, cached, cwd=cwd):
        return True, cached
    if cached:
        registry.clear(instance_id)
    return False, None


def schedule_antigravity_observation(
    *,
    registry: RoleSessionRegistry,
    inflight: set[str],
    instance_id: str,
    since_ts: float,
    target_cwd: Path,
    on_warning: Callable[[str, str], None],
    max_wait_seconds: float = 30.0,
    briefing_path: Path | None = None,
    dispatch_id: str = "",
) -> None:
    """Spawn a single background thread to observe a newly dispatched Antigravity worker session."""
    if registry.get_native_session_id(instance_id) is not None or instance_id in inflight:
        return
    if briefing_path is not None:
        expected = f"{instance_id}-{dispatch_id.removeprefix('run-')}.md"
        if (not dispatch_id.startswith("run-fanout-") or briefing_path.name != expected
                or briefing_path.parent != registry.path.parent / "briefings"):
            on_warning("antigravity_observe_ambiguous", "Fanout briefing does not match the role and dispatch")
            return
    if briefing_path is None and _unidentified_peer(registry, instance_id, target_cwd, suspended_before=since_ts):
        on_warning("antigravity_observe_ambiguous", "Another unbound Antigravity role shares this workspace")
        return
    inflight.add(instance_id)

    def _run() -> None:
        try:
            if observe_antigravity_session(
                registry, instance_id, cwd=target_cwd, since_ts=since_ts, max_wait_seconds=max_wait_seconds,
                briefing_path=briefing_path,
            ) is None:
                on_warning("antigravity_observe_timeout", "no antigravity session within 30s")
        except Exception as exc:
            on_warning("antigravity_observe_failed", f"observe error: {exc}")
        finally:
            inflight.discard(instance_id)

    threading.Thread(target=_run, daemon=True).start()
