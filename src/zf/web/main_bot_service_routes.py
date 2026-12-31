"""Checkout service controls and the verified binding used by page annotations."""

from __future__ import annotations

import re
import subprocess
import threading
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from zf.core.config.project_context import ProjectContext
from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.runtime.checkout_service import CheckoutService, service_output
from zf.web.chat_checkout import resolve_checkout
from zf.web.main_bot_checkpoint_git import git_output, preview_workspace_tree
from zf.web.main_bot_receipts import bind_receipt
from zf.web.projections.common import _payload_hash
from zf.web.projections.request_util import (
    _complete_idempotency_key, _request_json, _reserve_idempotency_key,
)

_PATH = "/api/projects/{project_id}/main-bot/checkouts/{checkout_id}/service"
_ACTION = "chat-checkout-service"
_SERVICES: dict[tuple[Path, str], CheckoutService] = {}
_LOCK = threading.Lock()
_FAILURES = (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired)


def _checkout(ctx: ProjectContext, checkout_id: str) -> CheckoutService:
    if not checkout_id:
        raise ValueError("Select a worktree first.")
    cwd = resolve_checkout(ctx.project_root, checkout_id)

    def revision() -> tuple[str, str]:
        if resolve_checkout(ctx.project_root, checkout_id) != cwd:
            raise ValueError("Worktree changed. Select again.")
        with preview_workspace_tree(ctx.state_dir, cwd) as (tree, _):
            return git_output(cwd, "rev-parse", "HEAD"), tree

    key = (ctx.state_dir, checkout_id)
    with _LOCK:
        if key not in _SERVICES:
            _SERVICES[key] = CheckoutService(cwd, checkout_id, ctx.state_dir, revision)
        return _SERVICES[key]


def owned_service(ctx: ProjectContext, checkout_id: str, service_id: str) -> dict[str, Any]:
    """Re-resolve the branch, foreground process and HTTP listener on every use."""
    try:
        state = _checkout(ctx, checkout_id).status(ctx)
        if not state["url"] or state["service_id"] != service_id:
            raise ValueError("The service changed or is not reachable. Open it again.")
        return {key: state[key] for key in (
            "service_id", "checkout_id", "url", "head", "source_digest", "pid", "cwd",
        )}
    except _FAILURES as exc:
        raise HTTPException(409, service_output(str(exc))) from exc


def _change(ctx: ProjectContext, service: CheckoutService, body: dict) -> dict:
    if (set(body) - {"action", "digest", "service_id", "idempotency_key", "confirmed"}
            or not all(isinstance(v, str) for k, v in body.items() if k != "confirmed")
            or body.get("action") not in {"prepare", "start", "stop"}
            or (body["action"] != "stop" and body.get("confirmed") is not True)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", body.get("idempotency_key", ""))):
        raise HTTPException(422, "Expected a reviewed worktree service request.")
    key = body["idempotency_key"]
    identity = dict(key=key, action=_ACTION, payload_hash=_payload_hash({
        **body, "checkout_id": service.checkout_id,
    }))
    with service.lock:
        record = _reserve_idempotency_key(ctx.state_dir, **identity)
        if record["status"] == "replayed":
            receipt = record["response"]
            if not receipt.get("ok"):
                raise HTTPException(409, receipt.get("reason") or "Check service status before retrying.")
            # Never replay an old PID, source version, URL or log.
            state = service.status(ctx)
            if receipt["service_id"] != state["service_id"]:
                raise HTTPException(409, "Service instance changed. Refresh the worktree.")
            return state
        if record["status"] != "reserved":
            raise HTTPException(409, "Request pending or already used for another action. Refresh the worktree.")
        try:
            service.change(ctx, body["action"], body.get("digest", ""), body.get("service_id", ""))
            receipt = {"ok": True, "service_id": service.service.id if service.service else ""}
        except _FAILURES as exc:
            receipt = {"ok": False, "reason": service_output(str(exc))}
        _complete_idempotency_key(ctx.state_dir, **identity, response=receipt)
        EventWriter(event_log_from_project(ctx.state_dir, config=ctx.config)).emit(
            "web.action.completed", actor="web", payload={
                "action": _ACTION, "operation": body["action"], "ok": receipt["ok"],
                "checkout_id": service.checkout_id, "service_id": receipt.get("service_id", ""),
            },
        )
        if not receipt["ok"]:
            raise HTTPException(409, receipt["reason"])
        return service.status(ctx)


def build_main_bot_service_router(
    *, resolve_ctx: Callable[[str], ProjectContext], mutation_auth_error: Callable[..., dict | None],
    session_cookie: Callable[[Request], str | None],
) -> APIRouter:
    managed: set[CheckoutService] = set()

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            for service in managed:
                await run_in_threadpool(service.close)
            with _LOCK:
                for key, item in list(_SERVICES.items()):
                    if item in managed:
                        del _SERVICES[key]

    router = APIRouter(lifespan=lifespan)

    def handle(project_id: str, checkout_id: str, body: dict | None, request: Request) -> dict:
        ctx = resolve_ctx(project_id)
        try:
            service = _checkout(ctx, checkout_id)
            managed.add(service)
            if request.method == "GET" and request.query_params.get("summary") == "1":
                return service.summary()
            if body and body.get("action") == "start":
                bind_receipt(request, ctx.state_dir, project_id, "service-start",
                             str(body.get("idempotency_key") or ""), {**body, "checkout_id": checkout_id})
            return service.status(ctx) if body is None else _change(ctx, service, body)
        except _FAILURES as exc:
            raise HTTPException(409, service_output(str(exc))) from exc

    @router.get(_PATH)
    @router.post(_PATH)
    async def checkout_service(project_id: str, checkout_id: str, request: Request) -> JSONResponse:
        # The read includes process logs and command previews, so protect it too.
        denied = mutation_auth_error(
            "chat-orchestrator", authorization=request.headers.get("authorization"),
            x_zf_web_token=request.headers.get("x-zf-web-token"), web_session_token=session_cookie(request),
        )
        if denied is not None:
            return JSONResponse(denied, status_code=int(denied.pop("_status_code", 403)))
        body = await _request_json(request) if request.method == "POST" else None
        status = await run_in_threadpool(handle, project_id, checkout_id, body, request)
        return JSONResponse(status, headers={"Cache-Control": "no-store"})

    return router
