"""Per-identity composer preferences. A stored mode is never an execution grant."""

from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from zf.integrations.controller.access import request_authority
from zf.integrations.controller.binding import project_binding
from zf.integrations.controller.workspace_transport import WorkspaceTransport
from zf.runtime.control_actions_workbench import get_l1_thread_lock
from zf.web.agent_runtime_db import connect, digest_json, transaction
from zf.web.chat_checkout import CheckoutError, resolve_checkout
from zf.web.cloud_sandbox import ENDPOINT, PROTOCOL
from zf.web.main_bot_handoff import browser_scope


class PermissionChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    tier: Literal["ask", "plan", "text", "full"]
    revision: str = Field(min_length=1, max_length=100)


def _eligible(root: Path, state: Path, claims: dict) -> bool:
    if os.environ.get("ZF_PROJECT_SANDBOX") != PROTOCOL:
        return False
    try:
        binding = project_binding(root)
        if not binding:
            return False
        config, credentials, ctx = binding
        if (config.hosting != "cloud" or config.workspace_id != claims["workspace_id"]
                or credentials["deployment_id"] != claims["deployment_id"]
                or credentials["generation"] != claims["generation"]
                or root != ctx.project_root or state.resolve() != ctx.state_dir.resolve()):
            return False
        data = dict(protocol=PROTOCOL, deployment_id=credentials["deployment_id"],
                    generation=credentials["generation"], policy_version=claims["policy_version"],
                    project_id=ctx.config.observability.controller.project_id)
        with WorkspaceTransport(config, credentials) as transport:
            reply = transport.request("POST", ENDPOINT + "/check", data)
        return (reply.get("eligible") is True and reply.get("workspace_id") == config.workspace_id
                and all(type(reply.get(k)) is type(v) and reply[k] == v for k, v in data.items()))
    except Exception as exc:
        if getattr(getattr(exc, "response", None), "status_code", None) == 403:
            return False
        raise HTTPException(503, "Could not verify sandbox permissions.") from None


def _thread(db, thread: str, project: str) -> str:
    row = db.execute(
        "SELECT conversation_id FROM main_bot_thread_meta WHERE thread_id=? AND project_id=? AND archived=0",
        (thread, project),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Active chat not found.")
    return row["conversation_id"]


def _saved(db, scope: str) -> tuple[str, int]:
    row = db.execute("SELECT tier, revision FROM main_bot_permission WHERE scope=?", (scope,)).fetchone()
    return (row["tier"], row["revision"]) if row else ("ask", 0)


def permission(ctx: Any, request: Request, project: str, thread: str, checkout: str,
               choice: PermissionChoice | None = None) -> dict:
    claims = request.scope.get("zf.access")
    if request_authority.get() is not True or not claims:
        raise HTTPException(403, "A verified, writable Gateway session is required.")
    subject = browser_scope(ctx, request)
    try:
        root = resolve_checkout(ctx.project_root, checkout).resolve()
    except CheckoutError:
        raise HTTPException(409, "The selected checkout changed.") from None
    with closing(connect(ctx.state_dir)) as db:
        conversation = _thread(db, thread, project)
        scope = digest_json([subject, project, conversation, thread, checkout, str(root)])
        db.execute("""CREATE TABLE IF NOT EXISTS main_bot_permission (
            scope TEXT PRIMARY KEY, tier TEXT NOT NULL CHECK(tier IN ('ask','plan','text','full')),
            revision INTEGER NOT NULL)""")
        tier, revision = _saved(db, scope)

    # Bind the optimistic revision to the verified user as well as the checkout.
    # No SQLite write lock is held during the live Controller check.
    if choice and choice.revision != digest_json([scope, revision]):
        raise HTTPException(409, "Chat permission changed. Refresh and select again.")
    wanted = choice.tier if choice else tier
    revoked = wanted == "full" and bool(
        get_l1_thread_lock(ctx.state_dir, thread) or not _eligible(root, ctx.state_dir, claims)
    )
    if choice:
        if revoked:
            raise HTTPException(403, "Full Access is unavailable for this project.")
        with transaction(ctx.state_dir) as db:
            if (_thread(db, thread, project) != conversation or _saved(db, scope)[1] != revision):
                raise HTTPException(409, "Chat permission changed. Refresh and select again.")
            revision += 1
            db.execute("""INSERT INTO main_bot_permission(scope, tier, revision) VALUES(?,?,?)
                ON CONFLICT(scope) DO UPDATE SET tier=excluded.tier, revision=excluded.revision""",
                       (scope, wanted, revision))
    return {"tier": "ask" if revoked else wanted, "revision": digest_json([scope, revision]), "revoked": revoked}


def install_permissions(router: APIRouter, resolve_ctx, auth) -> None:
    @router.get("/api/projects/{project_id}/main-bot/threads/{thread_id}/permission")
    def read_permission(project_id: str, thread_id: str, request: Request, checkout_id: str = "",
                        authorization: str | None = Header(None), x_zf_web_token: str | None = Header(None)):
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        result = permission(resolve_ctx(project_id), request, project_id, thread_id, checkout_id)
        return JSONResponse(result, headers={"Cache-Control": "private, no-store"})

    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id}/permission")
    def save_permission(project_id: str, thread_id: str, request: Request, choice: PermissionChoice,
                        checkout_id: str = "", authorization: str | None = Header(None),
                        x_zf_web_token: str | None = Header(None)):
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        result = permission(resolve_ctx(project_id), request, project_id, thread_id, checkout_id, choice)
        return JSONResponse(result, headers={"Cache-Control": "private, no-store"})
