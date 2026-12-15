"""Fork a completed reply into two Team members based on the same Git snapshot."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
import math
from pathlib import Path
import re
import sqlite3
from typing import Any
from uuid import uuid4

from fastapi import HTTPException

from zf.core.events.factory import event_log_from_project
from zf.core.security.redaction import redact_text
from zf.core.state.locks import FileLock
from zf.web.agent_artifact_store import AgentArtifactStore
from zf.web.agent_runtime_db import connect, digest_json, dumps, loads, transaction, utc_now
from zf.web.chat_checkout import resolve_checkout, select_branch
from zf.web.main_bot_checkpoint_git import git_output
from zf.web.main_bot_providers import require_provider
from zf.web.main_bot_review import _turns
from zf.web.main_bot_review_checks import available_tests, latest_verified_checks
from zf.web.main_bot_team import _field, _install as install_team, team_action, team_view, walkthrough


def _installed(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_comparison'").fetchone())


def _install(conn: sqlite3.Connection) -> None:
    install_team(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS main_bot_comparison (
        id TEXT PRIMARY KEY, project TEXT NOT NULL, parent TEXT NOT NULL, digest TEXT NOT NULL,
        source TEXT NOT NULL, assignment TEXT NOT NULL, providers TEXT NOT NULL, created TEXT NOT NULL,
        winner TEXT NOT NULL DEFAULT '', version TEXT NOT NULL DEFAULT ''
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS main_bot_candidate (
        group_id TEXT NOT NULL REFERENCES main_bot_comparison(id), slot TEXT NOT NULL,
        attempt TEXT PRIMARY KEY, action_id TEXT UNIQUE NOT NULL, branch TEXT NOT NULL,
        state TEXT NOT NULL, reason TEXT NOT NULL, created TEXT NOT NULL
    )""")


def groups(state: Path, project: str, parent: str) -> list[dict]:
    with closing(connect(state)) as conn:
        if not _installed(conn):
            return []
        return [dict(r) for r in conn.execute(
            "SELECT id,created,winner FROM main_bot_comparison WHERE project=? AND parent=? ORDER BY rowid DESC",
            (project, parent),
        )]


def _source(ctx: Any, project: str, parent: str, body: dict) -> dict:
    message = _field(body, "message_id")
    checkout = _field(body, "checkout_id")
    cwd = resolve_checkout(ctx.project_root, checkout)
    with closing(connect(ctx.state_dir)) as conn:
        row = conn.execute("""
            SELECT t.turn_id FROM webchat_turn t JOIN webchat_message m ON t.output_ref=m.content_ref
            AND t.project_id=m.project_id AND t.thread_id=m.thread_id AND t.conversation_id=m.conversation_id
            WHERE t.project_id=? AND t.conversation_id=? AND t.thread_id=? AND t.state='completed'
            AND m.message_id=? AND m.role='assistant' AND m.hidden=0 AND m.origin='runtime'
        """, (project, f"kanban-agent:{project}", parent, message)).fetchone()
    turns = _turns(ctx.state_dir, cwd, project_id=project, thread_id=parent, checkout_id=checkout)
    turn = next((t for t in turns if row and t["turn_id"] == row["turn_id"]), None)
    if not turn:
        raise ValueError("No frozen reply in this checkout. Choose the original worktree or a different reply.")
    tree = turn["target_tree"]
    if git_output(cwd, "cat-file", "-t", tree) != "tree":
        raise ValueError("The frozen tree is unavailable.")
    return dict(message_id=message, checkout_id=checkout, turn_id=turn["turn_id"],
                checkpoint_id=turn["checkpoint_id"], tree=tree, head=turn["target_head"])


def group_parents(state: Path, project: str) -> set[str]:
    with closing(connect(state)) as conn:
        if not _installed(conn):
            return set()
        return {r[0] for r in conn.execute("SELECT DISTINCT parent FROM main_bot_comparison WHERE project=?", (project,))}


def _group(state: Path, project: str, parent: str, ident: str) -> dict:
    with closing(connect(state)) as conn:
        if not _installed(conn):
            raise HTTPException(404, "Comparison not found in this chat.")
        row = conn.execute("SELECT * FROM main_bot_comparison WHERE id=? AND project=? AND parent=?",
                           (ident, project, parent)).fetchone()
        if not row:
            raise HTTPException(404, "Comparison not found in this chat.")
        attempts = conn.execute("""
            SELECT c.*, a.member, a.turn_id, a.checkout_id FROM main_bot_candidate c
            LEFT JOIN main_bot_team a ON a.action_id=c.action_id AND a.parent=? AND a.project_id=?
            WHERE c.group_id=? ORDER BY c.rowid
        """, (parent, project, ident))
        history: dict[str, list] = {"A": [], "B": []}
        for attempt in attempts:
            history[attempt["slot"]].append(dict(attempt))
        return {**dict(row), "source": loads(row["source"], {}), "providers": loads(row["providers"], {}),
                "history": history}


def _launch(ctx: Any, group: dict, slot: str, dispatch: Callable) -> None:
    state, project, parent = ctx.state_dir, group["project"], group["parent"]
    ident, source = group["id"], group["source"]
    attempt = uuid4().hex
    key = digest_json([project, parent, attempt, "candidate"])
    backend = group["providers"][slot]
    branch = f"compare/{ident[:10]}-{slot.lower()}-{attempt[:8]}"
    with transaction(state) as conn:
        conn.execute("INSERT INTO main_bot_candidate VALUES (?,?,?,?,?,?,?,?)",
                     (ident, slot, attempt, key, branch, "unknown", "", utc_now()))
    handed_off = False

    def submit(*args: Any, **kwargs: Any) -> dict:
        nonlocal handed_off
        handed_off = True
        return dispatch(*args, **kwargs)

    try:
        require_provider(backend, "team")
        if {**_source(ctx, project, parent, source), "test": source["test"]} != source:
            raise ValueError("The original reply changed.")
        _, data = AgentArtifactStore(state).read(group["assignment"], project_id=project, principal=ident)
        checkout = select_branch(ctx.project_root, state, source=source["checkout_id"], branch=branch,
                                 create=True, start_oid=source["head"])
        cwd = resolve_checkout(ctx.project_root, checkout, expected_head=source["head"])
        # Restore only the newly allocated directory. Preserve the original HEAD and the
        # distinction between its committed content and the reply's uncommitted files.
        git_output(cwd, "restore", "--worktree", "--source=" + source["tree"], "--", ".")
        reply = team_action(ctx, project, parent, {
            "action": "dispatch", "role": "develop", "name": f"{slot} · {ident[:8]} · {attempt[:4]}",
            "backend": backend, "request_id": attempt, "checkout_id": checkout,
            "head": source["head"], "message": data.decode(),
        }, submit, fork_message=source["message_id"], base_tree=source["tree"])
        status = "submitted" if reply.get("ok") else "unknown"
        reason = "" if reply.get("ok") else "Unconfirmed handoff. Check Team before taking action."
    except (HTTPException, OSError, RuntimeError, ValueError, KeyError, sqlite3.Error) as exc:
        status = "unknown" if handed_off else "start_failed"
        reason = "Unconfirmed handoff. Check Team before taking action." if handed_off else redact_text(str(exc))[:300]
    with transaction(state) as conn:
        conn.execute("UPDATE main_bot_candidate SET state=?, reason=? WHERE attempt=? AND group_id=? AND slot=?",
                     (status, reason, attempt, ident, slot))


def _costs(ctx: Any, project: str, turns: dict) -> dict:
    costs = {}
    if turns:
        for event in event_log_from_project(ctx.state_dir, config=ctx.config).read_all():
            if event.type != "kanban.agent.reply":
                continue
            p = event.payload
            tid = p.get("turn_id")
            if tid not in turns or p.get("project_id") != project or p.get("thread_key") != turns[tid]:
                continue
            usage = p.get("usage")
            cost = usage.get("cost_usd") if isinstance(usage, dict) else None
            if type(cost) in (float, int) and math.isfinite(cost) and cost >= 0:
                costs[tid] = cost
    return costs


def _delivery(ctx: Any, group: dict, attempt: dict) -> dict:
    source = group["source"]
    view = walkthrough(ctx, group["project"], group["parent"], attempt["turn_id"])
    result = {k: view[k] for k in ("version", "base_tree", "target_tree", "target_head", "rows",
                                   "file_count", "additions", "deletions", "truncated", "latest", "stale")}
    result["aligned"] = view["base_tree"] == source["tree"] and view["target_head"] == source["head"]
    result["selectable"] = bool(result["aligned"] and view["latest"] and not view["stale"] and view["file_count"])
    test = source["test"]
    result["check"] = "uncovered"
    if test and test not in view["tests"]:
        result["check"] = "test_changed"
    elif test:
        cwd = resolve_checkout(ctx.project_root, attempt["checkout_id"])
        checks = latest_verified_checks(ctx.state_dir, cwd, view, project_id=group["project"],
                                        thread_id=attempt["member"])
        proof = next((c for c in checks if c["path"] == test["path"]), None)
        if proof:
            result["check"] = "stale" if proof["stale"] else proof["status"]
            result["check_id"] = proof["id"]
    return result


def compare_view(ctx: Any, project: str, parent: str, ident: str) -> dict:
    group = _group(ctx.state_dir, project, parent, ident)
    members = team_view(ctx.state_dir, project, parent)["members"]
    turns = {t["turn_id"]: t for m in members for t in m["turns"]}
    candidates = []
    for slot, history in group["history"].items():
        if not history:
            candidates.append(dict(slot=slot, state="unknown", history=[], backend=group["providers"][slot]))
            continue
        last = history[-1]
        turn = turns.get(last["turn_id"])
        item = {**last, "history": history, "backend": group["providers"][slot]}
        if turn:
            item.update(state=turn["state"], active=turn["active"], answer=turn["answer"],
                        started=turn["created"], updated=turn["updated_at"], reason="")
            if turn["state"] == "completed":
                try:
                    item["delivery"] = _delivery(ctx, group, last)
                except (HTTPException, ValueError, RuntimeError, OSError):
                    item["reason"] = "Delivery unavailable. Check the worktree and frozen result."
        candidates.append(item)
    costs = _costs(ctx, project, {c["turn_id"]: c["member"] for c in candidates if c.get("delivery")})
    for candidate in candidates:
        candidate["cost_usd"] = costs.get(candidate.get("turn_id"))
    return {"id": ident, "source": group["source"], "winner": group["winner"], "version": group["version"],
            "candidates": candidates}


def compare_action(ctx: Any, project: str, parent: str, body: dict, dispatch: Callable) -> dict:
    action, state = body["action"], ctx.state_dir
    if action == "compare_preview":
        source = _source(ctx, project, parent, body)
        cwd = resolve_checkout(ctx.project_root, source["checkout_id"])
        return {"source": source, "tests": available_tests(state, cwd, source["tree"], frozen=True)}
    rid = _field(body, "request_id", 128)
    if not re.fullmatch(r"[\w-]+", rid):
        raise HTTPException(400, "Invalid request ID.")
    ident = digest_json([project, parent, rid]).split(":")[1] if action == "compare_start" else _field(body, "group_id")
    if not re.fullmatch("[a-f0-9]{64}", ident):
        raise HTTPException(400, "Invalid group ID.")
    with FileLock(state / "locks" / f"compare-{ident}.lock", timeout_seconds=12):
        if action == "compare_start":
            with transaction(state) as conn:
                _install(conn)
                old = conn.execute("SELECT digest FROM main_bot_comparison WHERE id=?", (ident,)).fetchone()
            if old:
                if old["digest"] != digest_json(body):
                    raise ValueError("Comparison request reused with different inputs.")
                return {"ok": True, "group_id": ident, "replayed": True}
            source = _source(ctx, project, parent, body)
            if source != body.get("source"):
                raise ValueError("Review the reply and checkpoint again.")
            cwd = resolve_checkout(ctx.project_root, source["checkout_id"])
            test = body.get("test")
            if test is not None and test not in available_tests(state, cwd, source["tree"], frozen=True):
                raise ValueError("Test does not match the frozen reply.")
            source["test"] = test
            backends = {k: _field(body, k) for k in ("A", "B")}
            for backend in set(backends.values()):
                require_provider(backend, "team")
            message = redact_text(_field(body, "message", 4000))
            item, _ = AgentArtifactStore(state).capture_bytes(
                project_id=project, logical_name=f"compare/{ident}.txt", data=message.encode(),
                media_type="text/plain", producer={"agent_id": ident},
                lineage={"thread_id": parent, "parent_turn_id": source["turn_id"]},
            )
            with transaction(state) as conn:
                conn.execute("""INSERT INTO main_bot_comparison
                    (id,project,parent,digest,source,assignment,providers,created) VALUES (?,?,?,?,?,?,?,?)""",
                    (ident, project, parent, digest_json(body), dumps(source), item["version_id"],
                     dumps(backends), utc_now()))
            group = _group(state, project, parent, ident)
            for slot in backends:
                _launch(ctx, group, slot, dispatch)
            return {"ok": True, "group_id": ident}
        group = _group(state, project, parent, ident)
        slot = _field(body, "slot")
        if slot not in group["history"] or not group["history"][slot]:
            raise ValueError("Unknown candidate.")
        last = group["history"][slot][-1]
        if group["winner"] or last["attempt"] != body.get("attempt"):
            raise ValueError("Selection or attempt changed. Refresh the comparison.")
        if action == "compare_retry":
            if last["state"] != "start_failed" or last["turn_id"]:
                raise ValueError("Only a confirmed pre-dispatch failure can be retried.")
            _launch(ctx, group, slot, dispatch)
        elif action == "compare_select":
            with FileLock(state / "locks" / "team-dispatch.lock", timeout_seconds=8):
                if not last["turn_id"]:
                    raise ValueError("No confirmed turn.")
                view = _delivery(ctx, group, last)
                if not view["selectable"] or view["version"] != body.get("version"):
                    raise ValueError("The candidate has changed. Review the latest worktree.")
                with transaction(state) as conn:
                    conn.execute("UPDATE main_bot_comparison SET winner=?,version=? WHERE id=?",
                                 (slot, view["version"], ident))
        else:
            raise HTTPException(400, "Unknown comparison action.")
        return {"ok": True, "group_id": ident}
