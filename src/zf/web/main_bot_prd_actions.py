"""Authenticated Main Agent PRD intents and durable workflow decisions."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from zf.core.events import EventWriter, ZfEvent
from zf.core.state.locks import locked_path
from zf.runtime.kanban_plan_requests import (
    PLAN_ANSWERED_EVENT,
    PLAN_REQUESTED_EVENT,
    PLAN_RESPONSE_SCHEMA_VERSION,
    plan_response_gate,
)
from zf.runtime.prd_review import WITHDRAWN, prd_revisions
from zf.runtime.sidecar_refs import SidecarRefError
from zf.web.main_bot_prd import (
    MainBotPrdError,
    _clean_digest,
    approve_main_bot_prd,
    publish_main_bot_prd,
)
from zf.web.proposal_extraction import action_json_candidates


_PRD_PROFILES = {"project_writer", "workspace_writer", "dangerous_full", "operator"}


def prd_turn_guidance(context: dict[str, Any], profile: str) -> list[str]:
    """Load registration instructions only on turns that can accept the envelope."""
    if (profile not in _PRD_PROFILES or context.get("operation_kind") != "kanban_turn"
            or context.get("plan_response") or context.get("plan_discussion")):
        return []
    routes = (context.get("workflow_route_catalog") or {}).get("routes") or []
    hints = []
    for route in routes:
        limits = route.get("single_task_limits") or {}
        if route.get("kind") == "prd" and route.get("flow_topology") == "light" and limits:
            hints.append(
                f"Light PRD admits a single task with these blocking limits: {limits}. "
                "Group related examples under one verifiable criterion when appropriate. "
                "Keep every requested behavior and existing acceptance ID. If the scope exceeds "
                "a limit, retain the full PRD for multi-task planning. Never drop or merge independent "
                "requirements to fit Light."
            )
    return [
        *hints,
        "In Main Agent chat, only when the operator explicitly asks to generate or revise a reviewable PRD "
        "and requirements are clear, respond with just one JSON object "
        '{"prd_draft":{"source_quote":"verbatim request from this turn","title":"...","markdown":"full PRD",'
        '"summary":"scope","exclusions":["..."],"acceptance":["..."],"changes":"..."}}. '
        "In the Markdown, start each acceptance criterion with its own numbered heading "
        "(e.g. ### AC-01 and ### AC-02). Reuse those IDs in the acceptance list. "
        "Keep task names separate from acceptance IDs. "
        "When revising the same requirement, include revises_revision and revises_digest in prd_draft "
        "from current_prd.revision and current_prd.artifact_digest. Omit for an unrelated requirement. "
        "No PRD envelope for discussion, examples, cancellation, a file write alone, read-only turns, "
        "or requests to defer generation. Registration only creates a draft. Never approve it, "
        "start a workflow or combine it with another control envelope. "
    ]


def _revision(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    raise MainBotPrdError(422, "invalid_revision", "Expected a non-negative integer revision")


def _defer(
    writer: EventWriter, events: list[ZfEvent], latest: dict[str, Any], identity: dict[str, str],
    plan_id: str,
) -> dict[str, Any]:
    approval = latest["approval"]
    plan = next((e for e in events if e.id == plan_id and e.type == PLAN_REQUESTED_EVENT), None)
    if (not approval or approval["workflow_plan_event_id"] != plan_id or not plan
            or plan.origin not in {"", "kernel"} or plan.task_id != approval["task_id"]
            or plan.payload.get("source") != "main-bot-prd-approve"
            or plan.payload.get("project_id") != identity["project_id"]
            or plan.payload.get("conversation_id") != identity["conversation_id"]
            or plan.payload.get("thread_key") != identity["thread_id"]):
        raise MainBotPrdError(409, "stale_plan", "Review the current PRD workflow plan")
    request = plan.payload["plan_request"]
    gate = plan_response_gate(
        events, request_event_id=plan_id, request_id=request["request_id"], revision=request["revision"],
        question_id=request["question_id"], option_id="defer-route", answer="",
    )
    if not gate["ok"] or gate.get("submit_action"):
        raise MainBotPrdError(409, "stale_plan", "The workflow plan changed or was already answered")
    if gate["status"] == "ready":
        writer.emit(
            PLAN_ANSWERED_EVENT, actor="web", task_id=plan.task_id, causation_id=plan.id,
            payload={
                "schema_version": PLAN_RESPONSE_SCHEMA_VERSION,
                "request_event_id": plan.id, "thread_key": identity["thread_id"], **identity,
                **{k: gate[k] for k in ("request_id", "request_digest", "revision", "question_id",
                                       "option_id", "answer", "answers")},
            },
        )
    return {"ok": True, "status": "deferred", "revision": latest["revision"]}


def apply_prd_action(
    action: str, ctx: Any, writer: EventWriter, project_id: str, thread_id: str, payload: dict[str, Any],
) -> dict[str, Any]:
    """Serialize version/approval checks with the last pre-start workflow check."""
    identity = {
        "project_id": project_id, "thread_id": thread_id,
        "conversation_id": str(payload.get("conversation_id") or f"kanban-agent:{project_id}"),
    }
    with locked_path(ctx.state_dir / "locks" / "workflow-preview-mutation"):
        if action == "publish":
            return publish_main_bot_prd(
                ctx.state_dir, ctx.project_root, writer, **identity,
                title=str(payload.get("title") or ""), markdown=str(payload.get("markdown") or ""),
                source_path=str(payload.get("source_path") or ""), turn_id=str(payload.get("turn_id") or ""),
                idempotency_key=str(payload.get("idempotency_key") or ""),
                revises_revision=_revision(payload.get("revises_revision")),
                revises_digest=str(payload.get("revises_digest") or ""),
            )
        revision = _revision(payload.get("revision"))
        ref = str(payload.get("artifact_ref") or "")
        digest = str(payload.get("artifact_digest") or "")
        plan_id = str(payload.get("workflow_plan_event_id") or "")
        if action in {"approve", "rematch"}:
            return approve_main_bot_prd(
                ctx.state_dir, ctx.project_root, ctx.config, writer, **identity,
                revision=revision, artifact_ref=ref, artifact_digest=digest,
                task_id=str(payload.get("task_id") or ""),
                auto_match_workflow=action == "rematch" or bool(payload.get("auto_match_workflow", True)),
                rematch_event_id=plan_id if action == "rematch" else None,
            )
        events = writer.event_log.read_all()
        rows = prd_revisions(events, project_id, thread_id)
        latest = next((r for r in reversed(rows) if not r["withdrawn"]), None)
        if action == "defer":
            latest = next((r for r in rows if r["revision"] == revision and r["approval_state"] == "approved"), None)
        if (not latest or latest["revision"] != revision or ref != latest["artifact_ref"]
                or _clean_digest(digest) != _clean_digest(latest["artifact_digest"])
                or latest["conversation_id"] != identity["conversation_id"]):
            raise MainBotPrdError(409, "prd_revision_stale", "Review the current PRD before continuing")
        if action == "defer":
            return _defer(writer, events, latest, identity, plan_id)
        if action != "withdraw" or not latest["withdrawable"]:
            raise MainBotPrdError(409, "prd_not_draft", "Only the latest draft can be withdrawn")
        writer.emit(
            WITHDRAWN, actor="web", causation_id=latest["event_id"],
            payload={**identity, "revision": revision, "artifact_ref": ref, "artifact_digest": latest["artifact_digest"]},
        )
        previous = max((r["revision"] for r in rows if not r["withdrawn"] and r is not latest), default=0)
        return {"ok": True, "status": "withdrawn", "revision": revision, "latest_revision": previous}


def register_headless_prd(
    result: Any, *, state_dir: Path, project_root: Path, writer: EventWriter,
    turn_started: ZfEvent, message: str, payload: dict[str, Any],
) -> Any:
    """Accept a single terminal, agent-declared draft. Never infer intent from prose or files."""
    if not result.ok or getattr(result, "incomplete", False) or payload.get("channel_id") or payload.get("plan_response") or payload.get("plan_discussion"):
        return result
    for candidate in action_json_candidates(result.reply):
        try:
            envelope = json.loads(candidate)
        except json.JSONDecodeError as exc:
            if re.match(r'\s*\{\s*"prd_draft"\s*:', candidate):
                return replace(result, ok=False, status="failed",
                    error=f"PRD 未登记。请修正 JSON 第 {exc.lineno} 行第 {exc.colno} 列的格式后重试。")
            continue
        if not isinstance(envelope, dict) or "prd_draft" not in envelope:
            continue
        if set(envelope) != {"prd_draft"}:
            return replace(result, ok=False, status="failed", error="PRD 未登记。请单独提交 prd_draft。")
        draft = envelope["prd_draft"]
        if (not isinstance(draft, dict) or not isinstance(draft.get("markdown"), str)
                or not draft["markdown"].strip()):
            return replace(result, ok=False, status="failed", error="PRD 未登记。缺少 prd_draft.markdown 正文。")
        markdown = draft["markdown"]
        source = turn_started.payload
        quote = draft.get("source_quote")
        if (not isinstance(quote, str) or not quote.strip() or quote not in message
                or set(draft) - {"title", "markdown", "summary", "acceptance", "exclusions",
                                 "changes", "source_quote", "revises_revision", "revises_digest"}
                or source.get("permission_profile") not in _PRD_PROFILES
                or not source.get("thread_key") or not source.get("turn_id")
                or any(not isinstance(draft.get(k, ""), str) for k in ("title", "summary", "changes", "revises_digest"))
                or any(not isinstance(draft.get(k, []), list)
                       or not all(isinstance(v, str) for v in draft.get(k, [])) for k in ("acceptance", "exclusions"))):
            return replace(result, reply=f"PRD 未登记。\n\n{markdown}\n\n请核对权限和来源后手动发布。")
        try:
            with locked_path(state_dir / "locks" / "workflow-preview-mutation"):
                published = publish_main_bot_prd(
                    state_dir, project_root, writer, project_id=source["project_id"],
                    thread_id=source["thread_key"], conversation_id=source["conversation_id"],
                    turn_id=source["turn_id"], source_event_id=turn_started.id,
                    title=draft.get("title", ""), markdown=markdown,
                    metadata={k: [s[:220] for s in draft.get(k, [])[:6]] for k in ("acceptance", "exclusions")}
                    | {"summary": draft.get("summary"), "changes": draft.get("changes")},
                    revises_revision=_revision(draft.get("revises_revision")),
                    revises_digest=draft.get("revises_digest", ""), actor="main-agent",
                )
        except (MainBotPrdError, OSError, SidecarRefError) as exc:
            code = getattr(exc, "code", "write_failed")
            return replace(result, ok=False, status="failed", error=f"PRD 未登记（{code}）。", reply=f"PRD 未登记（{code}）。\n\n{markdown}\n\n请核对后手动发布。")
        return replace(result, reply=f"已登记 PRD v{published['revision']}《{published['title']}》，请审阅。")
    return result
