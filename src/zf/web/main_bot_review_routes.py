"""Thread- and checkout-scoped diff and independent regression check endpoints."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.web.chat_checkout import resolve_checkout
from zf.web.main_bot_review import review_view
from zf.web.main_bot_review_checks import run_review_check
from zf.web.projections.request_util import _request_json


def build_main_bot_review_router(
    *, resolve_ctx: Callable[[str], Any], mutation_auth_error: Callable[..., dict | None],
    session_cookie: Callable[[Request], str | None],
) -> APIRouter:
    router = APIRouter()
    path = "/api/projects/{project_id}/main-bot/threads/{thread_id}/review"

    def authorization_error(request: Request) -> JSONResponse | None:
        denied = mutation_auth_error(
            "chat-orchestrator", authorization=request.headers.get("authorization"),
            x_zf_web_token=request.headers.get("x-zf-web-token"), web_session_token=session_cookie(request),
        )
        if denied is None:
            return None
        body = dict(denied)
        return JSONResponse(body, status_code=int(body.pop("_status_code", 403)))

    @router.get(path)
    def diff(project_id: str, thread_id: str, request: Request, checkout_id: str = "",
             checkpoint_id: str = "", check_id: str = "", file_path: str = ""):
        denied = authorization_error(request)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        if not checkout_id:
            raise HTTPException(400, "Select a Git workspace first.")
        try:
            view = review_view(
                ctx.state_dir, resolve_checkout(ctx.project_root, checkout_id), project_id=project_id,
                thread_id=thread_id, checkout_id=checkout_id, checkpoint_id=checkpoint_id, check_id=check_id,
                file_path=file_path,
            )
            return JSONResponse(view, headers={"Cache-Control": "no-store"})
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post(path + "/checks")
    async def verify(project_id: str, thread_id: str, request: Request):
        denied = authorization_error(request)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        try:
            result, created = await run_in_threadpool(
                run_review_check, ctx.state_dir, ctx.project_root, project_id=project_id, thread_id=thread_id,
                body=payload,
            )
        except TimeoutError as exc:
            raise HTTPException(409, "Another independent test is still running.") from exc
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
        if created:
            EventWriter(event_log_from_project(ctx.state_dir, config=ctx.config)).emit(
                "agent.review.checked", actor="web", payload={
                    "project_id": project_id, "thread_id": thread_id, "checkout_id": payload["checkout_id"],
                    **{k: result[k] for k in ("id", "artifact_ref", "digest", "tree", "head", "status")},
                },
            )
        return {"check": result, "replayed": not created}

    return router
