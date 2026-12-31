"""Thin HTTP adapters for the durable Kanban Agent WebChat runtime."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import threading
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.core.security.redaction import redact_obj
from zf.core.state.locks import locked_path
from zf.core.task.store import TaskStore
from zf.web.agent_artifact_store import (
    AgentArtifactAccessDenied,
    AgentArtifactConflict,
    AgentArtifactNotFound,
    AgentArtifactStore,
    validate_adoption_target,
)
from zf.web.agent_child_activity import build_child_activity_projection
from zf.web.agent_conversation_store import (
    AgentConversationStore,
    ConversationConflict,
    ConversationNotFound,
)
from zf.web.agent_profile_builder import (
    AgentProfileBuilder,
    AgentProfileConflict,
    AgentProfileNotFound,
)
from zf.web.agent_runtime_db import SCHEMA_VERSION
from zf.web.agent_session_runtime import (
    can_steer_agent_session_run,
    cancel_agent_session_run,
    run_key,
    steer_agent_session_run,
)
from zf.web.agent_tool_policy import AgentToolCatalog
from zf.web.agent_turn_store import AgentTurnConflict, AgentTurnNotFound, AgentTurnStore
from zf.web.agent_turn_contract import (
    TURN_ACTIVE_STATES,
    TURN_CLAIMABLE_STATES,
    TURN_TERMINAL_STATES,
)
from zf.web.agent_webchat_contract import build_legacy_shadow_projection, capabilities_for_surface
from zf.web.main_bot_threads import context_dividers
from zf.web.main_bot_runtime import (
    MainBotThreadMetaStore,
    QUEUE_EDIT_LEASES,
    TOOL_APPROVAL_BROKER,
    hydrate_recent_turn_parts,
    hydrate_turn_times,
    provider_model_catalog,
)
from zf.web.main_bot_threads import resolve_thread_native_sessions
from zf.web.projections.request_util import _request_json
from zf.web.main_bot_receipts import bind_receipt, reject_receipt
from zf.web.webchat_runtime import durable_webchat_enabled

_MODEL_CATALOG_LOCK = threading.BoundedSemaphore(1)


def build_webchat_router(
    *,
    resolve_ctx: Callable[[str], Any],
    mutation_auth_error: Callable[..., dict | None],
    session_cookie: Callable[[Request], str | None],
    resume_turn: Callable[[Any, dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None,
    dispatch_queue: Callable[[Any, dict[str, Any]], dict[str, Any] | None] | None = None,
) -> APIRouter:
    router = APIRouter()

    def auth(
        action: str,
        request: Request,
        authorization: str | None,
        token: str | None,
    ) -> JSONResponse | None:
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

    def services(project_id: str):
        ctx = resolve_ctx(project_id)
        return (
            ctx,
            AgentTurnStore(ctx.state_dir),
            AgentConversationStore(ctx.state_dir),
            AgentArtifactStore(ctx.state_dir, project_root=ctx.project_root),
        )

    def writer(ctx: Any) -> EventWriter:
        return EventWriter(event_log_from_project(ctx.state_dir, config=ctx.config))

    def emit(ctx: Any, event_type: str, payload: Mapping[str, Any], *, task_id: str = "") -> None:
        writer(ctx).emit(
            event_type,
            actor="web",
            task_id=task_id or None,
            payload=redact_obj(dict(payload)),
        )

    @router.get("/api/projects/{project_id}/webchat/runtime")
    def runtime(
        project_id: str,
        conversation_id: str = "",
        thread_id: str = "",
        surface: str = "kanban_agent",
        include_shadow: bool = False,
        include_context_dividers: bool = False,
        checkout_id: str = "",
    ) -> JSONResponse:
        ctx, turns, conversations, artifacts = services(project_id)
        current_profile = AgentProfileBuilder(
            ctx.state_dir, project_root=ctx.project_root,
        ).current("kanban-agent")
        recent_interactions = turns.list_interactions(
            project_id=project_id,
            conversation_id=conversation_id,
            thread_id=thread_id,
            limit=160,
        )
        pending_interactions = turns.list_interactions(
            project_id=project_id,
            conversation_id=conversation_id,
            thread_id=thread_id,
            status="pending",
            limit=500,
        )
        seen_keys = {
            (str(item.get("interaction_id") or ""), int(item.get("revision") or 0))
            for item in recent_interactions
        }
        interactions = [
            *recent_interactions,
            *[
                item for item in pending_interactions
                if (str(item.get("interaction_id") or ""), int(item.get("revision") or 0))
                not in seen_keys
            ],
        ]
        listed_turns = turns.list_turns(
            project_id=project_id,
            conversation_id=conversation_id,
            thread_id=thread_id,
            limit=160,
            visible_only=True,
        )
        hydrate_turn_times(turns, listed_turns)
        active = next((turn for turn in listed_turns
                       if turn["state"] in TURN_ACTIVE_STATES | TURN_CLAIMABLE_STATES), None)
        native_steer = bool(active and active["state"] == "running" and can_steer_agent_session_run(run_key(
            run_id=active["current_attempt_id"], thread_id=thread_id,
            project_id=project_id, conversation_id=conversation_id,
        )))
        page = conversations.list_messages(
            project_id=project_id, conversation_id=conversation_id, thread_id=thread_id, limit=500,
        ) if conversation_id and thread_id else None
        payload = {
            "schema_version": "webchat-runtime.v1",
            "rollout": {
                "mode": "durable" if durable_webchat_enabled() else "legacy",
                "store_schema": SCHEMA_VERSION,
                "rollback_env": "ZF_KANBAN_WEBCHAT_RUNTIME=legacy",
            },
            "project_id": project_id,
            "conversation_id": conversation_id,
            "thread_id": thread_id,
            "capabilities": capabilities_for_surface(surface, native_steer=native_steer),
            "turns": listed_turns,
            "turn_parts": hydrate_recent_turn_parts(turns, listed_turns),
            "checkout_id": checkout_id,
            "provider_sessions": resolve_thread_native_sessions(
                ctx.state_dir, ctx.project_root, thread_id=thread_id, checkout_id=checkout_id,
            ) if thread_id else {},
            "interactions": interactions,
            "pending_interaction_count": len(pending_interactions),
            "queue": turns.list_queue(
                project_id=project_id,
                conversation_id=conversation_id,
                thread_id=thread_id,
                include_terminal=True,
                terminal_limit=4,
            ),
            "queue_leased_ids": QUEUE_EDIT_LEASES.leased_ids(),
            "control_receipts": turns.list_control_receipts(
                project_id=project_id,
                conversation_id=conversation_id,
                thread_id=thread_id,
            ),
            "threads": conversations.list_threads(
                project_id=project_id,
                conversation_id=conversation_id,
            ) if conversation_id else [],
            "thread_meta": MainBotThreadMetaStore(ctx.state_dir).list_threads(
                project_id=project_id,
                conversation_id=conversation_id,
            ),
            "messages": page["items"] if page else [],
            "artifacts": artifacts.list_versions(
                project_id=project_id,
                conversation_id=conversation_id,
                principal="kanban-agent",
            ),
            "tool_catalog": AgentToolCatalog().projection(surface=surface),
            "agent_profile": {
                "profile_id": (current_profile or {}).get("profile_id") or "",
                "revision": (current_profile or {}).get("revision") or 0,
                "profile_digest": (current_profile or {}).get("profile_digest") or "",
                "profile": (current_profile or {}).get("profile") or {},
            },
        }
        if include_context_dividers and surface == "kanban_agent" and page:
            payload["context_dividers"] = context_dividers(
                conversations, writer(ctx).event_log, turns=listed_turns,
                project_id=project_id, conversation_id=conversation_id, thread_id=thread_id,
                since=page["next_before"] if page["has_more"] else "",
            )
        if include_shadow:
            payload["shadow"] = build_legacy_shadow_projection(
                writer(ctx).event_log.read_all(),
            )
        return JSONResponse(payload)

    @router.get("/api/projects/{project_id}/webchat/model-catalog")
    def model_catalog(
        project_id: str, request: Request, thread_key: str = "", task_id: str = "",
        backend: str = "codex-headless", refresh: bool = False, cached: bool = False,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        surface = request.query_params.get("surface", "kanban")
        action = {"kanban": "chat-orchestrator", "terminal": "terminal-session-create",
                  "channel": "channel-update-member-permission"}.get(surface)
        if action is None:
            raise HTTPException(422, "unknown model catalog surface")
        denied = auth(action, request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        from zf.core.config.provider_registry import canonical_headless_backend_id
        from zf.web.kanban_model_catalog import codex_model_catalog

        ctx = resolve_ctx(project_id)
        canonical = canonical_headless_backend_id(backend) or backend
        from zf.integrations.controller.model_catalog import ModelAccessError, web_catalog
        from zf.integrations.controller.binding import ManagedDenied
        default_client = {"codex-headless": "codex", "claude-headless": "claude-code"}.get(canonical)
        client = request.query_params.get("client", default_client)
        if client is not None:
            if client not in {"codex", "claude-code"}:
                raise HTTPException(422, "unknown model client")
            try:
                managed = web_catalog(ctx.project_root, client, state_dir=ctx.state_dir, thread_key=thread_key if surface == 'kanban' else '', task_id=task_id)
            except ModelAccessError as exc:
                return JSONResponse({"error": exc.code, "last_success": exc.last_success}, status_code=exc.status)
            except ManagedDenied:
                raise HTTPException(403, "workspace_model_access_denied") from None
            if managed is not None:
                return JSONResponse(managed)
        if surface != "kanban":
            raise HTTPException(404, "model_catalog_not_supported")
        if canonical != "codex-headless" or cached:
            return JSONResponse(
                provider_model_catalog(
                    ctx.project_root,
                    backend=canonical,
                    state_dir=ctx.state_dir,
                    thread_key=thread_key,
                    task_id=task_id,
                    refresh=refresh,
                )
            )
        if not _MODEL_CATALOG_LOCK.acquire(timeout=20):
            raise HTTPException(503, "model catalog is busy; retry")
        try:
            return JSONResponse(codex_model_catalog(ctx.project_root, state_dir=ctx.state_dir, thread_key=thread_key, task_id=task_id))
        except Exception as exc:
            raise HTTPException(503, "model catalog unavailable") from exc
        finally:
            _MODEL_CATALOG_LOCK.release()

    @router.get("/api/projects/{project_id}/webchat/turns/{turn_id}/parts")
    def turn_parts(project_id: str, turn_id: str, after_seq: int = 0, limit: int = 500) -> JSONResponse:
        _, turns, _, _ = services(project_id)
        try:
            turn = turns.get(turn_id)
            if str(turn["project_id"]) != project_id:
                raise AgentTurnNotFound(turn_id)
            return JSONResponse(turns.replay_parts(turn_id, after_seq=after_seq, limit=limit))
        except AgentTurnNotFound:
            raise HTTPException(404, "turn not found") from None

    @router.post("/api/projects/{project_id}/webchat/interactions/{interaction_id}/answer")
    async def answer_interaction(
        project_id: str,
        interaction_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-interaction-answer", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx, turns, _, _ = services(project_id)
        payload = await _request_json(request)
        try:
            pending = turns.get_interaction(interaction_id)
            turn = turns.get(str(pending["turn_id"]))
            if str(turn["project_id"]) != project_id:
                raise AgentTurnNotFound(interaction_id)
            requested_revision = int(payload.get("revision") or 0)
            if int(pending["revision"]) != requested_revision:
                raise AgentTurnConflict(
                    f"stale interaction revision {requested_revision}; "
                    f"current is {int(pending['revision'])}"
                )
            if "request_digest" in payload and (
                payload["request_digest"] != pending["request_digest"]
                or payload.get("currentness") != pending.get("currentness")
            ):
                raise AgentTurnConflict("interaction request or scope changed")
            item, consumed = turns.answer_interaction(
                interaction_id,
                revision=requested_revision,
                response=dict(payload.get("response") or {}),
                expected_currentness=(
                    dict(payload["currentness"])
                    if isinstance(payload.get("currentness"), Mapping)
                    else None
                ),
                resume=payload.get("resume") is not False,
            )
        except AgentTurnNotFound:
            raise HTTPException(404, "interaction not found") from None
        except (AgentTurnConflict, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
        if consumed:
            emit(ctx, "agent.session.interaction.answered", {
                "interaction_id": interaction_id,
                "revision": item["revision"],
                "turn_id": item["turn_id"],
                "response_digest": item["response_digest"],
                "consumed": consumed,
                "resume_requested": payload.get("resume") is not False,
            })
        resumed = None
        if consumed and item.get("kind") == "tool_approval":
            woke = TOOL_APPROVAL_BROKER.resolve(interaction_id, item.get("response") or {})
            resumed = {"status": "delivered_to_provider" if woke else "resolved_recorded"}
        elif (
            payload.get("resume") is not False
            and resume_turn is not None
            and item.get("kind") == "ask_user"
        ):
            def resume_queued_answer():
                # Serialize the read and provider claim across web processes.
                # Bound the number of lock files and never use request paths.
                turn_id = str(item["turn_id"])
                slot = hashlib.sha256(turn_id.encode()).hexdigest()[:2]
                with locked_path(ctx.state_dir / "locks" / ("answer-" + slot)):
                    current = turns.get(turn_id)
                    if current.get("state") != "resume_queued":
                        return None
                    # Only the original provider attempt can recover a committed
                    # answer. A replay must not wake a newer question or attempt.
                    attempt = item.get("attempt_id")
                    if (not consumed and not attempt) or attempt != current.get("current_attempt_id"):
                        return None
                    if current.get("terminal_reason") not in ("", "pending_interaction") or item.get("status") != "answered":
                        return None
                    return resume_turn(ctx, current, item)

            resumed = await asyncio.to_thread(resume_queued_answer)
        elif consumed and payload.get("resume") is False:
            resumed = {"status": "resolved_without_resume"}
        elif consumed:
            resumed = {"status": "awaiting_exact_interaction_consumer"}
        return JSONResponse({
            "ok": True,
            "consumed": consumed,
            "interaction": item,
            "resume": resumed,
        })

    @router.post("/api/projects/{project_id}/webchat/queue")
    async def enqueue(
        project_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-queue", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx, turns, _, _ = services(project_id)
        payload = await _request_json(request)
        thread_id = str(payload.get("thread_id") or payload.get("thread_key") or "")
        if payload.get("text_only", False) is not False:
            raise HTTPException(409, "Text only requires a direct Main Agent message.")
        source_id = str(payload.get("source_turn_id") or "")
        if source_id:
            try:
                source_turn = turns.get(source_id)
            except AgentTurnNotFound:
                source_turn = None
            if (source_turn and source_turn["project_id"] == project_id
                    and source_turn["request"].get("payload", {}).get("text_only") is True):
                raise HTTPException(409, "Text-only turns do not accept queued updates.")
        handle = bind_receipt(request, ctx.state_dir, project_id, "queue",
                              str(payload.get("idempotency_key") or ""), payload, thread=thread_id)
        try:
            item, created = turns.enqueue(
                project_id=project_id,
                conversation_id=str(payload.get("conversation_id") or ""),
                thread_id=thread_id,
                message=str(payload.get("message") or ""),
                idempotency_key=str(payload.get("idempotency_key") or f"queue-{uuid.uuid4().hex}"),
                request=dict(payload),
                source_turn_id=str(payload.get("source_turn_id") or ""),
            )
        except (ValueError, AgentTurnConflict) as exc:
            reject_receipt(ctx.state_dir, handle)
            raise HTTPException(400, str(exc)) from exc
        emit(ctx, "agent.session.queue.recorded", {
            "queue_id": item["queue_id"], "created": created,
            "source_turn_id": item["source_turn_id"],
        })
        queue_dispatch = None
        if created and dispatch_queue and (source := turns.queue_source(project_id, item["queue_id"])):
            queue_dispatch = dispatch_queue(ctx, source)
        return JSONResponse({
            "ok": True,
            "created": created,
            "item": item,
            "queue_dispatch": queue_dispatch,
        }, status_code=201 if created else 200)

    @router.delete("/api/projects/{project_id}/webchat/queue/{queue_id}")
    def cancel_queue(
        project_id: str,
        queue_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-queue-cancel", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx, turns, _, _ = services(project_id)
        try:
            item = turns.cancel_queue(queue_id, project_id=project_id, is_leased=QUEUE_EDIT_LEASES.is_leased)
            if item["state"] == "cancelled" and dispatch_queue:
                source = turns.queue_source(project_id, queue_id, state="cancelled")
                if source:
                    dispatch_queue(ctx, source)
            return JSONResponse({"ok": True, "item": item})
        except AgentTurnNotFound:
            raise HTTPException(404, "queue item not found") from None
        except AgentTurnConflict as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/api/projects/{project_id}/webchat/turns/{turn_id}/control")
    async def control_turn(
        project_id: str,
        turn_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-turn-control", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx, turns, _, _ = services(project_id)
        payload = await _request_json(request)
        raw_op = str(payload.get("operation") or payload.get("action") or "").strip().lower()
        is_force_stop = raw_op == "force_stop"
        operation = "cancel" if is_force_stop else raw_op
        idem_key = str(payload.get("idempotency_key") or "").strip() or f"ctrl-{turn_id}-{raw_op}-{uuid.uuid4().hex[:8]}"
        queue_id = str(payload.get("queue_id") or "").strip()
        if "queue_id" in payload and (not queue_id or payload.get("native_steer") is not True
                                      or not str(payload.get("idempotency_key") or "").strip()):
            raise HTTPException(409, "queued updates require an item, native steering and an idempotency key")
        handle = ""
        try:
            turn = turns.get(turn_id)
            if str(turn["project_id"]) != project_id:
                raise AgentTurnNotFound(turn_id)
            if operation != "cancel" and (payload.get("text_only", False) is not False
                                         or turn["request"].get("payload", {}).get("text_only") is True):
                raise AgentTurnConflict("Text-only turns support cancellation only.")
            if operation == "steer":
                handle = bind_receipt(request, ctx.state_dir, project_id, operation, idem_key,
                                      {**payload, "turn_id": turn_id}, thread=turn["thread_id"])
            receipt, created = turns.apply_control(
                operation=operation,
                turn_id=turn_id,
                idempotency_key=idem_key,
                native_steer=bool(payload.get("native_steer", False)),
                message=str(payload.get("message") or ""),
                expected_attempt_id=str(payload.get("expected_attempt_id") or ""),
                queue_id=queue_id, is_leased=QUEUE_EDIT_LEASES.is_leased,
            )
        except AgentTurnNotFound:
            raise HTTPException(404, "turn not found") from None
        except (AgentTurnConflict, ValueError) as exc:
            reject_receipt(ctx.state_dir, handle)
            raise HTTPException(409, str(exc)) from exc
        process = None
        if created and operation == "steer" and receipt["status"] == "pending":
            key = run_key(
                run_id=receipt["attempt_id"], thread_id=turn["thread_id"],
                project_id=project_id, conversation_id=turn["conversation_id"],
            )

            def send_steer() -> dict[str, Any]:
                # Finish the reservation even if the HTTP client disconnects during provider I/O.
                outcome = steer_agent_session_run(key, str(payload["message"]))
                settled = turns.settle_steer(receipt["receipt_id"], outcome)
                if queue_id and dispatch_queue and (source := turns.get(turn_id))["state"] in TURN_TERMINAL_STATES:
                    dispatch_queue(ctx, source)
                return settled

            receipt = await asyncio.to_thread(send_steer)
        if (created and operation in {"interrupt", "cancel"}) or is_force_stop:
            from zf.web.codex_app_server_pool import CODEX_APP_SERVER_POOL

            turn = turns.get(turn_id)
            provider_sid = str(turn.get("provider_session_id") or "").strip()
            if provider_sid:
                CODEX_APP_SERVER_POOL.interrupt_thread(provider_sid)
            process = cancel_agent_session_run(run_key(
                run_id=str(turn.get("current_attempt_id") or turn_id),
                thread_id=str(turn["thread_id"]),
                project_id=project_id,
                conversation_id=str(turn["conversation_id"]),
            ))
            if is_force_stop and str(turn.get("state") or "") not in {"completed", "failed"}:
                from zf.web.agent_runtime_db import transaction, utc_now

                with transaction(ctx.state_dir) as conn:
                    conn.execute(
                        "UPDATE webchat_turn SET state = 'cancelled', terminal_reason = 'operator_force_stop', updated_at = ? WHERE turn_id = ?",
                        (utc_now(), turn_id),
                    )
        helpers = []
        if operation == "cancel":
            from zf.web.main_bot_helpers import stop_helpers

            helpers = await asyncio.to_thread(stop_helpers, ctx.state_dir, project_id, turn_id, receipt["attempt_id"])
        resumed = None
        if created and operation == "interrupt" and resume_turn is not None:
            resumed = resume_turn(ctx, turns.get(turn_id), {
                "kind": "control_interrupt",
                "interaction_id": receipt["receipt_id"],
                "revision": 1,
                "response_digest": "",
                "response": {
                    "answer": str(payload.get("message") or "Continue after operator interrupt"),
                },
            })
        emit(ctx, "agent.session.control.recorded", {
            "receipt_id": receipt["receipt_id"], "turn_id": turn_id,
            "operation": operation, "status": receipt["status"],
            "fallback": receipt["fallback"],
        })
        return JSONResponse({
            "ok": True, "created": created, "receipt": receipt,
            "turn": turns.get(turn_id),
            "process": vars(process) if process is not None else None, "helpers": helpers,
            "resume": resumed,
        })

    @router.get("/api/projects/{project_id}/webchat/conversations/{conversation_id}/threads")
    def threads(project_id: str, conversation_id: str) -> JSONResponse:
        _, _, conversations, _ = services(project_id)
        return JSONResponse({"items": conversations.list_threads(project_id=project_id, conversation_id=conversation_id)})

    @router.get("/api/projects/{project_id}/webchat/conversations/{conversation_id}/threads/{thread_id}/messages")
    def messages(project_id: str, conversation_id: str, thread_id: str, before: str = "", limit: int = 100) -> JSONResponse:
        _, _, conversations, _ = services(project_id)
        return JSONResponse(conversations.list_messages(
            project_id=project_id, conversation_id=conversation_id,
            thread_id=thread_id, before=before, limit=limit,
        ))

    @router.get("/api/projects/{project_id}/webchat/conversations/search")
    def search_messages(project_id: str, q: str, conversation_id: str = "", thread_id: str = "") -> JSONResponse:
        _, _, conversations, _ = services(project_id)
        return JSONResponse({"items": conversations.search(
            project_id=project_id, query=q, conversation_id=conversation_id, thread_id=thread_id,
        )})

    @router.post("/api/projects/{project_id}/webchat/messages/{message_id}/correct")
    async def correct_message(
        project_id: str, message_id: str, request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-message-correct", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        _, _, conversations, _ = services(project_id)
        payload = await _request_json(request)
        try:
            return JSONResponse({"ok": True, "message": conversations.correct(
                message_id, content=str(payload.get("content") or ""), project_id=project_id,
            )})
        except ConversationNotFound:
            raise HTTPException(404, "message not found") from None
        except ConversationConflict as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/api/projects/{project_id}/webchat/messages/{message_id}/fork")
    async def fork_message(
        project_id: str, message_id: str, request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-message-fork", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        _, _, conversations, _ = services(project_id)
        payload = await _request_json(request)
        try:
            return JSONResponse({"ok": True, "thread": conversations.fork(
                message_id, title=str(payload.get("title") or "Fork"), project_id=project_id,
            )})
        except ConversationNotFound:
            raise HTTPException(404, "message not found") from None

    @router.post("/api/projects/{project_id}/webchat/conversations/{conversation_id}/threads/{thread_id}/compact")
    async def compact_thread(
        project_id: str, conversation_id: str, thread_id: str, request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-thread-compact", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        _, _, conversations, _ = services(project_id)
        payload = await _request_json(request)
        try:
            item = conversations.compact(
                project_id=project_id, conversation_id=conversation_id, thread_id=thread_id,
                summary=str(payload.get("summary") or ""),
                covered_message_ids=[str(item) for item in payload.get("covered_message_ids") or []],
            )
        except (ValueError, ConversationConflict, ConversationNotFound) as exc:
            raise HTTPException(409, str(exc)) from exc
        return JSONResponse({"ok": True, "summary": item})

    @router.get("/api/projects/{project_id}/webchat/conversations/{conversation_id}/threads/{thread_id}/export")
    def export_thread(project_id: str, conversation_id: str, thread_id: str, format: str = "markdown") -> Response:
        _, _, conversations, _ = services(project_id)
        try:
            media_type, body = conversations.export(
                project_id=project_id, conversation_id=conversation_id, thread_id=thread_id, format=format,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return Response(body, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="conversation.{format}"'})

    @router.post("/api/projects/{project_id}/webchat/artifacts")
    async def upload_artifact(
        project_id: str, request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-artifact-upload", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx, _, _, artifacts = services(project_id)
        payload = await _request_json(request)
        try:
            data = base64.b64decode(str(payload.get("data_base64") or ""), validate=True)
            item, created = artifacts.capture_bytes(
                project_id=project_id,
                logical_name=str(payload.get("logical_name") or "attachment"),
                data=data,
                media_type=str(payload.get("media_type") or ""),
                producer={"agent_id": "kanban-agent", "origin": "web-upload"},
                lineage=dict(payload.get("lineage") or {}),
            )
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        emit(ctx, "agent.artifact.captured", {
            "version_id": item["version_id"], "artifact_id": item["artifact_id"],
            "digest": item["digest"], "storage_uri": item["storage_uri"], "created": created,
        })
        return JSONResponse({"ok": True, "created": created, "artifact": item}, status_code=201 if created else 200)

    @router.get("/api/projects/{project_id}/webchat/artifacts/{version_id}")
    def artifact_detail(project_id: str, version_id: str) -> JSONResponse:
        _, _, _, artifacts = services(project_id)
        try:
            item, body = artifacts.read(
                version_id, principal="kanban-agent", project_id=project_id,
                limit=256 * 1024, redact=True,
            )
        except AgentArtifactNotFound:
            raise HTTPException(404, "artifact not found") from None
        except AgentArtifactAccessDenied:
            raise HTTPException(403, "artifact access denied") from None
        preview = body.decode("utf-8", errors="replace") if str(item["media_type"]).startswith("text/") else ""
        return JSONResponse({"artifact": item, "preview": preview, "preview_truncated": len(body) < int(item["size_bytes"])})

    @router.get("/api/projects/{project_id}/webchat/artifacts/{version_id}/content")
    def artifact_content(project_id: str, version_id: str) -> Response:
        _, _, _, artifacts = services(project_id)
        try:
            item, body = artifacts.read(
                version_id, principal="kanban-agent", project_id=project_id, redact=True,
            )
        except AgentArtifactNotFound:
            raise HTTPException(404, "artifact not found") from None
        except AgentArtifactAccessDenied:
            raise HTTPException(403, "artifact access denied") from None
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(str(item["logical_name"])).name).strip("._") or "artifact"
        return Response(body, media_type=str(item["media_type"]), headers={
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "X-Content-Type-Options": "nosniff",
        })

    @router.get("/api/projects/{project_id}/webchat/artifacts/compare/{left}/{right}")
    def compare_artifacts(project_id: str, left: str, right: str) -> JSONResponse:
        _, _, _, artifacts = services(project_id)
        try:
            return JSONResponse({
                "diff": artifacts.compare(
                    left, right, principal="kanban-agent", project_id=project_id,
                )
            })
        except (AgentArtifactNotFound, AgentArtifactAccessDenied):
            raise HTTPException(404, "artifact version not available") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/api/projects/{project_id}/webchat/artifacts/{version_id}/publish")
    async def publish_artifact(
        project_id: str, version_id: str, request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-artifact-publish", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx, _, _, artifacts = services(project_id)
        payload = await _request_json(request)
        try:
            item = artifacts.publish(
                version_id, expected_digest=str(payload.get("digest") or ""),
                principal="kanban-agent", project_id=project_id,
            )
        except AgentArtifactNotFound:
            raise HTTPException(404, "artifact not found") from None
        except AgentArtifactAccessDenied:
            raise HTTPException(403, "artifact access denied") from None
        except AgentArtifactConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        emit(ctx, "agent.artifact.published", {
            "version_id": version_id, "artifact_id": item["artifact_id"], "digest": item["digest"],
        })
        return JSONResponse({"ok": True, "artifact": item})

    @router.post("/api/projects/{project_id}/webchat/artifacts/{version_id}/adopt")
    async def adopt_artifact(
        project_id: str, version_id: str, request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-artifact-adopt", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx, _, _, artifacts = services(project_id)
        payload = await _request_json(request)
        try:
            target = validate_adoption_target(payload.get("target") or {})
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        task_id = str(target.get("task_id") or "")
        if task_id:
            task = TaskStore(ctx.state_dir / "kanban.json").get(task_id)
            if task is None:
                raise HTTPException(404, "target task not found")
            expected_revision = target.get(
                "contract_authority_revision", target.get("revision"),
            )
            current_revision = str(task.contract_authority_revision or "")
            if not str(expected_revision or ""):
                raise HTTPException(409, "target task contract authority revision is required")
            if str(expected_revision) != current_revision:
                raise HTTPException(409, "target task contract authority revision changed")
        try:
            item = artifacts.mark_adopted(
                version_id, expected_digest=str(payload.get("digest") or ""),
                target=target, principal="kanban-agent", project_id=project_id,
            )
        except AgentArtifactNotFound:
            raise HTTPException(404, "artifact not found") from None
        except AgentArtifactAccessDenied:
            raise HTTPException(403, "artifact access denied") from None
        except (AgentArtifactConflict, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
        emit(ctx, "agent.artifact.adopted", {
            "version_id": version_id, "artifact_id": item["artifact_id"],
            "digest": item["digest"], "target": target,
        }, task_id=task_id)
        return JSONResponse({"ok": True, "artifact": item, "controlled": True})

    @router.get("/api/projects/{project_id}/webchat/adoption-targets/tasks/{task_id}")
    def task_adoption_target(project_id: str, task_id: str) -> JSONResponse:
        ctx, _, _, _ = services(project_id)
        task = TaskStore(ctx.state_dir / "kanban.json").get(task_id)
        if task is None:
            raise HTTPException(404, "target task not found")
        revision = str(task.contract_authority_revision or "")
        if not revision:
            raise HTTPException(409, "target task has no contract authority revision")
        return JSONResponse({
            "schema_version": "webchat-artifact-adoption-target.v1",
            "kind": "task_input",
            "task_id": task_id,
            "contract_authority_revision": revision,
        })

    @router.get("/api/projects/{project_id}/webchat/child-activities")
    def child_activities(project_id: str, parent_turn_id: str = "") -> JSONResponse:
        ctx, _, _, _ = services(project_id)
        events = writer(ctx).event_log.read_all()
        statuses = {task.id: task.status for task in TaskStore(ctx.state_dir / "kanban.json").list_all()}
        return JSONResponse(build_child_activity_projection(
            events, parent_turn_id=parent_turn_id, task_status=statuses,
        ))

    @router.post("/api/projects/{project_id}/webchat/tools/evaluate")
    async def evaluate_tool(
        project_id: str, request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-tool-evaluate", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx, _, _, _ = services(project_id)
        payload = await _request_json(request)
        try:
            turn = AgentTurnStore(ctx.state_dir).get(str(payload.get("turn_id") or ""))
            if str(turn["project_id"]) != project_id:
                raise AgentTurnNotFound(str(payload.get("turn_id") or ""))
        except AgentTurnNotFound:
            raise HTTPException(404, "turn not found") from None
        decision = AgentToolCatalog().evaluate(
            state_dir=ctx.state_dir,
            turn_id=str(payload.get("turn_id") or ""),
            attempt_id=str(payload.get("attempt_id") or ""),
            name=str(payload.get("tool") or ""),
            args=dict(payload.get("args") or {}),
            workspace=str(ctx.project_root),
            surface="kanban_agent",
            unattended=False,
            overrides={},
        )
        return JSONResponse(decision.as_dict())

    @router.get("/api/projects/{project_id}/webchat/profiles/catalog")
    def profile_catalog(project_id: str) -> JSONResponse:
        ctx, _, _, _ = services(project_id)
        builder = AgentProfileBuilder(ctx.state_dir, project_root=ctx.project_root)
        result = builder.catalog()
        current = builder.current("kanban-agent")
        result["current_profile"] = (current or {}).get("profile") or {}
        result["current_revision"] = (current or {}).get("revision") or 0
        result["current_digest"] = (current or {}).get("profile_digest") or ""
        return JSONResponse(result)

    @router.post("/api/projects/{project_id}/webchat/profiles/{profile_id}/proposals")
    async def propose_profile(
        project_id: str, profile_id: str, request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-profile-propose", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx, _, _, _ = services(project_id)
        payload = await _request_json(request)
        requested_ceiling = str(payload.get("permission_ceiling") or "workspace_writer").strip()
        allowed_ceilings = {"read_only", "operator", "artifact_writer", "project_writer", "workspace_writer"}
        permission_ceiling = requested_ceiling if requested_ceiling in allowed_ceilings else "workspace_writer"
        try:
            result, created = AgentProfileBuilder(
                ctx.state_dir, project_root=ctx.project_root,
            ).propose(
                project_id=project_id, profile_id=profile_id,
                base_profile=dict(payload.get("base_profile") or {}),
                proposed_profile=dict(payload.get("profile") or {}),
                permission_ceiling=permission_ceiling,
            )
        except AgentProfileConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        emit(ctx, "agent.profile.proposed", {
            "proposal_id": result["proposal_id"], "profile_id": profile_id,
            "proposal_digest": result["proposal_digest"], "created": created,
        })
        return JSONResponse({"ok": True, "created": created, "proposal": result})

    @router.post("/api/projects/{project_id}/webchat/profiles/proposals/{proposal_id}/apply")
    async def apply_profile(
        project_id: str, proposal_id: str, request: Request,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = auth("webchat-profile-apply", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx, _, _, _ = services(project_id)
        payload = await _request_json(request)
        try:
            revision = AgentProfileBuilder(ctx.state_dir, project_root=ctx.project_root).apply(
                proposal_id,
                expected_base_digest=str(payload.get("base_digest") or ""),
                expected_proposal_digest=str(payload.get("proposal_digest") or ""),
            )
        except AgentProfileNotFound:
            raise HTTPException(404, "profile proposal not found") from None
        except AgentProfileConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        emit(ctx, "agent.profile.applied", {
            "proposal_id": proposal_id, "profile_id": revision["profile_id"],
            "profile_digest": revision["profile_digest"], "revision": revision["revision"],
        })
        return JSONResponse({"ok": True, "revision": revision})

    return router


__all__ = ["build_webchat_router"]
