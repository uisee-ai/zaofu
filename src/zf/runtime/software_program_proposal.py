"""Freeze authored software generation waits inside the approved native PRD proposal."""

from zf.core.workflow.run_program_schema import RunProgramError, digest
from zf.core.workflow.software_run_program import compile_software_program
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_registered_controller import selected_controller

SCHEMA = "software-run-program.v1"


def software_prompt(contract):
    import json

    from zf.runtime.workflow_program_proposal import SYNTHESIS_V2
    from zf.runtime.workflow_synthesis_support import RESULT_KEYS

    output_fields = sorted(RESULT_KEYS | {"returned_program"})
    return (
        f"Return {SYNTHESIS_V2} as one JSON object for this approved PRD requirement. "
        f"The only top-level output fields are {', '.join(output_fields)}. "
        "Copy request_id, request_revision, requirement_ref and requirement_digest from the supplied identity. "
        "The PRD source_ref is input provenance inside the requirement. Provide selected_flow_family "
        "PrdFlow, short_flow_spec with flow_family PrdFlow, purpose, intent software_delivery, "
        "program_ref='result.returned_program', and parameters for one registered blocking WRC controller. Select its "
        "exact controller_id and controller_digest, project verification_commands and approval_requirements. "
        "Use the registered stage teams unless the requirement asks you to override their composition. "
        "Copy its completion_profile unchanged. Declare requested_roles, requested_skills, requested_profiles, "
        "assumptions, decision_rationale, open_questions and risk_hints. returned_program contains only source. "
        "Write async def main(run, request) with a first call to await run.tool('software.plan-generation',"
        "step=...,inputs=[request],output='generation'). Await run.await_task_pipeline(step=...,generation_ref="
        "the returned variable) and return {'candidate': that second variable}. Choose step IDs suited to this "
        "project. Native Plan owns task decomposition, WRC owns assignment, Candidate Verify, Judge and delivery "
        "apply to the frozen candidate. Never invent task IDs, approvals or a candidate. JSON input:\n"
        + json.dumps({**contract, "schema_version": SYNTHESIS_V2}, ensure_ascii=False, sort_keys=True)
    )


def freeze_software_program(state_dir, result, *, request, parameters, catalog):
    draft = result.get("returned_program")
    if not isinstance(draft, dict) or set(draft) != {"source"}:
        raise RunProgramError(
            "Software program draft requires only source; the approved Plan supplies the generation"
        )
    selected = selected_controller(
        parameters, family="PrdFlow", catalog=catalog["registered_controllers"]
    )
    if (
        not selected
        or selected["task_pipeline"].get("mode") != "blocking"
        or selected.get("normal_frontier_owner") != "wrc"
        or result.get("completion_profile") != selected["completion_profile"]
        or selected["completion_profile"].get("id") != "software_delivery"
    ):
        raise RunProgramError(
            "Choose a registered WRC blocking PRD controller and preserve its software delivery contract"
        )
    ir = compile_software_program(draft["source"])
    frozen = {
        "schema_version": SCHEMA,
        "request_id": request["request_id"],
        "request_revision": request["revision"],
        "requirement_digest": request["requirement_spec_digest"],
        "draft": draft,
        "ir": ir,
        "controller_id": selected["id"],
        "controller_digest": selected["digest"],
        "effect": "delegate_to_admitted_task_generation",
        "completion_profile": selected["completion_profile"],
        "policy_digest": digest(catalog["effective_policy_digest"]),
    }
    policy = catalog.get("run_program") or {}
    owner_policy = policy.get("product_milestone_policy")
    controller_policy = selected.get("product_milestone_policy")
    if owner_policy and controller_policy and owner_policy != controller_policy:
        raise RunProgramError("The selected controller conflicts with the project milestone policy")
    if owner_policy or controller_policy:
        from zf.core.workflow.product_milestone_policy import parse_policy
        frozen["product_milestone_policy"] = parse_policy(owner_policy or controller_policy)
    if policy.get("revision_mode") == "bounded":
        frozen["revision_policy"] = {
            "revision_mode": "bounded",
            "max_program_revisions": 3,
            "max_supplemental_checks": 3,
            "capability": "software.review-milestone",
        }
    return write_immutable_json_sidecar(
        state_dir,
        frozen,
        root="workflow/synthesis/software-programs",
        kind="software_run_program",
        schema_version=SCHEMA,
        created_by="workflow-synthesis-admission",
    )


def proposal_software_ref(state_dir, preview):
    payload = preview.get("payload") or {}
    descriptor = payload.get("workflow_proposal_ref")
    proposal = (
        hydrate_sidecar_ref(state_dir, descriptor).payload
        if descriptor
        else preview.get("proposal") or {}
    )
    short_ref = proposal.get("short_flow_spec_ref")
    if proposal.get("flow_family") != "PrdFlow" or not short_ref:
        return {}
    short = hydrate_sidecar_ref(state_dir, short_ref).payload
    ref = short.get("program_ref")
    if not ref:
        return {}
    read_software_program(
        state_dir,
        ref,
        request_id=proposal["request_id"],
        revision=proposal["request_revision"],
        requirement_digest=proposal["requirement_spec_digest"],
    )
    return ref


def read_software_program(state_dir, ref, *, request_id, revision, requirement_digest):
    body = hydrate_sidecar_ref(state_dir, ref).payload
    if (
        ref.get("kind") != "software_run_program"
        or body.get("schema_version") != SCHEMA
        or body.get("request_id") != request_id
        or body.get("request_revision") != revision
        or body.get("requirement_digest") != requirement_digest
        or not requirement_digest
        or compile_software_program(body["draft"]["source"]) != body["ir"]
    ):
        raise RunProgramError(
            "Authored software program is stale, corrupt or bound to another request"
        )
    return body
