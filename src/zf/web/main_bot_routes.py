"""Main Bot (ZF-SPEC-008) HTTP API router: attention overview, unlimited threads,
FTS5 search, real /compact & /clear, queue edit leases, checkpoints/rewind,
workspace diff/files, MEMORY.md, zero-transcript secrets, and safe HTML preview.
"""

from __future__ import annotations

from asyncio import get_running_loop
import os
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.core.security.redaction import redact_obj
from zf.web.chat_checkout import CheckoutError, checkout_catalog, resolve_checkout, select_branch
from zf.integrations.controller.access import request_authority
from zf.web.main_bot_permissions import install_permissions
from zf.web.main_bot_skills import skill_catalog
from zf.web.main_bot_workers import dispatch_worker_followup, main_bot_activities
from zf.web.agent_turn_store import AgentTurnNotFound, AgentTurnStore
from zf.web.main_bot_checkpoints import (
    capture_turn_checkpoint,
    list_thread_checkpoints,
    list_workspace_files,
    read_workspace_file,
    rewind_to_checkpoint,
    workspace_git_diff,
)
from zf.web.main_bot_memory import (
    MainBotMemoryStore,
    SecretVaultHelper,
    git_push_hook_digest,
    sanitize_inline_html_prologue,
)
from zf.web.main_bot_runtime import (
    TOOL_APPROVAL_BROKER,
    build_turn_diagnostics,
    lease_queued_item,
    provider_model_catalog,
    reorder_queued_items,
    update_queued_item,
)
from zf.web.main_bot_threads import (
    MainBotThreadMetaStore,
    derive_thread_bucket,
    execute_thread_clear,
    execute_thread_compact,
    overview_task_attention,
)
from zf.web.projections.request_util import _request_json

_BUILTIN_SLASH_COMMANDS: tuple[dict[str, Any], ...] = (
    {"name": "/plan", "kind": "builtin", "description": "Switch to Plan / read-only analysis mode"},
    {"name": "/compact", "kind": "builtin", "description": "Summarize history & reset provider context window"},
    {"name": "/clear", "kind": "builtin", "description": "Clear conversation context and keep visible history and pinned goals"},
    {"name": "/btw", "kind": "builtin", "description": "Ask a side question in Right Panel without polluting context"},
    {"name": "/goal", "kind": "builtin", "description": "Set or clear an autonomous objective banner for this thread"},
    {"name": "/model", "kind": "builtin", "description": "Switch provider model or reasoning effort"},
    {"name": "/handoff", "kind": "builtin", "description": "Hand off structured context to another provider or workflow"},
    {"name": "/action", "kind": "builtin", "description": "Invoke a deterministic kernel controlled action"},
)


def build_main_bot_router(
    *,
    resolve_ctx: Callable[[str], Any],
    mutation_auth_error: Callable[..., dict | None],
    session_cookie: Callable[[Request], str | None],
    default_project_id: str = "",
    web_action: Callable[..., dict[str, Any]] | None = None,
    dispatch_queue: Callable[[Any, dict[str, Any]], dict[str, Any] | None] | None = None,
) -> APIRouter:
    from zf.web.main_bot_delivery_routes import build_delivery_router
    from zf.web.main_bot_evidence import build_project_evidence_router
    from zf.web.main_bot_operations import build_operations_router
    from zf.web.main_bot_browser import build_browser_router
    from zf.web.main_bot_team import build_team_router, team_parents
    from zf.web.main_bot_page_review import build_page_review_router
    from zf.web.main_bot_recovery import build_recovery_router
    from zf.web.main_bot_review_routes import build_main_bot_review_router
    from zf.web.main_bot_service_routes import build_main_bot_service_router
    from zf.web.main_bot_receipts import bind_receipt, build_receipt_router

    router = APIRouter()
    router.include_router(build_browser_router(
        resolve_ctx=resolve_ctx, mutation_auth_error=mutation_auth_error, session_cookie=session_cookie,
    ))
    router.include_router(build_team_router(
        resolve_ctx=resolve_ctx, mutation_auth_error=mutation_auth_error, session_cookie=session_cookie,
        web_action=web_action,
    ))
    router.include_router(build_delivery_router(
        resolve_ctx=resolve_ctx, mutation_auth_error=mutation_auth_error, session_cookie=session_cookie,
        web_action=web_action,
    ))
    router.include_router(build_project_evidence_router(
        resolve_ctx=resolve_ctx, mutation_auth_error=mutation_auth_error, session_cookie=session_cookie,
    ))
    router.include_router(build_receipt_router(
        resolve_ctx=resolve_ctx, mutation_auth_error=mutation_auth_error, session_cookie=session_cookie,
    ))
    for build_router in (build_operations_router, build_main_bot_review_router, build_main_bot_service_router, build_page_review_router):
        router.include_router(build_router(
            resolve_ctx=resolve_ctx, mutation_auth_error=mutation_auth_error, session_cookie=session_cookie,
        ))

    router.include_router(build_recovery_router(
        resolve_ctx=resolve_ctx, mutation_auth_error=mutation_auth_error, session_cookie=session_cookie,
    ))

    def alias_project_id(project_id: str) -> str:
        """Return peer project_id alias ('default' <-> default_project_id) if distinct."""
        pid = str(project_id or "").strip()
        if not default_project_id or default_project_id == "default":
            return ""
        if pid == default_project_id:
            return "default"
        if pid == "default":
            return default_project_id
        return ""

    def auth(action: str, request: Request, authorization: str | None, token: str | None) -> JSONResponse | None:
        error = mutation_auth_error(
            action,
            authorization=authorization,
            x_zf_web_token=token,
            web_session_token=session_cookie(request),
        )
        if error is None:
            return None
        body = dict(error)
        return JSONResponse(body, status_code=int(body.pop("_status_code", 403)))

    install_permissions(router, resolve_ctx, auth)

    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id}/revoke-directories")
    def revoke_directories(project_id: str, thread_id: str, request: Request,
                           authorization: str | None = Header(None), x_zf_web_token: str | None = Header(None)):
        denied = auth("main-bot-revoke-directories", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        return {"revoked": TOOL_APPROVAL_BROKER.revoke_directories(resolve_ctx(project_id).state_dir, thread_id)}

    def emit(ctx: Any, event_type: str, payload: dict[str, Any]) -> None:
        EventWriter(event_log_from_project(ctx.state_dir, config=ctx.config)).emit(
            event_type, actor="web", payload=redact_obj(payload),
        )

    def checkout_path(root: Path, checkout_id: str) -> Path:
        try:
            return resolve_checkout(root, checkout_id)
        except CheckoutError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/api/projects/{project_id}/main-bot/checkouts")
    def get_checkouts(project_id: str, checkout_id: str = "") -> dict:
        root = resolve_ctx(project_id).project_root
        try:
            resolve_checkout(root, checkout_id)
            return checkout_catalog(root)
        except CheckoutError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/api/projects/{project_id}/main-bot/checkouts")
    async def choose_checkout(
        project_id: str, request: Request, authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        body = await _request_json(request)
        try:
            selected = await run_in_threadpool(
                select_branch, ctx.project_root, ctx.state_dir, source=str(body.get("source") or ""),
                branch=str(body.get("branch") or ""), create=body.get("create") is True,
            )
            emit(ctx, "web.action.completed", {
                "action": "chat-select-branch", "project_id": project_id, "checkout_id": selected,
                "branch": str(body.get("branch") or ""), "created_branch": body.get("create") is True,
            })
            return JSONResponse({"selected_id": selected, **await run_in_threadpool(checkout_catalog, ctx.project_root)})
        except CheckoutError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/api/projects/{project_id}/main-bot/worker-reports/{report_id}/follow-ups")
    async def worker_followup(
        project_id: str, report_id: str, request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        if web_action is None:
            raise HTTPException(503, "Web actions are unavailable.")
        ctx = resolve_ctx(project_id)

        def tracked_action(state, action, **kwargs):
            # Bind the exact, already validated action passed to the existing idempotency journal.
            fields = kwargs["payload"]
            bind_receipt(request, state, project_id, "worker-followup", kwargs["x_idempotency_key"],
                         fields, thread=fields["thread_key"])
            return web_action(state, action, **kwargs)

        result = await run_in_threadpool(
            dispatch_worker_followup, ctx, project_id, report_id,
            await _request_json(request), web_action=tracked_action, authorization=authorization,
            token=x_zf_web_token, session=session_cookie(request),
        )
        return JSONResponse(result, status_code=result.pop("_status_code", 200))

    @router.get("/api/projects/{project_id}/main-bot/overview")
    def overview(project_id: str, include_archived: bool = False, include_needs_you: bool = True) -> JSONResponse:
        ctx = resolve_ctx(project_id)
        meta_store = MainBotThreadMetaStore(ctx.state_dir)
        default_tid = f"kanban:{project_id}"
        conversation_id = meta_store.conversation_for_thread(project_id, default_tid)
        meta_store.ensure_thread(
            project_id=project_id,
            conversation_id=conversation_id,
            thread_id=default_tid,
            title="Agent",
            scope_kind="project",
        )
        threads = meta_store.list_threads(
            project_id=project_id,
            conversation_id=conversation_id,
            include_archived=True,
        )
        turns_store = AgentTurnStore(ctx.state_dir)
        heads: dict[str, dict[str, Any]] = {}

        def recent_turns(pid: str, conv: str) -> list[dict[str, Any]]:
            rows = turns_store.list_turns(project_id=pid, conversation_id=conv, limit=240, visible_only=True)
            if len(rows) == 240:
                heads.update(meta_store.visible_turn_heads(pid, conv))
            return rows

        all_turns = recent_turns(project_id, conversation_id)
        all_interactions = turns_store.list_interactions(project_id=project_id, conversation_id=conversation_id, limit=200)
        peer_pid = alias_project_id(project_id)
        additional_scopes = []
        if conversation_id != f"kanban-agent:{project_id}":
            additional_scopes.append((project_id, f"kanban-agent:{project_id}"))
        if peer_pid:
            additional_scopes.append((peer_pid, f"kanban-agent:{peer_pid}"))
        for other_pid, other_conv in additional_scopes:
            peer_placeholder = f"kanban:{other_pid}"
            seen_tids = {str(t.get("thread_id") or "") for t in threads}
            for peer_thread in meta_store.list_threads(
                project_id=other_pid,
                conversation_id=other_conv,
                include_archived=True,
            ):
                ptid = str(peer_thread.get("thread_id") or "")
                if ptid and ptid != peer_placeholder and ptid not in seen_tids:
                    threads.append(peer_thread)
                    seen_tids.add(ptid)
            seen_turn_ids = {str(t.get("turn_id") or "") for t in all_turns}
            for pt in recent_turns(other_pid, other_conv):
                if str(pt.get("turn_id") or "") not in seen_turn_ids:
                    all_turns.append(pt)
            seen_inter_ids = {str(i.get("interaction_id") or "") for i in all_interactions}
            for pi in turns_store.list_interactions(project_id=other_pid, conversation_id=other_conv, limit=200):
                if str(pi.get("interaction_id") or "") not in seen_inter_ids:
                    all_interactions.append(pi)

        team_links = team_parents(ctx.state_dir, project_id)
        if peer_pid:
            team_links.update(team_parents(ctx.state_dir, peer_pid))
        from zf.web.main_bot_compare import group_parents

        parents = set(team_links.values()) | group_parents(ctx.state_dir, project_id)
        team_pending: dict[str, list[dict]] = {}
        turns_by_thread: dict[str, list[dict[str, Any]]] = {}
        for t in all_turns:
            turns_by_thread.setdefault(str(t.get("thread_id") or ""), []).append(t)
        pending_by_turn: dict[str, list[dict[str, Any]]] = {}
        for inter in all_interactions:
            if str(inter.get("status") or "") == "pending":
                if parent := team_links.get(inter["turn_id"]):
                    team_pending.setdefault(parent, []).append(inter)
                else:
                    pending_by_turn.setdefault(str(inter.get("turn_id") or ""), []).append(inter)

        # Read ledger once for pending kernel proposals/plans + passive child activity.
        try:
            from zf.runtime.kanban_plan_requests import pending_kanban_plan_requests
            from zf.runtime.kanban_proposals import pending_kanban_proposals

            events = list(event_log_from_project(ctx.state_dir, config=ctx.config).read_all_readonly())
            pending_proposals = pending_kanban_proposals(events)
            pending_plans = pending_kanban_plan_requests(events)
        except Exception:
            events = []
            pending_proposals = []
            pending_plans = []

        proposals_by_thread: dict[str, list[dict[str, Any]]] = {}
        for prop in pending_proposals:
            prop_tid = str(prop.get("thread_key") or "").strip() or default_tid
            proposals_by_thread.setdefault(prop_tid, []).append(prop)
        plans_by_thread: dict[str, list[dict[str, Any]]] = {}
        for plan in pending_plans:
            plan_tid = str(plan.get("thread_key") or plan.get("thread_id") or "").strip() or default_tid
            plans_by_thread.setdefault(plan_tid, []).append(plan)

        enriched: list[dict[str, Any]] = []
        counts = {"needs_you": 0, "attention": 0, "working": 0, "pinned": 0, "active": 0, "settled": 0, "archived": 0}
        for meta in threads:
            if meta.get("scope_kind") in {"subagent", "side_chat"}:
                continue
            if not include_archived and meta.get("archived"):
                counts["archived"] += 1
                continue
            tid = meta["thread_id"]
            t_turns = turns_by_thread.get(tid, [])
            t_pending: list[dict[str, Any]] = list(team_pending.get(tid, []))
            seen_proposal_events: set[str] = set()
            seen_plan_events: set[str] = set()
            for turn in t_turns:
                for inter in pending_by_turn.get(str(turn.get("turn_id") or ""), []):
                    t_pending.append(inter)
                    inter_req = inter.get("request") or {}
                    peid = str(inter_req.get("proposal_event_id") or "").strip()
                    if peid:
                        seen_proposal_events.add(peid)
                    reid = str(inter_req.get("request_event_id") or "").strip()
                    if reid:
                        seen_plan_events.add(reid)
            for prop in proposals_by_thread.get(tid, []):
                peid = str(prop.get("proposal_event_id") or "").strip()
                if peid and peid in seen_proposal_events:
                    continue
                t_pending.append(prop)
            for plan in plans_by_thread.get(tid, []):
                reid = str(plan.get("request_event_id") or "").strip()
                if reid and reid in seen_plan_events:
                    continue
                t_pending.append(plan)
            # AgentTurnStore returns the newest turn first.
            latest = heads.get(tid) or (t_turns[0] if t_turns else {})
            bucket, priority = derive_thread_bucket(meta=meta, latest=latest, pending_interactions=t_pending)
            counts[bucket] = counts.get(bucket, 0) + 1
            from zf.runtime.control_actions_workbench import get_l1_thread_lock

            l1_lock = get_l1_thread_lock(ctx.state_dir, tid)
            enriched.append({
                **meta,
                "bucket": bucket,
                "priority": priority,
                "turn_count": latest.get("turn_count", len(t_turns)),
                "latest_turn_id": str(latest.get("turn_id") or ""),
                "pending_count": len(t_pending),
                "has_team": tid in parents,
                "latest_state": str(latest.get("state") or "idle"),
                "latest_backend": str(latest.get("backend") or ""),
                "latest_updated_at": str(latest.get("updated_at") or meta.get("updated_at") or ""),
                "l1_read_only_lock": l1_lock,
            })
        enriched.sort(key=lambda item: (item["priority"], item["pin_order"], item["latest_updated_at"]))

        child_items = main_bot_activities(ctx, project_id, events, all_turns)

        from zf.web.claude_sdk_headless import sdk_available as claude_sdk_available
        from zf.web.codex_app_server_pool import CODEX_APP_SERVER_POOL, codex_pool_enabled

        claude_driver_env = str(os.environ.get("ZF_KANBAN_AGENT_CLAUDE_DRIVER", "auto")).strip().lower()
        claude_uses_sdk = claude_driver_env != "cli" and claude_sdk_available()
        provider_drivers = {
            "codex-headless": {
                "effective_driver": "codex_app_server_pool" if codex_pool_enabled(["codex"]) else "codex_app_server",
                "pool": CODEX_APP_SERVER_POOL.stats(),
            },
            "claude-headless": {
                "effective_driver": "claude_agent_sdk" if claude_uses_sdk else "cli_stream_json",
                "sdk_installed": claude_sdk_available(),
                "fallback_reason": "" if claude_uses_sdk else ("explicit cli driver" if claude_driver_env == "cli" else "claude_agent_sdk not installed"),
            },
            "antigravity-headless": {"effective_driver": "acp"},
            "dsh-headless": {"effective_driver": "acp"},
            "qoder-headless": {"effective_driver": "acp"},
        }

        return JSONResponse({
            "schema_version": "main-bot-overview.v1",
            "thread_permissions": request_authority.get() is True,
            "project_id": project_id,
            "conversation_id": conversation_id,
            "default_thread_id": default_tid,
            "browser_enabled": bool(getattr(getattr(ctx.config, "browser", None), "enabled", False)),
            "counts": counts,
            "threads": enriched,
            **({"l3_needs_you": overview_task_attention(ctx.state_dir)} if include_needs_you else {}),
            "child_activities": child_items,
            "pending_plan_requests": pending_plans[:20],
            "provider_drivers": provider_drivers,
            "git_hooks": git_push_hook_digest(ctx.project_root),
        })

    @router.post("/api/projects/{project_id}/main-bot/threads")
    async def create_thread(
        project_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        scope_kind = str(payload.get("scope_kind") or "project").strip()
        if scope_kind not in {"project", "task", "issue", "scratch", "side_chat"}:
            raise HTTPException(400, f"unsupported scope_kind: {scope_kind}")
        tid = str(payload.get("thread_id") or f"mb-{uuid.uuid4().hex[:12]}").strip()
        title = str(payload.get("title") or ("Side chat" if scope_kind == "side_chat" else ("Scratch" if scope_kind == "scratch" else "New chat"))).strip()
        conversation_id = str(payload.get("conversation_id") or f"kanban-agent:{project_id}")
        item = MainBotThreadMetaStore(ctx.state_dir).ensure_thread(
            project_id=project_id,
            conversation_id=conversation_id,
            thread_id=tid,
            title=title,
            scope_kind=scope_kind,
            linked_issue=payload.get("linked_issue") if isinstance(payload.get("linked_issue"), dict) else None,
        )
        return JSONResponse({"ok": True, "thread": item}, status_code=201)

    @router.patch("/api/projects/{project_id}/main-bot/threads/{thread_id}")
    async def patch_thread(
        project_id: str,
        thread_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        conversation_id = str(payload.get("conversation_id") or
                              MainBotThreadMetaStore(ctx.state_dir).conversation_for_thread(project_id, thread_id))
        # Support scratch promotion (`promote: true`) -> scope_kind='project'.
        patch = dict(payload)
        if patch.pop("promote", False):
            patch["scope_kind"] = "project"
        from zf.web.main_bot_threads import IssueLinkChanged
        try:
            updated = MainBotThreadMetaStore(ctx.state_dir).update_thread(
                project_id=project_id,
                conversation_id=conversation_id,
                thread_id=thread_id,
                patch=patch,
            )
        except IssueLinkChanged as exc:
            raise HTTPException(status_code=409, detail="Thread link changed. Refresh before replacing.") from exc
        return JSONResponse({"ok": True, "thread": updated})

    @router.get("/api/projects/{project_id}/main-bot/search")
    def search_messages(
        project_id: str,
        q: str = "",
        thread_id: str = "",
        limit: int = 30,
    ) -> JSONResponse:
        ctx = resolve_ctx(project_id)
        meta = MainBotThreadMetaStore(ctx.state_dir)
        items = meta.search_threads(
            project_id=project_id,
            query=q,
            thread_id=thread_id,
            limit=limit,
        )
        peer_pid = alias_project_id(project_id)
        if peer_pid and len(items) < limit:
            seen = {(i.get("message_id"), i.get("thread_id")) for i in items}
            for item in meta.search_threads(
                project_id=peer_pid,
                query=q,
                thread_id=thread_id,
                limit=limit,
            ):
                key = (item.get("message_id"), item.get("thread_id"))
                if key not in seen:
                    items.append(item)
                    seen.add(key)
                    if len(items) >= limit:
                        break
        return JSONResponse({"query": q, "items": items, "engine": "sqlite_fts5"})

    @router.get("/api/projects/{project_id}/main-bot/providers")
    def chat_providers(project_id: str) -> JSONResponse:
        from zf.core.config.provider_registry import canonical_headless_backend_id, target_headless_backends
        from zf.web.main_bot_providers import providers

        config = resolve_ctx(project_id).config
        # Project init binds the primary to the orchestrator, even in mixed teams.
        primary = canonical_headless_backend_id(config.orchestrator.backend) if config else ""
        return JSONResponse({
            "default_backend": primary if primary in target_headless_backends() else "",
            "providers": providers(),
        }, headers={"Cache-Control": "no-store"})

    @router.get("/api/projects/{project_id}/main-bot/model-catalog")
    def cached_model_catalog(
        project_id: str, request: Request, backend: str = "codex-headless",
        thread_key: str = "", task_id: str = "", refresh: bool = False,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        from zf.integrations.controller.binding import ManagedDenied
        from zf.integrations.controller.model_catalog import ModelAccessError

        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        try:
            catalog = provider_model_catalog(
                ctx.project_root, backend=backend, state_dir=ctx.state_dir,
                thread_key=thread_key, task_id=task_id, refresh=refresh,
            )
        except ModelAccessError as exc:
            return JSONResponse({"error": exc.code, "last_success": exc.last_success}, status_code=exc.status)
        except ManagedDenied:
            raise HTTPException(403, "workspace_model_access_denied") from None
        return JSONResponse(catalog, headers={"Cache-Control": "no-store"})

    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id}/compact")
    async def compact_thread(
        project_id: str,
        thread_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        conversation_id = str(payload.get("conversation_id") or
                              MainBotThreadMetaStore(ctx.state_dir).conversation_for_thread(project_id, thread_id))
        res = execute_thread_compact(
            ctx.state_dir,
            ctx.project_root,
            project_id=project_id,
            conversation_id=conversation_id,
            thread_id=thread_id,
            custom_summary=str(payload.get("summary") or ""),
            instructions=str(payload.get("instructions") or ""),
        )
        emit(ctx, "agent.session.compacted", {
            "conversation_id": conversation_id,
            "project_id": project_id,
            "thread_id": thread_id,
            "summary_id": res["summary_id"],
            "covered_count": res["covered_count"],
            "reset_backends": res["reset_backends"],
        })
        return JSONResponse(res)

    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id}/clear")
    async def clear_thread(
        project_id: str,
        thread_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        res = execute_thread_clear(ctx.state_dir, ctx.project_root, thread_id=thread_id)
        emit(ctx, "agent.session.cleared", {
            "conversation_id": MainBotThreadMetaStore(ctx.state_dir).conversation_for_thread(project_id, thread_id),
            "project_id": project_id,
            "thread_id": thread_id,
            "reset_backends": res["reset_backends"],
        })
        return JSONResponse(res)

    def wake_after_edit(ctx: Any, project_id: str, queue_id: str) -> None:
        if dispatch_queue and (source := AgentTurnStore(ctx.state_dir).queue_source(project_id, queue_id)):
            dispatch_queue(ctx, source)

    @router.post("/api/projects/{project_id}/main-bot/queue/{queue_id}/edit-lease")
    async def lease_queue_item(
        project_id: str,
        queue_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-queue", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        payload = await _request_json(request)
        ctx = resolve_ctx(project_id)
        try:
            lease = lease_queued_item(
                ctx.state_dir, project_id=project_id, queue_id=queue_id,
                owner=str(payload.get("owner") or "web"), release=payload.get("release") is True,
            )
        except KeyError:
            raise HTTPException(404, "queued item not found") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if lease["leased"] and dispatch_queue:
            # An editor can disappear without releasing. Recheck the stored item and the
            # current lease at admission, even if the source turn finished long ago.
            loop = get_running_loop()
            loop.call_later(lease["ttl_seconds"] + 0.1, loop.run_in_executor, None,
                            wake_after_edit, ctx, project_id, queue_id)
        elif not lease["leased"]:
            await run_in_threadpool(wake_after_edit, ctx, project_id, queue_id)
        return JSONResponse({"ok": True, **lease})

    @router.patch("/api/projects/{project_id}/main-bot/queue/{queue_id}")
    async def edit_queue_item(
        project_id: str,
        queue_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-queue", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        try:
            item = update_queued_item(
                ctx.state_dir, project_id=project_id, queue_id=queue_id,
                message=str(payload.get("message") or ""), owner=str(payload.get("owner") or "web"),
            )
        except KeyError:
            raise HTTPException(404, "queued item not found") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        await run_in_threadpool(wake_after_edit, ctx, project_id, queue_id)
        return JSONResponse({"ok": True, "item": item})

    @router.post("/api/projects/{project_id}/main-bot/queue/reorder")
    async def reorder_queue(
        project_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-queue", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        try:
            ordered = reorder_queued_items(
                ctx.state_dir, project_id=project_id, thread_id=str(payload.get("thread_id") or ""),
                conversation_id=str(payload.get("conversation_id") or ""), queue_ids=list(payload.get("queue_ids") or []),
            )
        except (ValueError, TypeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return JSONResponse({"ok": True, "queue_ids": ordered})

    @router.get("/api/projects/{project_id}/main-bot/turns/{turn_id}/diagnostics")
    def turn_diagnostics(project_id: str, turn_id: str) -> JSONResponse:
        ctx = resolve_ctx(project_id)
        turns = AgentTurnStore(ctx.state_dir)
        try:
            turn = turns.get(turn_id)
            if str(turn.get("project_id") or "") != project_id:
                raise AgentTurnNotFound(turn_id)
            parts = turns.replay_parts(turn_id, after_seq=0, limit=100).get("items") or []
        except AgentTurnNotFound:
            raise HTTPException(404, "turn not found") from None
        events = event_log_from_project(ctx.state_dir, config=ctx.config).read_all()
        return JSONResponse(build_turn_diagnostics(turn, parts=parts, events=events))

    @router.get("/api/projects/{project_id}/main-bot/threads/{thread_id}/checkpoints")
    def get_checkpoints(project_id: str, thread_id: str) -> JSONResponse:
        ctx = resolve_ctx(project_id)
        items = list_thread_checkpoints(ctx.state_dir, project_id=project_id, thread_id=thread_id)
        return JSONResponse({"thread_id": thread_id, "checkpoints": items})

    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id}/checkpoints")
    async def create_checkpoint(
        project_id: str,
        thread_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        checkout_id = str(payload.get("checkout_id") or "")
        chk = capture_turn_checkpoint(
            ctx.state_dir,
            checkout_path(ctx.project_root, checkout_id),
            checkout_id=checkout_id,
            project_id=project_id,
            thread_id=thread_id,
            turn_id=str(payload.get("turn_id") or f"manual-{uuid.uuid4().hex[:8]}"),
            prompt_preview=str(payload.get("prompt_preview") or "Manual checkpoint"),
        )
        if chk is None:
            raise HTTPException(409, "unable to capture git checkpoint in project root")
        return JSONResponse({"ok": True, "checkpoint": chk}, status_code=201)

    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id}/rewind/preview")
    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id}/rewind")
    async def rewind_thread(
        project_id: str,
        thread_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        preview_only = request.url.path.endswith("/preview")
        if not isinstance(payload.get("restore_files", False), bool):
            raise HTTPException(422, "restore_files must be a boolean")
        try:
            res = await run_in_threadpool(
                rewind_to_checkpoint,
                ctx.state_dir,
                ctx.project_root,
                project_id=project_id,
                thread_id=thread_id,
                checkpoint_id=str(payload.get("checkpoint_id") or ""),
                restore_files=payload.get("restore_files") is True,
                checkout_id=str(payload.get("checkout_id") or ""),
                preview_only=preview_only,
                preview_version=str(payload.get("preview_version") or ""),
            )
        except KeyError:
            raise HTTPException(404, "checkpoint not found") from None
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        if preview_only:
            return JSONResponse(res)
        emit(ctx, "agent.session.rewound", {
            "project_id": project_id,
            "thread_id": thread_id,
            "checkpoint_id": res["checkpoint_id"],
            "restore_files": res["restore_files"],
            "files_restored": res["files_restored"],
        })
        return JSONResponse(res)

    @router.get("/api/projects/{project_id}/main-bot/diff")
    def get_diff(project_id: str, base_ref: str = "", checkout_id: str = "") -> JSONResponse:
        ctx = resolve_ctx(project_id)
        try:
            rel_state = ctx.state_dir.resolve().relative_to(ctx.project_root.resolve()).as_posix().rstrip("/") + "/"
            excludes = (rel_state, ".zf/")
        except ValueError:
            excludes = (".zf/",)
        return JSONResponse(workspace_git_diff(checkout_path(ctx.project_root, checkout_id), base_ref=base_ref, exclude_prefixes=excludes))

    @router.get("/api/projects/{project_id}/main-bot/files")
    def get_files(project_id: str, q: str = "", limit: int = 80, checkout_id: str = "") -> JSONResponse:
        ctx = resolve_ctx(project_id)
        return JSONResponse({"items": list_workspace_files(
            checkout_path(ctx.project_root, checkout_id), query=q, limit=limit, state_dir=ctx.state_dir,
        )})

    @router.get("/api/projects/{project_id}/main-bot/file")
    def get_file(project_id: str, path: str = "", checkout_id: str = "") -> JSONResponse:
        ctx = resolve_ctx(project_id)
        try:
            return JSONResponse(read_workspace_file(
                checkout_path(ctx.project_root, checkout_id), path, state_dir=ctx.state_dir,
            ))
        except FileNotFoundError:
            raise HTTPException(404, "file not found") from None

    @router.get("/api/projects/{project_id}/main-bot/memory")
    def get_memory(project_id: str) -> JSONResponse:
        ctx = resolve_ctx(project_id)
        return JSONResponse(MainBotMemoryStore(ctx.state_dir).read())

    @router.put("/api/projects/{project_id}/main-bot/memory")
    async def put_memory(
        project_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        res = MainBotMemoryStore(ctx.state_dir).write(
            str(payload.get("content") or ""),
            actor=str(payload.get("actor") or "owner"),
            reason=str(payload.get("reason") or "manual_edit"),
            user_prompt_context=str(payload.get("user_prompt_context") or ""),
            enforce_zombie_guard=bool(payload.get("enforce_zombie_guard")),
        )
        return JSONResponse(res)

    @router.post("/api/projects/{project_id}/main-bot/memory/undo")
    async def undo_memory(
        project_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        try:
            res = MainBotMemoryStore(ctx.state_dir).undo(str(payload.get("entry_id") or ""))
        except KeyError:
            raise HTTPException(404, "memory history entry not found") from None
        except PermissionError as exc:
            raise HTTPException(409, str(exc)) from exc
        return JSONResponse(res)

    @router.post("/api/projects/{project_id}/main-bot/secrets")
    async def store_secret(
        project_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        try:
            res = SecretVaultHelper(ctx.state_dir).store_secret(
                name=str(payload.get("name") or "secret"),
                value=str(payload.get("value") or ""),
                thread_id=str(payload.get("thread_id") or ""),
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        # Record ONLY the opaque ref (never plaintext!) in events.jsonl.
        emit(ctx, "agent.session.secret.stored", {
            "project_id": project_id,
            "name": res["name"],
            "secret_ref": res["secret_ref"],
            "mode": res["mode"],
        })
        return JSONResponse(res, status_code=201)

    @router.get("/api/projects/{project_id}/main-bot/skills-commands")
    def skills_and_commands(project_id: str, checkout_id: str = "", provider: str = "") -> JSONResponse:
        root = checkout_path(resolve_ctx(project_id).project_root, checkout_id)
        error = ""
        try:
            skills = skill_catalog(root, provider, include_delivery=True)
        except (OSError, ValueError, RuntimeError):
            # A broken project catalog must not disable the built-in slash commands.
            skills = []
            error = "catalog_unavailable"
        return JSONResponse({
            "commands": list(_BUILTIN_SLASH_COMMANDS),
            "checkout_id": checkout_id,
            "provider": provider,
            "skills": skills,
            "skill_error": error,
        })

    @router.post("/api/projects/{project_id}/main-bot/html-preview")
    async def html_preview(
        project_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("chat-orchestrator", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        payload = await _request_json(request)
        try:
            return JSONResponse(sanitize_inline_html_prologue(
                str(payload.get("html") or ""), fixed_viewport=payload.get("viewport") == "fixed",
            ))
        except (PermissionError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc

    # --- ZF-SPEC-009: Main Bot PRD Preview / Approve & Unified Workflow Preview ---
    @router.get("/api/projects/{project_id}/main-bot/threads/{thread_id:path}/prd/preview")
    def thread_prd_preview(
        project_id: str,
        thread_id: str,
        revision: int = 1,
        digest: str = "",
    ) -> JSONResponse:
        from zf.web.main_bot_prd import MainBotPrdError, preview_main_bot_prd

        ctx = resolve_ctx(project_id)
        events = list(event_log_from_project(ctx.state_dir, config=ctx.config).read_all_readonly())
        try:
            return JSONResponse(
                preview_main_bot_prd(
                    ctx.state_dir,
                    events,
                    project_id=project_id,
                    thread_id=thread_id,
                    revision=revision,
                    digest=digest,
                    config=ctx.config,
                )
            )
        except MainBotPrdError as exc:
            raise HTTPException(exc.status_code, {"code": exc.code, "reason": str(exc)}) from exc

    @router.get("/api/projects/{project_id}/main-bot/threads/{thread_id:path}/prd")
    def thread_prd_list(project_id: str, thread_id: str) -> JSONResponse:
        from zf.web.main_bot_prd import list_thread_prds

        ctx = resolve_ctx(project_id)
        events = list(event_log_from_project(ctx.state_dir, config=ctx.config).read_all_readonly())
        return JSONResponse(
            list_thread_prds(
                ctx.state_dir,
                events,
                project_id=project_id,
                thread_id=thread_id,
                project_root=ctx.project_root,
            )
        )

    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id:path}/prd/publish")
    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id:path}/prd/approve")
    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id:path}/prd/withdraw")
    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id:path}/prd/defer")
    @router.post("/api/projects/{project_id}/main-bot/threads/{thread_id:path}/prd/rematch")
    async def thread_prd_action(
        project_id: str,
        thread_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        from zf.web.main_bot_prd import MainBotPrdError
        from zf.web.main_bot_prd_actions import apply_prd_action

        action = request.url.path.rsplit("/", 1)[-1]
        permission = "chat-orchestrator" if action in {"publish", "withdraw"} else "create-task"
        denied = auth(permission, request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        writer = EventWriter(event_log_from_project(ctx.state_dir, config=ctx.config))
        try:
            res = apply_prd_action(action, ctx, writer, project_id, thread_id, payload)
            return JSONResponse(res, status_code=201 if action == "publish" else 200)
        except MainBotPrdError as exc:
            raise HTTPException(exc.status_code, {"code": exc.code, "reason": str(exc)}) from exc

    @router.post("/api/projects/{project_id}/main-bot/workflow-preview")
    async def main_bot_workflow_preview(
        project_id: str,
        request: Request,
    ) -> JSONResponse:
        from zf.web.main_bot_workflow_preview import build_main_bot_workflow_preview

        ctx = resolve_ctx(project_id)
        payload = await _request_json(request)
        res = build_main_bot_workflow_preview(
            ctx.state_dir,
            ctx.project_root,
            ctx.config,
            project_id=project_id,
            payload=payload,
        )
        return JSONResponse(res, status_code=200 if res.get("ok") else 404)

    return router


__all__ = ["build_main_bot_router"]
