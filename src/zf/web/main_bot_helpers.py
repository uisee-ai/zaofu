"""Attempt-scoped Team relations and observations of provider-owned children."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import re
import sqlite3
from typing import Any

from zf.core.state.locks import FileLock
from zf.web.codex_app_server_pool import CODEX_APP_SERVER_POOL
from zf.web.agent_runtime_db import connect, loads
from zf.web.agent_session_runtime import cancel_agent_session_run, run_key
from zf.web.agent_turn_contract import TURN_TERMINAL_STATES
from zf.web.agent_turn_store import AgentTurnConflict, AgentTurnStore


def relation(members: list[dict], body: dict) -> tuple[str, str, str]:
    """An assistant runs within a live attempt. A dependent starts after an accepted handoff."""
    kind = body.get("relation", "")
    if not kind:
        return "", "", ""
    member = next((m for m in members if m["id"] == body.get("related")), None)
    if not member or kind not in ("helper", "after") or member["turns"][0]["area"].startswith("helper:"):
        raise ValueError("Choose a top-level member in this conversation.")
    turn = member["turns"][-1]
    if turn["turn_id"] != body.get("related_turn"):
        raise ValueError("The related turn changed.")
    if kind == "helper":
        attempt = turn["current_attempt_id"]
        if not attempt or not turn["active"] or attempt != body.get("related_attempt"):
            raise ValueError("The parent attempt is no longer active.")
        return turn["turn_id"], "helper:" + attempt, "Support the active member. Work only in your own scope. "
    acceptance = turn.get("acceptance")
    if (not acceptance or body.get("acceptance") != acceptance["id"]
            or body.get("checkout_id") != member["checkout_id"]):
        raise ValueError("Choose the accepted version and its checkout.")
    return turn["turn_id"], "after:" + acceptance["id"], "Prior accepted result for reference: " + turn["answer"] + "\n"


def native_children(item: dict) -> list[dict[str, str]]:
    """Record only native identifiers and explicit child states, never infer success from tool exit."""
    if item.get("type") != "collabAgentToolCall":
        return []
    states = item.get("agentsStates")
    states = states if isinstance(states, dict) else {}
    ids = item.get("receiverThreadIds")
    keys = dict.fromkeys([k for k in (ids if isinstance(ids, list) else []) if isinstance(k, str)] + list(states))
    children = []
    for key in list(keys)[:64]:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", key):
            continue
        state = states.get(key)
        status = state.get("status") if isinstance(state, dict) else state
        allowed = ("completed", "failed", "cancelled", "running", "pendingInit", "shutdown", "errored")
        children.append({"id": key, "state": status if status in allowed else "unknown"})
    return children


def attach_helpers(conn: sqlite3.Connection, project: str, parent: str, turns: dict) -> None:
    for row in conn.execute("""
        SELECT a.previous, a.area, a.turn_id, a.name, t.state, t.current_attempt_id
        FROM main_bot_team a LEFT JOIN webchat_turn t ON a.turn_id=t.turn_id
          AND a.project_id=t.project_id AND a.member=t.thread_id
        WHERE a.project_id=? AND a.parent=? AND a.action='dispatch' AND a.area LIKE 'helper:%'
    """, (project, parent)):
        if (target := turns.get(row["previous"])) is not None:
            target.setdefault("helpers", []).append({
                "id": row["turn_id"], "name": row["name"], "state": row["state"] or "unknown",
                "attempt": row["current_attempt_id"], "parent_attempt": row["area"][7:], "source": "team",
            })
    children = {}
    for part in conn.execute("""
        SELECT p.turn_id,p.attempt_id,p.refs_json FROM main_bot_team a JOIN webchat_part p USING(turn_id)
        WHERE a.project_id=? AND a.parent=? AND p.refs_json LIKE '%"native_children"%' ORDER BY p.seq
    """, (project, parent)):
        for child in loads(part["refs_json"], {}).get("native_children", []):
            children[(part["turn_id"], part["attempt_id"], child["id"])] = child["state"]
    for (tid, attempt, key), status in children.items():
        if target := turns.get(tid):
            if status in ("running", "pendingInit") and (not target["active"] or target["current_attempt_id"] != attempt):
                status = "unknown"
            target.setdefault("helpers", []).append({
                "id": key, "name": key[:12], "state": status, "parent_attempt": attempt, "source": "provider",
            })


def stop_helpers(state: Path, project: str, turn: str, attempt: str) -> list[dict[str, Any]]:
    """Fence late launches against parent cancellation. Do not target native IDs from provider output."""
    if not attempt:
        return []
    with closing(connect(state)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_team'").fetchone():
            return []
        with FileLock(state / "locks" / "team-dispatch.lock", timeout_seconds=15):
            children = conn.execute("""
                SELECT a.turn_id, t.current_attempt_id
                FROM main_bot_team a LEFT JOIN webchat_turn t ON t.turn_id=a.turn_id AND t.thread_id=a.member
                  AND t.project_id=a.project_id
                WHERE a.project_id=? AND a.previous=? AND a.action='dispatch' AND a.area=?
            """, (project, turn, "helper:" + attempt)).fetchall()
    return [stop_bound_turn(state, project, row["turn_id"], row["current_attempt_id"]) for row in children]


def stop_bound_turn(state: Path, project: str, tid: str, aid: str) -> dict[str, Any]:
    """Apply the durable fence first. Never signal an unbound or newer provider run."""
    item = {"turn_id": tid, "attempt_id": aid, "state": "unknown"}
    if not aid:
        return item
    store = AgentTurnStore(state)
    row = store.get(tid)
    if row["project_id"] != project or row["current_attempt_id"] != aid:
        return item
    item["state"] = row["state"]
    if row["state"] in TURN_TERMINAL_STATES:
        return item
    try:
        receipt, created = store.apply_control(
            operation="cancel", turn_id=tid, expected_attempt_id=aid, idempotency_key=f"team-cancel:{tid}:{aid}",
        )
        item.update(receipt_id=receipt["receipt_id"], state=store.get(tid)["state"])
        if created:
            if row.get("provider_session_id") and row["backend"] == "codex-headless":
                CODEX_APP_SERVER_POOL.interrupt_thread(row["provider_session_id"])
            process = cancel_agent_session_run(run_key(
                run_id=aid, thread_id=row["thread_id"], project_id=project, conversation_id=row["conversation_id"],
            ))
            item["process"] = vars(process)
    except (AgentTurnConflict, RuntimeError, OSError):
        item["state"] = store.get(tid)["state"]
        item["process"] = "unconfirmed"
    return item
