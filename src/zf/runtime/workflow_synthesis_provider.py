"""Read-only OA provider invocation shared by synthesis and authorized program revisions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from zf.runtime.workflow_synthesis_support import WORKFLOW_SYNTHESIS_RESULT_SCHEMA, synthesis_prompt


class WorkflowSynthesisError(ValueError):
    pass


def invoke_synthesis_agent(
    *,
    config: Any,
    state_dir: Path,
    project_root: Path,
    request: Mapping[str, Any],
    requirement: Mapping[str, Any],
    operation_id: str,
    backend: str,
    agent: Any | None,
    catalog: Mapping[str, Any],
    correction_prompt: str = "",
) -> dict[str, Any]:
    if not backend:
        raise WorkflowSynthesisError(
            "synthesis backend is unavailable; use the manual FlowSpec path"
        )
    if agent is None:
        from zf.web.headless_agent import KanbanHeadlessAgent

        agent = KanbanHeadlessAgent(
            state_dir=state_dir,
            project_root=project_root,
        )
    prompt = correction_prompt or synthesis_prompt(
        request=request,
        requirement=requirement,
        catalog=catalog,
    )
    from zf.web.headless_agent import canonical_headless_backend

    oa_profile = config.workflow.orchestration.oa_profile
    oa = next(
        (
            role
            for role in config.roles
            if (role.instance_id or role.name) == oa_profile
        ),
        None,
    )
    provider_options = {}
    if (
        oa
        and canonical_headless_backend(backend) in {"codex-headless", "antigravity-headless"}
        and canonical_headless_backend(oa.backend) == canonical_headless_backend(backend)
    ):
        if oa.model:
            provider_options["model"] = oa.model
        if oa.model_reasoning_effort:
            provider_options["thinking_level"] = oa.model_reasoning_effort
    result = agent.run_turn(
        **provider_options,
        backend=backend,
        message=prompt,
        scope="project",
        thread_key=f"workflow-synthesis:{operation_id}",
        context={
            "project_id": str(request.get("project_id") or ""),
            "conversation_id": str(request.get("request_id") or ""),
            "turn_id": operation_id,
        },
        permission_profile="read_only",
    )
    if not bool(getattr(result, "ok", False)):
        reason = str(
            getattr(result, "error", "")
            or getattr(result, "status", "")
            or "provider unavailable"
        )
        raise WorkflowSynthesisError(f"workflow synthesis provider failed: {reason}")
    reply = str(getattr(result, "reply", "") or "").strip()
    if not reply:
        raise WorkflowSynthesisError("workflow synthesis provider returned no reply")
    try:
        parsed = json.loads(reply)
    except json.JSONDecodeError as exc:
        raise WorkflowSynthesisError(
            "workflow synthesis provider returned invalid JSON"
        ) from exc
    if not isinstance(parsed, dict):
        raise WorkflowSynthesisError(
            "workflow synthesis provider result must be an object"
        )
    if (
        not correction_prompt
        and "run_program" not in catalog
        and parsed.get("schema_version") == WORKFLOW_SYNTHESIS_RESULT_SCHEMA
        and "requirement_ref" not in parsed
    ):
        # Only live v1 turns can omit the path. Admission still checks explicit
        # references, request identity and the digest of the immutable input.
        if type(parsed.get("request_revision")) is not int:
            raise WorkflowSynthesisError("workflow synthesis request revision is stale")
        parsed["requirement_ref"] = request["requirement_spec_ref"]
    return parsed
