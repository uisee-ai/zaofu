"""Read the scoped inputs that a Main Agent turn can carry between providers."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from zf.core.events import ZfEvent
from zf.core.security.redaction import redact_obj, redact_text
from zf.core.task.store import TERMINAL_STATES, TaskStore
from zf.runtime.task_contract_snapshot import criterion_text
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.main_agent_history import newer_than
from zf.web.main_bot_prd import MAIN_BOT_PRD_APPROVED_EVENT, MAIN_BOT_PRD_PUBLISHED_EVENT, list_thread_prds
from zf.web.main_bot_threads import MainBotThreadMetaStore


def _recent_decisions(state_dir: Path, scope: dict[str, str], since: str) -> list[dict[str, Any]]:
    # Do not carry tool permissions or action approvals into another run.
    decisions = []
    seen = set()
    for item in AgentTurnStore(state_dir).list_interactions(**scope, limit=12):
        if item["kind"] != "ask_user" or item["interaction_id"] in seen:
            continue
        if not newer_than(item["created_at"], since):
            continue
        seen.add(item["interaction_id"])
        request = item["request"]
        response = item["response"]
        if item["status"] != "answered" or response.get("skipped"):
            continue
        questions = request["questions"] if isinstance(request.get("questions"), list) else [request]
        answers = response.get("answers")
        if not isinstance(answers, list) or not answers:
            answers = [response]
        excerpts = []
        for answer in answers[:3]:
            if isinstance(answer, dict):
                value = answer.get("answer") or answer.get("option_id") or answer.get("decision")
                if isinstance(value, str) and value:
                    excerpts.append(redact_text(value)[:480])
        decisions.append({
            "interaction_id": item["interaction_id"],
            "revision": item["revision"],
            "response_digest": item["response_digest"],
            "questions": [redact_text(str(q.get("question") or q.get("text") or ""))[:240] for q in questions],
            "answers": excerpts,
        })
    return decisions


def thread_context_snapshot(
    state_dir: Path, *, project_id: str, conversation_id: str, thread_id: str,
    task_id: str, events: Sequence[ZfEvent], decisions_since: str = "", task_conversation: bool = False,
) -> dict[str, Any]:
    """Collect operator decisions and open acceptance from their owning stores."""
    scope = dict(project_id=project_id, conversation_id=conversation_id, thread_id=thread_id)
    snapshot: dict[str, Any] = {}
    goal = MainBotThreadMetaStore(state_dir).goal_snapshot(**scope)
    if goal:
        snapshot["goal"] = goal
    decisions = _recent_decisions(state_dir, scope, decisions_since)
    if decisions:
        snapshot["recent_decisions"] = decisions

    prd_events = [
        event for event in events
        if event.type in {MAIN_BOT_PRD_PUBLISHED_EVENT, MAIN_BOT_PRD_APPROVED_EVENT}
        and all(event.payload.get(field) == value for field, value in scope.items())
    ]
    linked_task = task_id if thread_id == f"task:{task_id}" else ""
    if prd_events:
        current = list_thread_prds(state_dir, prd_events, project_id=project_id, thread_id=thread_id)["latest"]
        if current and current["approval"] and (not linked_task or current["approval"]["task_id"] == linked_task):
            approval = current["approval"]
            linked_task = approval["task_id"]
            snapshot["approved_prd"] = {
                name: approval[name]
                for name in ("revision", "approval_event_id", "artifact_ref", "artifact_digest", "task_id")
            }
    if linked_task:
        task = TaskStore(state_dir / "kanban.json").get(linked_task)
        if (task_conversation and task and task.id == task_id and thread_id == f"task:{task_id}"
                and conversation_id == f"kanban:{project_id}"):
            # Keep the server-owned identity visible even for an archived task.
            # Never take a title, status or task object from the request body.
            snapshot["current_task"] = {
                "task_id": task.id,
                "title": " ".join(redact_text(task.title or "").split())[:360],
                "status": task.status,
            }
        if task and task.status not in TERMINAL_STATES and task.contract:
            snapshot["open_acceptance"] = {
                "task_id": task.id,
                "status": task.status,
                "contract_authority_revision": task.contract_authority_revision,
                "criteria": task.contract.acceptance,
                "acceptance_criteria": [criterion_text(item) for item in task.contract.acceptance_criteria],
                "evidence_refs": task.contract.acceptance_evidence,
                "verification": task.contract.verification,
            }
    return redact_obj(snapshot)
