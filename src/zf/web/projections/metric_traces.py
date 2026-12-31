"""Trace list selection from indexed scalar facts, with stable cursor windows."""
from __future__ import annotations

import json
from pathlib import Path

from zf.core.events.model import ZfEvent
from zf.web.projections import metric_facts as facts
from zf.web.projections.read_model import db_path
from zf.web.projections.sqlite_reader import connect_readonly


def current_seq(state_dir: Path, config=None) -> int:
    return int(facts.refresh_events(state_dir, config).get("source_seq", 0))


def list_events(state_dir: Path, *, as_of_seq: int, before_seq: int | None, limit: int,
                task_id: str = "", actor: str = "", q: str = "", category: str = ""):
    """Select the requested traces before loading their bounded scalar inputs.

    Trace identity is resolved once from the complete canonical payload during
    ingestion. A nested trace id therefore has the same membership as before.
    The snapshot cutoff applies before grouping, including subsequent appends
    to a trace that already appeared on an earlier page.
    """
    with connect_readonly(db_path(state_dir)) as conn:
        from zf.web.projections.trace_pages import _matches_category, _matches_query
        conditions = ["MAX(seq)<?"]
        params = [as_of_seq, before_seq if before_seq is not None else as_of_seq + 1]
        if task_id:
            conditions.append("MAX(task_id=?)")
            params.append(task_id)
        if actor:
            conn.create_function("matches_actor", 1, lambda value: actor in (value or "").casefold())
            conditions.append("MAX(matches_actor(actor))")
        if category:
            conn.create_function("in_category", 2, lambda key, kind: _matches_category(key, kind, category))
            conditions.append("MAX(in_category(trace_key,type))")
        if q:
            conn.create_function("matches_query", 4, lambda *values: _matches_query(*values, q))
            conditions.append("MAX(matches_query(trace_key,task_id,actor,type))")
        keys = [row[0] for row in conn.execute(
            "SELECT trace_key FROM metric_event WHERE seq<=? AND trace_key!='' "
            "GROUP BY trace_key HAVING " + " AND ".join(conditions) + " ORDER BY MAX(seq) DESC LIMIT ?",
            [*params, limit])]
        if not keys:
            return []
        rows = conn.execute(
            "SELECT * FROM metric_event WHERE seq<=? AND trace_key IN ("
            + ",".join("?" for _ in keys) + ") ORDER BY seq", [as_of_seq, *keys]).fetchall()
    return [(r["seq"], ZfEvent(id=r["event_id"], ts=r["ts"], type=r["type"], actor=r["actor"],
                              task_id=r["task_id"], correlation_id=r["trace_key"],
                              causation_id=r["causation_id"], payload=json.loads(r["payload"]))) for r in rows]


def summaries(state_dir: Path, *, as_of_seq: int, before_seq: int | None, limit: int,
              task_id: str = "", actor: str = "", q: str = "", category: str = "") -> list[dict]:
    """Current cursor reads bounded aggregates; older snapshots replay scalars."""
    from zf.web.projections.trace_pages import _finalize_trace_summaries, _trace_summaries
    with connect_readonly(db_path(state_dir)) as conn:
        conn.execute("BEGIN")
        current = int(facts.meta(conn, "events", {}).get("source_seq", 0))
        if current == as_of_seq and not (task_id or actor or q or category):
            rows = conn.execute("SELECT trace_key,payload FROM metric_trace WHERE last_seq<? ORDER BY last_seq DESC LIMIT ?",
                                (before_seq if before_seq is not None else as_of_seq + 1, limit)).fetchall()
            return _finalize_trace_summaries({r[0]: json.loads(r[1]) for r in rows})
    return _trace_summaries(list_events(state_dir, as_of_seq=as_of_seq, before_seq=before_seq, limit=limit,
                                        task_id=task_id, actor=actor, q=q, category=category),
                            as_of_seq=as_of_seq)


def trace_events(state_dir: Path, trace_ref: str, *, as_of_seq: int, config=None):
    """Load every event of one trace, never truncate metrics to the visible page."""
    from zf.web.projections.trace_identity import OPAQUE_TRACE_REF_PREFIX, wire_trace_id
    from zf.web.projections.source_cache import fingerprint

    before = fingerprint(state_dir, [], config)
    current_seq(state_dir, config)
    with connect_readonly(db_path(state_dir)) as conn:
        conn.execute("BEGIN")
        key = trace_ref
        if trace_ref.startswith(OPAQUE_TRACE_REF_PREFIX):
            keys = conn.execute("SELECT DISTINCT trace_key FROM metric_event WHERE seq<=?", (as_of_seq,))
            key = next((r[0] for r in keys if wire_trace_id(r[0])[0] == trace_ref), trace_ref)
        rows = conn.execute("SELECT * FROM metric_event WHERE trace_key=? AND seq<=? ORDER BY seq",
                            (key, as_of_seq)).fetchall()
    events = facts.hydrate_rows(state_dir, rows, config=config)
    if before != fingerprint(state_dir, [], config):
        raise ValueError("Trace source changed during hydration")
    return events
