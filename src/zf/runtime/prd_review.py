"""Derive Main Agent PRD lineage and protect an unsubmitted workflow at its write boundary."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from zf.core.events.model import ZfEvent
from zf.runtime.kanban_plan_requests import PLAN_ANSWERED_EVENT

PUBLISHED = "main_bot.prd.published"
APPROVED = "main_bot.prd.approved"
WITHDRAWN = "main_bot.prd.withdrawn"
REMATCHED = "main_bot.prd.rematched"


def prd_revisions(events: Iterable[ZfEvent], project_id: str, thread_id: str) -> list[dict[str, Any]]:
    """Keep historical decisions. Only explicit revision links suspend prior approvals."""
    rows: dict[int, dict[str, Any]] = {}
    deferred: set[str] = set()
    for event in events:
        if event.origin not in {"", "kernel"}:
            continue
        body = event.payload
        if event.type == PLAN_ANSWERED_EVENT and body.get("option_id") == "defer-route":
            deferred.add(str(body.get("request_event_id")))
        if event.type not in {PUBLISHED, APPROVED, WITHDRAWN, REMATCHED}:
            continue
        if (body.get("thread_id") or body.get("thread_key")) != thread_id or body.get("project_id") != project_id:
            continue
        rev = int(body.get("revision") or 0)
        if rev <= 0:
            continue
        if event.type == PUBLISHED:
            rows[rev] = {
                "revision": rev, "event_id": event.id, "ts": event.ts,
                "title": str(body.get("title") or "PRD"),
                "source_path": str(body.get("source_path") or ""),
                "turn_id": str(body.get("turn_id") or ""),
                "conversation_id": str(body.get("conversation_id") or ""),
                "artifact_ref": str(body.get("artifact_ref") or ""),
                "artifact_digest": str(body.get("artifact_digest") or ""),
                "byte_count": int(body.get("byte_count") or 0),
                "revises_revision": int(body.get("revises_revision") or 0),
                "summary": str(body.get("summary") or ""),
                "changes": str(body.get("changes") or ""),
                "acceptance": body.get("acceptance") or [],
                "exclusions": body.get("exclusions") or [],
                "approval": None, "withdrawn": False,
            }
            continue
        row = rows.get(rev)
        if (not row or body.get("artifact_digest") != row["artifact_digest"]
                or body.get("artifact_ref") != row["artifact_ref"]
                or (row["conversation_id"] and body.get("conversation_id") != row["conversation_id"])):
            continue
        if event.type == WITHDRAWN and not row["approval"]:
            row["withdrawn"] = True
            row["withdrawal_event_id"] = event.id
        if event.type == APPROVED:
            row["approval"] = {
                "revision": rev, "approval_event_id": event.id,
                "ts": event.ts, "actor": event.actor, "task_id": body.get("task_id", ""),
                "artifact_ref": row["artifact_ref"], "artifact_digest": row["artifact_digest"],
                "workflow_paused": False,
            }
        if event.type in {APPROVED, REMATCHED} and row["approval"]:
            row["approval"].update(
                workflow_plan_event_id=body.get("workflow_plan_event_id", ""),
                matched_routes=body.get("matched_routes") or [],
                workflow_plan_warning=body.get("workflow_plan_warning") or "",
                full_prd_recommended=bool(body.get("full_prd_recommended")),
            )
    latest = max((n for n, row in rows.items() if not row["withdrawn"]), default=0)
    for n, row in rows.items():
        approval = row["approval"]
        if approval:
            approval["workflow_deferred"] = approval["workflow_plan_event_id"] in deferred
        row["withdrawable"] = not approval and n == latest
        row["approval_state"] = ("withdrawn" if row["withdrawn"] else "approved" if approval
                                 else "draft" if n == latest else "superseded")
        parent = rows.get(row["revises_revision"])
        if row["withdrawn"]:
            if parent and parent["approval"]:
                parent["approval"]["prd_review_event_id"] = row["withdrawal_event_id"]
            continue
        while parent and parent["revision"] < n:
            if parent["approval"]:
                parent["approval"]["workflow_paused"] = True
                parent["approval_state"] = "superseded"
                break
            prior = parent["revises_revision"]
            if prior >= parent["revision"]:
                break
            parent = rows.get(prior)
    return [rows[n] for n in sorted(rows)]


def prd_review_state(events: list[ZfEvent], task_id: str) -> dict[str, str]:
    """Pin resumed reviews to the exact withdrawal, even when proposal bytes did not change."""
    state = {"prd_blocker": "", "prd_review_event_id": ""}
    if not task_id:
        return state
    for event in reversed(events):
        if event.type != APPROVED or event.origin not in {"", "kernel"}:
            continue
        body = event.payload
        if body.get("task_id") != task_id:
            continue
        revisions = prd_revisions(events, str(body.get("project_id") or ""),
                                  str(body.get("thread_id") or body.get("thread_key") or ""))
        for row in revisions:
            approval = row["approval"]
            if not approval or approval["task_id"] != task_id:
                continue
            if approval["workflow_paused"]:
                state["prd_blocker"] = (
                    "A newer PRD revision supersedes this workflow. Review the current requirements before starting."
                )
            state["prd_review_event_id"] = approval.get("prd_review_event_id", "")
        break
    return state


def _matches_inline_source(service: Any, action: str, task_id: str, payload: dict) -> bool:
    parameters = payload.get("parameters") if isinstance(payload.get("parameters"), dict) else {}
    contract = payload.get("task_input_contract") if isinstance(payload.get("task_input_contract"), dict) else {}
    carriers = (payload, parameters, contract)
    approval = next((e.payload for e in reversed(service.writer.event_log.read_all())
                     if e.type == APPROVED and e.origin in {"", "kernel"} and e.task_id == task_id), None) if task_id else None
    if not approval or approval.get("source_path"):
        return not any(str(c.get("source_ref") or "").startswith("artifacts/main-bot-prd/") for c in carriers)
    expected = {
        "source_ref": approval["artifact_ref"], "source_digest": approval["artifact_digest"],
        "prd_revision": approval["revision"],
    }
    if any(c.get(k) not in (None, "", v) for c in carriers for k, v in expected.items()):
        return False
    if action == "workflow-start":
        return True
    if payload.get("task_input_binding"):
        return (contract.get("task_id") == task_id and contract.get("source_ref") == approval["artifact_ref"]
                and contract.get("product_contract_ref") == approval["artifact_ref"])
    return bool(payload.get("prepare_workflow") or payload.get("kind", "auto") == "auto")


def guarded_workflow_action(service: Any, handler: Any, *, requested: ZfEvent,
                            action: str, requested_action: str, payload: dict) -> dict:
    """Serialize PRD changes with ordinary, chat and config-apply workflow actions."""
    from zf.core.state.locks import locked_path
    from zf.runtime.workflow_requests import load_workflow_request
    from zf.runtime.workflow_task_binding import project_request_task_id

    kwargs = dict(requested=requested, action=action, requested_action=requested_action, payload=payload)
    if action in {"workflow-config-propose", "workflow-config-validate"}:
        return handler(**kwargs)
    with locked_path(Path(service.state_dir) / "locks" / "workflow-preview-mutation"):
        if action in {"workflow-request", "workflow-start"}:
            task_id = str(payload.get("task_id") or "").strip()
            if not _matches_inline_source(service, action, task_id, payload):
                return service._failed(
                    requested=requested, action=action, requested_action=requested_action,
                    task_id=task_id, reason="Main Agent PRD source does not match the approved revision",
                    status_code=409, status="prd_source_mismatch",
                )
        if action in {"workflow-start", "workflow-submit", "workflow-config-apply"}:
            task_id = str(payload.get("task_id") or "").strip()
            request_id = str(payload.get("request_id") or "").strip()
            if action == "workflow-config-apply" and isinstance(payload.get("proposal_ref"), dict):
                from zf.runtime.workflow_proposal import load_workflow_proposal

                try:
                    proposal = load_workflow_proposal(service.state_dir, payload["proposal_ref"])
                    request_id = proposal["request_id"]
                except (OSError, KeyError, ValueError, TypeError):
                    return handler(**kwargs)  # Existing approval gate rejects the invalid proposal.
            if request_id and action != "workflow-start":
                try:
                    request = load_workflow_request(service.state_dir, request_id)
                except (OSError, ValueError):
                    return handler(**kwargs)
                if request:
                    task_id = project_request_task_id(service.state_dir, request) or str(request.get("task_id") or task_id)
                    if task_id and action == "workflow-config-apply" and request.get("workflow_input_manifest_ref"):
                        from zf.runtime.workflow_prepare import prepared_task_error

                        if reason := prepared_task_error(service.state_dir, request):
                            return service._failed(
                                requested=requested, action=action, requested_action=requested_action,
                                task_id=task_id, reason=reason, status_code=409, status="workflow_task_stale",
                            )
            review = prd_review_state(service.writer.event_log.read_all() if task_id else [], task_id)
            if reason := review["prd_blocker"]:
                return service._failed(
                    requested=requested, action=action, requested_action=requested_action,
                    task_id=task_id, reason=reason, status_code=409, status="prd_revision_stale",
                )
            if (payload.get("prd_review_event_id") or "") != review["prd_review_event_id"]:
                return service._failed(
                    requested=requested, action=action, requested_action=requested_action, task_id=task_id,
                    reason="A PRD draft was withdrawn. Reopen and review the workflow before starting.",
                    status_code=409, status="prd_review_required",
                )
            if "prd_review_event_id" in payload:
                # The evidence belongs to this review, not to the downstream workflow or config schema.
                kwargs["payload"] = {k: v for k, v in payload.items() if k != "prd_review_event_id"}
        return handler(**kwargs)
