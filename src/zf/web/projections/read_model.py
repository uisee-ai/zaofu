"""SQLite read models for high-frequency Web projections.

This store is a rebuildable projection over ``events.jsonl`` and its archive
segments. It never replaces the append-only log as business truth.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from zf.core.config.schema import ZfConfig
from zf.core.events.factory import event_log_from_project
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.segments import (
    build_event_manifest,
    count_event_records,
    current_event_cursor,
    hydrate_event_at,
    hydrate_indexed_events,
    iter_event_records,
    iter_event_records_from_cursor,
    write_event_manifest,
)
from zf.core.security.redaction import public_event_metadata, redact_obj, restricted_event_payload
from zf.core.state.locks import locked_path
from zf.web.projections.sqlite_reader import connect_readonly
from zf.web.projections.event_index_cursor import active_identity, can_resume
SCHEMA_VERSION = "event-read-model.v6"
_JOBS: dict[str, threading.Thread] = {}
_JOBS_LOCK = threading.Lock()
# Throttle background tail catch-ups: a busy dashboard calls hydrate/events/
# timeline many times per second; without this each call would spawn (after the
# previous finished) a fresh 43MB re-read. Converge within a couple seconds
# instead. Env-tunable for tests / tuning.
_LAST_CATCH_UP: dict[str, float] = {}
_CATCH_UP_MIN_INTERVAL_S = max(0.0, float(os.environ.get("ZF_READMODEL_CATCHUP_MIN_INTERVAL_S", "2.0") or 2.0))
_PAYLOAD_SLIM_SAFE_ROUTING_KEYS = {
    "decision_token",
    "response_token",
}
_EVENT_INDEX_REF_COLUMNS = {
    "event": "event_id",
    "type": "type",
    "actor": "actor",
    "task": "task_id",
    "trace": "trace_id",
    "feature": "feature_id",
    "channel": "channel_id",
    "causation": "causation_id",
    "correlation": "correlation_id",
}
_PAYLOAD_EVENT_REF_KEYS = (
    ("run_id", "run_id"),
    ("workflow_run_id", "workflow_run_id"),
    ("fanout_id", "fanout_id"),
    ("loop_id", "loop_id"),
    ("dispatch_id", "dispatch_id"),
    ("active_dispatch_id", "dispatch_id"),
    ("operation_id", "operation_id"),
    ("parent_operation_id", "parent_operation_id"),
    ("attempt_id", "attempt_id"),
    ("active_attempt_id", "attempt_id"),
    ("parent_attempt_id", "attempt_id"),
    ("plan_id", "plan_id"),
    ("request_id", "request_id"),
    ("stage_id", "stage_id"),
    ("task_map_generation", "task_map_generation"),
    ("package_id", "plan_artifact_package_id"),
    ("plan_artifact_package_id", "plan_artifact_package_id"),
    ("approval_id", "approval_id"),
    ("approval_ref", "approval_ref"),
    ("message_id", "message_id"),
    ("thread_id", "thread_id"),
    ("worker_id", "worker_id"),
    ("instance_id", "instance_id"),
    ("task_ids", "task"),
    ("child_task_ids", "task"),
    ("related_task_ids", "task"),
    ("feature_ids", "feature"),
    ("trace_ids", "trace"),
)
_MAX_EVENT_REFS_PER_PAYLOAD_KEY = 100
KANBAN_AGENT_HISTORY_TYPES = (
    "user.message",
    "kanban.agent.reply",
    "kanban.agent.action.proposed",
    "kanban.agent.proposal.resolved",
    "operator.action.proposed",
    "operator.action.resolved",
    "task.created",
    "agent.session.run.started",
    "agent.session.run.completed",
    "agent.session.run.failed",
    "agent.session.run.cancelled",
    "agent.session.part.started",
    "agent.session.part.delta",
    "agent.session.part.completed",
    "agent.session.part.failed",
    "workflow.result.available",
    "workflow.research.adopted",
)
KANBAN_AGENT_HISTORY_PREFIXES = (
    "kanban.agent.turn.",
    "kanban.agent.message.",
    "kanban.agent.plan.",
)
KANBAN_AGENT_CONTEXT_TYPES = (
    "user.message",
    "kanban.agent.turn.created",
    "kanban.agent.turn.started",
    "agent.session.run.started",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def db_path(state_dir: Path) -> Path:
    return Path(state_dir) / "projections" / "read_model.sqlite"


def _connect(path: Path, *, timeout: float = 30) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=timeout)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn
    except BaseException:
        conn.close()
        raise


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS projection_meta (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        )
        """
    )
    meta = _meta(conn)
    schema_changed = bool(meta and meta.get("schema_version") != SCHEMA_VERSION)
    if schema_changed:
        conn.executescript(
            """
            DROP TABLE IF EXISTS event_ref;
            DROP TABLE IF EXISTS sidecar_ref;
            DROP TABLE IF EXISTS task_timeline;
            DROP TABLE IF EXISTS event_index;
            DROP TABLE IF EXISTS projection_cache;
            DELETE FROM projection_meta;
            """
        )
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS event_index (
          seq INTEGER PRIMARY KEY,
          event_id TEXT,
          ts TEXT,
          type TEXT,
          actor TEXT,
          task_id TEXT,
          correlation_id TEXT,
          causation_id TEXT,
          feature_id TEXT,
          trace_id TEXT,
          channel_id TEXT,
          status TEXT,
          summary TEXT,
          payload_digest TEXT,
          payload_slim TEXT,
          raw_segment TEXT NOT NULL,
          raw_offset INTEGER NOT NULL,
          raw_length INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_event_index_task_seq ON event_index(task_id, seq);
        CREATE INDEX IF NOT EXISTS idx_event_index_type_seq ON event_index(type, seq);
        CREATE INDEX IF NOT EXISTS idx_event_index_actor_seq ON event_index(actor, seq);
        CREATE INDEX IF NOT EXISTS idx_event_index_trace_seq ON event_index(trace_id, seq);
        CREATE INDEX IF NOT EXISTS idx_event_index_feature_seq ON event_index(feature_id, seq);
        CREATE INDEX IF NOT EXISTS idx_event_index_channel_seq ON event_index(channel_id, seq);
        CREATE INDEX IF NOT EXISTS idx_event_index_event_id ON event_index(event_id);
        CREATE INDEX IF NOT EXISTS idx_event_index_causation_seq ON event_index(causation_id, seq);
        CREATE INDEX IF NOT EXISTS idx_event_index_correlation_seq ON event_index(correlation_id, seq);

        CREATE TABLE IF NOT EXISTS event_ref (
          ref_kind TEXT NOT NULL,
          ref_id TEXT NOT NULL,
          seq INTEGER NOT NULL,
          PRIMARY KEY (ref_kind, ref_id, seq)
        ) WITHOUT ROWID;

        CREATE TABLE IF NOT EXISTS task_timeline (
          task_id TEXT NOT NULL,
          seq INTEGER NOT NULL,
          event_id TEXT,
          ts TEXT,
          type TEXT,
          actor TEXT,
          status TEXT,
          summary TEXT,
          trace_id TEXT,
          payload_slim TEXT,
          raw_segment TEXT NOT NULL,
          raw_offset INTEGER NOT NULL,
          raw_length INTEGER NOT NULL,
          PRIMARY KEY (task_id, seq)
        );

        CREATE TABLE IF NOT EXISTS projection_cache (
          key TEXT PRIMARY KEY,
          kind TEXT NOT NULL,
          source_seq INTEGER NOT NULL,
          payload_json TEXT NOT NULL,
          updated_at TEXT NOT NULL
        );
        """
    )
    _set_meta(conn, "schema_version", SCHEMA_VERSION)
    if schema_changed:
        _set_meta(conn, "vacuum_required", "1")
    conn.commit()


def _meta(conn: sqlite3.Connection) -> dict[str, str]:
    try:
        rows = conn.execute("SELECT key, value FROM projection_meta").fetchall()
    except sqlite3.Error:
        return {}
    return {str(row["key"]): str(row["value"]) for row in rows}


def _set_meta(conn: sqlite3.Connection, key: str, value: object) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO projection_meta(key, value) VALUES (?, ?)",
        (key, str(value)),
    )


def projection_status(state_dir: Path, *, count_source: bool = False) -> dict[str, Any]:
    manifest = build_event_manifest(state_dir)
    path = db_path(state_dir)
    exists = path.exists()
    meta: dict[str, str] = {}
    row_count = 0
    if exists:
        try:
            with connect_readonly(path) as conn:
                meta = _meta(conn)
                row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS seq FROM event_index").fetchone()
                row_count = int(row["seq"] or 0) if row else 0
        except sqlite3.Error:
            exists = False
    projected_seq = int(meta.get("source_seq") or row_count or 0)
    source_seq = count_event_records(state_dir) if count_source else projected_seq
    source_cursor: dict[str, Any]
    if count_source:
        source_cursor = current_event_cursor(state_dir).to_dict()
    else:
        source_cursor = {
            "schema_version": "event-segment-cursor.v1",
            "segment": meta.get("tail_segment", ""),
            "byte_offset": int(meta.get("tail_offset") or 0),
            "line_no": projected_seq,
            "last_event_id": meta.get("tail_event_id", ""),
            "archive_manifest_digest": manifest.digest,
        }
    digest = str(meta.get("manifest_digest") or "")
    projected_layout = str(meta.get("segment_layout_digest") or "")
    # Layout-based freshness: a plain append to the active segment changes the
    # full manifest digest (size+mtime of the active segment, segments.py) but
    # NOT the archive layout digest (_layout_digest zeroes the active segment).
    # Treating an append as "stale" forced an in-request full rebuild on every
    # call against a live project. Stay "ready" while the archive layout is
    # stable (only rotation forces a full, seq-stable reindex) and surface tail
    # growth via `tail_behind` so callers fire a non-blocking catch-up instead.
    layout_current = bool(exists and projected_layout and projected_layout == _layout_digest(manifest))
    current = layout_current and meta.get("schema_version") == SCHEMA_VERSION
    tail_behind = bool(layout_current and (digest != manifest.digest or not can_resume(meta, active_identity(state_dir))))
    lag = max(0, source_seq - projected_seq) if count_source else (0 if current and not tail_behind else None)
    return {
        "schema_version": SCHEMA_VERSION,
        "db_path": str(path),
        "exists": exists,
        "projection_state": "ready" if current else ("stale" if exists else "missing"),
        "tail_behind": tail_behind,
        "source_seq": source_seq,
        "source_cursor": source_cursor,
        "projected_seq": projected_seq,
        "projection_lag": lag,
        "manifest_digest": manifest.digest,
        "projected_manifest_digest": digest,
        "segment_count": len(manifest.segments),
        "total_bytes": manifest.total_bytes,
        "updated_at": meta.get("updated_at", ""),
    }


_INFLIGHT_REBUILDS: dict[str, threading.Event] = {}
_INFLIGHT_REBUILDS_LOCK = threading.Lock()


def _rebuild_single_flight(
    state_dir: Path,
    *,
    config: ZfConfig | None = None,
    wait_timeout_s: float = 15.0,
) -> None:
    """Run at most one rebuild per db at a time; joiners wait for the owner.

    Concurrent page loads each saw tail_behind and each called rebuild(),
    convoying on the cross-process FileLock and holding threadpool tokens
    (contributing to the live-project full-site hangs). The owner builds;
    joiners block until it lands (read-your-writes preserved) or time out.
    """
    key = str(db_path(state_dir).resolve())
    with _INFLIGHT_REBUILDS_LOCK:
        event = _INFLIGHT_REBUILDS.get(key)
        owner = event is None
        if owner:
            event = threading.Event()
            _INFLIGHT_REBUILDS[key] = event
    if owner:
        try:
            rebuild(state_dir, config=config)
        finally:
            with _INFLIGHT_REBUILDS_LOCK:
                _INFLIGHT_REBUILDS.pop(key, None)
            event.set()
    else:
        event.wait(wait_timeout_s)


def ensure_requested(
    state_dir: Path,
    *,
    config: ZfConfig | None = None,
    synchronous_if_missing: bool = True,
) -> dict[str, Any]:
    status = projection_status(state_dir)
    if status["projection_state"] == "ready":
        # Ordinary reads serve the last-known projection. A tail append only
        # schedules the existing per-DB single-flight job; request threads do
        # not join the rebuild or wait behind its file/SQLite locks.
        if status.get("tail_behind"):
            request_catch_up(state_dir, config=config)
        return status
    if synchronous_if_missing and status["projection_state"] == "missing":
        _rebuild_single_flight(state_dir, config=config)
        return projection_status(state_dir)
    request_catch_up(state_dir, config=config)
    return status


def _ensure_for_read(
    state_dir: Path,
    *,
    config: ZfConfig | None,
    require_fresh: bool,
) -> dict[str, Any]:
    if not require_fresh:
        return ensure_requested(state_dir, config=config)
    status = projection_status(state_dir)
    if (
        status.get("projection_state") != "ready"
        or status.get("tail_behind")
    ):
        _rebuild_single_flight(state_dir, config=config)
        status = projection_status(state_dir)
    return status


def request_catch_up(state_dir: Path, *, config: ZfConfig | None = None) -> None:
    key = str(db_path(state_dir).resolve())
    now = time.monotonic()
    with _JOBS_LOCK:
        existing = _JOBS.get(key)
        if existing is not None and existing.is_alive():
            return
        if now - _LAST_CATCH_UP.get(key, 0.0) < _CATCH_UP_MIN_INTERVAL_S:
            return
        _LAST_CATCH_UP[key] = now
        thread = threading.Thread(
            target=_catch_up_job,
            args=(Path(state_dir), config, key),
            name=f"zf-read-model-{Path(state_dir).name}",
            daemon=True,
        )
        _JOBS[key] = thread
        thread.start()


def _catch_up_job(state_dir: Path, config: ZfConfig | None, key: str) -> None:
    try:
        _rebuild_single_flight(state_dir, config=config)
    finally:
        with _JOBS_LOCK:
            current = _JOBS.get(key)
            if current is threading.current_thread():
                _JOBS.pop(key, None)


def rebuild(state_dir: Path, *, config: ZfConfig | None = None) -> dict[str, Any]:
    """Rebuild/catch up the read model from event truth."""

    path = db_path(state_dir)
    manifest = build_event_manifest(state_dir, strict_io=True)
    write_event_manifest(state_dir, manifest=manifest)
    with locked_path(path):
        with closing(_connect(path)) as conn, conn:
            _ensure_schema(conn)
            meta = _meta(conn)
            vacuum_required = meta.get("vacuum_required") == "1"
            identity = active_identity(state_dir)
            previous_layout_digest = meta.get("segment_layout_digest", "")
            layout_digest = _layout_digest(manifest)
            row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS seq FROM event_index").fetchone()
            start_seq = int(row["seq"] or 0) if row else 0
            resume = previous_layout_digest == layout_digest and can_resume(meta, identity)
            reset = bool(start_seq and not resume)
            if reset:
                start_seq = 0
            tail_segment = meta.get("tail_segment", "") if resume else ""
            tail_offset = int(meta.get("tail_offset") or 0) if resume else 0
            from zf.web.projections.event_index_rows import prepare_rows, insert_rows
            records = iter_event_records_from_cursor(
                state_dir, config=config, start_seq=start_seq,
                segment=tail_segment, byte_offset=tail_offset, strict_io=True,
            )
            capture = None
            if start_seq == 0 and not tail_segment:
                from zf.web.projections.event_index_capture import capture_cold_index_events
                records, capture = capture_cold_index_events(state_dir, config, records)
            rows, refs, timeline, last = prepare_rows(records)
            # Parsing, hashing and redaction above hold no SQLite writer lock.
            # On rotation replace the old generation in the same transaction.
            if reset:
                for table in ("event_ref", "task_timeline", "event_index", "projection_cache"):
                    conn.execute(f"DELETE FROM {table}")
            insert_rows(conn, rows, refs, timeline)
            inserted = len(rows)
            last_seq = start_seq
            last_event_id = meta.get("tail_event_id", "") if resume else ""
            if last:
                last_seq, tail_segment, tail_offset, last_event_id = last

            _set_meta(conn, "byte_cursor_version", 1)
            _set_meta(conn, "tail_segment", tail_segment)
            _set_meta(conn, "tail_offset", tail_offset)
            _set_meta(conn, "tail_event_id", last_event_id)
            _set_meta(conn, "active_identity", json.dumps(identity) if identity else "")
            _set_meta(conn, "source_seq", last_seq)
            _set_meta(conn, "manifest_digest", manifest.digest)
            _set_meta(conn, "segment_layout_digest", layout_digest)
            _set_meta(conn, "updated_at", _now())
            _set_meta(conn, "segment_count", len(manifest.segments))
            _set_meta(conn, "total_bytes", manifest.total_bytes)
            conn.commit()
            if capture is not None:
                from zf.web.projections.event_index_capture import admit_cold_index_events
                admit_cold_index_events(state_dir, config, capture)
            if vacuum_required:
                try:
                    conn.execute("VACUUM")
                    _set_meta(conn, "vacuum_required", "0")
                    conn.commit()
                except sqlite3.Error:
                    pass
    return {
        "schema_version": SCHEMA_VERSION,
        "projection_state": "ready",
        "inserted": inserted,
        "source_seq": last_seq,
        "manifest_digest": manifest.digest,
    }


def events_page(
    state_dir: Path,
    *,
    limit: int,
    cursor: int | None = None,
    task_id: str | None = None,
    actor: str | None = None,
    event_type: str | None = None,
    event_prefix: str | None = None,
    failed: bool = False,
    blocked: bool = False,
    config: ZfConfig | None = None,
    require_fresh: bool = False,
) -> dict[str, Any] | None:
    status = _ensure_for_read(
        state_dir,
        config=config,
        require_fresh=require_fresh,
    )
    if not db_path(state_dir).exists():
        return None
    limit = max(1, min(int(limit or 100), 500))
    where: list[str] = []
    args: list[Any] = []
    if cursor is not None:
        where.append("seq > ?")
        args.append(int(cursor))
    if task_id:
        where.append("task_id = ?")
        args.append(task_id)
    if actor:
        where.append("actor = ?")
        args.append(actor)
    if event_type:
        where.append("type = ?")
        args.append(event_type)
    if event_prefix:
        where.append("type LIKE ?")
        args.append(f"{event_prefix}%")
    if failed:
        where.append("(type LIKE '%.failed' OR type LIKE '%.rejected' OR status IN ('failed', 'rejected'))")
    if blocked:
        where.append("(type LIKE '%.blocked' OR status = 'blocked')")
    selected_seq = int(status.get("projected_seq") or status.get("source_seq") or 0)
    where.append("seq <= ?")
    args.append(selected_seq)
    sql_where = f"WHERE {' AND '.join(where)}" if where else ""
    order = "ASC" if cursor is not None else "DESC"
    with connect_readonly(db_path(state_dir)) as conn:
        rows = conn.execute(
            f"""
            SELECT * FROM event_index
            {sql_where}
            ORDER BY seq {order}
            LIMIT ?
            """,
            (*args, limit),
        ).fetchall()
    if cursor is None:
        rows = list(reversed(rows))
    items = [_row_event_dict(row) for row in rows]
    next_cursor = items[-1]["seq"] if items else cursor
    return {
        "items": items,
        "next_cursor": next_cursor,
        "current_seq": selected_seq,
        "limit": limit,
        "projection_state": status.get("projection_state", "unknown"),
        "projection_lag": status.get("projection_lag"),
        "tail_behind": bool(status.get("tail_behind")),
        "source": "read_model.sqlite",
    }


def task_timeline(
    state_dir: Path,
    task_id: str,
    *,
    limit: int,
    config: ZfConfig | None = None,
    require_fresh: bool = True,
) -> dict[str, Any] | None:
    status = _ensure_for_read(
        state_dir,
        config=config,
        require_fresh=require_fresh,
    )
    if not db_path(state_dir).exists():
        return None
    limit = max(1, min(int(limit or 200), 1000))
    with connect_readonly(db_path(state_dir)) as conn:
        rows = conn.execute(
            """
            SELECT * FROM task_timeline
            WHERE task_id = ?
            ORDER BY seq DESC
            LIMIT ?
            """,
            (task_id, limit),
        ).fetchall()
    rows = list(reversed(rows))
    if not rows:
        return None
    events = [_row_event_dict(row) for row in rows]
    return {
        "schema_version": "task-timeline.v1",
        "task_id": task_id,
        "event_count": len(events),
        "timeline": events,
        "events": events,
        "current_seq": int(status.get("projected_seq") or status.get("source_seq") or 0),
        "projection_state": status.get("projection_state", "unknown"),
        "projection_lag": status.get("projection_lag"),
        "tail_behind": bool(status.get("tail_behind")),
        "source": "read_model.sqlite",
    }


def hydrate_event_by_seq(
    state_dir: Path,
    seq: int,
    *,
    config: ZfConfig | None = None,
) -> ZfEvent | None:
    try:
        with connect_readonly(db_path(state_dir)) as conn:
            row = conn.execute(
                "SELECT raw_segment, raw_offset, raw_length FROM event_index WHERE seq = ?",
                (int(seq),),
            ).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    return hydrate_event_at(
        state_dir,
        segment=str(row["raw_segment"]),
        offset=int(row["raw_offset"]),
        length=int(row["raw_length"]),
        config=config,
    )


def sidecar_refs(
    state_dir: Path,
    *,
    kind: str | None = None,
    ref: str | None = None,
    limit: int = 200,
    config: ZfConfig | None = None,
) -> dict[str, Any] | None:
    from zf.runtime.artifact_query import ArtifactQueryService

    service = ArtifactQueryService(
        state_dir=state_dir,
        project_root=Path(state_dir).parent,
        config=config,
    )
    result = service.catalog_list(
        context=service.context(
            actor="web",
            purpose="catalog",
            mode="canonical",
            limit=limit,
        ),
        kind=kind or "",
        ref=ref or "",
        view="occurrences",
    )
    return {
        "schema_version": "sidecar-ref-index.v1",
        "items": [
            {
                "kind": item.get("kind", ""),
                "ref": item.get("ref", ""),
                "seq": item.get("source_seq", 0),
                "event_id": item.get("event_id", ""),
                "sha256": item.get("sha256", ""),
                "byte_count": item.get("byte_count", 0),
                "content_type": item.get("content_type", ""),
                "schema_version": item.get("schema_version", ""),
                "required": item.get("required", False),
                "access_scope": item.get("access_scope", {}),
                "retention": item.get("retention", {}),
                "source_event_id": item.get("source_event_id", ""),
                "preview": item.get("preview", ""),
            }
            for item in result.get("items", [])
        ],
        "limit": int(result.get("limit") or limit),
        "current_seq": int(
            (result.get("source_snapshot") or {}).get("projected_seq") or 0
        ),
        "projection_state": result.get("projection_state", "unknown"),
        "source": result.get("source", "read_model.sqlite"),
    }


def hydrate_event_by_id(
    state_dir: Path,
    event_id: str,
    *,
    config: ZfConfig | None = None,
) -> tuple[int, ZfEvent] | None:
    if not event_id:
        return None
    try:
        with connect_readonly(db_path(state_dir)) as conn:
            row = conn.execute(
                """
                SELECT seq, raw_segment, raw_offset, raw_length
                FROM event_index
                WHERE event_id = ?
                ORDER BY seq DESC
                LIMIT 1
                """,
                (event_id,),
            ).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    event = hydrate_event_at(
        state_dir,
        segment=str(row["raw_segment"]),
        offset=int(row["raw_offset"]),
        length=int(row["raw_length"]),
        config=config,
    )
    if event is None:
        return None
    return int(row["seq"] or 0), event


_SLIM_COLUMN_NAMES = (
    "seq",
    "event_id",
    "ts",
    "type",
    "actor",
    "task_id",
    "correlation_id",
    "causation_id",
    "payload_slim",
)
_SLIM_COLUMNS = ", ".join(_SLIM_COLUMN_NAMES)


def _event_from_index_row(row: sqlite3.Row) -> ZfEvent:
    """Reconstruct a ZfEvent from indexed columns + slim payload, with NO raw
    file read. Lossy on the full payload (only the slim keep-set survives) but
    sufficient for structural projections (graph topology, trace grouping) that
    read type/actor/task_id/correlation_id and a few slim refs."""
    raw_payload = row["payload_slim"]
    try:
        payload = json.loads(raw_payload) if raw_payload else {}
    except (json.JSONDecodeError, TypeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    return ZfEvent(
        type=str(row["type"] or ""),
        id=str(row["event_id"] or ""),
        ts=str(row["ts"] or ""),
        actor=row["actor"],
        task_id=row["task_id"],
        correlation_id=row["correlation_id"],
        causation_id=row["causation_id"],
        payload=public_event_metadata(str(row["type"] or ""), payload),
    )


def hydrate_events(
    state_dir: Path,
    *,
    types: Sequence[str] | None = None,
    type_prefixes: Sequence[str] | None = None,
    task_id: str | None = None,
    channel_id: str | None = None,
    max_seq: int | None = None,
    limit: int | None = None,
    config: ZfConfig | None = None,
    require_fresh: bool = True,
    slim: bool = False,
) -> list[ZfEvent]:
    _ensure_for_read(
        state_dir,
        config=config,
        require_fresh=require_fresh,
    )
    where: list[str] = []
    args: list[Any] = []
    type_filters: list[str] = []
    if types:
        placeholders = ", ".join("?" for _ in types)
        type_filters.append(f"type IN ({placeholders})")
        args.extend(types)
    if type_prefixes:
        prefix_clauses = []
        for prefix in type_prefixes:
            prefix_clauses.append("type LIKE ?")
            args.append(f"{prefix}%")
        type_filters.append(f"({' OR '.join(prefix_clauses)})")
    if type_filters:
        where.append(f"({' OR '.join(type_filters)})")
    if task_id:
        where.append("task_id = ?")
        args.append(task_id)
    if channel_id:
        where.append("channel_id = ?")
        args.append(channel_id)
    if max_seq is not None:
        where.append("seq <= ?")
        args.append(max(0, int(max_seq)))
    sql_where = f"WHERE {' AND '.join(where)}" if where else ""
    sql_limit = "LIMIT ?" if limit is not None else ""
    if limit is not None:
        args.append(max(1, int(limit)))
    rows: list[sqlite3.Row]
    columns = _SLIM_COLUMNS if slim else "raw_segment, raw_offset, raw_length"
    try:
        with connect_readonly(db_path(state_dir)) as conn:
            rows = conn.execute(
                f"""
                SELECT {columns}
                FROM event_index
                {sql_where}
                ORDER BY seq ASC
                {sql_limit}
                """,
                tuple(args),
            ).fetchall()
    except sqlite3.Error:
        return []
    if slim:
        # Build straight from indexed columns — no per-event raw file read,
        # which is what made graph/trace projections take tens of seconds.
        return [_event_from_index_row(row) for row in rows]
    return _hydrate_raw_rows(state_dir, rows, config)


def _hydrate_raw_rows(state_dir: Path, rows: Iterable[sqlite3.Row], config: ZfConfig | None) -> list[ZfEvent]:
    positions = ((str(row["raw_segment"]), int(row["raw_offset"]), int(row["raw_length"])) for row in rows)
    return hydrate_indexed_events(state_dir, positions, config=config)


def hydrate_events_by_ref(
    state_dir: Path,
    *,
    ref_kind: str,
    ref_id: str,
    limit: int | None = None,
    config: ZfConfig | None = None,
    require_fresh: bool = True,
    slim: bool = False,
) -> list[ZfEvent] | None:
    """Hydrate one bounded event slice through the rebuildable ref index.

    ``None`` means the read model was unavailable and callers may fall back to
    EventLog. An empty list is a valid indexed result with no matching events.
    """

    kind = str(ref_kind or "").strip()
    identity = str(ref_id or "").strip()
    if not kind or not identity:
        return []
    try:
        _ensure_for_read(
            state_dir,
            config=config,
            require_fresh=require_fresh,
        )
    except (OSError, sqlite3.Error):
        return None
    if not db_path(state_dir).exists():
        return None

    alias = "e"
    columns = (
        ", ".join(f"{alias}.{name}" for name in _SLIM_COLUMN_NAMES)
        if slim
        else ", ".join(
            f"{alias}.{name}"
            for name in ("seq", "raw_segment", "raw_offset", "raw_length")
        )
    )
    direct_column = _EVENT_INDEX_REF_COLUMNS.get(kind)
    args: list[Any]
    if direct_column:
        sql = f"""
            SELECT {columns}
            FROM event_index AS e
            WHERE e.{direct_column} = ?
            UNION
            SELECT {columns}
            FROM event_ref AS r
            JOIN event_index AS e ON e.seq = r.seq
            WHERE r.ref_kind = ? AND r.ref_id = ?
            ORDER BY seq ASC
        """
        args = [identity, kind, identity]
    else:
        sql = f"""
            SELECT {columns}
            FROM event_ref AS r
            JOIN event_index AS e ON e.seq = r.seq
            WHERE r.ref_kind = ? AND r.ref_id = ?
            ORDER BY e.seq ASC
        """
        args = [kind, identity]
    if limit is not None:
        sql += "\nLIMIT ?"
        args.append(max(1, int(limit)))

    try:
        with connect_readonly(db_path(state_dir)) as conn:
            rows = conn.execute(sql, tuple(args)).fetchall()
    except sqlite3.Error:
        return None
    if slim:
        return [_event_from_index_row(row) for row in rows]
    return _hydrate_raw_rows(state_dir, rows, config)


def agent_session_history(
    state_dir: Path,
    *,
    surface: str,
    thread_id: str,
    limit: int,
    before_seq: int | None = None,
    project_id: str = "",
    conversation_id: str = "",
    backend: str = "",
    task_id: str = "",
    config: ZfConfig | None = None,
    require_fresh: bool = False,
) -> dict[str, Any] | None:
    """Page full agent-session events for a conversation surface."""

    if surface != "kanban_agent":
        return None
    status = _ensure_for_read(
        state_dir,
        config=config,
        require_fresh=require_fresh,
    )
    if not db_path(state_dir).exists():
        return None
    limit = max(1, min(int(limit or 120), 500))
    before = int(before_seq) if before_seq is not None else None
    type_placeholders = ", ".join("?" for _ in KANBAN_AGENT_HISTORY_TYPES)
    prefix_clause = " OR ".join("type LIKE ?" for _ in KANBAN_AGENT_HISTORY_PREFIXES)
    selected_seq = int(status.get("projected_seq") or status.get("source_seq") or 0)
    base_where = [
        f"(type IN ({type_placeholders}) OR {prefix_clause})",
        "seq <= ?",
    ]
    base_args: list[Any] = [
        *KANBAN_AGENT_HISTORY_TYPES,
        *(f"{prefix}%" for prefix in KANBAN_AGENT_HISTORY_PREFIXES),
        selected_seq,
    ]
    filter_where, filter_args = _kanban_history_sql_predicates(
        project_id=project_id,
        conversation_id=conversation_id,
        thread_id=thread_id,
        task_id=task_id,
    )
    base_where.extend(filter_where)
    base_args.extend(filter_args)

    # Hydrating each raw row used to construct a new EventLog (and load its
    # side index) per event. A long Kanban history can inspect many candidate
    # rows, so share one signer-aware decoder for the whole query.
    decoder = event_log_from_project(state_dir, config=config, warn=False)
    out: list[dict[str, Any]] = []
    has_more = False
    cursor_before = before
    batch_size = max(limit + 1, 200)
    try:
        with connect_readonly(db_path(state_dir)) as conn:
            while len(out) <= limit:
                where = list(base_where)
                args = list(base_args)
                if cursor_before is not None:
                    where.append("seq < ?")
                    args.append(cursor_before)
                rows = conn.execute(
                    f"""
                    SELECT seq, raw_segment, raw_offset, raw_length
                    FROM event_index
                    WHERE {' AND '.join(where)}
                    ORDER BY seq DESC
                    LIMIT ?
                    """,
                    (*args, batch_size),
                ).fetchall()
                if not rows:
                    break
                for row in rows:
                    seq = int(row["seq"])
                    event = hydrate_event_at(
                        state_dir,
                        segment=str(row["raw_segment"]),
                        offset=int(row["raw_offset"]),
                        length=int(row["raw_length"]),
                        config=config,
                        event_log=decoder,
                    )
                    if event is None:
                        continue
                    if not _kanban_agent_history_event_matches(
                        event,
                        project_id=project_id,
                        conversation_id=conversation_id,
                        thread_id=thread_id,
                        backend=backend,
                        task_id=task_id,
                    ):
                        continue
                    out.append(_bind_kanban_history_event(
                        _full_event_dict(seq, event),
                        project_id=project_id,
                        conversation_id=conversation_id,
                        thread_id=thread_id,
                    ))
                    if len(out) > limit:
                        has_more = True
                        break
                if has_more or len(rows) < batch_size:
                    break
                cursor_before = int(rows[-1]["seq"])
    except sqlite3.Error:
        return None
    if len(out) > limit:
        out = out[:limit]
    primary_oldest_seq = int(out[-1]["seq"]) if out else None
    primary_items = list(reversed(out))
    context_items = _kanban_agent_context_events(
        state_dir,
        primary_items,
        project_id=project_id,
        conversation_id=conversation_id,
        thread_id=thread_id,
        backend=backend,
        task_id=task_id,
        config=config,
        max_seq=selected_seq,
        event_log=decoder,
    )
    items = _merge_full_events_by_seq(context_items, primary_items)
    next_before_seq = primary_oldest_seq if primary_items else before
    return {
        "schema_version": "agent-session-history.v1",
        "surface": surface,
        "thread_id": thread_id,
        "items": items,
        "limit": limit,
        "next_before_seq": next_before_seq,
        "has_more": has_more,
        "context_event_count": len(context_items),
        "current_seq": selected_seq,
        "projection_state": status.get("projection_state", "unknown"),
        "projection_lag": status.get("projection_lag"),
        "tail_behind": bool(status.get("tail_behind")),
        "source": "read_model.sqlite",
    }


def get_cached_projection(
    state_dir: Path,
    key: str,
    *,
    source_seq: int | None = None,
) -> dict[str, Any] | None:
    if not db_path(state_dir).exists():
        return None
    try:
        with connect_readonly(db_path(state_dir)) as conn:
            row = conn.execute(
                "SELECT payload_json, source_seq, updated_at FROM projection_cache WHERE key = ?",
                (key,),
            ).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    if source_seq is not None and int(row["source_seq"] or 0) != int(source_seq):
        return None
    try:
        payload = json.loads(str(row["payload_json"]))
    except json.JSONDecodeError:
        return None
    if isinstance(payload, dict):
        payload.setdefault("projection_cache", {
            "key": key,
            "source": "read_model.sqlite",
            "source_seq": int(row["source_seq"] or 0),
            "updated_at": str(row["updated_at"] or ""),
        })
        return payload
    return {"payload": payload}


def set_cached_projection(
    state_dir: Path,
    key: str,
    *,
    kind: str,
    source_seq: int,
    payload: dict[str, Any],
    timeout: float = 30,
) -> None:
    # Serialize before taking SQLite's writer slot. Callers that can return a
    # canonical result without this cache may choose a shorter contention wait.
    encoded = json.dumps(payload, ensure_ascii=False, default=str)
    with closing(_connect(db_path(state_dir), timeout=timeout)) as conn, conn:
        _ensure_schema(conn)
        conn.execute(
            """
            INSERT OR REPLACE INTO projection_cache(
              key, kind, source_seq, payload_json, updated_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                key,
                kind,
                int(source_seq),
                encoded,
                _now(),
            ),
        )
        conn.commit()


def current_projected_seq(
    state_dir: Path,
    *,
    config: ZfConfig | None = None,
    require_fresh: bool = True,
) -> int:
    status = _ensure_for_read(
        state_dir,
        config=config,
        require_fresh=require_fresh,
    )
    return int(status.get("projected_seq") or status.get("source_seq") or 0)


def channel_summary(
    state_dir: Path,
    *,
    config: ZfConfig | None = None,
    require_fresh: bool = False,
) -> dict[str, Any] | None:
    from zf.runtime.channel_projection import CHANNEL_EVENT_TYPES, project_channels

    # A4-1: this hydrated + re-projected *every* channel event on each request
    # (0.45s@28MB, 1.18s@46MB) — even to return None for a project with zero
    # channels. Materialize the result in projection_cache keyed by the current
    # projected seq: a request with no new events since the last build returns
    # the cached payload without touching the event log. A new channel event
    # advances projected_seq (via ensure_requested/rebuild) and invalidates it.
    status = _ensure_for_read(
        state_dir,
        config=config,
        require_fresh=require_fresh,
    )
    if not db_path(state_dir).exists():
        return None
    source_seq = int(status.get("projected_seq") or 0)
    cache_key = "channel_summary"
    cached = get_cached_projection(state_dir, cache_key, source_seq=source_seq)
    if cached is not None:
        cached["projected_seq"] = source_seq
        cached["projection_lag"] = status.get("projection_lag")
        cached["tail_behind"] = bool(status.get("tail_behind"))
        return cached

    # Materialize from the already selected projected watermark. If the tail
    # is behind this remains a last-known row; the selected page issues one
    # explicit fresh follow-up without blocking the initial response.
    events = hydrate_events(
        state_dir,
        types=sorted(CHANNEL_EVENT_TYPES),
        config=config,
        require_fresh=False,
        max_seq=source_seq,
    )
    if not events:
        empty = {
            "schema_version": "channels.v1",
            "generated_at": _now(),
            "seq": source_seq,
            "source": "read_model.sqlite",
            "channels": [],
            "projected_seq": source_seq,
            "projection_state": status.get("projection_state", "unknown"),
            "projection_lag": status.get("projection_lag"),
            "tail_behind": bool(status.get("tail_behind")),
        }
        set_cached_projection(
            state_dir,
            cache_key,
            kind="channel_summary",
            source_seq=source_seq,
            payload=empty,
        )
        return empty
    projected = project_channels(state_dir, events=events)
    projected["source"] = "read_model.sqlite"
    projected["projection_state"] = status.get("projection_state", "unknown")
    projected["projected_seq"] = source_seq
    projected["projection_lag"] = status.get("projection_lag")
    projected["tail_behind"] = bool(status.get("tail_behind"))
    set_cached_projection(
        state_dir,
        cache_key,
        kind="channel_summary",
        source_seq=source_seq,
        payload=projected,
    )
    return projected


def _operator_inbox_filters() -> tuple[list[str], tuple[str, ...]]:
    from zf.runtime.channel_prd_inbox import PRD_EVENT_PREFIXES, PRD_EVENT_TYPES
    from zf.runtime.provider_gate_projection import PROVIDER_GATE_EVENTS
    from zf.runtime.delivery_review import DELIVERY_CHECKPOINTS
    from zf.runtime.run_admission import RUN_TERMINAL_EVENT_TYPES
    from zf.runtime.operator_inbox import (
        GENERIC_APPROVAL_EXPIRED,
        GENERIC_APPROVAL_POLICY_REJECTED,
        GENERIC_APPROVAL_REQUESTED,
        GENERIC_APPROVAL_RESOLVED,
        HUMAN_ESCALATION_ACKNOWLEDGED,
        HUMAN_ESCALATION_REQUESTED,
        HUMAN_ESCALATION_SENT,
        INBOX_ALL_READ,
        INBOX_ITEM_READ,
        OWNER_VISIBLE_MESSAGE_REQUESTED,
        RUN_MANAGER_HUMAN_DECISION_APPLIED,
        RUN_MANAGER_HUMAN_DECISION_REJECTED,
    )
    from zf.runtime.operator_plan_preview import (
        PLAN_APPROVAL_REQUESTED,
        PLAN_APPROVED,
        PLAN_REJECTED,
    )
    from zf.runtime.run_manager import (
        RUN_COMPLETED, _POST_TERMINAL_WORK_EVENTS, _PROGRESS_SUCCESS_EVENTS,
    )

    types = [
        PLAN_APPROVAL_REQUESTED,
        PLAN_APPROVED,
        PLAN_REJECTED,
        "fanout.cancelled", "plan.artifact_package.superseded",
        # Semantic PRD approvals can be emitted without a preceding plan
        # approval request.  Keep task_map.ready available so the inbox can
        # bind the resolved item to its canonical Plan/PRD artifacts.
        "task_map.ready",
        GENERIC_APPROVAL_REQUESTED,
        GENERIC_APPROVAL_RESOLVED,
        GENERIC_APPROVAL_EXPIRED,
        GENERIC_APPROVAL_POLICY_REJECTED,
        HUMAN_ESCALATION_REQUESTED,
        HUMAN_ESCALATION_SENT,
        HUMAN_ESCALATION_ACKNOWLEDGED,
        "prd.plan.failed", "orchestrator.semantic.decision.admitted",
        RUN_MANAGER_HUMAN_DECISION_APPLIED,
        RUN_MANAGER_HUMAN_DECISION_REJECTED,
        INBOX_ITEM_READ,
        INBOX_ALL_READ,
        OWNER_VISIBLE_MESSAGE_REQUESTED,
        "owner.visible_message.superseded",
        "schedule.definition.changed",
        *sorted(PROVIDER_GATE_EVENTS),
        *PRD_EVENT_TYPES,
        *DELIVERY_CHECKPOINTS, *RUN_TERMINAL_EVENT_TYPES, "workflow.invoke.accepted",
        "channel.question.opened",
        "channel.question.updated",
        "channel.question.resolved",
        "channel.question.merged",
        "kanban.agent.plan.requested",
        "kanban.agent.plan.answered",
    ]
    from zf.runtime.run_admission import RUN_ADMISSION_EVENT_TYPES

    from zf.runtime.workflow_owner_wait import JUDGE_WAIT_EVENTS

    types.extend([*JUDGE_WAIT_EVENTS, *RUN_ADMISSION_EVENT_TYPES, "run.paused", "run.resumed", "workflow.invoke.requested",
                  RUN_COMPLETED, "run.goal.updated", *_POST_TERMINAL_WORK_EVENTS, *_PROGRESS_SUCCESS_EVENTS])
    return types, ("runtime.attention.", *PRD_EVENT_PREFIXES, "workflow.request.", "main_bot.prd.")


def inbox_snapshot_events(snapshot: Sequence[ZfEvent]) -> list[ZfEvent]:
    """Select the indexed inbox's inputs from one already decoded snapshot."""
    types, prefixes = _operator_inbox_filters()
    exact = set(types)
    selected = [e for e in snapshot if e.type in exact or e.type.startswith(prefixes)]
    # Plan synthesis can point at an event outside the inbox types. Keep
    # that evidence in its original position without duplicating it.
    sources = {
        str(e.payload.get("source_event_id") or "").strip()
        for e in selected
        if isinstance(e.payload, dict) and e.payload.get("owner_route") == "plan_synth_owner_decision"
    }
    sources.discard("")
    if sources:
        return [e for e in snapshot if e.id in sources or e.type in exact or e.type.startswith(prefixes)]
    return selected


def operator_inbox(
    state_dir: Path,
    *,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
) -> dict[str, Any] | None:
    from zf.runtime.operator_inbox import build_operator_inbox

    types, prefixes = _operator_inbox_filters()
    events = hydrate_events(
        state_dir,
        types=types,
        type_prefixes=prefixes,
        config=config,
        require_fresh=True,
        slim=False,
    )
    if not events:
        return None
    # Owner checkpoint approvals can refer to a separate synth source event.
    # Hydrate that event to backfill the bound preview.
    source_events: list[ZfEvent] = []
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        if str(payload.get("owner_route") or "") != "plan_synth_owner_decision":
            continue
        source_id = str(payload.get("source_event_id") or "").strip()
        hydrated = hydrate_event_by_id(state_dir, source_id, config=config)
        if hydrated is not None:
            source_events.append(hydrated[1])
    if source_events:
        events = [*source_events, *events]
    projected = build_operator_inbox(state_dir, events, project_root=project_root)
    projected["source"] = "read_model.sqlite"
    projected["projection_state"] = projection_status(state_dir).get("projection_state", "unknown")
    return projected


def _full_event_dict(seq: int, event: ZfEvent) -> dict[str, Any]:
    data = asdict(event)
    data["seq"] = seq
    return data


def _merge_full_events_by_seq(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    for group in groups:
        for item in group:
            seq = item.get("seq")
            key = f"seq:{seq}" if seq is not None else f"id:{item.get('id')}"
            by_key[key] = item
    return sorted(by_key.values(), key=lambda item: int(item.get("seq") or 0))


def _kanban_history_sql_predicates(
    *,
    project_id: str,
    conversation_id: str,
    thread_id: str,
    task_id: str,
    include_type_prefilters: bool = True,
) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    args: list[Any] = []
    slim_clauses: list[str] = []
    slim_args: list[Any] = []

    if task_id:
        clauses.append("(task_id IS NULL OR task_id = '' OR task_id = ?)")
        args.append(task_id)

    if project_id:
        slim_clauses.append(
            "(COALESCE(TRIM(CAST(json_extract(payload_slim, '$.project_id') AS TEXT)), '') = '' "
            "OR TRIM(CAST(json_extract(payload_slim, '$.project_id') AS TEXT)) = ?)"
        )
        slim_args.append(project_id)

    if conversation_id:
        allowed_conversations = {conversation_id}
        if project_id and conversation_id in {f"kanban:{project_id}", f"kanban-agent:{project_id}"}:
            allowed_conversations.update({f"kanban:{project_id}", f"kanban-agent:{project_id}"})
        ordered_convs = sorted(allowed_conversations)
        placeholders = ", ".join("?" for _ in ordered_convs)
        slim_clauses.append(
            "(COALESCE(TRIM(CAST(json_extract(payload_slim, '$.conversation_id') AS TEXT)), '') = '' "
            f"OR TRIM(CAST(json_extract(payload_slim, '$.conversation_id') AS TEXT)) IN ({placeholders}))"
        )
        slim_args.extend(ordered_convs)

    if thread_id:
        allowed_threads = {thread_id}
        if project_id and thread_id in {f"kanban:{project_id}", "main"}:
            allowed_threads.update({f"kanban:{project_id}", "main"})
        ordered_threads = sorted(allowed_threads)
        placeholders = ", ".join("?" for _ in ordered_threads)
        slim_clauses.append(
            "(type IN ('kanban.agent.proposal.resolved', 'operator.action.resolved', 'task.created') "
            "OR COALESCE("
            "NULLIF(TRIM(CAST(json_extract(payload_slim, '$.thread_key') AS TEXT)), ''), "
            "NULLIF(TRIM(CAST(json_extract(payload_slim, '$.thread_id') AS TEXT)), ''), "
            "'main'"
            f") IN ({placeholders}))"
        )
        slim_args.extend(ordered_threads)

    if include_type_prefilters:
        slim_clauses.append(
            "(type != 'user.message' OR ("
            "TRIM(CAST(json_extract(payload_slim, '$.target') AS TEXT)) = 'kanban-agent' "
            "AND TRIM(CAST(json_extract(payload_slim, '$.runtime_delivery') AS TEXT)) = 'headless'))"
        )
        slim_clauses.append(
            "(type != 'task.created' OR "
            "COALESCE(TRIM(CAST(json_extract(payload_slim, '$.proposal_event_id') AS TEXT)), '') != '')"
        )
        slim_clauses.append(
            "(type NOT IN ('workflow.result.available', 'workflow.research.adopted') OR "
            "COALESCE(TRIM(CAST(json_extract(payload_slim, '$.conversation_id') AS TEXT)), '') != '')"
        )

    if slim_clauses:
        clauses.append(
            f"(payload_slim IS NULL OR NOT json_valid(payload_slim) OR ({' AND '.join(slim_clauses)}))"
        )
        args.extend(slim_args)
    return clauses, args


def _kanban_agent_context_events(
    state_dir: Path,
    primary_items: list[dict[str, Any]],
    *,
    project_id: str,
    conversation_id: str,
    thread_id: str,
    backend: str,
    task_id: str,
    config: ZfConfig | None,
    max_seq: int,
    event_log: EventLog,
) -> list[dict[str, Any]]:
    if not primary_items:
        return []
    turn_ids, message_event_ids = _kanban_agent_context_keys(primary_items)
    if not turn_ids and not message_event_ids:
        return []
    primary_seqs = {int(item.get("seq") or 0) for item in primary_items if item.get("seq") is not None}
    type_placeholders = ", ".join("?" for _ in KANBAN_AGENT_CONTEXT_TYPES)
    base_where = [f"type IN ({type_placeholders})", "seq <= ?"]
    base_args: list[Any] = [*KANBAN_AGENT_CONTEXT_TYPES, max_seq]
    filter_where, filter_args = _kanban_history_sql_predicates(
        project_id=project_id,
        conversation_id=conversation_id,
        thread_id=thread_id,
        task_id=task_id,
    )
    base_where.extend(filter_where)
    base_args.extend(filter_args)

    out: list[dict[str, Any]] = []
    cursor_before: int | None = None
    batch_size = 500
    try:
        with connect_readonly(db_path(state_dir)) as conn:
            while len(out) < 80:
                where = list(base_where)
                args = list(base_args)
                if cursor_before is not None:
                    where.append("seq < ?")
                    args.append(cursor_before)
                rows = conn.execute(
                    f"""
                    SELECT seq, raw_segment, raw_offset, raw_length
                    FROM event_index
                    WHERE {' AND '.join(where)}
                    ORDER BY seq DESC
                    LIMIT ?
                    """,
                    (*args, batch_size),
                ).fetchall()
                if not rows:
                    break
                for row in rows:
                    seq = int(row["seq"])
                    if seq in primary_seqs:
                        continue
                    event = hydrate_event_at(
                        state_dir,
                        segment=str(row["raw_segment"]),
                        offset=int(row["raw_offset"]),
                        length=int(row["raw_length"]),
                        config=config,
                        event_log=event_log,
                    )
                    if event is None:
                        continue
                    if not _kanban_agent_history_event_matches(
                        event,
                        project_id=project_id,
                        conversation_id=conversation_id,
                        thread_id=thread_id,
                        backend=backend,
                        task_id=task_id,
                    ):
                        continue
                    if not _kanban_agent_is_context_event(event, turn_ids=turn_ids, message_event_ids=message_event_ids):
                        continue
                    out.append(_bind_kanban_history_event(
                        _full_event_dict(seq, event),
                        project_id=project_id,
                        conversation_id=conversation_id,
                        thread_id=thread_id,
                    ))
                    if len(out) >= 80:
                        break
                if len(out) >= 80 or len(rows) < batch_size:
                    break
                cursor_before = int(rows[-1]["seq"])
    except sqlite3.Error:
        return []
    return list(reversed(out))


def _kanban_agent_context_keys(items: list[dict[str, Any]]) -> tuple[set[str], set[str]]:
    turn_ids: set[str] = set()
    message_event_ids: set[str] = set()
    for item in items:
        payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        for key in ("turn_id", "run_id"):
            value = str(payload.get(key) or "").strip()
            if value:
                turn_ids.add(value)
        for key in ("message_event_id", "message_id"):
            value = str(payload.get(key) or "").strip()
            if value:
                message_event_ids.add(value)
        causation_id = str(item.get("causation_id") or "").strip()
        if causation_id and str(item.get("type") or "") == "kanban.agent.turn.created":
            message_event_ids.add(causation_id)
    return turn_ids, message_event_ids


def _kanban_agent_is_context_event(
    event: ZfEvent,
    *,
    turn_ids: set[str],
    message_event_ids: set[str],
) -> bool:
    payload = event.payload if isinstance(event.payload, dict) else {}
    if event.id and event.id in message_event_ids:
        return True
    for key in ("message_event_id", "message_id"):
        if str(payload.get(key) or "").strip() in message_event_ids:
            return True
    for key in ("turn_id", "run_id"):
        if str(payload.get(key) or "").strip() in turn_ids:
            return True
    request = payload.get("request")
    if isinstance(request, dict) and str(request.get("turn_id") or "").strip() in turn_ids:
        return True
    if str(event.causation_id or "").strip() in message_event_ids:
        return True
    return False


def _kanban_agent_history_event_matches(
    event: ZfEvent,
    *,
    project_id: str,
    conversation_id: str,
    thread_id: str,
    backend: str,
    task_id: str,
) -> bool:
    payload = event.payload if isinstance(event.payload, dict) else {}
    event_type = str(event.type or "")
    if event_type == "user.message":
        if str(payload.get("target") or "") != "kanban-agent":
            return False
        if str(payload.get("runtime_delivery") or "") != "headless":
            return False
    elif event_type in {
        "workflow.result.available",
        "workflow.research.adopted",
    }:
        origin_binding = (
            payload.get("origin_binding")
            if isinstance(payload.get("origin_binding"), dict)
            else {}
        )
        if str(
            payload.get("origin_surface")
            or origin_binding.get("surface")
            or ""
        ) != "kanban_agent":
            return False
        if not str(payload.get("conversation_id") or "").strip():
            return False
    elif event_type == "task.created":
        if not str(payload.get("proposal_event_id") or ""):
            return False
    elif event_type not in {
        "kanban.agent.action.proposed",
        "kanban.agent.proposal.resolved",
        "operator.action.proposed",
        "operator.action.resolved",
    } and not (
        event_type.startswith("kanban.agent.turn.")
        or event_type.startswith("kanban.agent.message.")
        or event_type.startswith("kanban.agent.plan.")
        or event_type == "kanban.agent.reply"
        or event_type.startswith("agent.session.")
    ):
        return False
    if (
        event_type == "operator.action.proposed"
        and not isinstance(payload.get("proposal"), dict)
    ):
        return False
    if (
        event_type in {
            "operator.action.proposed",
            "operator.action.resolved",
        }
        and not str(payload.get("conversation_id") or "").strip()
        and not str(payload.get("turn_id") or "").strip()
    ):
        return False
    payload_project = str(payload.get("project_id") or "").strip()
    if project_id and payload_project and payload_project != project_id:
        return False
    payload_conversation = str(payload.get("conversation_id") or "").strip()
    if conversation_id and payload_conversation and payload_conversation != conversation_id:
        if not _kanban_identity_alias(
            project_id,
            requested=conversation_id,
            actual=payload_conversation,
            kind="conversation",
        ):
            return False
    if event_type not in {
        "kanban.agent.proposal.resolved",
        "operator.action.resolved",
        "task.created",
    }:
        payload_thread = str(payload.get("thread_key") or payload.get("thread_id") or "").strip() or "main"
        if thread_id and payload_thread != thread_id:
            if not _kanban_identity_alias(
                project_id,
                requested=thread_id,
                actual=payload_thread,
                kind="thread",
            ):
                return False
    # NOTE (frontend-stress S9/S10 2026-07-15): do NOT exclude by backend.
    # The kanban-agent conversation is one durable thread per (project, thread_id)
    # that legitimately spans backends — a user may switch codex<->claude mid
    # conversation (runbook D4), and a fresh browser session defaults to Claude
    # even when the existing transcript was produced by Codex. Filtering the
    # transcript by the currently-selected backend re-introduced the
    # "fresh/other-backend session sees an empty chat" symptom (cousin of the
    # e812d7d2 thread-key regression): the durable turns exist but vanished from
    # the panel. `backend` is retained as an accepted param (advisory) but is no
    # longer an exclusion filter; thread_id/conversation_id/project_id already
    # scope the conversation.
    if task_id and event.task_id and event.task_id != task_id:
        return False
    return True


def _kanban_identity_alias(
    project_id: str,
    *,
    requested: str,
    actual: str,
    kind: str,
) -> bool:
    """Match the pre-migration Kanban identity in a project read projection.

    Older headless turns used ``kanban-agent:<project>/main`` while the Web
    surface now uses ``kanban:<project>/kanban:<project>``.  The event ledger
    remains unchanged; this narrow alias only lets the current read model
    render those historical turns in the canonical project conversation.
    """
    if not project_id or not requested or not actual:
        return False
    if kind == "conversation":
        aliases = {f"kanban:{project_id}", f"kanban-agent:{project_id}"}
    elif kind == "thread":
        aliases = {f"kanban:{project_id}", "main"}
    else:
        return False
    return requested in aliases and actual in aliases


def _bind_kanban_history_event(
    item: dict[str, Any],
    *,
    project_id: str,
    conversation_id: str,
    thread_id: str,
) -> dict[str, Any]:
    payload = item.get("payload")
    if not isinstance(payload, dict):
        return item
    actual_conversation = str(payload.get("conversation_id") or "").strip()
    actual_thread = str(payload.get("thread_key") or payload.get("thread_id") or "").strip() or "main"
    if (
        conversation_id
        and actual_conversation
        and actual_conversation != conversation_id
        and _kanban_identity_alias(project_id, requested=conversation_id, actual=actual_conversation, kind="conversation")
    ) or (
        thread_id
        and actual_thread != thread_id
        and _kanban_identity_alias(project_id, requested=thread_id, actual=actual_thread, kind="thread")
    ):
        bound = dict(item)
        bound_payload = dict(payload)
        if conversation_id:
            bound_payload["conversation_id"] = conversation_id
        if thread_id:
            bound_payload["thread_key"] = thread_id
        bound["payload"] = bound_payload
        return bound
    return item


def _canonical_backend(value: str) -> str:
    raw = str(value or "").strip()
    if raw in {"claude", "claude-code", "claude-code-headless", "claude_headless"}:
        return "claude-headless"
    if raw in {"codex", "codex-cli", "codex-app-server", "codex_headless"}:
        return "codex-headless"
    return raw


def _row_event_dict(row: sqlite3.Row) -> dict[str, Any]:
    keys = set(row.keys())

    def value(key: str) -> Any:
        return row[key] if key in keys else None

    payload = {}
    try:
        payload = json.loads(str(value("payload_slim") or "{}"))
    except json.JSONDecodeError:
        payload = {}
    event_type = str(value("type") or "")
    # Older SQLite projections may still contain a full excerpt in both columns.
    payload = public_event_metadata(event_type, payload)
    restricted = restricted_event_payload(event_type)
    summary = "" if restricted else str(value("summary") or "")
    status = _event_status(event_type) if restricted else str(value("status") or "")
    return {
        "seq": int(value("seq") or 0),
        "id": str(value("event_id") or ""),
        "ts": str(value("ts") or ""),
        "type": event_type,
        "actor": value("actor"),
        "task_id": value("task_id"),
        "payload": payload,
        "payload_slim": True,
        "summary": summary,
        "status": status,
        "causation_id": value("causation_id"),
        "correlation_id": value("correlation_id") or value("trace_id"),
        "event_ref": {
            "raw_segment": str(value("raw_segment") or ""),
            "raw_offset": int(value("raw_offset") or 0),
            "raw_length": int(value("raw_length") or 0),
        },
    }


def _event_refs(payload: dict[str, Any]) -> Iterable[tuple[str, str]]:
    seen: set[tuple[str, str]] = set()
    for key, kind in _PAYLOAD_EVENT_REF_KEYS:
        if key not in payload:
            continue
        for ref_id in _payload_ref_values(payload, key):
            item = (kind, ref_id)
            if item in seen:
                continue
            seen.add(item)
            yield item


def _payload_slim(payload: dict[str, Any]) -> dict[str, Any]:
    keep: dict[str, Any] = {}
    for key in (
        "summary",
        "source",
        "target",
        "message",
        "message_type",
        "tool_call_id",
        "reason",
        "text",
        "content",
        "delta",
        "answer",
        "status",
        "backend",
        "permission_profile",
        "project_id",
        "conversation_id",
        "task_id",
        "feature_id",
        "trace_id",
        "channel_id",
        "thread_key",
        "run_id",
        "instance_id",
        "from",
        "to",
        "turn_id",
        "fanout_id",
        "loop_id",
        "plan_id",
        "stage_id",
        "pdd_id",
        "task_count",
        "digest_ref",
        "task_map_ref",
        "candidate_task_map_ref",
        "plan_artifact_ref",
        "plan_artifact_digest",
        "plan_ref",
        "source_index_ref",
        "plan_preview_bundle_ref",
        "plan_preview_bundle_digest",
        "plan_content_profile",
        "authority_refs",
        "requirement_spec_ref",
        "owner_route",
        "plan_preview",
        "owner_decision_items",
        "previous_plan_candidate_refs",
        "approval_ref",
        "approval_id",
        "title",
        "approve_action",
        "reject_action",
        "resolution",
        "message_id",
        # kanban.agent.turn.* events link back to their user.message via
        # message_event_id; dropping it from the slim payload split the
        # question and the answer into two separate turns in the web timeline
        # (operator report 2026-07-16).
        "message_event_id",
        "permission_escalation_retry_for",
        "thread_id",
        "attention_id",
        "fingerprint",
        "source_event_id",
        "projection_ref",
        "snooze_until",
        "decision_token",
        "response_token",
        "source_message_id",
        "escalation_event_id",
        "checkpoint_id",
        "question",
        "decision",
        "next_route",
        "id",
        "provider_session_id",
        "session_id",
        "runtime_delivery",
        "requested_action",
        "scope",
        "tool",
        "input",
        "output",
        "usage",
        "error",
        "resumed",
        "fallback_reason",
        "mutates_task_state",
        "plan_request",
        "plan_response",
        "request_event_id",
        "request_id",
        "request_digest",
        "revision",
        "proposal_event_id",
        "question_id",
        "option_id",
        "answers",
        "action_proposal",
        "artifact_ref",
        "artifact_digest",
        "origin_surface",
        "request_revision",
        "result_event_id",
        "terminal_event_id",
        "workflow_run_id",
        # kanban.agent.action.proposed carries the proposal object under
        # `proposal` (both Web-panel and Feishu emitters); without it the
        # Triage Accept card cannot reconstruct the action to run.
        "proposal",
        "has_action_proposal",
        "delta_count",
        "reply_event_id",
        "provider_stop_reason",
        "stop_reason",
    ):
        value = payload.get(key)
        if value in (None, ""):
            continue
        if key in {
            "action_proposal",
            "plan_request",
            "plan_response",
            "proposal",
        } and isinstance(value, dict):
            keep[key] = redact_obj(value)
            continue
        if isinstance(value, (str, int, float, bool)):
            keep[key] = value
        elif isinstance(value, list):
            keep[key] = value[:20]
        elif isinstance(value, dict):
            keep[key] = _shallow_dict(value)
    if not keep and payload:
        for key, value in list(payload.items())[:8]:
            if isinstance(value, (str, int, float, bool)):
                keep[str(key)] = value
    redacted = redact_obj(keep)
    if isinstance(redacted, dict):
        for key in _PAYLOAD_SLIM_SAFE_ROUTING_KEYS:
            if key in keep:
                redacted[key] = keep[key]
    return redacted


def _shallow_dict(value: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, item in list(value.items())[:20]:
        if isinstance(item, (str, int, float, bool)) or item is None:
            out[str(key)] = item
        else:
            out[str(key)] = str(item)[:240]
    return out


def _event_summary(event_type: str, payload: dict[str, Any]) -> str:
    for key in ("summary", "message", "reason", "text", "status"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:240]
    if event_type == "worker.state.changed":
        from_state = payload.get("from")
        to_state = payload.get("to")
        if to_state:
            return f"{from_state or 'unknown'} -> {to_state}"[:240]
    stop_reason = _first_nonempty(payload.get("provider_stop_reason"), payload.get("stop_reason"))
    return str(stop_reason or "")[:240]


def _payload_ref(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if isinstance(value, (str, int, float)):
        return str(value).strip()
    return ""


def _payload_ref_values(payload: dict[str, Any], key: str) -> tuple[str, ...]:
    value = payload.get(key)
    values = value if isinstance(value, list) else [value]
    refs: list[str] = []
    for item in values[:_MAX_EVENT_REFS_PER_PAYLOAD_KEY]:
        if not isinstance(item, (str, int, float)):
            continue
        ref = str(item).strip()
        if ref and ref not in refs:
            refs.append(ref)
    return tuple(refs)


def _first_nonempty(*values: object) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _feature_from_task_id(task_id: str | None) -> str:
    if not task_id or ":" not in task_id:
        return ""
    return task_id.split(":", 1)[0]


def _event_status(event_type: str) -> str:
    if event_type.endswith((".failed", ".rejected")):
        return "failed"
    if event_type.endswith((".passed", ".approved", ".completed", ".done")):
        return "done"
    if event_type.endswith(".blocked"):
        return "blocked"
    return ""


def _payload_digest(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _layout_digest(manifest: Any) -> str:
    digest = hashlib.sha256()
    for segment in manifest.segments:
        size_part = segment.size if segment.kind != "active" else 0
        mtime_part = segment.mtime_ns if segment.kind != "active" else 0
        digest.update(
            f"{segment.ordinal}\0{segment.rel_path}\0{segment.kind}\0{size_part}\0{mtime_part}\n".encode("utf-8")
        )
    return digest.hexdigest()
