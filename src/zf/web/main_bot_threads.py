"""Main Bot thread lifecycle store (pin/archive/settle/rename/goal/scratch),
SQLite FTS5 full-text search, and real /compact & /clear operations.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Mapping

from zf.core.events import EventLog
from zf.web.agent_conversation_store import AgentConversationStore, ConversationConflict
from zf.web.agent_runtime_db import connect, digest_json, dumps, loads, transaction, utc_now
from zf.web.agent_turn_contract import TURN_ACTIVE_STATES, TURN_CLAIMABLE_STATES
from zf.web.main_agent_history import context_diagnostics, newer_than


def overview_task_attention(state_dir: Path) -> dict[str, Any]:
    """Load the independent workbench summary for consumers that request it."""
    from zf.web.projections.workbench_cache import WorkbenchProjectionCache

    try:
        return WorkbenchProjectionCache(state_dir).query_needs_you(limit=30)
    except Exception:
        return {"view": "needs_you", "total_count": 0, "needs_you_task_ids": [], "items": []}


def derive_thread_bucket(
    *,
    meta: dict[str, Any],
    latest: dict[str, Any],
    pending_interactions: list[dict[str, Any]],
) -> tuple[str, int]:
    """Derive Paseo/T3-aligned priority bucket: needs_you > failed > working > waiting > pinned/active > settled."""
    if meta.get("archived"):
        return ("archived", 99)
    if pending_interactions:
        return ("needs_you", 0)
    latest_state = str(latest.get("state") or "")
    if latest_state in {"waiting_input", "waiting_user", "waiting_approval", "failed", "interrupted"}:
        return ("attention", 1)
    if latest_state in TURN_ACTIVE_STATES:
        return ("working", 2)
    if meta.get("settled"):
        return ("settled", 5)
    if meta.get("pinned"):
        return ("pinned", 3)
    return ("active", 4)


class IssueLinkChanged(ValueError):
    """A reviewer confirmed an older link or a different thread scope."""


def _decode_goal(raw: str) -> tuple[dict[str, Any], str, int]:
    goal = loads(raw, {})
    if not isinstance(goal, dict):
        return {}, "", 0
    text = str(goal.get("text") or goal.get("objective") or "").strip()
    # Older thread metadata has no counter. Give a pre-existing goal revision 1.
    revision = goal.pop("_zf_revision", None)
    return goal, text, revision if isinstance(revision, int) else int(bool(text))


def _ensure_main_bot_tables(conn: sqlite3.Connection) -> None:
    # executescript implicitly commits the caller's BEGIN IMMEDIATE, allowing
    # concurrent first visits to both observe an absent thread.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS main_bot_thread_meta (
          thread_id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          conversation_id TEXT NOT NULL,
          title TEXT NOT NULL DEFAULT '',
          scope_kind TEXT NOT NULL DEFAULT 'project',
          pinned INTEGER NOT NULL DEFAULT 0,
          pin_order INTEGER NOT NULL DEFAULT 0,
          archived INTEGER NOT NULL DEFAULT 0,
          settled_at TEXT NOT NULL DEFAULT '',
          linked_issue_json TEXT NOT NULL DEFAULT '{}',
          goal_json TEXT NOT NULL DEFAULT '{}',
          last_read_seq INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_main_bot_thread_meta_proj
          ON main_bot_thread_meta(project_id, archived, pinned, updated_at);
        """
    )
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS main_bot_message_fts USING fts5(
          message_id UNINDEXED,
          project_id UNINDEXED,
          conversation_id UNINDEXED,
          thread_id UNINDEXED,
          role UNINDEXED,
          content
        );
        """
    )


class MainBotThreadMetaStore:
    """Manages unlimited thread metadata (pin/archive/settle/rename/goal/scratch) and FTS5 search."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = Path(state_dir)

    def conversation_for_thread(self, project_id: str, thread_id: str) -> str:
        """Resolve the legacy chat identity only for a thread bound to this project."""
        legacy = f"kanban:{project_id}"
        with closing(connect(self.state_dir)) as conn:
            row = conn.execute(
                "SELECT 1 FROM webchat_thread WHERE project_id=? AND thread_id=? AND conversation_id=?",
                (project_id, thread_id, legacy),
            ).fetchone()
        return legacy if row is not None else f"kanban-agent:{project_id}"

    def ensure_thread(
        self,
        *,
        project_id: str,
        conversation_id: str,
        thread_id: str,
        title: str = "",
        scope_kind: str = "project",
        linked_issue: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        AgentConversationStore(self.state_dir).ensure_thread(
            project_id=project_id,
            conversation_id=conversation_id,
            thread_id=thread_id,
            title=title or thread_id,
        )
        with transaction(self.state_dir) as conn:
            _ensure_main_bot_tables(conn)
            row = conn.execute(
                "SELECT * FROM main_bot_thread_meta WHERE thread_id = ?", (thread_id,),
            ).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO main_bot_thread_meta (
                      thread_id, project_id, conversation_id, title, scope_kind,
                      pinned, pin_order, archived, settled_at, linked_issue_json,
                      goal_json, last_read_seq, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 0, 0, 0, '', ?, '{}', 0, ?, ?)
                    """,
                    (
                        thread_id,
                        project_id,
                        conversation_id,
                        title or "",
                        scope_kind or "project",
                        dumps(dict(linked_issue or {})),
                        now,
                        now,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM main_bot_thread_meta WHERE thread_id = ?", (thread_id,),
                ).fetchone()
        return self._row_to_dict(row)

    def update_thread(
        self,
        *,
        project_id: str,
        conversation_id: str,
        thread_id: str,
        patch: Mapping[str, Any],
    ) -> dict[str, Any]:
        self.ensure_thread(project_id=project_id, conversation_id=conversation_id, thread_id=thread_id)
        now = utc_now()
        with transaction(self.state_dir) as conn:
            row = conn.execute(
                "SELECT * FROM main_bot_thread_meta WHERE thread_id = ?", (thread_id,),
            ).fetchone()
            assert row is not None
            title = str(patch["title"]).strip()[:120] if "title" in patch else str(row["title"])
            pinned = int(bool(patch["pinned"])) if "pinned" in patch else int(row["pinned"])
            pin_order = int(patch["pin_order"]) if "pin_order" in patch else int(row["pin_order"])
            archived = int(bool(patch["archived"])) if "archived" in patch else int(row["archived"])
            scope_kind = str(patch.get("scope_kind") or row["scope_kind"]).strip() or "project"
            settled_at = str(row["settled_at"])
            if "settled" in patch:
                settled_at = now if bool(patch["settled"]) else ""
            if "linked_issue" in patch and (
                row["project_id"] != project_id or row["conversation_id"] != conversation_id
                or ("expected_link_digest" in patch and
                    patch["expected_link_digest"] != digest_json(loads(row["linked_issue_json"], {})))
            ):
                raise IssueLinkChanged
            linked_issue_json = dumps(dict(patch["linked_issue"])) if isinstance(patch.get("linked_issue"), Mapping) else str(row["linked_issue_json"])
            goal_json = str(row["goal_json"])
            if "goal_text" in patch or isinstance(patch.get("goal"), Mapping):
                previous, _, revision = _decode_goal(goal_json)
                if "goal_text" in patch:
                    text = str(patch["goal_text"] or "").strip()
                    goal = {"text": text} if text else {}
                else:
                    goal = dict(patch["goal"])
                    goal.pop("_zf_revision", None)
                if goal != previous:
                    goal_json = dumps({**goal, "_zf_revision": revision + 1})
            last_read_seq = int(patch["last_read_seq"]) if "last_read_seq" in patch else int(row["last_read_seq"])

            conn.execute(
                """
                UPDATE main_bot_thread_meta
                SET title = ?, scope_kind = ?, pinned = ?, pin_order = ?, archived = ?,
                    settled_at = ?, linked_issue_json = ?, goal_json = ?, last_read_seq = ?, updated_at = ?
                WHERE thread_id = ?
                """,
                (
                    title,
                    scope_kind,
                    pinned,
                    pin_order,
                    archived,
                    settled_at,
                    linked_issue_json,
                    goal_json,
                    last_read_seq,
                    now,
                    thread_id,
                ),
            )
            if title:
                conn.execute(
                    "UPDATE webchat_thread SET title = ?, updated_at = ? WHERE thread_id = ?",
                    (title, now, thread_id),
                )
            updated = conn.execute(
                "SELECT * FROM main_bot_thread_meta WHERE thread_id = ?", (thread_id,),
            ).fetchone()
        return self._row_to_dict(updated)

    def goal_snapshot(self, *, project_id: str, conversation_id: str, thread_id: str) -> dict[str, Any]:
        with closing(connect(self.state_dir)) as conn:
            _ensure_main_bot_tables(conn)
            row = conn.execute(
                """SELECT goal_json FROM main_bot_thread_meta
                   WHERE project_id = ? AND conversation_id = ? AND thread_id = ?""",
                (project_id, conversation_id, thread_id),
            ).fetchone()
        if not row:
            return {}
        _, text, revision = _decode_goal(row["goal_json"])
        if text:
            return {"text": text, "revision": revision}
        return {"revision": revision, "cleared": True} if revision else {}

    def auto_title_if_empty(self, *, project_id: str, conversation_id: str, thread_id: str, prompt: str) -> str:
        clean = " ".join(str(prompt or "").strip().split())
        if not clean:
            return ""
        candidate = clean[:56] + ("…" if len(clean) > 56 else "")
        meta = self.ensure_thread(project_id=project_id, conversation_id=conversation_id, thread_id=thread_id)
        existing = str(meta.get("title") or "").strip()
        if not existing or existing == thread_id or existing.startswith("kanban:") or re.fullmatch(r"chat\s+\d+", existing, re.IGNORECASE):
            self.update_thread(
                project_id=project_id,
                conversation_id=conversation_id,
                thread_id=thread_id,
                patch={"title": candidate},
            )
            return candidate
        return existing

    def list_threads(self, *, project_id: str, conversation_id: str = "", include_archived: bool = True) -> list[dict[str, Any]]:
        conn = connect(self.state_dir)
        try:
            _ensure_main_bot_tables(conn)
            params: list[Any] = [project_id]
            where = "t.project_id = ? AND t.thread_id NOT LIKE 'btw-%' AND COALESCE(m.scope_kind, 'project') != 'side_chat'"
            if conversation_id:
                where += " AND t.conversation_id = ?"
                params.append(conversation_id)
            rows = conn.execute(
                f"""
                SELECT
                  t.thread_id, t.project_id, t.conversation_id,
                  COALESCE(NULLIF(m.title, ''), t.title) AS title,
                  t.parent_thread_id, t.fork_message_id,
                  COALESCE(m.scope_kind, 'project') AS scope_kind,
                  COALESCE(m.pinned, 0) AS pinned,
                  COALESCE(m.pin_order, 0) AS pin_order,
                  COALESCE(m.archived, 0) AS archived,
                  COALESCE(m.settled_at, '') AS settled_at,
                  COALESCE(m.linked_issue_json, '{{}}') AS linked_issue_json,
                  COALESCE(m.goal_json, '{{}}') AS goal_json,
                  COALESCE(m.last_read_seq, 0) AS last_read_seq,
                  t.created_at,
                  COALESCE(m.updated_at, t.updated_at) AS updated_at
                FROM webchat_thread t
                LEFT JOIN main_bot_thread_meta m ON m.thread_id = t.thread_id
                WHERE {where}
                ORDER BY COALESCE(m.pinned, 0) DESC, COALESCE(m.pin_order, 0) ASC, COALESCE(m.updated_at, t.updated_at) DESC
                """,
                params,
            ).fetchall()
            items: list[dict[str, Any]] = []
            for row in rows:
                d = self._row_to_dict(row)
                if not include_archived and d["archived"]:
                    continue
                items.append(d)
            return items
        finally:
            conn.close()

    def visible_turn_heads(self, project_id: str, conversation_id: str) -> dict[str, dict[str, Any]]:
        """Read each thread's latest visible turn when the recent activity page is full."""
        with closing(connect(self.state_dir)) as conn:
            rows = conn.execute(
                """
                SELECT thread_id, turn_id, state, backend, updated_at, turn_count FROM (
                  SELECT t.thread_id, t.turn_id, t.state, t.backend, t.updated_at,
                    COUNT(*) OVER (PARTITION BY t.thread_id) AS turn_count,
                    ROW_NUMBER() OVER (
                      PARTITION BY t.thread_id ORDER BY t.created_at DESC, t.rowid DESC
                    ) AS position
                  FROM webchat_turn t
                  WHERE t.project_id = ? AND t.conversation_id = ?
                    AND NOT EXISTS (
                      SELECT 1 FROM webchat_message m WHERE m.message_id = t.input_message_id
                        AND m.project_id = t.project_id AND m.thread_id = t.thread_id AND m.hidden = 1
                    )
                ) WHERE position = 1
                """,
                (project_id, conversation_id),
            )
            return {row["thread_id"]: dict(row) for row in rows}

    def index_message(
        self,
        *,
        message_id: str,
        project_id: str,
        conversation_id: str,
        thread_id: str,
        role: str,
        content: str,
    ) -> None:
        if not message_id or not content:
            return
        with transaction(self.state_dir) as conn:
            _ensure_main_bot_tables(conn)
            conn.execute("DELETE FROM main_bot_message_fts WHERE message_id = ?", (message_id,))
            conn.execute(
                "INSERT INTO main_bot_message_fts(message_id, project_id, conversation_id, thread_id, role, content) VALUES (?, ?, ?, ?, ?, ?)",
                (message_id, project_id, conversation_id, thread_id, role, content),
            )

    def search_fts(
        self,
        *,
        project_id: str,
        query: str,
        conversation_id: str = "",
        thread_id: str = "",
        limit: int = 30,
        message_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", " ", str(query or "")).strip()
        if not cleaned:
            return []
        self._backfill_fts_if_needed(project_id)
        fts_query = " ".join(f'"{tok}"*' for tok in cleaned.split()[:8])
        conn = connect(self.state_dir)
        try:
            _ensure_main_bot_tables(conn)
            where = ["project_id = ?", """EXISTS (
                SELECT 1 FROM webchat_message m
                WHERE m.message_id = main_bot_message_fts.message_id AND m.hidden = 0
                  AND m.project_id = main_bot_message_fts.project_id
                  AND m.thread_id = main_bot_message_fts.thread_id
            )"""]
            params: list[Any] = [project_id]
            if conversation_id:
                where.append("conversation_id = ?")
                params.append(conversation_id)
            if thread_id:
                where.append("thread_id = ?")
                params.append(thread_id)
            if message_ids is not None:
                where.append("message_id IN (SELECT value FROM json_each(?))")
                params.append(dumps(sorted(message_ids)))
            cap = max(1, min(int(limit), 100))
            filters = " AND ".join(where)
            rows = conn.execute(
                f"""SELECT message_id, project_id, conversation_id, thread_id, role,
                       snippet(main_bot_message_fts, 5, '<mark>', '</mark>', '…', 20) AS snippet
                FROM main_bot_message_fts WHERE {filters} AND main_bot_message_fts MATCH ?
                ORDER BY bm25(main_bot_message_fts) LIMIT ?""", (*params, fts_query, cap),
            ).fetchall()
            hits = {row["message_id"]: dict(row) for row in rows}
            # FTS5 treats an adjacent CJK phrase and an ASCII code as one
            # token. Supplement ranked hits with bounded literal excerpts.
            if len(hits) < cap and " " not in cleaned:
                extras = conn.execute(
                    f"""SELECT message_id, project_id, conversation_id, thread_id, role,
                        substr(content, max(1, instr(lower(content), lower(?)) - 60), 180) AS snippet
                    FROM main_bot_message_fts WHERE {filters}
                        AND instr(lower(content), lower(?)) > 0 ORDER BY rowid DESC LIMIT ?""",
                    (cleaned, *params, cleaned, cap),
                )
                for row in extras:
                    hits.setdefault(row["message_id"], dict(row))
            return list(hits.values())[:cap]
        except sqlite3.OperationalError:
            return []
        finally:
            conn.close()

    def search_threads(self, *, project_id: str, query: str, thread_id: str, limit: int) -> list[dict]:
        """Resolve shared messages against each fork's visible prefix without copying content."""
        threads = self.list_threads(project_id=project_id)
        available = {t["thread_id"]: t for t in threads}
        cap = max(1, min(limit, 100))
        store = AgentConversationStore(self.state_dir)

        def message_ids(thread: dict) -> set[str]:
            try:
                return store.thread_message_ids(
                    project_id=project_id, conversation_id=thread["conversation_id"], thread_id=thread["thread_id"],
                )
            except ConversationConflict:
                return set()

        if thread_id:
            if thread_id not in available:
                return []
            thread = available[thread_id]
            matches = self.search_fts(project_id=project_id, query=query, limit=cap,
                                      conversation_id=thread["conversation_id"], message_ids=message_ids(thread))
            return [{**hit, "thread_id": thread_id, "thread_title": thread["title"]} for hit in matches]

        hits = self.search_fts(project_id=project_id, query=query, limit=cap)
        results = [{**hit, "thread_title": available[hit["thread_id"]]["title"]}
                   for hit in hits if hit["thread_id"] in available]
        # A full page of direct hits takes precedence over inherited duplicates.
        if not results or len(results) >= cap:
            return results
        for fork in threads:
            if not fork["parent_thread_id"]:
                continue
            visible = message_ids(fork)
            for hit in hits:
                if (hit["thread_id"] in available and hit["thread_id"] != fork["thread_id"]
                        and hit["message_id"] in visible):
                    results.append({**hit, "thread_id": fork["thread_id"], "thread_title": fork["title"]})
                    if len(results) >= cap:
                        return results
        return results

    def _backfill_fts_if_needed(self, project_id: str) -> None:
        conn = connect(self.state_dir)
        try:
            _ensure_main_bot_tables(conn)
            fts_count = conn.execute(
                "SELECT COUNT(*) FROM main_bot_message_fts WHERE project_id = ?", (project_id,),
            ).fetchone()[0]
            msg_count = conn.execute(
                "SELECT COUNT(*) FROM webchat_message WHERE project_id = ? AND hidden = 0", (project_id,),
            ).fetchone()[0]
        finally:
            conn.close()
        if fts_count >= msg_count:
            return
        conv = AgentConversationStore(self.state_dir)
        with transaction(self.state_dir) as conn:
            _ensure_main_bot_tables(conn)
            rows = conn.execute(
                "SELECT message_id, project_id, conversation_id, thread_id, role FROM webchat_message WHERE project_id = ? AND hidden = 0 ORDER BY created_at DESC LIMIT 500",
                (project_id,),
            ).fetchall()
            existing = {
                str(r[0])
                for r in conn.execute(
                    "SELECT message_id FROM main_bot_message_fts WHERE project_id = ?", (project_id,),
                ).fetchall()
            }
            for row in rows:
                mid = str(row["message_id"])
                if mid in existing:
                    continue
                try:
                    full = conv.get_message(mid, project_id=project_id)
                    body = str(full.get("content") or "")
                except Exception:
                    continue
                if body:
                    conn.execute(
                        "INSERT INTO main_bot_message_fts(message_id, project_id, conversation_id, thread_id, role, content) VALUES (?, ?, ?, ?, ?, ?)",
                        (mid, str(row["project_id"]), str(row["conversation_id"]), str(row["thread_id"]), str(row["role"]), body),
                    )

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        goal_obj, goal_text, revision = _decode_goal(row["goal_json"])
        return {
            "thread_id": str(row["thread_id"]),
            "project_id": str(row["project_id"]),
            "conversation_id": str(row["conversation_id"]),
            "title": str(row["title"] or ""),
            "parent_thread_id": str(row["parent_thread_id"] or "") if "parent_thread_id" in keys else "",
            "fork_message_id": str(row["fork_message_id"] or "") if "fork_message_id" in keys else "",
            "scope_kind": str(row["scope_kind"] or "project"),
            "pinned": bool(row["pinned"]),
            "pin_order": int(row["pin_order"] or 0),
            "archived": bool(row["archived"]),
            "settled": bool(row["settled_at"]),
            "settled_at": str(row["settled_at"] or ""),
            "linked_issue": loads(row["linked_issue_json"], {}),
            "goal": goal_obj,
            "goal_text": goal_text,
            "goal_revision": revision,
            "last_read_seq": int(row["last_read_seq"] or 0),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }


@contextmanager
def _context_change(state_dir: Path, project_root: Path, thread_id: str):
    from fastapi import HTTPException
    from zf.web.headless_agent import HeadlessThreadStore

    store = HeadlessThreadStore(state_dir=state_dir, project_root=project_root)
    busy = TURN_ACTIVE_STATES | TURN_CLAIMABLE_STATES
    try:
        with store.locked(store.thread_id(thread_key=thread_id), timeout=0):
            with closing(connect(state_dir)) as conn:
                active = conn.execute(
                    "SELECT 1 FROM webchat_turn WHERE thread_id=? AND state IN ("
                    + ",".join("?" for _ in busy) + ") LIMIT 1", (thread_id, *busy),
                ).fetchone()
            if active:
                raise HTTPException(409, "Finish or cancel the active turn first")
            yield store, store.load(thread_key=thread_id)
    except TimeoutError as exc:
        raise HTTPException(409, "Thread context is busy") from exc


def context_dividers(
    conversations: AgentConversationStore, log: EventLog, *,
    project_id: str, conversation_id: str, thread_id: str, turns: list[dict[str, Any]], since: str = "",
) -> list[dict[str, Any]]:
    """Project Main Agent actions without adding synthetic turns to provider history."""
    kinds = {"agent.session.compacted": "compact", "agent.session.cleared": "clear"}
    legacy_conversation = None
    completed = {t["turn_id"]: t for t in turns if t["state"] == "completed" and t.get("input_message_id")}
    entries: dict[str, dict[str, Any]] = {}
    for event in log.read_all_readonly():
        if event.actor != "web" or event.origin not in ("", "kernel"):
            continue
        data = event.payload
        if event.type == "kanban.agent.reply":
            # A provider switch alone is not proof that history was delivered.
            turn = completed.get(data.get("turn_id"))
            if not turn or not isinstance(data.get("telemetry"), dict):
                continue
            stats = context_diagnostics(turn, [event])
            bridge = data["telemetry"].get("cross_provider_bridge")
            if (stats.get("bridge") not in ("handoff", "delta") or not stats["turns"]
                    or not isinstance(bridge, dict) or bridge.get("injected") is not True
                    or not isinstance(bridge.get("source_backends"), list)):
                continue
            sources = [b for b in bridge["source_backends"] if isinstance(b, str) and b and b != turn["backend"]]
            if sources:
                key = f"handoff-{turn['turn_id']}"
                entries[key] = {
                    "id": key, "kind": "handoff", "message_id": turn["input_message_id"],
                    "sources": sources, "target": turn["backend"],
                }
            continue
        kind = kinds.get(event.type)
        if not kind:
            continue
        if data.get("project_id") != project_id or data.get("thread_id") != thread_id:
            continue
        # Old actions omit conversation_id. Only the owning Main Agent thread can replay them.
        if "conversation_id" not in data and legacy_conversation is None:
            legacy_conversation = MainBotThreadMetaStore(conversations.state_dir).conversation_for_thread(
                project_id, thread_id,
            )
        if data.get("conversation_id", legacy_conversation) != conversation_id:
            continue
        stamp = event.ts.replace("+00:00", "Z")
        if since and stamp < since:
            continue
        # Compacting without new messages returns the prior summary or no summary.
        key = event.id if kind == "clear" else data.get("summary_id")
        if not isinstance(key, str) or not key or key in entries:
            continue
        entries[key] = {"id": key, "kind": kind, "created_at": stamp, "summary": ""}

    page = list(entries.values())[-500:]
    texts = conversations.summary_texts(
        project_id=project_id, conversation_id=conversation_id, thread_id=thread_id,
        summary_ids=[entry["id"] for entry in page if entry["kind"] == "compact"],
    )
    for entry in page:
        if entry["kind"] == "compact":
            entry["summary"] = texts.get(entry["id"], "")
    return page


def execute_thread_compact(
    state_dir: Path,
    project_root: Path,
    *,
    project_id: str,
    conversation_id: str,
    thread_id: str,
    custom_summary: str = "",
    instructions: str = "",
) -> dict[str, Any]:
    """Perform real compaction: synthesize durable summary and reset underlying native sessions."""
    scope = dict(project_id=project_id, conversation_id=conversation_id, thread_id=thread_id)
    with _context_change(state_dir, project_root, thread_id) as (store, thread):
        conv = AgentConversationStore(state_dir)
        boundary = thread.get("main_context") or {}
        cutoff = boundary.get("at", "")
        prior = conv.latest_summary(**scope) if boundary.get("summary_id") else None
        if prior and prior["summary_id"] != boundary["summary_id"]:
            raise ConversationConflict("compact summary changed")
        items = [
            m for m in conv.list_messages(**scope, limit=200)["items"]
            if newer_than(m["created_at"], cutoff)
        ]
        saved = _summarize(conv, scope, items, prior, custom_summary, instructions)
        reset_backends = _reset_context(store, thread, summary_id=saved["summary_id"])
        return {
            "ok": True,
            "mode": "compacted",
            "summary_id": saved["summary_id"],
            "summary": saved["summary"],
            "covered_count": len(items),
            "reset_backends": reset_backends,
            "created_at": saved["created_at"],
        }


def _summarize(
    conv: AgentConversationStore, scope: dict[str, str], items: list[dict[str, Any]],
    prior: dict[str, Any] | None, custom_summary: str, instructions: str,
) -> dict[str, Any]:
    if not items:
        return prior or {"summary_id": "", "summary": "", "created_at": utc_now()}
    covered_ids = [str(m["message_id"]) for m in items if m.get("message_id")]
    summary_text = str(custom_summary or "").strip()
    if not summary_text:
        user_turns = [str(m.get("content") or "").strip() for m in items if m.get("role") == "user" and m.get("content")]
        asst_turns = [str(m.get("content") or "").strip() for m in items if m.get("role") == "assistant" and m.get("content")]
        lines = [
            f"Compacted conversation summary ({len(items)} messages; {len(user_turns)} user, {len(asst_turns)} assistant).",
        ]
        if prior:
            lines.append(prior["summary"][-2000:])
        if instructions.strip():
            lines.append(f"Focus: {instructions.strip()}")
        if user_turns:
            lines.append("Initial request: " + " ".join(user_turns[0].split())[:280])
            if len(user_turns) > 1:
                lines.append("Recent requests:")
                for u in user_turns[1:][-4:]:
                    lines.append("- " + " ".join(u.split())[:220])
        if asst_turns:
            lines.append("Latest settled conclusion: " + " ".join(asst_turns[-1].split())[:420])
        summary_text = "\n".join(lines)

    return conv.compact(**scope, summary=summary_text, covered_message_ids=covered_ids)


def execute_thread_clear(
    state_dir: Path, project_root: Path, *, thread_id: str,
) -> dict[str, Any]:
    """Keep the timeline and durable goals, but start a new dialogue."""
    with _context_change(state_dir, project_root, thread_id) as (store, thread):
        reset_backends = _reset_context(store, thread, summary_id="")
    return {
        "ok": True,
        "mode": "cleared",
        "thread_id": thread_id,
        "reset_backends": reset_backends,
        "created_at": utc_now(),
    }


def _reset_context(store, thread: dict[str, Any], *, summary_id: str) -> list[str]:
    thread["main_context"] = {
        "after_seq": int(thread.get("turn_seq") or 0),
        "at": utc_now(),
        "summary_id": summary_id,
    }
    return _reset_providers(store, thread)


def _reset_native_sessions_for_thread(state_dir: Path, project_root: Path, *, thread_id: str) -> list[str]:
    """A checkpoint rewind resets native sessions without moving the dialogue boundary."""
    from zf.web.headless_agent import HeadlessThreadStore

    store = HeadlessThreadStore(state_dir=state_dir, project_root=project_root)
    with store.locked(store.thread_id(thread_key=thread_id)):
        return _reset_providers(store, store.load(thread_key=thread_id))


def _reset_providers(store, thread: dict[str, Any]) -> list[str]:
    providers = thread.get("providers")
    reset: list[str] = []
    if isinstance(providers, dict):
        for backend_id, pdata in providers.items():
            if isinstance(pdata, dict) and pdata.get("provider_session_id"):
                pdata["previous_session_id"] = str(pdata["provider_session_id"])
                pdata["provider_session_id"] = ""
                pdata["status"] = "cleared"
                reset.append(str(backend_id))
    store.save(thread)
    return reset


def resolve_thread_native_sessions(
    state_dir: Path,
    project_root: Path,
    *,
    thread_id: str,
    checkout_id: str = "",
) -> dict[str, str]:
    """Return active provider_session_id per backend for a Main Bot thread (for Continue in Terminal)."""
    from zf.web.headless_agent import HeadlessThreadStore

    try:
        store = HeadlessThreadStore(state_dir=state_dir, project_root=project_root)
        candidates = [thread_id] if thread_id else [""]
        if thread_id and thread_id.startswith("kanban:"):
            candidates.append("")
        out: dict[str, str] = {}
        for key in candidates:
            thread = store.load(thread_key=key)
            providers = thread.get("providers") or {}
            if not isinstance(providers, dict):
                continue
            for backend, entry in providers.items():
                if isinstance(entry, dict):
                    if checkout_id:
                        snapshot = entry.get("permission_snapshot") or {}
                        saved = snapshot.get("chat_checkout_id")
                        if saved != checkout_id:
                            # Legacy sessions only carried a cwd. Their original project
                            # checkout can still be resumed while its binding is current.
                            from zf.web.chat_checkout import resolve_checkout
                            if saved or entry.get("workdir") != str(project_root.resolve()) or resolve_checkout(project_root, checkout_id) != project_root.resolve():
                                continue
                    sid = str(entry.get("provider_session_id") or "").strip()
                    if sid and str(backend) not in out:
                        out[str(backend)] = sid
            if out:
                break
        return out
    except Exception:
        return {}


__all__ = [
    "MainBotThreadMetaStore",
    "execute_thread_clear",
    "execute_thread_compact",
    "resolve_thread_native_sessions",
    "restore_local_transcripts",
]


def restore_local_transcripts(state_dir: Path, *, source: str, target: str, apply: bool) -> dict[str, Any]:
    """Copy visible project chat text inside one restored database. Never import provider or action identities."""
    from zf.web.agent_runtime_db import database_path

    if not source or not target or source == target or not database_path(state_dir).is_file():
        raise ValueError("Expected distinct projects and a restored local chat database")
    meta = MainBotThreadMetaStore(state_dir)
    store = AgentConversationStore(state_dir)
    summary = {"source": source, "target": target, "apply": apply, "threads": 0, "visible_messages": 0, "imported": 0}
    for thread in meta.list_threads(project_id=source, include_archived=False):
        conversation = thread["conversation_id"]
        if thread["scope_kind"] != "project" or conversation not in {f"kanban-agent:{source}", f"kanban:{source}"}:
            continue
        scope = {"project_id": source, "conversation_id": conversation, "thread_id": thread["thread_id"]}
        pages = []
        before = ""
        while True:
            page = store.list_messages(**scope, before=before, limit=500)
            pages.append(page["items"])
            if not page["has_more"]:
                break
            before = page["next_before"]
        visible = [item for page in reversed(pages) for item in page if item["role"] in {"user", "assistant"}]
        if not visible:
            continue
        summary["threads"] += 1
        summary["visible_messages"] += len(visible)
        if not apply:
            continue
        restored = {"project_id": target, "conversation_id": f"kanban-agent:{target}",
                    "thread_id": "restored-" + digest_json([target, scope]).split(":")[-1][:32]}
        meta.ensure_thread(**restored, title="Restored · " + str(thread.get("title") or thread["thread_id"]))
        for item in visible:
            mid = "restored-" + digest_json([restored, item["message_id"]]).split(":")[-1]
            message, added = store.add_message(**restored, message_id=mid, origin="restored",
                                               content=item["content"], role=item["role"])
            if not message.get("hidden"):
                meta.index_message(**restored, message_id=mid, content=message["content"], role=message["role"])
            summary["imported"] += int(added)
    if not summary["threads"]:
        raise ValueError("No visible local conversations for that original project root")
    return summary
