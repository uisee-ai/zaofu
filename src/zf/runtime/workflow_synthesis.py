"""Typed Workflow Synthesis caller and deterministic result admission."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from zf.core.events import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_synthesis_provider import WorkflowSynthesisError, invoke_synthesis_agent as _invoke_synthesis_agent
from zf.runtime.workflow_request_routing import synthesis_request_is_ready
from zf.runtime.workflow_program_proposal import DRAFT_REF, SYNTHESIS_V2, freeze_program
from zf.runtime.workflow_synthesis_support import (
    ALLOWED_FLOW_FAMILIES,
    COMPLETION_KEYS as _COMPLETION_KEYS,
    FLOW_SPEC_KEYS as _FLOW_SPEC_KEYS,
    RESULT_KEYS as _RESULT_KEYS,
    WORKFLOW_SYNTHESIS_RESULT_SCHEMA,
    admission_catalog as _admission_catalog,
    admission_contract,
    normalized_strings as _strings,
    safe_component as _safe_component,
)
from zf.runtime.workflow_synthesis_generic import (
    FLOW_PARAMETER_KEYS as _FLOW_PARAMETER_KEYS,
    GenericWorkflowSynthesisError,
    admit_generic_workflow_selection,
    canonical_flow_family as _canonical_flow_family,
)
from zf.runtime.workflow_operation import (
    WorkflowOperationService,
    load_workflow_operation,
    stable_operation_id,
)
from zf.runtime.workflow_requests import (
    WorkflowRequestError,
    bind_workflow_synthesis_operation,
    bind_workflow_synthesis_result,
    hydrate_workflow_requirement,
    load_workflow_request,
)


WORKFLOW_SYNTHESIS_OPERATION_TYPE = "workflow_synthesis"
WORKFLOW_SYNTHESIS_PROPOSAL_RETRY_LIMIT = 3


@dataclass(frozen=True)
class WorkflowSynthesisOutcome:
    operation_id: str
    request_hash: str
    result: dict[str, Any]
    result_ref: dict[str, Any]
    request_projection: dict[str, Any]
    replayed: bool = False


@dataclass(frozen=True)
class WorkflowSynthesisQueueOutcome:
    operation_id: str
    request_hash: str
    request_id: str
    status: str
    created: bool = False
    replayed: bool = False


def enqueue_workflow_synthesis(
    *,
    state_dir: Path,
    project_root: Path,
    config: Any,
    writer: EventWriter,
    request_id: str,
    actor: str,
    backend: str,
    operation_context: Mapping[str, Any] | None = None,
    causation_id: str = "",
) -> WorkflowSynthesisQueueOutcome:
    """Persist one synthesis operation without invoking its Provider."""

    prepared = _prepare_synthesis_operation(
        state_dir=state_dir,
        project_root=project_root,
        config=config,
        request_id=request_id,
        actor=actor,
        backend=backend,
        operation_context=operation_context,
    )
    service = WorkflowOperationService(
        state_dir=Path(state_dir),
        event_log=writer.event_log,
        event_writer=writer,
    )
    ensured = service.ensure_operation(
        workflow_run_id=prepared["workflow_run_id"],
        operation_id=prepared["operation_id"],
        operation_type=WORKFLOW_SYNTHESIS_OPERATION_TYPE,
        request=prepared["operation_request"],
        parent_stage_id="workflow-synthesis",
        parent_operation_id=str((operation_context or {}).get("retry_of_operation_id") or ""),
        causation_id=causation_id,
        correlation_id=request_id,
    )
    if ensured.status == "divergent":
        raise WorkflowSynthesisError(
            "workflow synthesis operation request diverged"
        )
    status = {
        "requested": "queued",
        "running": "running",
        "settled": "settled",
        "failed": "failed",
        "blocked": "blocked",
        "superseded": "superseded",
        "cancelled": "cancelled",
    }.get(ensured.status, ensured.status)
    bind_workflow_synthesis_operation(
        state_dir,
        request_id=request_id,
        request_revision=prepared["revision"],
        operation_id=ensured.operation_id,
        request_hash=ensured.request_hash,
        actor=actor,
        writer=writer,
        retry_of_operation_id=str((operation_context or {}).get("retry_of_operation_id") or ""),
    )
    if ensured.created:
        writer.append(ZfEvent(
            type="workflow.synthesis.queued",
            actor=actor,
            causation_id=causation_id or None,
            correlation_id=request_id,
            payload={
                "request_id": request_id,
                "request_revision": prepared["revision"],
                "operation_id": ensured.operation_id,
                "request_hash": ensured.request_hash,
                "backend": backend,
                "status": "queued",
            },
        ))
    return WorkflowSynthesisQueueOutcome(
        operation_id=ensured.operation_id,
        request_hash=ensured.request_hash,
        request_id=request_id,
        status=status,
        created=ensured.created,
        replayed=ensured.replay_hit,
    )


def run_workflow_synthesis(
    *,
    state_dir: Path,
    project_root: Path,
    config: Any,
    writer: EventWriter,
    request_id: str,
    actor: str,
    backend: str = "",
    candidate_result: Mapping[str, Any] | None = None,
    agent: Any | None = None,
    operation_context: Mapping[str, Any] | None = None,
    causation_id: str = "",
    resume_running: bool = False,
) -> WorkflowSynthesisOutcome:
    """Run or admit one synthesis result through a Workflow Operation."""

    state_dir = Path(state_dir)
    prepared = _prepare_synthesis_operation(
        state_dir=state_dir,
        project_root=project_root,
        config=config,
        request_id=request_id,
        actor=actor,
        backend=backend,
        operation_context=operation_context,
    )
    request = prepared["request"]
    requirement_ref = prepared["requirement_ref"]
    requirement_digest = prepared["requirement_digest"]
    revision = prepared["revision"]
    workflow_run_id = prepared["workflow_run_id"]
    operation_id = prepared["operation_id"]
    operation_request = prepared["operation_request"]
    service = WorkflowOperationService(
        state_dir=state_dir,
        event_log=writer.event_log,
        event_writer=writer,
    )
    ensured = service.ensure_operation(
        workflow_run_id=workflow_run_id,
        operation_id=operation_id,
        operation_type=WORKFLOW_SYNTHESIS_OPERATION_TYPE,
        request=operation_request,
        parent_stage_id="workflow-synthesis",
        parent_operation_id=str((operation_context or {}).get("retry_of_operation_id") or ""),
        causation_id=causation_id,
        correlation_id=request_id,
    )
    if ensured.status == "divergent":
        raise WorkflowSynthesisError(
            "workflow synthesis operation request diverged"
        )
    if ensured.status == "settled":
        return _replay_settled_synthesis(
            state_dir=state_dir,
            writer=writer,
            request=request,
            operation_id=operation_id,
            request_hash=ensured.request_hash,
            actor=actor,
        )
    if ensured.status == "running" and resume_running:
        prepared_result = _prepared_synthesis_result(
            state_dir=state_dir,
            writer=writer,
            operation_id=operation_id,
            request=request,
        )
        if prepared_result is not None:
            return _settle_synthesis_result(
                state_dir=state_dir,
                writer=writer,
                service=service,
                request=request,
                admitted=prepared_result[0],
                result_ref=prepared_result[1],
                operation_id=operation_id,
                request_hash=ensured.request_hash,
                workflow_run_id=workflow_run_id,
                revision=revision,
                requirement_digest=requirement_digest,
                actor=actor,
                causation_id=causation_id,
            )
        writer.append(ZfEvent(
            type="workflow.synthesis.retried",
            actor=actor,
            causation_id=causation_id or None,
            correlation_id=request_id,
            payload={
                "request_id": request_id,
                "request_revision": revision,
                "operation_id": operation_id,
                "request_hash": ensured.request_hash,
                "reason": "recover running synthesis operation",
            },
        ))
    elif ensured.status in {
        "running",
        "reserved",
        "failed",
        "blocked",
        "superseded",
        "cancelled",
    }:
        raise WorkflowSynthesisError(
            f"workflow synthesis operation cannot start from {ensured.status}"
        )

    if ensured.status != "running":
        service.mark_started(
            operation_id=operation_id,
            request_hash=ensured.request_hash,
            workflow_run_id=workflow_run_id,
            causation_id=causation_id,
            correlation_id=request_id,
        )
    writer.append(ZfEvent(
        type="workflow.synthesis.requested",
        actor=actor,
        causation_id=causation_id or None,
        correlation_id=request_id,
        payload={
            "request_id": request_id,
            "request_revision": revision,
            "operation_id": operation_id,
            "request_hash": ensured.request_hash,
            "requirement_spec_ref": requirement_ref,
            "requirement_spec_digest": requirement_digest,
            "backend": backend,
        },
    ))
    try:
        from zf.runtime.workflow_synthesis_recovery import reusable_synthesis_candidate
        reusable = reusable_synthesis_candidate(
            state_dir, operation_context or {}, request=request, writer=writer,
        )
        from zf.runtime.workflow_synthesis_input_correction import admit_with_source_correction
        admitted = admit_with_source_correction(
            prepared, state_dir=state_dir, project_root=project_root, config=config, writer=writer,
            request_hash=ensured.request_hash, supplied=candidate_result if isinstance(candidate_result, Mapping) else reusable,
            agent=agent, backend=backend, resume=resume_running, causation_id=causation_id,
        )
        result_ref = write_immutable_json_sidecar(
            state_dir,
            admitted,
            root=f"workflow/synthesis/{_safe_component(request_id)}/results",
            kind="workflow_synthesis_result",
            schema_version=admitted["schema_version"],
            created_by="workflow-synthesis-admission",
            source_event_id=causation_id,
        )
        writer.append(ZfEvent(
            type="workflow.synthesis.result.prepared",
            actor=actor,
            causation_id=causation_id,
            correlation_id=request_id,
            payload={
                "request_id": request_id,
                "request_revision": revision,
                "operation_id": operation_id,
                "request_hash": ensured.request_hash,
                "result_ref": result_ref,
            },
        ))
        return _settle_synthesis_result(
            state_dir=state_dir,
            writer=writer,
            service=service,
            request=request,
            admitted=admitted,
            result_ref=result_ref,
            operation_id=operation_id,
            request_hash=ensured.request_hash,
            workflow_run_id=workflow_run_id,
            revision=revision,
            requirement_digest=requirement_digest,
            actor=actor,
            causation_id=causation_id,
        )
    except Exception as exc:
        current = load_workflow_operation(writer.event_log, operation_id) or {}
        current_status = str(current.get("status") or "")
        if current_status not in {
            "settled",
            "cancelled",
            "superseded",
            "blocked",
            "suspended",
            "failed",
        }:
            service.fail(
                operation_id=operation_id,
                request_hash=ensured.request_hash,
                workflow_run_id=workflow_run_id,
                reason=str(exc),
                causation_id=causation_id,
                correlation_id=request_id,
            )
        writer.append(ZfEvent(
            type=(
                "workflow.synthesis.result.discarded"
                if current_status in {"cancelled", "superseded"}
                else "workflow.synthesis.failed"
            ),
            actor=actor,
            causation_id=causation_id or None,
            correlation_id=request_id,
            payload={
                "request_id": request_id,
                "request_revision": revision,
                "operation_id": operation_id,
                "reason": str(exc)[:512],
                "operation_status": current_status,
            },
        ))
        if isinstance(exc, WorkflowSynthesisError):
            raise
        raise WorkflowSynthesisError(str(exc)) from exc


def _prepared_synthesis_result(
    *,
    state_dir: Path,
    writer: EventWriter,
    operation_id: str,
    request: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    prepared = next((
        event
        for event in reversed(writer.event_log.read_all())
        if event.type == "workflow.synthesis.result.prepared"
        and str((event.payload or {}).get("operation_id") or "")
        == operation_id
    ), None)
    if prepared is None:
        return None
    descriptor = (prepared.payload or {}).get("result_ref")
    if not isinstance(descriptor, Mapping):
        raise WorkflowSynthesisError(
            "prepared workflow synthesis result has no immutable ref"
        )
    result = hydrate_sidecar_ref(state_dir, dict(descriptor)).payload
    if not isinstance(result, dict):
        raise WorkflowSynthesisError(
            "prepared workflow synthesis result is unreadable"
        )
    if (
        result.get("schema_version") not in {WORKFLOW_SYNTHESIS_RESULT_SCHEMA, SYNTHESIS_V2}
        or str(result.get("operation_id") or "") != operation_id
        or str(result.get("request_id") or "")
        != str(request.get("request_id") or "")
        or int(result.get("request_revision") or 0)
        != int(request.get("revision") or 0)
        or str(result.get("requirement_digest") or "")
        != str(request.get("requirement_spec_digest") or "")
        or _canonical_flow_family(result.get("selected_flow_family"))
        not in ALLOWED_FLOW_FAMILIES
    ):
        raise WorkflowSynthesisError(
            "prepared workflow synthesis result identity is invalid"
        )
    return result, dict(descriptor)


def _settle_synthesis_result(
    *,
    state_dir: Path,
    writer: EventWriter,
    service: WorkflowOperationService,
    request: Mapping[str, Any],
    admitted: dict[str, Any],
    result_ref: dict[str, Any],
    operation_id: str,
    request_hash: str,
    workflow_run_id: str,
    revision: int,
    requirement_digest: str,
    actor: str,
    causation_id: str,
) -> WorkflowSynthesisOutcome:
    request_id = str(request.get("request_id") or "")
    _require_synthesis_operation_open(
        writer,
        operation_id=operation_id,
    )
    service.settle(
        operation_id=operation_id,
        request_hash=request_hash,
        workflow_run_id=workflow_run_id,
        admitted_call_result_ref=result_ref,
        causation_id=causation_id,
        correlation_id=request_id,
    )
    settled = load_workflow_operation(writer.event_log, operation_id) or {}
    if str(settled.get("status") or "") != "settled":
        raise WorkflowSynthesisError(
            "workflow synthesis result lost the terminal-state race"
        )
    projection = bind_workflow_synthesis_result(
        state_dir,
        request_id=request_id,
        request_revision=revision,
        requirement_digest=requirement_digest,
        synthesis_ref=result_ref,
        synthesis_digest=str(result_ref.get("sha256") or ""),
        selected_flow_family=str(admitted["selected_flow_family"]),
        open_questions=list(admitted["open_questions"]),
        actor=actor,
        writer=writer,
    )
    return WorkflowSynthesisOutcome(
        operation_id=operation_id,
        request_hash=request_hash,
        result=admitted,
        result_ref=result_ref,
        request_projection=projection,
    )


def _require_synthesis_operation_open(
    writer: EventWriter,
    *,
    operation_id: str,
) -> None:
    current = load_workflow_operation(writer.event_log, operation_id) or {}
    status = str(current.get("status") or "")
    if status in {"cancelled", "superseded", "suspended", "blocked", "failed"}:
        raise WorkflowSynthesisError(
            f"workflow synthesis operation is terminal: {status}"
        )


def consume_workflow_synthesis_operations(
    *,
    state_dir: Path,
    project_root: Path,
    config: Any,
    writer: EventWriter,
    agent: Any | None = None,
    limit: int = 1,
) -> int:
    from zf.runtime.workflow_synthesis_consumer import (
        consume_workflow_synthesis_operations as consume,
    )

    return consume(
        state_dir=state_dir,
        project_root=project_root,
        config=config,
        writer=writer,
        agent=agent,
        limit=limit,
    )


def _prepare_synthesis_operation(
    *,
    state_dir: Path,
    project_root: Path,
    config: Any,
    request_id: str,
    actor: str,
    backend: str,
    operation_context: Mapping[str, Any] | None,
) -> dict[str, Any]:
    request = load_workflow_request(state_dir, request_id)
    if not request:
        raise WorkflowSynthesisError(
            f"workflow request not found: {request_id}"
        )
    if not synthesis_request_is_ready(request):
        raise WorkflowSynthesisError(
            "workflow synthesis requires a ready request"
        )
    requirement_ref = str(request.get("requirement_spec_ref") or "")
    requirement_digest = str(request.get("requirement_spec_digest") or "")
    try:
        requirement = hydrate_workflow_requirement(state_dir, request)
    except WorkflowRequestError as exc:
        raise WorkflowSynthesisError(str(exc)) from exc
    revision = int(request.get("revision") or 0)
    workflow_run_id = f"workflow-request:{request_id}:r{revision}"
    operation_id = stable_operation_id(
        workflow_run_id=workflow_run_id,
        parent_stage_id="workflow-synthesis",
        operation_key=("select-flow:retry:" + str(operation_context["retry_of_operation_id"])
                       if operation_context and operation_context.get("retry_of_operation_id")
                       else "select-flow"),
        operation_type=WORKFLOW_SYNTHESIS_OPERATION_TYPE,
    )
    catalog = _admission_catalog(config, project_root, requirement=requirement)
    if (operation_context or {}).get("author_program") is True:
        from zf.runtime.workflow_program_proposal import program_policy
        catalog["run_program"] = program_policy(catalog, config)
        if (operation_context or {}).get("allow_program_revision") is True:
            catalog["run_program"].update(revision_mode="bounded", max_program_revisions=3)
        if request.get("kind") == "prd":
            catalog["run_program"]["software_request"] = True
            policy = getattr(getattr(config, "workflow", None), "product_milestone_policy", {})
            if policy:
                catalog["run_program"]["product_milestone_policy"] = policy
    operation_request = {
        "request_id": request_id,
        "request_revision": revision,
        "requirement_ref": requirement_ref,
        "requirement_digest": requirement_digest,
        **admission_contract(catalog),
        "adapter_skill_plan_ref": str(
            request.get("skill_adapter_plan_ref") or ""
        ),
        "project_constraints": list(requirement.get("constraints") or []),
        "access": "read_only",
        "actor": actor,
        "backend": backend,
        "operation_context": dict(operation_context or {}),
    }
    return {
        "request": request,
        "requirement": requirement,
        "requirement_ref": requirement_ref,
        "requirement_digest": requirement_digest,
        "revision": revision,
        "workflow_run_id": workflow_run_id,
        "operation_id": operation_id,
        "catalog": catalog,
        "operation_request": operation_request,
    }


def _hydrate_operation_request(
    state_dir: Path,
    operation: Mapping[str, Any],
) -> dict[str, Any]:
    descriptor = operation.get("request_ref")
    if not isinstance(descriptor, Mapping):
        raise WorkflowSynthesisError(
            "workflow synthesis operation has no request ref"
        )
    payload = hydrate_sidecar_ref(state_dir, dict(descriptor)).payload
    request = payload.get("request") if isinstance(payload, Mapping) else None
    if not isinstance(request, Mapping):
        raise WorkflowSynthesisError(
            "workflow synthesis operation request is unreadable"
        )
    return dict(request)


def _build_synthesis_proposal(
    *,
    state_dir: Path,
    outcome: WorkflowSynthesisOutcome,
    operation_context: Mapping[str, Any],
    actor: str,
) -> dict[str, Any]:
    from zf.runtime.workflow_synthesis_proposal import (
        WorkflowSynthesisProposalError,
        build_synthesis_proposal,
    )

    try:
        return build_synthesis_proposal(
            state_dir=state_dir,
            result=outcome.result,
            result_ref=outcome.result_ref,
            operation_context=operation_context,
            actor=actor,
        )
    except WorkflowSynthesisProposalError as exc:
        raise WorkflowSynthesisError(str(exc)) from exc


def _admit_result(
    result: Mapping[str, Any],
    *,
    request: Mapping[str, Any],
    catalog: Mapping[str, Any],
    state_dir: Path,
    project_root: Path,
    operation_id: str,
) -> dict[str, Any]:
    version = result.get("schema_version")
    v2 = version == SYNTHESIS_V2
    if v2 and not catalog.get("run_program"):
        raise WorkflowSynthesisError("authored program synthesis was not requested")
    unknown = sorted(set(result) - (_RESULT_KEYS | {"returned_program"} if v2 else _RESULT_KEYS))
    if unknown:
        raise WorkflowSynthesisError(
            "workflow synthesis result has unsupported fields: "
            + ", ".join(unknown)
        )
    if not v2 and version != WORKFLOW_SYNTHESIS_RESULT_SCHEMA:
        raise WorkflowSynthesisError(
            f"workflow synthesis schema_version must be "
            f"{WORKFLOW_SYNTHESIS_RESULT_SCHEMA}"
        )
    request_id = str(request.get("request_id") or "")
    revision = int(request.get("revision") or 0)
    requirement_ref = str(request.get("requirement_spec_ref") or "")
    requirement_digest = str(request.get("requirement_spec_digest") or "")
    if str(result.get("request_id") or "") != request_id:
        raise WorkflowSynthesisError("workflow synthesis request_id is stale")
    if int(result.get("request_revision") or 0) != revision:
        raise WorkflowSynthesisError(
            "workflow synthesis request revision is stale"
        )
    if str(result.get("requirement_ref") or "") != requirement_ref or str(
        result.get("requirement_digest") or ""
    ) != requirement_digest:
        raise WorkflowSynthesisError(
            "workflow synthesis requirement identity is stale"
        )
    flow_family = _canonical_flow_family(result.get("selected_flow_family"))
    if flow_family not in ALLOWED_FLOW_FAMILIES:
        raise WorkflowSynthesisError(
            f"unsupported workflow flow family: {flow_family!r}"
        )
    short_spec = result.get("short_flow_spec")
    if not isinstance(short_spec, Mapping):
        raise WorkflowSynthesisError(
            "workflow synthesis short_flow_spec must be an object"
        )
    unknown_spec = sorted(set(short_spec) - (_FLOW_SPEC_KEYS | {"program_ref"} if v2 else _FLOW_SPEC_KEYS))
    if unknown_spec:
        raise WorkflowSynthesisError(
            "short FlowSpec has unsupported fields: "
            + ", ".join(unknown_spec)
        )
    if _canonical_flow_family(short_spec.get("flow_family")) != flow_family:
        raise WorkflowSynthesisError(
            "short FlowSpec family does not match selected flow family"
        )
    parameters = short_spec.get("parameters") or {}
    if not isinstance(parameters, Mapping):
        raise WorkflowSynthesisError(
            "short FlowSpec parameters must be an object"
        )
    unknown_parameters = sorted(set(parameters) - _FLOW_PARAMETER_KEYS)
    if unknown_parameters:
        raise WorkflowSynthesisError(
            "short FlowSpec parameters contain unsupported fields: "
            + ", ".join(unknown_parameters)
        )
    lanes = parameters.get("lanes")
    if lanes is not None and (
        isinstance(lanes, bool)
        or not isinstance(lanes, int)
        or lanes < 1
        or lanes > 64
    ):
        raise WorkflowSynthesisError(
            "short FlowSpec lanes must be an integer between 1 and 64"
        )
    if "plan_review" in parameters:
        from zf.core.config.plan_review import resolve_plan_review
        if flow_family != "PrdFlow":
            raise WorkflowSynthesisError("plan_review requires PrdFlow")
        try:
            resolve_plan_review(parameters)
        except ValueError as exc:
            raise WorkflowSynthesisError(str(exc)) from exc
    pipeline = parameters.get("task_pipeline")
    critic_enabled = parameters.get("plan_critic_enabled")
    if "plan_critic_enabled" in parameters and (flow_family != "PrdFlow" or type(critic_enabled) is not bool):
        raise WorkflowSynthesisError("plan_critic_enabled requires PrdFlow and a boolean")
    if "plan_mode" in parameters:
        pm = str(parameters.get("plan_mode") or "").strip().lower()
        if flow_family != "PrdFlow" or pm not in {"full", "task_map_only"}:
            raise WorkflowSynthesisError("plan_mode requires PrdFlow and value full|task_map_only")
    if "prd_readiness" in parameters:
        pr = str(parameters.get("prd_readiness") or "").strip().lower()
        if flow_family != "PrdFlow" or pr not in {"raw", "approved"}:
            raise WorkflowSynthesisError("prd_readiness requires PrdFlow and value raw|approved")
    if "change_surface" in parameters:
        cs = str(parameters.get("change_surface") or "").strip().lower()
        if flow_family != "PrdFlow" or cs not in {"auto", "library", "backend_library", "api", "ui", "fullstack"}:
            raise WorkflowSynthesisError("change_surface requires PrdFlow and valid surface")
    if "skip_scan" in parameters and (flow_family != "PrdFlow" or type(parameters.get("skip_scan")) is not bool):
        raise WorkflowSynthesisError("skip_scan requires PrdFlow and a boolean")
    if pipeline is not None:
        from zf.runtime.workflow_task_pipeline_inputs import validate_prd_task_pipeline
        try:
            validate_prd_task_pipeline(pipeline, family=flow_family, lanes=lanes)
        except ValueError as exc:
            raise WorkflowSynthesisError(str(exc)) from exc
    for key in ("strictness", "pattern_id"):
        value = parameters.get(key)
        if value is not None and (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > 128
        ):
            raise WorkflowSynthesisError(
                f"short FlowSpec {key} must be a non-empty bounded string"
            )
    rationale = str(result.get("decision_rationale") or "").strip()
    if not rationale:
        raise WorkflowSynthesisError(
            "workflow synthesis decision_rationale is required"
        )
    requested_roles = _strings(result.get("requested_roles"))
    requested_skills = _strings(result.get("requested_skills"))
    requested_profiles = _strings(result.get("requested_profiles"))
    from zf.runtime.workflow_registered_controller import admit_capabilities
    try:
        admit_capabilities(parameters, flow_family, catalog, requested_roles, requested_skills, requested_profiles)
        from zf.runtime.workflow_approval_requirements import validate_approval_requirements
        requirement = hydrate_workflow_requirement(state_dir, dict(request))
        validate_approval_requirements(parameters, requirement, required=bool(parameters.get("controller_id")))
        from zf.runtime.workflow_registered_controller import check_workflow_version
        selected = catalog["registered_controllers"].get(parameters.get("controller_id"))
        if selected and selected["topology"] == "light":
            from zf.runtime.light_flow_contract import bind_light_checks
            bound = bind_light_checks(parameters, requirement, state_dir)
            if bound is not parameters:
                admit_capabilities(bound, flow_family, catalog, requested_roles, requested_skills, requested_profiles)
                parameters = bound
        kind = flow_family.removesuffix("Flow").lower()
        check_workflow_version(
            requirement, flow_family, selected["version"] if selected else catalog.get("project_version", ""),
            selected["topology"] if selected else catalog.get("project_topologies", {}).get(kind, ""),
        )
    except ValueError as exc:
        raise WorkflowSynthesisError(str(exc)) from exc
    from zf.runtime.plan_team_inputs import validate_plan_project_sources
    validate_plan_project_sources((parameters.get("stage_teams") or {}).get("plan", {}), project_root, state_dir, requirement)
    completion = result.get("completion_profile") or {}
    if not isinstance(completion, Mapping):
        raise WorkflowSynthesisError(
            "workflow synthesis completion_profile must be an object"
        )
    from zf.runtime.workflow_requirement_specs import issue_delivery_choice
    choice = issue_delivery_choice(requirement)
    if choice and (flow_family != "IssueFlow" or completion.get("delivery_policy") != choice
                   or (choice == "ship_candidate" and (not selected or selected["topology"] != "light"))):
        raise WorkflowSynthesisError("Use the follow-up Issue delivery choice and a Light controller for manual merge.")
    unknown_completion = sorted(set(completion) - _COMPLETION_KEYS)
    if unknown_completion:
        raise WorkflowSynthesisError(
            "completion_profile has unsupported fields: "
            + ", ".join(unknown_completion)
        )
    for key in ("delivery_policy", "completion_threshold"):
        value = completion.get(key)
        if value is not None and (
            not isinstance(value, str)
            or len(value) > 128
        ):
            raise WorkflowSynthesisError(
                f"completion_profile {key} must be a bounded string"
            )
    required_artifacts = completion.get("required_artifacts")
    if required_artifacts is not None and (
        not isinstance(required_artifacts, list)
        or any(
            not isinstance(item, str)
            or not item.strip()
            or len(item) > 256
            for item in required_artifacts
        )
    ):
        raise WorkflowSynthesisError(
            "completion_profile required_artifacts must be a list of "
            "bounded strings"
        )
    intent = str(short_spec.get("intent") or "").strip()
    template = str(short_spec.get("template") or "").strip()
    program_ref = None
    if v2:
        software = (flow_family == "PrdFlow" and catalog["run_program"].get("software_request") is True
                    and str(request.get("kind") or "") == "prd")
        if (flow_family != "Workflow" and not software) or bool(template) == ("program_ref" in short_spec):
            raise WorkflowSynthesisError("Workflow v2 requires exactly one template or program_ref")
        if software:
            if short_spec.get("program_ref") != DRAFT_REF or intent != "software_delivery" or template:
                raise WorkflowSynthesisError("Authored PRD requires its software program and registered delivery policy")
            from zf.runtime.software_program_proposal import freeze_software_program
            program_ref = freeze_software_program(state_dir,result,request=request,parameters=parameters,catalog=catalog)
        elif "program_ref" in short_spec:
            if (short_spec["program_ref"] != DRAFT_REF or intent != "artifact_delivery" or parameters
                    or any(key in completion for key in ("delivery_policy", "completion_threshold"))):
                raise WorkflowSynthesisError("invalid program reference, intent, parameters, or completion policy")
            program_ref = freeze_program(result.get("returned_program"), policy=catalog["run_program"], request=request,
                                         completion=completion, roles=requested_roles, state_dir=state_dir)
        elif "returned_program" in result:
            raise WorkflowSynthesisError("template cannot carry a returned program")
    try:
        generic_spec, completion, generic_digest = (({}, dict(completion), "") if program_ref else
            admit_generic_workflow_selection(
                flow_family=flow_family,
                intent=intent,
                template=template,
                parameters=parameters,
                completion=completion,
                required_artifacts=required_artifacts,
                catalog=catalog,
                requested_roles=requested_roles,
            )
        )
    except GenericWorkflowSynthesisError as exc:
        raise WorkflowSynthesisError(str(exc)) from exc
    questions = _strings(result.get("open_questions"))
    if flow_family == "PrdFlow":
        from zf.runtime.workflow_clarification import prd_questions
        role = selected.get("independent_product_role") if selected else catalog.get("project_prd_product_role")
        questions = prd_questions(questions, requirement, registered=bool(selected), independent=bool(role))
    short_spec_body = {
        "schema_version": "workflow-short-flow-spec.v1",
        "request_id": request_id,
        "request_revision": revision,
        "flow_family": flow_family,
        "purpose": str(short_spec.get("purpose") or "").strip(),
        "parameters": dict(parameters),
        **({"intent": intent} if intent else {}),
        **({"template": template} if template else {}),
        **({"program_ref": program_ref} if program_ref else {}),
        **({
            "generic_workflow_spec": generic_spec,
            "generic_workflow_contract_source_digest": generic_digest,
        } if generic_spec else {}),
    }
    short_spec_ref = write_immutable_json_sidecar(
        state_dir,
        short_spec_body,
        root=f"workflow/synthesis/{_safe_component(request_id)}/flow-specs",
        kind="workflow_short_flow_spec",
        schema_version="workflow-short-flow-spec.v1",
        created_by="workflow-synthesis-admission",
    )
    return {
        "schema_version": version,
        "operation_id": operation_id,
        "request_id": request_id,
        "request_revision": revision,
        "requirement_ref": requirement_ref,
        "requirement_digest": requirement_digest,
        "selected_flow_family": flow_family,
        "short_flow_spec_ref": short_spec_ref,
        "short_flow_spec_digest": str(short_spec_ref.get("sha256") or ""),
        "decision_rationale": rationale,
        "assumptions": _strings(result.get("assumptions")),
        "open_questions": questions,
        "requested_roles": requested_roles,
        "requested_skills": requested_skills,
        "requested_profiles": requested_profiles,
        "completion_profile": dict(completion),
        "risk_hints": _strings(result.get("risk_hints")),
    }


def _replay_settled_synthesis(
    *,
    state_dir: Path,
    writer: EventWriter,
    request: Mapping[str, Any],
    operation_id: str,
    request_hash: str,
    actor: str,
) -> WorkflowSynthesisOutcome:
    operation = load_workflow_operation(writer.event_log, operation_id) or {}
    descriptor = operation.get("admitted_call_result_ref")
    if not isinstance(descriptor, Mapping):
        raise WorkflowSynthesisError(
            "settled workflow synthesis has no admitted result"
        )
    result = hydrate_sidecar_ref(state_dir, dict(descriptor)).payload
    if not isinstance(result, dict):
        raise WorkflowSynthesisError(
            "settled workflow synthesis result is unreadable"
        )
    projection = load_workflow_request(
        state_dir,
        str(request.get("request_id") or ""),
    )
    if (
        not projection.get("synthesis_digest")
        and str(projection.get("status") or "") in {"ready", "clarifying"}
    ):
        projection = bind_workflow_synthesis_result(
            state_dir,
            request_id=str(request.get("request_id") or ""),
            request_revision=int(request.get("revision") or 0),
            requirement_digest=str(
                request.get("requirement_spec_digest") or ""
            ),
            synthesis_ref=dict(descriptor),
            synthesis_digest=str(descriptor.get("sha256") or ""),
            selected_flow_family=str(
                result.get("selected_flow_family") or ""
            ),
            open_questions=list(result.get("open_questions") or []),
            actor=actor,
            writer=writer,
        )
    return WorkflowSynthesisOutcome(
        operation_id=operation_id,
        request_hash=request_hash,
        result=result,
        result_ref=dict(descriptor),
        request_projection=projection,
        replayed=True,
    )


__all__ = [
    "ALLOWED_FLOW_FAMILIES",
    "WORKFLOW_SYNTHESIS_RESULT_SCHEMA",
    "WorkflowSynthesisError",
    "WorkflowSynthesisOutcome",
    "WorkflowSynthesisQueueOutcome",
    "consume_workflow_synthesis_operations",
    "enqueue_workflow_synthesis",
    "run_workflow_synthesis",
]
