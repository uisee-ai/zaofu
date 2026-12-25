"""Rebuildable SQLite read-only projection cache for Design 219 Workbench.

Stores derived query indexes in ``<state_dir>/projections/workbench.sqlite3``
to serve high-throughput cursor pagination for ``BoardWorkbench · List / Table``
and noise-suppressed ``Needs You`` aggregation at hundreds-to-thousands of L3
tasks/week.

STRICT INVARIANT: This SQLite file is a disposable, rebuildable read cache
derived exclusively from canonical ``TaskStore`` (``kanban.json`` + daily &
monthly archives) and ``events.jsonl``. Deleting the file triggers an automatic
lossless rebuild on the next query. Never mutate canonical business state here.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from zf.core.events import EventLog
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.web.projections.board_hierarchy import (
    compute_parent_rollup,
    extract_task_runtime_signals,
    infer_work_type,
    is_hidden_by_default,
    task_column_id,
)

CACHE_SCHEMA_VERSION = "workbench-cache.v1"

# Design 219 §4.5: 6 exact attention types in strict priority rank order.
ATTENTION_PRIORITY: dict[str, int] = {
    "asked_question": 1,
    "spec_review": 2,
    "pr_landing_review": 3,
    "answered_question": 4,
    "blocked": 5,
    "failed": 6,
}
_GENERIC_SUPPRESSIBLE_TYPES = frozenset({"blocked", "failed"})
_SPECIFIC_ATTENTION_TYPES = frozenset({
    "asked_question",
    "spec_review",
    "pr_landing_review",
    "answered_question",
})


def _encode_cursor(sort_ts: str, task_id: str) -> str:
    raw = json.dumps({"ts": sort_ts, "id": task_id}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[str, str] | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        obj = json.loads(raw.decode("utf-8"))
        if isinstance(obj, dict) and "ts" in obj and "id" in obj:
            return str(obj["ts"]), str(obj["id"])
    except Exception:
        return None
    return None


def _event_task_id(ev: dict[str, Any]) -> str:
    payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
    return str(
        payload.get("task_id")
        or ev.get("task_id")
        or payload.get("target_task_id")
        or ""
    ).strip()


def _extract_attention_candidates(
    tasks_by_id: dict[str, Task],
    events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Derive 6-type attention items and enforce all 3 Design 219 §4.5 invariants."""
    resolved_ids: set[str] = set()
    raw_items: dict[str, dict[str, Any]] = {}

    def _upsert(
        item_id: str,
        *,
        task_id: str,
        attention_type: str,
        title: str,
        summary: str,
        ts: str,
        payload: dict[str, Any],
    ) -> None:
        if attention_type not in ATTENTION_PRIORITY:
            return
        raw_items[item_id] = {
            "item_id": item_id,
            "task_id": task_id,
            "attention_type": attention_type,
            "priority_rank": ATTENTION_PRIORITY[attention_type],
            "title": title,
            "summary": summary,
            "updated_at": ts,
            "payload": payload,
        }

    # 1. Derive from event stream
    for ev in events:
        etype = str(ev.get("type") or "")
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        ts = str(ev.get("ts") or "")
        tid = _event_task_id(ev)

        if etype == "inbox.item.resolved":
            iid = str(payload.get("item_id") or "")
            if iid:
                resolved_ids.add(iid)
            continue
        if etype == "inbox.item.restored":
            iid = str(payload.get("item_id") or "")
            if iid:
                resolved_ids.discard(iid)
            continue

        if etype in {"human.question", "agent.question", "worker.question", "kanban.question"}:
            iid = f"{tid or 'global'}:asked_question"
            _upsert(
                iid,
                task_id=tid,
                attention_type="asked_question",
                title=str(payload.get("title") or f"Question on {tid or 'project'}"),
                summary=str(payload.get("question") or payload.get("message") or ""),
                ts=ts,
                payload=payload,
            )
        elif etype in {"human.answered", "agent.question.answered"}:
            iid = f"{tid or 'global'}:answered_question"
            resolved_ids.add(f"{tid or 'global'}:asked_question")
            _upsert(
                iid,
                task_id=tid,
                attention_type="answered_question",
                title=str(payload.get("title") or f"Answered on {tid or 'project'}"),
                summary=str(payload.get("answer") or payload.get("message") or ""),
                ts=ts,
                payload=payload,
            )
        elif etype in {"plan.ready", "prd.review.requested", "workflow.proposal.created", "spec.review.requested"}:
            iid = f"{tid or payload.get('proposal_id') or 'plan'}:spec_review"
            _upsert(
                iid,
                task_id=tid,
                attention_type="spec_review",
                title=str(payload.get("title") or f"Spec review: {tid or 'proposal'}"),
                summary=str(payload.get("summary") or payload.get("reason") or "Awaiting spec/plan approval"),
                ts=ts,
                payload=payload,
            )
        elif etype in {"plan.approved", "plan.rejected", "workflow.proposal.approved"}:
            resolved_ids.add(f"{tid or payload.get('proposal_id') or 'plan'}:spec_review")
        elif etype in {"ship.conflict", "ship.conflict.classified", "pr.review.requested"}:
            risk = str(payload.get("risk_level") or "high")
            if etype == "ship.conflict.classified" and risk == "low":
                continue
            iid = f"{tid or payload.get('target_ref') or 'ship'}:pr_landing_review"
            _upsert(
                iid,
                task_id=tid,
                attention_type="pr_landing_review",
                title=str(payload.get("title") or f"Landing review: {tid or payload.get('target_ref') or 'candidate'}"),
                summary=str(payload.get("reason") or ", ".join(payload.get("conflict_files") or []) or "Awaiting merge/conflict decision"),
                ts=ts,
                payload=payload,
            )
        elif etype in {"ship.completed", "ship.pr.merged", "human.resolved"}:
            if tid:
                for suffix in ("pr_landing_review", "blocked", "failed", "asked_question"):
                    resolved_ids.add(f"{tid}:{suffix}")
        elif etype in {"human.escalate", "task.blocked", "ship.blocked"}:
            iid = f"{tid or 'runtime'}:blocked"
            _upsert(
                iid,
                task_id=tid,
                attention_type="blocked",
                title=str(payload.get("title") or f"Blocked: {tid or 'runtime'}"),
                summary=str(payload.get("reason") or payload.get("message") or "Execution blocked"),
                ts=ts,
                payload=payload,
            )
        elif etype in {"task.failed", "workflow.failed", "run.failed"}:
            iid = f"{tid or 'runtime'}:failed"
            _upsert(
                iid,
                task_id=tid,
                attention_type="failed",
                title=str(payload.get("title") or f"Failed: {tid or 'runtime'}"),
                summary=str(payload.get("reason") or payload.get("error") or "Execution failed"),
                ts=ts,
                payload=payload,
            )

    # 2. Add blocked active tasks directly from TaskStore if not yet represented
    for tid, task in tasks_by_id.items():
        if str(task.status or "").lower() == "blocked":
            iid = f"{tid}:blocked"
            if iid not in raw_items:
                _upsert(
                    iid,
                    task_id=tid,
                    attention_type="blocked",
                    title=task.title or tid,
                    summary=task.blocked_reason or "Task blocked",
                    ts=task.created_at or "",
                    payload={"task_id": tid, "blocked_reason": task.blocked_reason},
                )

    # 3. Apply Invariant 3 (lossless resolve) & Invariant 1 (priority suppression)
    unresolved = [
        item for iid, item in raw_items.items() if iid not in resolved_ids
    ]
    tasks_with_specific = {
        item["task_id"]
        for item in unresolved
        if item["task_id"] and item["attention_type"] in _SPECIFIC_ATTENTION_TYPES
    }

    final_items: list[dict[str, Any]] = []
    for item in unresolved:
        if (
            item["task_id"]
            and item["attention_type"] in _GENERIC_SUPPRESSIBLE_TYPES
            and item["task_id"] in tasks_with_specific
        ):
            # Design 219 §4.5 Invariant 1: suppress generic Blocked/Failed
            continue
        final_items.append(item)

    final_items.sort(key=lambda x: (x["priority_rank"], x["updated_at"], x["item_id"]))
    return final_items


class WorkbenchProjectionCache:
    """Disposable SQLite read projection cache under ``<state_dir>/projections/``."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = Path(state_dir)
        self.db_path = self.state_dir / "projections" / "workbench.sqlite3"
        self.store = TaskStore(self.state_dir / "kanban.json")
        self.event_log = EventLog(self.state_dir / "events.jsonl")

    def _source_fingerprint(self) -> str:
        parts: list[str] = [CACHE_SCHEMA_VERSION]
        for candidate in [
            self.state_dir / "kanban.json",
            self.state_dir / "kanban-terminal-index.json",
            self.state_dir / "events.jsonl",
        ]:
            if candidate.exists():
                st = candidate.stat()
                parts.append(f"{candidate.name}:{st.st_size}:{st.st_mtime_ns}")
            else:
                parts.append(f"{candidate.name}:missing")
        for arc in self.store._all_archive_files():
            st = arc.stat()
            parts.append(f"{arc.parent.name}/{arc.name}:{st.st_size}:{st.st_mtime_ns}")
        return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(str(self.db_path))) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def _init_schema(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS cache_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS delivery_items (
                task_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                status TEXT NOT NULL,
                kanban_column TEXT NOT NULL,
                work_type TEXT NOT NULL,
                priority INTEGER NOT NULL,
                owner TEXT NOT NULL,
                parent_task_id TEXT NOT NULL,
                is_parent INTEGER NOT NULL,
                workflow_run_id TEXT NOT NULL,
                feature_id TEXT NOT NULL,
                campaign TEXT NOT NULL,
                fix_of TEXT NOT NULL,
                source_key TEXT NOT NULL,
                source_ref TEXT NOT NULL,
                checkpoint_note TEXT NOT NULL,
                receipt_stale INTEGER NOT NULL,
                is_archived INTEGER NOT NULL,
                hidden_default INTEGER NOT NULL,
                sort_ts TEXT NOT NULL,
                payload_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_delivery_scope_sort
                ON delivery_items (is_archived, parent_task_id, sort_ts DESC, task_id DESC);
            CREATE INDEX IF NOT EXISTS idx_delivery_filters
                ON delivery_items (work_type, workflow_run_id, source_key, receipt_stale);
            CREATE TABLE IF NOT EXISTS attention_items (
                item_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                attention_type TEXT NOT NULL,
                priority_rank INTEGER NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                payload_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_attention_rank
                ON attention_items (priority_rank ASC, updated_at DESC, item_id ASC);
            """
        )

    def ensure_fresh(self, *, force_rebuild: bool = False) -> str:
        """Rebuild the SQLite cache if missing, corrupt, or out-of-date."""
        fp = self._source_fingerprint()
        if not force_rebuild and self.db_path.exists():
            try:
                with self._connect() as conn:
                    row = conn.execute(
                        "SELECT value FROM cache_meta WHERE key = 'fingerprint'"
                    ).fetchone()
                    if row and row["value"] == fp:
                        return fp
            except sqlite3.DatabaseError:
                self.db_path.unlink(missing_ok=True)
        self.rebuild(fingerprint=fp)
        return fp

    def rebuild(self, *, fingerprint: str | None = None) -> None:
        """Atomically rebuild all read tables from TaskStore + EventLog."""
        fp = fingerprint or self._source_fingerprint()
        active_tasks = self.store.list_all()
        active_ids = {t.id for t in active_tasks}
        all_tasks_map: dict[str, tuple[Task, bool]] = {}
        for t in self.store.list_all_with_archive():
            is_arch = t.id not in active_ids
            # Active task wins over any duplicate archive row
            if t.id not in all_tasks_map or not is_arch:
                all_tasks_map[t.id] = (t, is_arch)

        events_raw = [asdict(ev) for ev in self.event_log.read_all()]
        events_by_task: dict[str, list[tuple[int, dict[str, Any]]]] = {}
        events_by_run: dict[str, list[tuple[int, dict[str, Any]]]] = {}
        for idx, ev in enumerate(events_raw):
            tid = _event_task_id(ev)
            if tid:
                events_by_task.setdefault(tid, []).append((idx, ev))
            else:
                payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
                run_ref = str(
                    payload.get("workflow_run_id")
                    or payload.get("pdd_id")
                    or ev.get("correlation_id")
                    or ""
                ).strip()
                if run_ref:
                    events_by_run.setdefault(run_ref, []).append((idx, ev))

        active_by_id = {t.id: t for t in active_tasks}
        attention_items = _extract_attention_candidates(active_by_id, events_raw)
        attention_by_task: dict[str, dict[str, Any]] = {}
        for item in attention_items:
            tid = item["task_id"]
            if tid and tid not in attention_by_task:
                attention_by_task[tid] = item

        children_by_parent: dict[str, list[Task]] = {}
        for task, _ in all_tasks_map.values():
            pid = str(task.contract.parent_task_id or "").strip()
            if pid:
                children_by_parent.setdefault(pid, []).append(task)

        signals_by_task: dict[str, dict[str, Any]] = {}
        for tid, (task, _is_arch) in all_tasks_map.items():
            indexed_events = list(events_by_task.get(tid, []))
            run_id = str(task.execution_binding.workflow_run_id or "").strip()
            # Correlate run-scoped events (e.g. ship.completed emitted with pdd_id
            # and empty task_id) onto the top-level delivery card for that run.
            if run_id and not str(task.contract.parent_task_id or "").strip():
                run_events = events_by_run.get(run_id)
                if run_events:
                    indexed_events.extend(run_events)
                    indexed_events.sort(key=lambda pair: pair[0])
            signals_by_task[tid] = extract_task_runtime_signals(
                tid,
                [ev for _, ev in indexed_events],
            )

        delivery_rows: list[tuple[Any, ...]] = []
        for tid, (task, is_arch) in all_tasks_map.items():
            children = children_by_parent.get(tid, [])
            is_parent = bool(children)
            rollup = compute_parent_rollup(
                task,
                children,
                signals_by_task=signals_by_task,
                attention_by_task=attention_by_task,
            )
            work_type = rollup["work_type"]
            sig = signals_by_task[tid]
            sort_ts = task.completed_at or task.started_at or task.created_at or ""
            item_payload = {
                "id": task.id,
                "task_id": task.id,
                "title": task.title,
                "status": task.status,
                "kanban_column": rollup["rolled_up_column"],
                "priority": task.priority,
                "assigned_to": task.assigned_to,
                "blocked_reason": task.blocked_reason,
                "created_at": task.created_at,
                "completed_at": task.completed_at,
                "is_archived": is_arch,
                "work_type": work_type,
                "is_parent": is_parent,
                "parent_task_id": task.contract.parent_task_id,
                "feature_id": task.contract.feature_id,
                "campaign": task.contract.campaign,
                "fix_of": task.contract.fix_of,
                "source_key": task.contract.source_key,
                "source_ref": task.contract.source_ref,
                "workflow_run_id": task.execution_binding.workflow_run_id,
                "child_progress": rollup["child_progress"],
                "rolled_up_column": rollup["rolled_up_column"],
                "attention_type": rollup["attention_type"],
                "rolled_up_attention": rollup["rolled_up_attention"],
                "checkpoint_note": rollup["checkpoint_note"],
                "review_notes": rollup["review_notes"],
                "related_run_ids": rollup["related_run_ids"],
                "receipt": rollup["receipt"],
                "takeover": rollup["takeover"],
                "landing": rollup["landing"],
                "human_takeover": sig["human_takeover"],
                "human_touchpoints": sig["human_touchpoints"],
                "revert_of": sig["revert_of"],
            }
            delivery_rows.append((
                task.id,
                task.title or task.id,
                str(task.status or ""),
                rollup["rolled_up_column"],
                work_type,
                int(task.priority),
                str(task.assigned_to or ""),
                str(task.contract.parent_task_id or ""),
                1 if is_parent else 0,
                str(task.execution_binding.workflow_run_id or ""),
                str(task.contract.feature_id or ""),
                str(task.contract.campaign or ""),
                str(task.contract.fix_of or ""),
                str(task.contract.source_key or ""),
                str(task.contract.source_ref or ""),
                rollup["checkpoint_note"],
                1 if rollup["receipt"].get("is_stale") else 0,
                1 if is_arch else 0,
                1 if is_hidden_by_default(task) else 0,
                sort_ts,
                json.dumps(item_payload, ensure_ascii=False),
            ))

        tmp_path = self.db_path.with_suffix(".sqlite3.tmp")
        tmp_path.unlink(missing_ok=True)
        tmp_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(tmp_path))
        try:
            self._init_schema(conn)
            conn.executemany(
                """
                INSERT INTO delivery_items VALUES (
                    ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                )
                """,
                delivery_rows,
            )
            conn.executemany(
                "INSERT INTO attention_items VALUES (?,?,?,?,?,?,?,?)",
                [
                    (
                        a["item_id"],
                        a["task_id"],
                        a["attention_type"],
                        a["priority_rank"],
                        a["title"],
                        a["summary"],
                        a["updated_at"],
                        json.dumps(a["payload"], ensure_ascii=False),
                    )
                    for a in attention_items
                ],
            )
            conn.execute(
                "INSERT OR REPLACE INTO cache_meta (key, value) VALUES ('fingerprint', ?)",
                (fp,),
            )
            conn.commit()
        finally:
            conn.close()
        tmp_path.replace(self.db_path)

    def query_needs_you(self, *, limit: int = 50) -> dict[str, Any]:
        """Return suppressed 6-type Needs You attention items + mutual-exclusion ids."""
        self.ensure_fresh()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT item_id, task_id, attention_type, priority_rank, title,
                       summary, updated_at, payload_json
                FROM attention_items
                ORDER BY priority_rank ASC, updated_at DESC, item_id ASC
                LIMIT ?
                """,
                (max(1, min(limit, 200)),),
            ).fetchall()
            total = conn.execute("SELECT COUNT(*) FROM attention_items").fetchone()[0]
        items = [
            {
                "item_id": r["item_id"],
                "task_id": r["task_id"],
                "attention_type": r["attention_type"],
                "priority_rank": r["priority_rank"],
                "title": r["title"],
                "summary": r["summary"],
                "updated_at": r["updated_at"],
                "payload": json.loads(r["payload_json"]),
            }
            for r in rows
        ]
        return {
            "view": "needs_you",
            "total_count": int(total),
            "needs_you_task_ids": [i["task_id"] for i in items if i["task_id"]],
            "items": items,
        }

    def query_deliveries(
        self,
        *,
        scope: str = "active",
        view: str = "list",
        detail: str = "delivery",
        iteration: str = "",
        work_type: str = "",
        source_key: str = "",
        receipt_stale: bool | None = None,
        swimlane: str = "none",
        include_hidden: bool = False,
        cursor: str = "",
        limit: int = 50,
        board_soft_cap: int = 30,
    ) -> dict[str, Any]:
        """Serve Design 219 §6.3 project-scoped cursor-paginated delivery queries."""
        self.ensure_fresh()
        if view == "needs_you":
            return self.query_needs_you(limit=limit)

        capped_limit = max(1, min(int(limit), 200))
        where: list[str] = []
        params: list[Any] = []

        if scope == "active":
            where.append("is_archived = 0")
            if not include_hidden:
                where.append("hidden_default = 0")
        elif scope == "archived":
            where.append("is_archived = 1")

        if detail == "delivery":
            where.append("parent_task_id = ''")

        if iteration:
            where.append("(workflow_run_id = ? OR feature_id = ? OR campaign = ?)")
            params.extend([iteration, iteration, iteration])

        if work_type and work_type != "all":
            where.append("work_type = ?")
            params.append(work_type)

        if source_key:
            where.append("source_key LIKE ?")
            params.append(f"{source_key}%")

        if receipt_stale is not None:
            where.append("receipt_stale = ?")
            params.append(1 if receipt_stale else 0)

        base_where = " WHERE " + " AND ".join(where) if where else ""

        page_where = list(where)
        page_params = list(params)
        decoded = _decode_cursor(cursor)
        if decoded is not None:
            c_ts, c_id = decoded
            page_where.append("(sort_ts < ? OR (sort_ts = ? AND task_id < ?))")
            page_params.extend([c_ts, c_ts, c_id])
        page_where_sql = " WHERE " + " AND ".join(page_where) if page_where else ""

        with self._connect() as conn:
            total_count = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM delivery_items{base_where}",
                    params,
                ).fetchone()[0]
            )
            archived_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM delivery_items WHERE is_archived = 1 AND parent_task_id = ''"
                ).fetchone()[0]
            )
            active_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM delivery_items WHERE is_archived = 0 AND hidden_default = 0 AND parent_task_id = ''"
                ).fetchone()[0]
            )
            rows = conn.execute(
                f"""
                SELECT task_id, sort_ts, payload_json
                FROM delivery_items
                {page_where_sql}
                ORDER BY sort_ts DESC, task_id DESC
                LIMIT ?
                """,
                [*page_params, capped_limit + 1],
            ).fetchall()

        has_more = len(rows) > capped_limit
        page_rows = rows[:capped_limit]
        items = [json.loads(r["payload_json"]) for r in page_rows]
        next_cursor = (
            _encode_cursor(page_rows[-1]["sort_ts"], page_rows[-1]["task_id"])
            if has_more and page_rows
            else ""
        )
        return {
            "scope": scope,
            "view": view,
            "detail": detail,
            "swimlane": swimlane,
            "items": items,
            "next_cursor": next_cursor,
            "has_more": has_more,
            "total_count": total_count,
            "active_count": active_count,
            "archived_count": archived_count,
            "board_soft_cap": board_soft_cap,
            "suggest_list_view": view == "board" and active_count > board_soft_cap,
        }


__all__ = [
    "ATTENTION_PRIORITY",
    "CACHE_SCHEMA_VERSION",
    "WorkbenchProjectionCache",
]
