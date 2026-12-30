"""Authenticated chat delivery feed, committed preview and controlled continuation."""

from __future__ import annotations

import os
import secrets

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from zf.core.events.factory import event_log_from_project
from zf.core.security.redaction import redact_text
from zf.web.main_bot_deliveries import delivery_feed
from zf.web.projections.request_util import _bearer_token, _request_json

_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_SELECTION = {"thread_id", "run_id", "event_id"}


def _operator(request: Request) -> bool:
    expected = os.environ.get("ZF_WEB_ACTION_TOKEN", "")
    supplied = request.headers.get("x-zf-web-token") or _bearer_token(request.headers.get("authorization")) or ""
    return bool(expected and secrets.compare_digest(expected.encode(), supplied.encode()))


def build_delivery_router(*, resolve_ctx, mutation_auth_error, session_cookie, web_action) -> APIRouter:
    router = APIRouter()
    path = "/api/projects/{project_id}/main-bot/deliveries"

    def authorized(request, project, action="chat-orchestrator"):
        auth = dict(authorization=request.headers.get("authorization"),
                    x_zf_web_token=request.headers.get("x-zf-web-token"), web_session_token=session_cookie(request))
        denied = mutation_auth_error(action, **auth)
        if denied is not None:
            raise HTTPException(int(denied.get("_status_code", 403)), "当前账户未获此项目授权。")
        if action == "candidate-continue" and (not _operator(request) or not web_action):
            raise HTTPException(403, "检查接续资格需要操作员令牌。")
        return resolve_ctx(project), auth

    def read(ctx, project, request, thread, run="", *, detail_thread=""):
        log = event_log_from_project(ctx.state_dir, config=ctx.config)
        try:
            return delivery_feed(ctx, log, project, thread=thread, selected_run=run,
                                 detail_thread=detail_thread, operator=bool(web_action and _operator(request)))
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "原始交付记录缺失或冲突。") from exc

    @router.get(path)
    def deliveries(project_id: str, request: Request, thread_id: str = "", detail_thread_id: str = ""):
        ctx, _ = authorized(request, project_id)
        feed, _ = read(ctx, project_id, request, thread_id, detail_thread=detail_thread_id)
        return JSONResponse(feed, headers=_HEADERS)

    def selection(ctx, project, request, body, fields):
        if set(body) != _SELECTION | fields or not all(
            isinstance(v, str) and 0 < len(v) <= 512 for k, v in body.items() if k != "confirmed"
        ):
            raise HTTPException(400, "请指定完整的原始交付记录。")
        feed, bundle = read(ctx, project, request, body["thread_id"], body["run_id"])
        if len(feed["items"]) != 1 or feed["items"][0]["event_id"] != body["event_id"]:
            raise HTTPException(409, "交付记录已变更或不属于当前对话。")
        return feed["items"][0], bundle

    @router.post(path + "/preview")
    async def preview(project_id: str, request: Request):
        ctx, _ = authorized(request, project_id)
        body = await _request_json(request)
        item, bundle = await run_in_threadpool(selection, ctx, project_id, request, body, {"commit", "digest"})
        if not item["verified"] or not bundle:
            raise HTTPException(409, item["preview"]["reason"] or item["reason"] or "已验版本不可用。")
        if any(body[key] != bundle[key] for key in ("commit", "digest")):
            raise HTTPException(409, "候选版本或文件清单已变更。")
        return JSONResponse(bundle, headers=_HEADERS)

    @router.post(path + "/continue")
    async def continue_candidate(project_id: str, request: Request):
        ctx, auth = authorized(request, project_id, "candidate-continue")
        body = await _request_json(request)
        applying = body.get("confirmed") is True
        fields = {"candidate_event_id"} | ({"confirmed", "reviewed_digest"} if applying else set())
        item, _ = await run_in_threadpool(selection, ctx, project_id, request, body, fields)
        if (not item["candidate_event_id"] or item["candidate_event_id"] != body["candidate_event_id"]
                or not item["can_continue"]):
            raise HTTPException(409, "当前记录没有可供检查的冻结候选。")
        payload = {"source_run_id": item["run_id"], "candidate_event_id": item["candidate_event_id"]}
        if applying:
            payload.update(reviewed_digest=body["reviewed_digest"], approval_ref="web:confirmed:" + item["id"])
        else:
            payload.update(dry_run=True)
        result = await run_in_threadpool(
            web_action, ctx.state_dir, "candidate-continue", payload=payload, **auth, config=ctx.config,
            project_root=ctx.project_root, project_id=project_id,
        )
        if not result.get("ok"):
            raise HTTPException(result.get("_status_code", 409), redact_text(str(result.get("reason") or "接续被拒绝。"))[:400])
        if not applying:
            manifest = result["manifest"]
            return JSONResponse({
                "status": "preview", "reviewed_digest": manifest["manifest_digest"],
                "commit": manifest["candidate_head_commit"],
                "task_ids": [proof["task_id"] for proof in manifest["task_proofs"]],
            }, headers=_HEADERS)
        return JSONResponse({
            "status": result["status"], "run_id": result["workflow_run_id"], "event_id": result["event_id"],
        }, headers=_HEADERS)

    return router
