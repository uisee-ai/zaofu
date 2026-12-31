"""Validation owned by Kanban collaboration and coding actions."""

from __future__ import annotations

from zf.runtime.channel_contracts import CHANNEL_PERMISSION_PROFILES
from zf.runtime.channel_provider_preflight import normalize_channel_dispatch_policy
from zf.runtime.research_templates import RESEARCH_TEMPLATES_BY_ID


def validate_collaboration_action_payload(
    action: str,
    payload: dict,
) -> str:
    if action == "kanban-plan-apply":
        plan_response = payload.get("plan_response")
        if not isinstance(plan_response, dict):
            return "plan_response is required"
        for field in (
            "request_event_id",
            "request_id",
            "revision",
            "question_id",
        ):
            if not str(plan_response.get(field) or "").strip():
                return f"plan_response.{field} is required"
        if plan_response.get("skipped") is not True and not str(plan_response.get("option_id") or "").strip():
            return "plan_response.option_id is required"
    if action in {
        "chat-orchestrator",
        "provider-dev-chat-start",
        "provider-dev-chat-send",
    }:
        profile_error = _permission_profile_error(payload)
        if profile_error:
            return profile_error
    if action == "channel-create-from-template":
        if not str(payload.get("template_id") or "").strip():
            return "template_id is required"
        if (
            payload.get("overrides") is not None
            and not isinstance(payload.get("overrides"), dict)
        ):
            return "overrides must be a mapping"
    if action == "channel-create-and-start":
        if not str(payload.get("template_id") or "").strip():
            return "template_id is required"
        if (
            payload.get("overrides") is not None
            and not isinstance(payload.get("overrides"), dict)
        ):
            return "overrides must be a mapping"
        if not any(
            str(payload.get(key) or "").strip()
            for key in ("message", "objective", "text")
        ):
            return "message or objective is required"
        try:
            normalize_channel_dispatch_policy(payload.get("dispatch_policy"))
        except ValueError as exc:
            return str(exc)
    if action == "channel-discussion-start":
        if not str(payload.get("channel_id") or "").strip():
            return "channel_id is required"
        if not any(
            str(payload.get(key) or "").strip()
            for key in ("message", "objective", "text")
        ):
            return "message or objective is required"
        try:
            normalize_channel_dispatch_policy(payload.get("dispatch_policy"))
        except ValueError as exc:
            return str(exc)
    if action == "research-start":
        if not str(payload.get("task_id") or "").strip():
            return "task_id is required"
        if not any(
            str(payload.get(key) or "").strip()
            for key in ("topic", "objective", "message")
        ):
            return "topic, objective, or message is required"
        template_id = str(payload.get("template_id") or "").strip()
        if template_id and template_id not in RESEARCH_TEMPLATES_BY_ID:
            allowed = ", ".join(sorted(RESEARCH_TEMPLATES_BY_ID))
            return f"template_id must be one of: {allowed}"
        if str(payload.get("channel_id") or "").strip():
            if not str(payload.get("request_id") or "").strip():
                return "channel-bound research requires request_id"
            try:
                request_revision = int(payload.get("request_revision"))
            except (TypeError, ValueError):
                request_revision = 0
            if request_revision < 1:
                return "channel-bound research requires request_revision"
    if action in {"workflow-start", "task-workflow-start"}:
        if not str(payload.get("task_id") or "").strip():
            return "task_id is required"
        if not str(payload.get("task_contract_digest") or "").strip():
            return "task_contract_digest is required"
        if not str(payload.get("route_id") or "").strip():
            return "route_id is required"
        if not any(
            str(payload.get(key) or "").strip()
            for key in ("objective", "message")
        ):
            return "objective or message is required"
        if (
            payload.get("parameters") is not None
            and not isinstance(payload.get("parameters"), dict)
        ):
            return "parameters must be a mapping"
    if action == "research-adopt":
        for key in (
            "result_event_id",
            "request_id",
            "request_revision",
            "artifact_ref",
            "artifact_digest",
            "summary",
        ):
            if payload.get(key) in (None, ""):
                return f"{key} is required"
        try:
            request_revision = int(payload.get("request_revision"))
        except (TypeError, ValueError):
            request_revision = 0
        if request_revision < 1:
            return "request_revision must be a positive integer"
    return ""


def _permission_profile_error(payload: dict) -> str:
    permission_profile = str(
        payload.get("permission_profile") or ""
    ).strip()
    normalized_profile = (
        permission_profile
        .lower()
        .replace("-", "_")
        .replace(" ", "_")
    )
    if (
        permission_profile
        and normalized_profile not in CHANNEL_PERMISSION_PROFILES
    ):
        return "permission_profile must be one of " + ", ".join(
            sorted(CHANNEL_PERMISSION_PROFILES)
        )
    if normalized_profile == "dangerous_full" and not _truthy(
        payload.get("dangerous_ack")
        or payload.get("permission_profile_ack")
        or payload.get("confirm_dangerous")
    ):
        return (
            "permission_profile dangerous_full requires "
            "dangerous_ack=true"
        )
    return ""


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


__all__ = ["validate_collaboration_action_payload"]
