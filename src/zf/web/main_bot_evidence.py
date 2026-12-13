"""Project-scoped lookup of linked execution records and independently verified attempts."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from zf.core.events.factory import event_log_from_project
from zf.runtime.checkout_service import service_output
from zf.web.agent_artifact_store import AgentArtifactStore
from zf.web.agent_runtime_db import connect, digest_json, loads
from zf.web.chat_checkout import CheckoutError, checkout_catalog, resolve_checkout
from zf.web.main_bot_checkpoint_git import preview_workspace_tree
from zf.web.main_bot_memory import project_memory_sources
from zf.web.main_bot_review import review_diff
from zf.web.main_bot_review_checks import check_environment, verified_check
from zf.web.main_bot_threads import MainBotThreadMetaStore
from zf.web.main_bot_workers import _report_rows

_LINK = re.compile(
    r"https?://[a-z0-9.-]+(?::\d+)?/(?:[\w.-]+/){2,}(?:pull|pulls|issues|merge_requests)/\d+/?", re.I,
)
_ISSUE = re.compile(r"#?\d+|[a-z][\w.-]*-\d+", re.I)


def _reference(text: str) -> str:
    value = text.strip()
    if _LINK.fullmatch(value):
        return value.rstrip("/").casefold()
    return value.lstrip("#").casefold() if _ISSUE.fullmatch(value) else ""


def _link(issue: dict) -> str:
    for field in ("pr_url", "pull_request_url", "issue_url", "url", "html_url", "reference", "key", "issue_id",
                  "identifier", "id", "number"):
        value = str(issue.get(field) or "")
        if _reference(value):
            if _LINK.fullmatch(value) or (issue.get("type") or issue.get("kind")) not in ("pr", "pull_request"):
                return value
            break
    return ""


def _matches(issue: dict, reference: str) -> bool:
    link = _reference(_link(issue))
    if reference == link:
        return True
    # Issue aliases may resolve to an explicit issue URL, never to a PR with the same number.
    if re.search(r"/issues/\d+$", link):
        return reference == link.rsplit("/", 1)[-1]
    return False


def _mentions(
    conn: sqlite3.Connection, store: MainBotThreadMetaStore, project: str, allowed: set[str],
    terms: list[str], reference: str,
) -> list[dict]:
    matches: dict[str, dict] = {}
    for term in terms:
        for item in store.search_fts(
            project_id=project, conversation_id=f"kanban-agent:{project}", query=term, limit=100,
        ):
            tid, mid = item["thread_id"], item["message_id"]
            if tid not in allowed or mid in matches:
                continue
            # An old FTS entry may refer to a message hidden by /clear or /compact.
            row = conn.execute(
                """SELECT created_at FROM webchat_message WHERE project_id=? AND thread_id=?
                   AND message_id=? AND hidden=0 AND conversation_id=?""",
                (project, tid, mid, f"kanban-agent:{project}"),
            ).fetchone()
            if not row:
                continue
            text = re.sub("</?mark>", "", item["snippet"])
            if reference:
                prefix = r"(?<![\w/-])#?" if reference.isdigit() else r"(?<![\w/])"
                if not re.search(prefix + re.escape(reference) + r"(?![\w-])", text, re.I):
                    continue
            matches[mid] = {
                "thread_id": tid, "message_id": mid, "created_at": row["created_at"],
                "snippet": service_output(text)[:800], "role": item["role"],
            }
    return list(matches.values())[:100]


def _check_current(ctx: Any, checkout: dict) -> tuple[str, dict]:
    try:
        cwd = resolve_checkout(ctx.project_root, checkout["id"], expected_head=checkout["head"])
        with preview_workspace_tree(ctx.state_dir, cwd) as (tree, _):
            return tree, check_environment(cwd)
    except (OSError, RuntimeError, ValueError):
        return "", {}


def _matching_versions(conn: sqlite3.Connection, project: str, mentions: list[dict]) -> dict[tuple, str]:
    if not mentions or not conn.execute("PRAGMA table_info(main_bot_turn_result)").fetchone():
        return {}
    ids = {m["message_id"] for m in mentions}
    return {
        (tid, key, head, tree): created for tid, key, head, tree, mid, created in conn.execute("""
            SELECT thread_id, checkout_id, target_head, target_tree, message_id, created_at
            FROM main_bot_checkpoint JOIN main_bot_checkpoint_checkout USING(checkpoint_id)
            JOIN main_bot_turn_result USING(checkpoint_id) WHERE project_id=? ORDER BY created_at DESC
        """, (project,)) if mid in ids
    }


def _checks(ctx: Any, conn: sqlite3.Connection, project: str, allowed: set[str], terms: list[str],
            trees: dict[str, dict], matched: set[str], mentions: list[dict]) -> dict[str, list[dict]]:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_review_check'").fetchone():
        return {}
    store = AgentArtifactStore(ctx.state_dir)
    versions = _matching_versions(conn, project, mentions) if terms else {}
    current: dict[str, tuple[str, dict]] = {}
    by_thread: dict[str, list[dict]] = {}
    for row in conn.execute(
        "SELECT * FROM main_bot_review_check WHERE project_id=? ORDER BY rowid DESC", (project,),
    ):
        tid, key = row["thread_id"], row["checkout_id"]
        if tid not in allowed:
            continue
        result = loads(row["result"], {})
        if not isinstance(result, dict):
            continue
        check = verified_check(store, row, result)
        searchable = (check.get("command", "") + " " + check.get("output", "")).casefold()
        source = versions.get((tid, key, check.get("head"), check.get("tree")))
        related = bool(source and source <= check["created_at"]) or any(term in searchable for term in terms)
        if related:
            matched.add(tid)
        by_thread.setdefault(tid, []).append({**check, "checkout_id": key, "query_match": related})
    for tid in list(by_thread):
        if tid not in matched:
            del by_thread[tid]
            continue
        # A later, unrelated test in the same conversation proves nothing about the query.
        # Pair only the same test and immutable checkout, with both original artifacts intact.
        by_id = {c["id"]: c for c in by_thread[tid]}
        relevant = {c["id"] for c in by_thread[tid] if c["query_match"] or c["status"] == "unverified"}
        for passed in by_thread[tid]:
            previous = by_id.get(passed.get("previous_failure_id"))
            if (not passed.get("verified") or not previous or previous["status"] != "failed"
                    or any(previous[k] != passed[k] for k in ("checkout_id", "blob", "path", "command"))
                    or previous["tree"] == passed["tree"]):
                continue
            if terms and not {previous["id"], passed["id"]} & relevant:
                continue
            relevant.update([previous["id"], passed["id"]])
            try:
                cwd = resolve_checkout(ctx.project_root, passed["checkout_id"])
                diff = review_diff(ctx.state_dir, cwd, base_tree=previous["tree"], target_tree=passed["tree"])
                passed["repair_diff"] = diff["diff"][:6000]
                passed["diff_truncated"] = diff["truncated"] or len(diff["diff"]) > 6000
            except (OSError, RuntimeError, ValueError):
                pass  # A removed checkout does not invalidate the original test artifacts.
        if terms:
            by_thread[tid] = [c for c in by_thread[tid] if c["id"] in relevant]
        for check in by_thread[tid]:
            key = check["checkout_id"]
            if not check.get("verified") or key not in trees:
                continue
            if key not in current:
                current[key] = _check_current(ctx, trees[key])
            tree, environment = current[key]
            check["current_environment"] = environment
            check["needs_recheck"] = (not environment or environment != check["environment"]
                                      or check["tree"] != tree or check["head"] != trees[key]["head"])
    return by_thread


def repair_evidence(ctx: Any, project: str, source: str, check_id: str, checkout: str) -> dict:
    """Reload the failure and its verified repair, scoped to the original project and thread."""
    invalid = "Choose a verified repair with the original failure and diff still available."
    if not isinstance(source, str) or not isinstance(check_id, str) or not re.fullmatch(r"[a-f0-9]{32}", check_id):
        raise ValueError(invalid)
    threads = MainBotThreadMetaStore(ctx.state_dir).list_threads(
        project_id=project, conversation_id=f"kanban-agent:{project}", include_archived=True,
    )
    if not any(row["thread_id"] == source for row in threads):
        raise ValueError(invalid)
    with closing(connect(ctx.state_dir)) as conn:
        checks = _checks(ctx, conn, project, {source}, [], {}, {source}, []).get(source, [])
    repair = next((c for c in checks if c["id"] == check_id and c.get("repair_diff")), None)
    if not repair:
        raise ValueError(invalid)
    failure = next(c for c in checks if c["id"] == repair["previous_failure_id"])
    keys = ("id", "head", "tree", "checkout_id", "command", "path", "environment", "digest", "artifact_ref")
    return {
        "source_thread": source,
        "failed": {**{key: failure[key] for key in keys}, "output": failure["output"][-2500:]},
        "passed": {key: repair[key] for key in keys},
        "diff": service_output(repair["repair_diff"]),
        "truncated": repair["diff_truncated"],
        "same_checkout": checkout == repair["checkout_id"],
        "current_environment": check_environment(resolve_checkout(ctx.project_root, checkout)),
    }


def _executions(ctx: Any, conn: sqlite3.Connection, project: str, matched: set[str],
                trees: dict[str, dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {tid: [] for tid in matched}
    if not matched:
        return grouped
    cols = {r[1] for r in conn.execute("PRAGMA table_info(main_bot_turn_result)")}
    if cols:
        for row in conn.execute("""
            SELECT c.thread_id, c.created_at, c.workdir, c.checkpoint_id, c.turn_id,
                   t.backend, t.task_id, t.state, b.checkout_id, r.*
            FROM main_bot_checkpoint c
            JOIN main_bot_checkpoint_checkout b USING(checkpoint_id)
            JOIN main_bot_turn_result r USING(checkpoint_id)
            JOIN webchat_turn t ON t.turn_id=c.turn_id AND t.project_id=c.project_id
                 AND t.thread_id=c.thread_id AND t.input_message_id=c.message_id
            WHERE c.project_id=? ORDER BY c.created_at DESC
        """, (project,)):
            if row["thread_id"] in matched:
                checkout = trees.get(row["checkout_id"], {})
                grouped[row["thread_id"]].append({
                    "source": "turn", "id": row["checkpoint_id"], "turn_id": row["turn_id"],
                    "task_id": row["task_id"], "actor": row["backend"], "status": row["state"],
                    "created_at": row["created_at"], "workdir": row["workdir"],
                    "branch": row["branch"] if "branch" in cols else checkout.get("branch", ""),
                    "missing": row["workdir"] != checkout.get("path"), "checkout_id": row["checkout_id"],
                    "head": row["target_head"], "tree": row["target_tree"],
                })
    events = event_log_from_project(ctx.state_dir, config=ctx.config).read_all()
    paths = {tree["path"] for tree in trees.values()}
    for report in _report_rows(ctx, project, events, history=True):
        if report["thread_id"] in matched:
            grouped[report["thread_id"]].append({
                "source": "worker", "id": report["report_id"], "dispatch_id": report["dispatch_id"],
                "task_id": report["task_id"], "actor": report["role"], "status": report["status"],
                "workdir": report["workdir"], "branch": report["branch"], "created_at": report["updated_at"],
                "missing": report["workdir"] not in paths, "head": report["source_commit"],
                "summary": service_output(report["summary"]),
            })
    return grouped


def _search(ctx: Any, project: str, tid: str, kind: str, q: str, archived: bool) -> dict:
    store = MainBotThreadMetaStore(ctx.state_dir)
    threads = {t["thread_id"]: t for t in store.list_threads(
        project_id=project, conversation_id=f"kanban-agent:{project}", include_archived=archived,
    )}
    issue = threads.get(tid, {}).get("linked_issue") or {}
    result = {"current": {"link": _link(issue), "has_link": bool(issue), "digest": digest_json(issue)}
              if tid in threads else None, "threads": [], "mentions": []}
    if not q:
        return result
    reference = _reference(q) if kind == "issue" else ""
    if kind == "issue" and not reference:
        raise HTTPException(400, "Use an issue number, issue key or a full pull request URL.")
    terms = [reference] if reference else list(dict.fromkeys(re.findall(
        r"[a-z0-9][a-z0-9_.-]*|[\u4e00-\u9fff]{2,}", q.casefold(),
    )))[:8]
    if not terms:
        raise HTTPException(400, "Enter a search term.")
    try:
        trees = {item["id"]: item for item in checkout_catalog(ctx.project_root)["worktrees"]}
    except CheckoutError:
        trees = {}
    with closing(connect(ctx.state_dir)) as conn:
        mentions = _mentions(conn, store, project, set(threads), terms, reference)
        matched = ({key for key, t in threads.items() if _matches(t["linked_issue"] or {}, reference)}
                   if reference else {m["thread_id"] for m in mentions})
        checks = _checks(ctx, conn, project, matched if reference else set(threads),
                         [] if reference else terms, trees, matched, mentions)
        executions = _executions(ctx, conn, project, matched, trees)
    result["mentions"] = [m for m in mentions if not reference or m["thread_id"] not in matched]
    for key, thread in threads.items():
        if key not in matched:
            continue
        result["threads"].append({
            "thread_id": key, "title": service_output(thread["title"]), "archived": thread["archived"],
            "link": _link(thread["linked_issue"] or {}), "checks": checks.get(key, []),
            "executions": sorted(executions[key], key=lambda item: item["created_at"], reverse=True),
        })
    return result


def build_project_evidence_router(
    *, resolve_ctx: Callable[[str], Any], mutation_auth_error: Callable[..., dict | None],
    session_cookie: Callable[[Request], str | None],
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/projects/{project_id}/main-bot/evidence")
    def evidence(project_id: str, request: Request, kind: str, q: str = "", thread_id: str = "",
                 include_archived: bool = False):
        denied = mutation_auth_error(
            "chat-orchestrator", authorization=request.headers.get("authorization"),
            x_zf_web_token=request.headers.get("x-zf-web-token"), web_session_token=session_cookie(request),
        )
        if denied is not None:
            body = dict(denied)
            return JSONResponse(body, status_code=int(body.pop("_status_code", 403)))
        ctx = resolve_ctx(project_id)
        if kind == "memory":
            result = {"sources": project_memory_sources(ctx.state_dir, ctx.project_root)}
        elif kind == "worktrees":
            from zf.web.main_bot_cleanup_preview import cleanup_preview
            result = cleanup_preview(ctx, project_id)
        elif kind in {"issue", "history"} and len(q) <= 400:
            result = _search(ctx, project_id, thread_id, kind, q.strip(), include_archived)
        else:
            raise HTTPException(400, "Invalid evidence search.")
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    return router
