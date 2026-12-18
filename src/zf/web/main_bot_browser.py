"""Opt-in, authenticated Main Agent board checks and independent evidence replay."""

from __future__ import annotations

import base64
import json
import re
import socket
import threading
import time
from contextlib import closing
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from zf.web.agent_artifact_store import AgentArtifactStore
from zf.web.agent_runtime_db import (
    connect,
    digest_json,
    dumps,
    loads,
    transaction,
    utc_now,
)
from zf.web.browser_provider import browser_provider
from zf.web.browser_report import render_report
from zf.web.browser_runner import FILES, JOURNEY, RESET, SCENARIOS, Blocked, StartupFailure, run_check
from zf.web.chat_checkout import resolve_checkout
from zf.web.main_bot_checkpoint_git import git_output, preview_workspace_tree
from zf.web.main_bot_delivery_binding import verified_delivery
from zf.web.main_bot_handoff import browser_scope
from zf.web.main_bot_page_capture import safe_text
from zf.web.main_bot_threads import MainBotThreadMetaStore
from zf.web.projections.request_util import _request_json

def snapshot(ctx, checkout, backend, scenario=RESET):
    if not isinstance(scenario, str) or scenario not in SCENARIOS:
        raise ValueError("Unknown browser scenario")
    names = FILES
    policy = asdict(ctx.config.browser)
    if scenario == JOURNEY:
        from zf.core.config.browser import validate_journey

        if policy["runtime"] != "container":
            raise ValueError("Static journeys require a container.")
        spec = policy.get("journey")
        validate_journey(spec)
        names = (spec["entry"], *spec["assets"])
    else:
        policy.pop("journey", None)
    root = resolve_checkout(ctx.project_root, checkout)
    with preview_workspace_tree(ctx.state_dir, root) as (tree, env):
        files = {}
        for name in names:
            entry = git_output(root, "ls-tree", "-l", tree, "--", name, env=env).split()
            if len(entry) < 5 or entry[0] not in ("100644", "100755") or int(entry[3]) > 128_000:
                raise ValueError(
                    f"Missing, unsafe or oversized local file: {name}" if scenario == JOURNEY else
                    "Select a static issue-board checkout with index.html, board.mjs and model.mjs."
                )
            content = git_output(root, "cat-file", "blob", entry[2], env=env)
            if safe_text(content) == "[redacted]":
                raise ValueError("Potentially sensitive page. Use a synthetic test board.")
            source = content.encode()
            if len(source) < int(entry[3]):
                source += b"\n"
            files[name] = base64.b64encode(source).decode()
        binding = {
            "checkout_id": checkout,
            "backend": backend,
            "head": git_output(root, "rev-parse", "HEAD"),
            "tree": tree,
            "source": digest_json(files),
            "scenario": scenario,
            "node": socket.gethostname(),
            "policy": policy,
        }
        return binding, files


def _install(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS main_bot_browser (
        id TEXT PRIMARY KEY, scope TEXT NOT NULL, digest TEXT NOT NULL,
        status TEXT NOT NULL, expires REAL NOT NULL, detail TEXT NOT NULL, proof TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS board_scope ON main_bot_browser(scope)")


def _summary(row):
    return {**loads(row["detail"], {}), "id": row["id"], "status": row["status"]}


def _check(policy, files, backend, deadline, cancelled, result, progress=None):
    scenario = result.get("binding", {}).get("scenario", RESET)

    def attempt(engine, mode, provider=None):
        row = {"scenario": scenario, "engine": engine, "mode": mode, "status": "blocked"}
        result["attempts"].append(row)
        start = time.monotonic()
        try:
            if progress:
                progress(mode, 0)
            run_check(policy, engine, files, deadline, cancelled, row, provider, progress)
        except Blocked as exc:
            row.update(
                status="failed" if any(not s["ok"] for s in row.get("steps", [])) else "blocked",
                reason=str(exc),
            )
            raise
        finally:
            row["duration_ms"] = round(1000 * (time.monotonic() - start))

    try:
        attempt(policy.engine, "model", browser_provider(backend, result["calls"], policy.max_steps, scenario))
    except StartupFailure:
        if result["calls"] or result["attempts"][0].get("steps") or cancelled():
            raise
        attempt(policy.fallback, "fallback")
    attempt("playwright", "independent")


def _matches_delivery(ctx, detail):
    old = detail["binding"]
    current, _ = snapshot(ctx, detail["checkout_id"], detail["backend"], old["scenario"])
    if "delivery" in old:
        try:
            cwd = resolve_checkout(ctx.project_root, detail["checkout_id"])
            current["delivery"] = verified_delivery(
                ctx, detail["project"], detail["parent"], old["delivery"], cwd, snapshot=current,
            )
        except (OSError, ValueError, RuntimeError):
            return False
    return old == current


def _execute(ctx, project, ident, detail, files):
    state = ctx.state_dir
    config = ctx.config.browser
    deadline = time.monotonic() + config.timeout_seconds
    receipt = {**detail, "id": ident, "calls": [], "attempts": []}
    status = "blocked"

    def cancelled():
        with closing(connect(state)) as conn:
            row = conn.execute("SELECT status FROM main_bot_browser WHERE id=?", (ident,)).fetchone()
            return not row or row[0] != "running"

    def progress(mode, completed):
        view = {**detail, "progress": {"mode": mode, "completed": completed}}
        with transaction(state) as conn:
            updated = conn.execute(
                "UPDATE main_bot_browser SET detail=? WHERE id=? AND status='running'", (dumps(view), ident)
            )
            if not updated.rowcount:
                raise Blocked("Cancelled or expired")

    try:
        _check(config, files, detail["backend"], deadline, cancelled, receipt, progress)
        status = "fallback" if len(receipt["attempts"]) == 3 else "passed"
        if not _matches_delivery(ctx, detail):
            status = "stale"
    except Blocked as exc:
        receipt["reason"] = str(exc)
        if any(row["status"] == "failed" for row in receipt["attempts"]):
            status = "failed"
    except Exception as exc:
        receipt["reason"] = "Browser infrastructure error: " + type(exc).__name__
    if cancelled():
        status = "cancelled"
    receipt.update(status=status, finished=utc_now())
    proof = ""
    try:
        record, _ = AgentArtifactStore(state).capture_bytes(
            project_id=project,
            logical_name=f"browser/{ident}.json",
            media_type="application/json",
            producer={"agent_id": "browser-check"},
            lineage={"run_id": ident, "tree": detail["binding"]["tree"]},
            data=dumps(receipt).encode(),
        )
        proof = record["version_id"]
    except Exception:
        status = "unverified"
    with transaction(state) as conn:
        conn.execute(
            """UPDATE main_bot_browser SET status=CASE WHEN status='stopping'
                        THEN 'cancelled' ELSE ? END,proof=?,detail=? WHERE id=? AND status IN ('running','stopping')""",
            (status, proof, dumps(detail), ident),
        )


def _load(ctx, project, row):
    meta = _summary(row)
    if not row["proof"]:
        return meta
    try:
        item, data = AgentArtifactStore(ctx.state_dir).read(
            row["proof"], principal="browser-check", project_id=project
        )
        receipt = json.loads(data)
        if any(receipt.get(k) != value for k, value in meta.items() if k != "status" or meta["status"] != "cancelled"):
            raise ValueError("Receipt binding mismatch")
    except Exception:
        return {**meta, "status": "unverified"}
    try:
        stale = (
            not getattr(ctx.config, "browser", None)
            or not _matches_delivery(ctx, meta)
        )
    except (OSError, ValueError, RuntimeError):
        stale = True
    return {**receipt, **meta, "stale": stale, "digest": item["digest"]}


def operate(ctx, project, parent, subject, body):
    policy = getattr(ctx.config, "browser", None)
    action = body.get("action")
    enabled = bool(policy and policy.enabled)
    if not enabled and action not in ("read", "stop", "report"):
        if action == "list":
            return {"enabled": False}
        raise ValueError("Browser checks are disabled")
    state = ctx.state_dir
    if not any(
        item["thread_id"] == parent and item["scope_kind"] in {"project", "issue", "task"}
        for item in MainBotThreadMetaStore(state).list_threads(
            project_id=project, conversation_id=f"kanban-agent:{project}", include_archived=False
        )
    ):
        raise ValueError("Select an open parent conversation.")
    if not isinstance(action, str):
        raise ValueError("Invalid browser action")
    scope = digest_json([project, parent, subject])
    with transaction(state) as conn:
        _install(conn)
        conn.execute(
            """UPDATE main_bot_browser SET status='interrupted' WHERE scope=? AND
                        expires<? AND status IN ('running','stopping')""",
            (scope, time.time()),
        )
        rows = conn.execute(
            "SELECT * FROM main_bot_browser WHERE scope=? ORDER BY rowid DESC LIMIT 12", (scope,)
        ).fetchall()
        if action == "list":
            return {"enabled": True, "runs": [_summary(r) for r in rows], "policy": asdict(policy)}
        if action in ("read", "stop", "report"):
            row = conn.execute(
                "SELECT * FROM main_bot_browser WHERE scope=? AND id=?", (scope, str(body.get("id", "")))
            ).fetchone()
            if not row:
                raise ValueError("Unknown browser check")
            if action == "stop":
                conn.execute(
                    "UPDATE main_bot_browser SET status='stopping' WHERE id=? AND status='running'",
                    (row["id"],),
                )
                return {"ok": True}
    if action in ("read", "report"):
        receipt = _load(ctx, project, row)
        if action == "report":
            if not receipt.get("digest"):
                raise ValueError("A verified receipt is required for export")
            return {"html": render_report(receipt)}
        return receipt
    checkout = body.get("checkout_id")
    if not isinstance(checkout, str) or not checkout:
        raise ValueError("Choose a checkout")
    backend = body.get("backend")
    if not isinstance(backend, str):
        raise ValueError("Choose a supported provider")
    key = body.get("request_id", "")
    if not isinstance(key, str):
        raise ValueError("Invalid request ID")
    signature = digest_json(body)
    ident = digest_json([scope, key]).split(":")[1]
    if action == "start":
        if body.get("confirmed") is not True or not re.fullmatch(r"[a-zA-Z0-9-]{8,80}", key):
            raise ValueError("Explicit confirmation and request ID required")
        with closing(connect(state)) as conn:
            old = conn.execute("SELECT * FROM main_bot_browser WHERE id=?", (ident,)).fetchone()
            if old:
                if old["digest"] != signature:
                    raise ValueError("Request ID already used")
                return _summary(old)
    from zf.web.main_bot_providers import require_provider

    require_provider(backend, "browser")
    binding, files = snapshot(ctx, checkout, backend, body.get("scenario", RESET))
    if "delivery" in body:
        cwd = resolve_checkout(ctx.project_root, checkout)
        binding["delivery"] = verified_delivery(ctx, project, parent, body["delivery"], cwd, snapshot=binding)
    if action == "preview":
        return binding
    if action != "start" or body.get("binding") != binding:
        raise ValueError("Review the current checkout and runtime policy before starting")
    detail = {
        "project": project,
        "parent": parent,
        "checkout_id": checkout,
        "binding": binding,
        "backend": backend,
        "created": utc_now(),
    }
    with transaction(state) as conn:
        if conn.execute(
            "SELECT 1 FROM main_bot_browser WHERE scope=? AND status IN ('running','stopping')", (scope,)
        ).fetchone():
            raise ValueError("A browser check is already active in this chat")
        added = conn.execute(
            "INSERT OR IGNORE INTO main_bot_browser VALUES(?,?,?,'running',?,?, '')",
            (ident, scope, signature, time.time() + policy.timeout_seconds + 30, dumps(detail)),
        )
        if not added.rowcount:
            raise ValueError("Refresh the browser check")
    threading.Thread(target=_execute, args=(ctx, project, ident, detail, files), daemon=True).start()
    return {**detail, "id": ident, "status": "running"}


def build_browser_router(*, resolve_ctx, mutation_auth_error, session_cookie):
    router = APIRouter()

    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id}/browser")
    async def board(project_id: str, thread_id: str, request: Request):
        denied = mutation_auth_error(
            "chat-orchestrator",
            authorization=request.headers.get("authorization"),
            x_zf_web_token=request.headers.get("x-zf-web-token"),
            web_session_token=session_cookie(request),
        )
        if denied is not None:
            error = dict(denied)
            code = error.pop("_status_code", 403)
            return JSONResponse(error, code)
        ctx = resolve_ctx(project_id)
        body = await _request_json(request)
        try:
            result = await run_in_threadpool(
                operate, ctx, project_id, thread_id, browser_scope(ctx, request), body
            )
        except (OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    return router
