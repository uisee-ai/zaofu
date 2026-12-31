"""Original decision cards, run evidence and the two supported operator recoveries."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from zf.core.events.factory import event_log_from_project
from zf.core.security.redaction import redact_text
from zf.runtime.kanban_plan_requests import pending_kanban_plan_requests
from zf.runtime.kanban_proposals import pending_kanban_proposals
from zf.runtime.thread_pipeline_retry import thread_retry, thread_runs
from zf.web.agent_runtime_db import utc_now
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.main_bot_run_status import run_status
from zf.web.main_bot_decision_receipts import decision_receipts
from zf.web.projections.request_util import _request_json

__all__ = ["build_recovery_router", "thread_runs"]


def _decision(request: dict, *, item_id, kind, thread, revision, digest, created, turn=None) -> dict:
    turn = turn or {}
    payload = request.get("payload") or request.get("input") or {}
    if not isinstance(payload, dict):
        payload = {}
    questions = request.get("questions")
    first = questions[0] if isinstance(questions, list) and questions and isinstance(questions[0], dict) else {}
    question = (request.get("question") or first.get("question") or request.get("text")
                or first.get("text") or request.get("command")
                or request.get("title") or request.get("summary") or request.get("tool") or request.get("action"))
    scope = [turn.get("task_id") or request.get("task_id") or payload.get("task_id"),
             (turn.get("request") or {}).get("checkout_id"), request.get("action") or request.get("tool"),
             request.get("scope") or payload.get("scope") or payload.get("path"), request.get("reason")]
    return {
        "id": item_id, "kind": kind, "thread_id": thread, "revision": revision, "digest": digest,
        "created_at": created, "turn_id": turn.get("turn_id") or request.get("turn_id") or "",
        "question": redact_text(str(question or kind))[:2000],
        "subject_type": request.get("subject_type", ""),
        "scope": redact_text(" · ".join(str(field) for field in scope if field))[:600],
    }


def pending_decisions(ctx: Any, events, project_id: str) -> list[dict]:
    store = AgentTurnStore(ctx.state_dir)
    conversation = f"kanban-agent:{project_id}"
    rows = []
    linked = set()
    for item in store.list_interactions(
        project_id=project_id, conversation_id=conversation, status="pending", limit=500,
    ):
        turn = store.get(item["turn_id"])
        if item.get("expires_at") and item["expires_at"] < utc_now():
            continue
        request = item["request"]
        if not isinstance(request, dict):
            continue
        linked.update(key for key in (request.get("proposal_event_id"), request.get("request_event_id"))
                      if isinstance(key, str) and key)
        rows.append(_decision(
            request, item_id=item["interaction_id"], kind=item["kind"], thread=turn["thread_id"],
            revision=item["revision"], digest=item["request_digest"], created=item["created_at"], turn=turn,
        ))
    scoped = [e for e in events if isinstance(e.payload, dict) and e.payload.get("project_id") in (None, "", project_id)
              and e.payload.get("conversation_id") in (None, "", conversation)]
    for request in [*pending_kanban_plan_requests(scoped), *pending_kanban_proposals(scoped)]:
        proposal = request.get("proposal_event_id")
        event_id = proposal or request["request_event_id"]
        if event_id in linked:
            continue
        rows.append(_decision(
            request, item_id=event_id, kind="proposal" if proposal else "plan",
            thread=request.get("thread_key") or request.get("thread_id") or f"kanban:{project_id}",
            revision=int(request.get("revision") or 1),
            digest=request.get("proposal_digest" if proposal else "request_digest", ""),
            created=request.get("ts", ""),
        ))
    return sorted(rows, key=lambda row: row["created_at"])


def build_recovery_router(*, resolve_ctx, mutation_auth_error, session_cookie) -> APIRouter:
    router = APIRouter()
    path = "/api/projects/{project_id}/main-bot/threads/{thread_id}/recovery"

    def denied(request):
        error = mutation_auth_error(
            "chat-orchestrator", authorization=request.headers.get("authorization"),
            x_zf_web_token=request.headers.get("x-zf-web-token"), web_session_token=session_cookie(request),
        )
        if error is not None:
            body = dict(error)
            return JSONResponse(body, status_code=int(body.pop("_status_code", 403)))
        return None

    @router.get("/api/projects/{project_id}/main-bot/decision-links")
    def decision_links(project_id: str, request: Request):
        error = denied(request)
        if error is not None:
            return error
        from urllib.parse import urlencode
        from zf.web.main_bot_team import team_parents
        from zf.web.main_bot_handoff import browser_scope
        from zf.web.main_bot_swarm import turn_topics

        ctx = resolve_ctx(project_id)
        from zf.web.projections.page_sync import page_events

        events = page_events(ctx)
        parents = team_parents(ctx.state_dir, project_id)
        origins = turn_topics(ctx.state_dir, project_id, browser_scope(ctx, request)) if parents else {}
        links = []
        labels = {
            "plan": "确认计划", "proposal": "审核操作提案", "ask_user": "回答问题",
            "action_approval": "批准操作", "tool_approval": "检查操作权限",
        }
        for row in pending_decisions(ctx, events, project_id):
            parent = parents.get(row["turn_id"])
            if not parent and row["kind"] not in {"plan", "proposal", "ask_user", "action_approval", "tool_approval"}:
                continue
            thread = parent or row["thread_id"]
            if not thread:
                continue
            origin = origins.get(row["turn_id"], {}) if parent else {}
            params = urlencode({"project": project_id, "page": "chat", "focusThread": thread, "decision": row["id"],
                                "rev": row["revision"], "proof": row["digest"], **origin})
            # Keep private questions and tool arguments in the original chat.
            links.append({
                "id": f"agent-review:{row['id']}:{row['revision']}", "kind": "agent_question" if row["kind"] in {"plan", "ask_user"} else "approval",
                "status": "pending", "subject_type": row["subject_type"], "reviewable": True, "source_role": "agent",
                "actionability": "human_required", "category": "action_required",
                "title": ("团队成员 · " if parent else "Agent · ") + labels.get(row["kind"], "待确认"),
                "summary": f"在原对话核对内容和范围 · v{row['revision']} · {row['id'][-8:]}",
                "created_ts": row["created_at"], "actions": [], "unread": False,
                "deep_link": f"/?{params}", "deep_link_label": "回父聊天审批" if parent else "在对话中查看",
            })
        if request.headers.get("x-zf-view") == "count":
            return JSONResponse({"pending": [{"id": link["id"]} for link in links]},
                                headers={"Cache-Control": "private, no-store"})
        recent = []
        for row in decision_receipts(ctx, events, project_id):
            params = urlencode({"project": project_id, "page": "chat", "focusThread": row["thread_id"],
                                "decision": row["id"], "rev": row["revision"], "proof": row["digest"]})
            title = "自定义方向已记录" if row["custom"] else "决定已记录"
            if row["subject_type"] == "channel-profile-register" and row.get("decision"):
                title = "频道成员档案已登记" if row["decision"] == "approved" else "频道成员登记已拒绝"
            recent.append({
                "id": f"agent-receipt:{row['id']}:{row['revision']}", "kind": "decision_receipt",
                "status": "answered", "category": "resolved", "actionability": "resolved", "actions": [],
                "source_role": "agent", "subject_type": row["subject_type"], "created_ts": row["created_at"],
                "title": title,
                "summary": f"v{row['revision']} · {row['id'][-8:]}", "deep_link": f"/?{params}",
                "deep_link_label": "查看原对话回执",
            })
        return JSONResponse({"pending": links, "recent": recent}, headers={"Cache-Control": "no-store"})

    @router.get("/api/projects/{project_id}/main-bot/threads/{thread_id}/decision-receipts")
    def receipts(project_id: str, thread_id: str, request: Request, decision: str = "", rev: int = 0, proof: str = ""):
        if (error := denied(request)) is not None:
            return error
        ctx = resolve_ctx(project_id)
        events = event_log_from_project(ctx.state_dir, config=ctx.config).read_all_readonly()
        rows = decision_receipts(ctx, events, project_id, thread=thread_id, decision=decision, revision=rev, digest=proof)
        return JSONResponse({"receipts": rows}, headers={"Cache-Control": "no-store"})

    @router.get(path)
    def view(project_id: str, thread_id: str, request: Request, checkout_id: str = ""):
        error = denied(request)
        if error is not None:
            return error
        ctx = resolve_ctx(project_id)
        log = event_log_from_project(ctx.state_dir, config=ctx.config)
        events = log.read_all()
        return JSONResponse({
            "project_id": project_id, "thread_id": thread_id,
            "pending": pending_decisions(ctx, events, project_id),
            **run_status(ctx, log, events, project_id, thread_id, checkout_id),
        }, headers={"Cache-Control": "no-store"})

    @router.post(path + "/retry")
    async def retry(project_id: str, thread_id: str, request: Request):
        error = denied(request)
        if error is not None:
            return error
        ctx = resolve_ctx(project_id)
        body = await _request_json(request)
        if set(body) != {"confirmed", "run_id", "operation_id", "version", "next_stage", "reason"} or not all(
            isinstance(body[k], str) for k in body if k != "confirmed"
        ):
            raise HTTPException(400, "Confirm the original operation and repair reason.")
        body["reason"] = redact_text(body["reason"])
        try:
            return await run_in_threadpool(
                thread_retry, ctx, event_log_from_project(ctx.state_dir, config=ctx.config),
                project_id=project_id, thread_id=thread_id, operation_id=body["operation_id"], confirmation=body,
            )
        except OSError as exc:
            raise HTTPException(409, "The original evidence is unavailable.") from exc
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(409, redact_text(str(exc))[:400]) from exc

    return router
