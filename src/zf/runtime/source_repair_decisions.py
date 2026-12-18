"""Controlled human-decision handlers for source-repair operator prompts.

``_emit_source_repair_not_allowed`` advertises ``approve_source_repair_once``,
``create_backlog_only``, and ``snooze`` in ``approval.requested`` payloads.
This helper consumes those decisions deterministically so valid operator
responses do not fall through to ``run.manager.human_decision.rejected``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter

SOURCE_REPAIR_OPERATOR_DECISIONS: frozenset[str] = frozenset({
    "approve_source_repair_once",
    "create_backlog_only",
    "snooze",
})


def find_source_repair_approval_request(
    events: list[ZfEvent],
    token: str,
) -> dict[str, Any]:
    """Locate an ``approval.requested`` (``repair_not_allowed``) event by ref."""
    if not token:
        return {}
    for event in reversed(events):
        if event.type != "approval.requested":
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if not payload.get("repair_not_allowed"):
            continue
        ref = str(
            payload.get("approval_ref")
            or payload.get("decision_token")
            or event.id
            or ""
        ).strip()
        if ref == token or event.id == token:
            return {**payload, "event_id": event.id, "event_type": event.type}
    return {}


def consume_source_repair_decision(
    *,
    writer: EventWriter,
    event: ZfEvent,
    token: str,
    decision: str,
    escalation: Mapping[str, Any],
    events: list[ZfEvent] | None = None,
    action: Mapping[str, Any],
    action_payload: Mapping[str, Any],
    applied_event_type: str,
    rejected_event_type: str,
) -> str | None:
    """Handle one source-repair operator decision; return 'applied'/'rejected'/None."""
    if decision not in SOURCE_REPAIR_OPERATOR_DECISIONS:
        return None

    resolved_escalation: Mapping[str, Any] = escalation
    if not resolved_escalation and events:
        resolved_escalation = find_source_repair_approval_request(events, token)

    payload = event.payload if isinstance(event.payload, dict) else {}
    reason = str(payload.get("reason") or "")
    source_escalation_id = str(resolved_escalation.get("event_id") or "")

    if decision == "approve_source_repair_once":
        if not resolved_escalation:
            writer.emit(
                rejected_event_type,
                actor="run-manager",
                task_id=event.task_id,
                causation_id=event.id,
                correlation_id=event.correlation_id,
                payload={
                    "schema_version": "run-manager.human-decision.v1",
                    "decision_token": token,
                    "source_event_id": event.id,
                    "decision": decision,
                    "reason": "matching source-repair escalation not found",
                },
            )
            return "rejected"
        accepted = writer.emit(
            "run.manager.repair.accepted",
            actor="run-manager",
            task_id=event.task_id,
            causation_id=event.id,
            correlation_id=event.correlation_id,
            payload={
                "schema_version": "run-manager.repair-acceptance.v1",
                "approval_scope": "once",
                "approved_decision_token": token,
                "source_escalation_event_id": source_escalation_id,
                "checkpoint_id": str(
                    action.get("checkpoint_id") or resolved_escalation.get("checkpoint_id") or ""
                ),
                "fingerprint": str(
                    action.get("fingerprint") or resolved_escalation.get("fingerprint") or ""
                ),
                "patch_area": list(
                    resolved_escalation.get("patch_area") or action.get("patch_area") or []
                ),
                "minimal_repro": str(
                    resolved_escalation.get("minimal_repro") or action.get("minimal_repro") or ""
                ),
                "reason": reason or "operator approved single-use source repair",
            },
        )
        writer.emit(
            applied_event_type,
            actor="run-manager",
            task_id=event.task_id,
            causation_id=event.id,
            correlation_id=event.correlation_id,
            payload={
                "schema_version": "run-manager.human-decision.v1",
                "decision_token": token,
                "source_event_id": event.id,
                "source_escalation_event_id": source_escalation_id,
                "decision": decision,
                "next_route": "source_repair_once",
                "repair_accepted_event_id": accepted.id,
                "reason": reason,
                **dict(action_payload),
            },
        )
        return "applied"

    next_route = "backlog_only" if decision == "create_backlog_only" else "snooze"
    writer.emit(
        applied_event_type,
        actor="run-manager",
        task_id=event.task_id,
        causation_id=event.id,
        correlation_id=event.correlation_id,
        payload={
            "schema_version": "run-manager.human-decision.v1",
            "decision_token": token,
            "source_event_id": event.id,
            "source_escalation_event_id": source_escalation_id,
            "decision": decision,
            "next_route": next_route,
            "reason": reason,
            **dict(action_payload),
        },
    )
    return "applied"


__all__ = [
    "SOURCE_REPAIR_OPERATOR_DECISIONS",
    "consume_source_repair_decision",
]
