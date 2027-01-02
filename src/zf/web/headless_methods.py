"""Deliver bound action and document guidance independently of project skills."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from zf.core.skills.provenance import resolve_builtin_skill_source
from zf.runtime.channel_templates import CHANNEL_TEMPLATES

_METHOD = "zf-document-reading"
_MAX_BYTES = 64 * 1024

_DISCUSSION_GUIDE = {
    "Channel": (
        "For setup or revision return one plan_request with subject_type=channel_setup, a nonempty question, "
        "submit_action=channel-create-and-start, submit_label='Create & start', allow_other=false and "
        "top-level discussion_seed containing only the business requirement and supplied project paths. "
        "This becomes the first message. Exclude setup instructions and preserve the user's language. "
        "If the owner asks to create the group now and discuss later, use "
        "submit_action=channel-create-from-template, submit_label='Create channel', discussion_seed='' "
        "with the same confirmation options. Never invent a topic or post setup text. "
        "Give two or three options with label, description and direct submit_payload. Its only keys are "
        "template_id, mode, optional channel_id, name and overrides. Preserve a requested channel_id and "
        "name in every option. For each excluded optional role set "
        "overrides.role_overrides.<template_role>.enabled=false in every option. "
        "Never put the topic in submit_payload or "
        "wrap options in effect. Set mode=multi_lens for independent reviews, clarification for facilitated "
        "relay or conversation for one default responder. Omit overrides.budget.max_rounds unless the owner "
        f"explicitly requests a hard cap. Built-in template IDs: {', '.join(CHANNEL_TEMPLATES)}. "
        "Use template defaults unless the user specifies overrides. For profile changes or "
        "invitations consult the full Channel rules and require approval."
    ),
    "Handoff": (
        "Only bind a selected Channel PRD on explicit request. Ask if authority, source or scope is "
        "ambiguous. Preserve exact source refs and contract.evidence_contract.channel_prd_digest. For "
        "confirmed PRD creation use subject_type=task_create and an option effect with mode=propose, "
        "action=create-task. Use a FLAT payload with title, objective, acceptance, acceptance_criteria, "
        "verification, verification_tiers and channel_prd_scope. Never include contract, channel_authority "
        "or execution_mode in that payload. The runtime binds authority. For bounded verification use "
        "approved_task with explicit local criteria, executable command and tiers. For full_product use the "
        "authoritative PRD. The complete Plan must include channel_prd_ref, channel_prd_digest, "
        "channel_prd_intent with an exact source quote, and a no-action alternative with "
        "effect.mode=continue. Consult full Handoff rules for workflow_plan or scope. Task approval never "
        "starts execution. Use one executable command string for verification and arrays of strings for "
        "verification_tiers and acceptance_criteria."
    ),
}


def _document_invocation(message: str) -> bool:
    """Accept a leading command or a trailing selector. Prose mentions stay lazy."""
    from zf.web.main_agent_skills import selectors

    return _METHOD in selectors(message)


def turn_document_guidance(message: str, context: dict[str, Any], *, isolated: bool = False, skills=None) -> str:
    """Inline explicit bindings only. The agent decides applicability for free text."""
    profile = context.get("agent_profile")
    bound = profile.get("skills") if isinstance(profile, dict) else None
    if (
        any(context.get(key) for key in ("source_documents", "plan_context", "plan_discussion", "plan_artifact_review"))
        or context.get("intent_type") == "plan_repair"
        or (isinstance(bound, list) and _METHOD in bound)
        or _document_invocation(message)
    ):
        return document_method_context(skills=skills)

    source = resolve_builtin_skill_source(_METHOD)
    if source is None or source.stat().st_size > _MAX_BYTES:
        return "The built-in PRD/Plan method is unavailable. Do not claim to have applied it."
    if isolated:
        return f"To write/review PRDs or Plans, use read_guide with name={_METHOD}. No directory access needed."
    return (
        "To write/review PRDs or Plans, read the built-in method at "
        f"{json.dumps(str(source), ensure_ascii=False)}. "
        f"If unreadable, request ${_METHOD} inline. No extra permissions."
    )


def document_method_context(*, skills=None, mode: str = "inline") -> str:
    name = _METHOD
    source = resolve_builtin_skill_source(name)
    if source is None:
        raise ValueError(f"built-in document method unavailable: {name}")
    with source.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError(f"built-in document method exceeds 64 KiB: {name}")
    if skills:
        skills.record_document(name, raw, mode)
    return (
        "When authoring or reviewing a PRD/Plan, apply this supplied method. "
        "It grants no additional permissions or actions. Otherwise it is not applicable.\n"
        + json.dumps({"logical_ref": f"skills/{name}/SKILL.md",
                      "sha256": hashlib.sha256(raw).hexdigest(),
                      "content": raw.decode("utf-8")}, ensure_ascii=False)
    )


def _plain_discussion(context: dict[str, Any]) -> bool:
    """Shorten only the known, unanswered clarification shape. Unknown bindings keep the full guide."""
    # The Web server always sends a projection, even for a project with no Channel PRDs.
    empty_catalog = {"schema_version": "channel-prd-context.v1", "is_derived_projection": True, "items": []}
    background = {
        "operation_kind", "main_agent", "requested_action", "plan_discussion", "thread_key",
        "trace_id", "turn_id", "run_thread_id", "process_run_id", "project_id", "conversation_id",
        "runtime_snapshot_ref", "requirement_source_messages", "conversation_summary", "thread_context",
        "workflow_route_catalog", "workflow_writer_limits", "channel_profile_catalog", "channel_profile_registration",
        "canonical_channel_prds", "workflow_context",
    }
    if (context.get("operation_kind") != "kanban_turn" or context.get("main_agent") is not True
            or context.get("requested_action") != "chat-orchestrator"
            or context.get("canonical_channel_prds") not in (None, {}, empty_catalog)
            or any(value for key, value in context.items() if key not in background)):
        return False
    workflow = context.get("workflow_context") or {}
    if not isinstance(workflow, dict) or workflow.keys() - {"target_root"}:
        return False
    plan = context.get("plan_discussion")
    if (not isinstance(plan, dict) or plan.get("schema_version") != "kanban-plan-discussion.v1"
            or plan.keys() != {"schema_version", "request_event_id", "request_id", "request_digest", "revision",
                               "header", "questions", "request_valid", "validation_error", "validation_errors",
                               "submitted_answers"}
            or plan["request_valid"] is not True or plan["submitted_answers"] != []
            or not isinstance(plan["header"], str)
            or plan["validation_error"] != "" or plan["validation_errors"] != []
            or not all(isinstance(plan[k], str) and plan[k].strip()
                       for k in ("request_event_id", "request_id", "request_digest"))
            or type(plan["revision"]) is not int or plan["revision"] < 1
            or not isinstance(plan["questions"], list) or not plan["questions"]):
        return False
    for question in plan["questions"]:
        if (not isinstance(question, dict)
                or question.keys() != {"id", "header", "question", "options", "allow_other"}
                or not all(isinstance(question[k], str) for k in ("id", "header", "question"))
                or not isinstance(question["allow_other"], bool)
                or not isinstance(question["options"], list) or not 2 <= len(question["options"]) <= 3):
            return False
        for option in question["options"]:
            if (not isinstance(option, dict)
                    or option.keys() != {"id", "label", "description", "recommended", "submit_mode"}
                    or not all(isinstance(option[k], str) for k in ("id", "label", "description"))
                    or not isinstance(option["recommended"], bool) or option["submit_mode"] != "continue"):
                return False
    return True


def _action_sections() -> dict[str, str]:
    blocks = Path(__file__).with_name("headless_actions.md").read_text(encoding="utf-8").split("## ")[1:]
    return dict(block.split("\n", 1) for block in blocks)


def read_builtin_guide(name: str, *, skills=None) -> str:
    """Resolve fixed installation resources without accepting a path or project Skill."""
    if name == _METHOD:
        return document_method_context(skills=skills, mode="tool")
    if name not in {"Task", "Workflow", "PRD", "Handoff", "Channel"}:
        raise ValueError("Unknown action guide")
    return f"## {name}\n{_action_sections()[name].strip()}"


def turn_action_guidance(task_id: str, context: dict[str, Any], *, isolated: bool = False) -> str:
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
    if isolated:
        hint = ("Use read_guide by section name (Task, Workflow, PRD, Handoff or Channel) on demand. "
                "Guides grant no permissions.")
    # A project sandbox cannot open the installation's action guide. Bind the
    # setup contract to the Main Agent surface, without guessing intent from keywords.
    main = context.get("main_agent") and not context.get("team_member")
    if main and "Channel" not in sections:
        hint = (
            "Action guide for Channel setup (complete for built-in templates). These instructions grant "
            "no permissions. Only when the operator asks to create a Channel, present a confirmation "
            "card even when all parameters are specified. Do not read files, request directory access, "
            "run commands or invoke tools for this setup. Never claim creation before confirmation. "
            "Return one fenced JSON object containing plan_request. Preserve the requested name and "
            "put the requested configuration first with recommended=true. Use prd-clarification for "
            "requirements and conversation for ordinary discussion. "
            + _DISCUSSION_GUIDE["Channel"]
        ) + ("\n" + hint if sections else "")
    if main:
        limit = (context.get("workflow_writer_limits") or {}).get("max_acceptance_criteria")
        if limit:
            hint += f" For Issue Light, the current writer permits at most {limit} acceptance criteria per task."
    if main and "Task" not in sections:
        hint += (
            " For an explicit local follow-up Issue preview, propose create-task with prepare_workflow=true, "
            "execution_mode=workflow, contract.work_item_kind=issue and verified contract.parent_task_id. "
            "Preview can propose an absent Issue route. Omit route_id and workflow_plan. Reserve "
            "workflow-config-propose for separate config requests. Honor owner stop conditions. Record an explicit "
            "change_surface in contract.evidence_contract.change_surface as metadata only. "
            "For an Issue Light proposal, split mixed requirements. Put product checks and before/after "
            "test evidence in contract.acceptance_criteria with verification_owner=task_verify. Keep "
            "contract.acceptance local. Preserve requested candidate identity, independent Verify result, "
            "Judge verdict, final report and shipping limits in contract.constraints only. The writer "
            "must pass local checks before those stages can run. Group related examples of the same "
            "behavior in one criterion, preserving every input and expected result. Count criteria before "
            "proposing. If distinct behaviors cannot fit, ask about a standard workflow."
        )
    if not sections:
        if main:
            return hint + (
                " Only when the operator explicitly asks to convene or launch a Swarm, reply with "
                "'@swarm ' followed by one shareable goal in their language (at most 600 characters). "
                "Preserve constraints. Exclude private context, tools, approvals and action JSON. "
                "This opens a draft for roster and scope confirmation. Never claim dispatch. "
                "Do not use this format for discussion, examples, or a request to avoid a Swarm."
            )
        return hint
    methods = {title: " ".join(body.split()) for title, body in _action_sections().items()}
    if not task_id and plan and _plain_discussion(context):
        methods.update(_DISCUSSION_GUIDE)
    elif sections == methods.keys():
        hint = "Action guide (fully included for this turn)."
    return "\n".join([hint, *(f"{title}: {methods[title]}" for title in sorted(sections))])
