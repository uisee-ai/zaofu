"""Main Agent operations scoped to the selected conversation and project."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.web import main_bot_ci as ci
from zf.web import main_bot_handoff as team
from zf.web.projections.request_util import _request_json


def build_operations_router(*, resolve_ctx, mutation_auth_error, session_cookie) -> APIRouter:
    router = APIRouter()
    base = "/api/projects/{project_id}/main-bot"

    def respond(data, code=200):
        return JSONResponse(data, status_code=code, headers={"Cache-Control": "no-store"})

    def operate(ctx, project, thread, action, body, scope, secret):
        if action == "register":
            session, identity = team.register(ctx, scope, secret)
            return {"browser": identity}, session
        if action == "handoff":
            result = team.change_handoff(ctx, project, thread, body, team.browser_id(scope, secret))
            if body.get("action") == "view":
                return result, ""
            detail = result["history"][0]
        elif action == "ci-list":
            return {"items": ci.ci_summary(ctx.state_dir, project, thread)}, ""
        elif action == "ci-wait":
            result = ci.create_wait(ctx, project, thread, body)
            detail = {k: result[k] for k in ("id", "head", "checkout_id")}
        elif action == "analyze":
            from zf.web.main_bot_analysis import analyze
            result = analyze(ctx, project, thread, body)
            detail = {k: result[k] for k in ("version", "kind", "artifact_ref")}
        else:
            raise HTTPException(404, "Unknown operation.")
        EventWriter(event_log_from_project(ctx.state_dir, config=ctx.config)).emit(
            "web.action.completed", actor="web", payload={
                "action": "main-agent-" + action, "project_id": project, "thread_id": thread,
                "ok": True, "operation": detail,
            },
        )
        return result, ""

    @router.post(base + "/threads/{thread_id}/operations/{operation}")
    async def operations(project_id: str, thread_id: str, operation: str, request: Request):
        denied = mutation_auth_error(
            "chat-orchestrator", authorization=request.headers.get("authorization"),
            x_zf_web_token=request.headers.get("x-zf-web-token"), web_session_token=session_cookie(request),
        )
        if denied is not None:
            error = dict(denied)
            return respond(error, error.pop("_status_code", 403))
        ctx = resolve_ctx(project_id)
        if not thread_id.strip() or len(thread_id) > 256:
            raise HTTPException(422, "Invalid thread.")
        scope = team.browser_scope(ctx, request)
        name = team.cookie_name(scope)
        try:
            result, session = await run_in_threadpool(
                operate, ctx, project_id, thread_id, operation, await _request_json(request),
                scope, request.cookies.get(name, ""),
            )
        except (RuntimeError, ValueError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc
        response = respond(result)
        if session:
            response.set_cookie(name, session, httponly=True, secure=request.url.scheme == "https",
                                samesite="strict", path="/api", max_age=60 * 60 * 24 * 90)
        return response

    @router.post(base + "/ci/{wait_id}/result")
    async def callback(project_id: str, wait_id: str, request: Request):
        token = request.headers.get("x-zf-ci-token", "")
        if not token:
            raise HTTPException(403, "A check-specific CI token is required.")
        try:
            result = await run_in_threadpool(ci.receive, resolve_ctx(project_id), project_id, wait_id, token,
                                             await _request_json(request))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return respond(result, 422 if result["status"] == "needs_evidence" else 200)

    return router
