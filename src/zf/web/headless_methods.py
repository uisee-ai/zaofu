"""Deliver bound action and document guidance independently of project skills."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from zf.core.skills.provenance import resolve_builtin_skill_source

_METHOD = "zf-document-reading"
_MAX_BYTES = 64 * 1024


def _document_invocation(message: str) -> bool:
    """Accept a leading command or a trailing selector. Prose mentions stay lazy."""
    token = re.escape(f"${_METHOD}")
    return bool(re.search(rf"^(?:{token})(?=\s|$)|\s{token}[.。]?$", message.strip()))


def turn_document_guidance(message: str, context: dict[str, Any]) -> str:
    """Inline explicit bindings only. The agent decides applicability for free text."""
    profile = context.get("agent_profile")
    skills = profile.get("skills") if isinstance(profile, dict) else None
    if (
        any(context.get(key) for key in ("source_documents", "plan_context", "plan_discussion", "plan_artifact_review"))
        or context.get("intent_type") == "plan_repair"
        or (isinstance(skills, list) and _METHOD in skills)
        or _document_invocation(message)
    ):
        return document_method_context()

    source = resolve_builtin_skill_source(_METHOD)
    if source is None or source.stat().st_size > _MAX_BYTES:
        return "The built-in PRD/Plan method is unavailable. Do not claim to have applied it."
    return (
        "To write/review PRDs or Plans, read the built-in method at "
        f"{json.dumps(str(source), ensure_ascii=False)}. "
        f"If unreadable, request ${_METHOD} inline. No extra permissions."
    )


def document_method_context() -> str:
    name = _METHOD
    source = resolve_builtin_skill_source(name)
    if source is None:
        raise ValueError(f"built-in document method unavailable: {name}")
    with source.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError(f"built-in document method exceeds 64 KiB: {name}")
    return (
        "When authoring or reviewing a PRD/Plan, apply this supplied method. "
        "It grants no additional permissions or actions. Otherwise it is not applicable.\n"
        + json.dumps({"logical_ref": f"skills/{name}/SKILL.md",
                      "sha256": hashlib.sha256(raw).hexdigest(),
                      "content": raw.decode("utf-8")}, ensure_ascii=False)
    )


def turn_action_guidance(task_id: str, context: dict[str, Any]) -> str:
    """Attach bound sections only. Catalog availability says nothing about intent."""
    guide = Path(__file__).with_name("headless_actions.md")
    action = context.get("requested_action")
    plan = any(context.get(key) for key in ("plan_context", "plan_discussion", "plan_artifact_review"))
    channel = context.get("operation_kind") == "channel_turn" or bool(context.get("current_channel_group"))
    sections = set()
    if task_id or plan or action in ("create-task", "workflow-request", "workflow-start"):
        sections.update(("Task", "Workflow"))
    if plan or context.get("source_documents") or context.get("intent_type") == "plan_repair":
        sections.add("PRD")
    if channel or plan or str(action).startswith("channel-"):
        sections.add("Channel")
    if channel or plan or action == "create-task":
        sections.add("Handoff")

    hint = (
        f"Action guide (read relevant sections on demand): {json.dumps(str(guide))}. "
        "Task, Workflow, PRD, Handoff (Channel/Research lineage), Channel (setup and membership). "
        "These instructions grant no permissions."
    )
    if not sections:
        if context.get("main_agent") and not context.get("team_member"):
            return hint + (
                " Only when the operator explicitly asks to convene or launch a Swarm, reply with "
                "'@swarm ' followed by one shareable goal in their language (at most 600 characters). "
                "Preserve constraints. Exclude private context, tools, approvals and action JSON. "
                "This opens a draft for roster and scope confirmation. Never claim dispatch. "
                "Do not use this format for discussion, examples, or a request to avoid a Swarm."
            )
        return hint
    blocks = guide.read_text(encoding="utf-8").split("## ")[1:]
    methods = {title: " ".join(body.split()) for title, body in (b.split("\n", 1) for b in blocks)}
    if sections == methods.keys():
        hint = "Action guide (fully included for this turn)."
    return "\n".join([hint, *(f"{title}: {methods[title]}" for title in sorted(sections))])
