"""Freeze an OA-returned program inside the existing versioned Synthesis operation."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from zf.core.config.host_verification import host_policy_snapshot
from zf.core.workflow.run_program import (
    COMPILER,
    INTERFACE,
    READ_OPERATIONS,
    READONLY_HOST_TOOLS,
    compile_run_program,
)
from zf.core.workflow.run_program_schema import RunProgramError, digest, validate_value
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


SYNTHESIS_V2 = "workflow-synthesis-result.v2"
PROGRAM = "workflow-run-program.v1"
DRAFT_REF = "result.returned_program"


def program_policy(catalog: Mapping[str, Any], config: Any) -> dict:
    ops = {key: effect for key, effect in READ_OPERATIONS.items() if key in catalog["operations"]}
    for readonly_tool in sorted(READONLY_HOST_TOOLS):
        ops[readonly_tool] = "read_only"
    host = config.runtime.host_verification
    probe = {}
    if host.enabled:
        probe = host_policy_snapshot(host)
        ops["host.probe"] = "read_only"
    return {"interface": INTERFACE, "compiler": COMPILER, "operations": ops, "host_verification": probe,
            "reader_roles": sorted(catalog["reader_roles"]), "policy_digest": catalog["effective_policy_digest"]}


def program_prompt(contract: dict) -> str:
    import json
    return (
        "Author a read-only artifact workflow for this confirmed goal. Return one JSON object with "
        "schema_version workflow-synthesis-result.v2, request_id, request_revision, requirement_ref, "
        "requirement_digest, selected_flow_family Workflow, decision_rationale, requested_roles and "
        'short_flow_spec {"flow_family":"Workflow","intent":"artifact_delivery","program_ref":"result.returned_program"}. '
        "Set returned_program to {source,contract,inputs,roles}. Source is async def main(run, request). "
        "Assign the result of each awaited run.agent(capability,step=...,task=...,inputs=[...],output=...) "
        "or run.tool(capability,step=...,inputs=[...],output=...). The closed contract has request, outputs, "
        "max_operations and max_members. Data schemas support object with properties, array with items and "
        "maxItems, or scalar string, boolean, integer, null. Use constant field access and finite loops only. "
        "For await run.map use items and item_key. Each step has a unique ID. Bind agent step IDs to separate "
        "registered reader instances as appropriate in roles. Use actual request input values in inputs. "
        "Return a dict of named artifact results plus verdict from a final independent agent.verify consuming "
        "the delivered artifacts. completion_profile is {id:'artifact_delivery',required_artifacts:[return keys]}. "
        "If host.probe is registered, pass inputs=[{version,command,probe_id}] or map those records using "
        "item_key='probe_id'. version must be a full Git commit listed in request.versions or request.target_commit. "
        "Use one exact command from the frozen host policy. Its output schema is an object with one string field receipt. "
        "Use only listed operations. Do not improvise host facts or request approval. JSON input:\n"
        + json.dumps({**contract, "schema_version": SYNTHESIS_V2}, ensure_ascii=False, sort_keys=True)
    )


def names_in(value: Any) -> set[str]:
    if isinstance(value, list):
        return set().union(*(names_in(child) for child in value))
    if isinstance(value, dict):
        if set(value) == {"var"} and isinstance(value["var"], str):
            return {value["var"]}
        return set().union(*(names_in(child) for child in value.values()))
    return set()


def freeze_program(draft: dict, *, policy: dict, request: Mapping[str, Any], completion: Mapping,
                   roles: list[str], state_dir: Path) -> dict:
    if not isinstance(draft, dict) or set(draft) != {"source", "contract", "inputs", "roles"}:
        raise RunProgramError("returned_program requires source, contract, inputs and roles")
    ir = compile_run_program(draft["source"], draft["contract"], capabilities=policy["operations"])
    validate_value(draft["inputs"], ir["contract"]["request"], "inputs")
    bindings = draft["roles"]
    agent_steps = {s["step"] for s in ir["steps"] if s["capability"].startswith("agent.")}
    if (not isinstance(bindings, dict) or set(bindings) != agent_steps
            or any(not isinstance(r, str) or r not in roles or r not in policy["reader_roles"] for r in bindings.values())):
        raise RunProgramError("each agent step requires a declared, registered reader instance")
    required = completion.get("required_artifacts")
    if (completion.get("id") != "artifact_delivery" or not isinstance(required, list) or not required
            or not all(isinstance(key, str) and key for key in required) or len(set(required)) != len(required)):
        raise RunProgramError("program requires artifact_delivery with distinct named required artifacts")
    body = [item for item in ir["instructions"] if item.get("kind") != "phase"]
    result = body[-1]["value"]["object"]
    final = body[-2] if len(body) >= 2 else {}
    if (final.get("kind") != "agent" or final["capability"] != "agent.verify" or
            result.get("verdict") != {"var": final.get("bind")}):
        raise RunProgramError("verdict must be returned from the final independent agent.verify")
    session_roles: dict[str, str] = {}
    for step_meta in ir["steps"]:
        skey = step_meta.get("session_affinity_key")
        if skey:
            bound_role = bindings.get(step_meta["step"], "")
            if skey in session_roles and session_roles[skey] != bound_role:
                raise RunProgramError(f"stateful session {skey!r} turns must bind to the same reader instance")
            session_roles[skey] = bound_role
    from zf.core.workflow.run_program_stages import unconditional_producers
    producers = unconditional_producers(body[:-2])
    for key in completion["required_artifacts"]:
        value = result.get(key) or {}
        producer_name = value.get("var")
        producer = producers.get(producer_name, {})
        if (key == "verdict" or producer_name == final["bind"] or producer.get("kind") != "agent"
                or producer["capability"] not in {"agent.read", "agent.synthesize"}
                or producer_name not in names_in(final.get("inputs"))
                or bindings[producer["step"]] == bindings[final["step"]]):
            raise RunProgramError("each required artifact must reach an independent final verifier")
    frozen = {"schema_version": PROGRAM, "request_id": request["request_id"],
              "request_revision": request["revision"], "requirement_digest": request["requirement_spec_digest"],
              "policy": policy, "capability_digest": digest(policy), "draft": draft, "ir": ir,
              "required_artifacts": list(completion["required_artifacts"])}
    return write_immutable_json_sidecar(
        state_dir, frozen, root="workflow/synthesis/programs", kind="workflow_run_program",
        schema_version=PROGRAM, created_by="workflow-synthesis-admission",
    )


def read_program(state_dir: Path, descriptor: Mapping, *, request: Mapping) -> dict:
    frozen = hydrate_sidecar_ref(state_dir, dict(descriptor)).payload
    if (not isinstance(frozen, dict) or frozen.get("schema_version") != PROGRAM
            or frozen.get("request_id") != request.get("request_id")
            or frozen.get("request_revision") != request.get("revision")
            or frozen.get("requirement_digest") != request.get("requirement_spec_digest")):
        raise RunProgramError("program binding does not match this requirement revision")
    return frozen


def review_program(state_dir: Path, request: Mapping) -> dict:
    descriptor = request.get("synthesis_ref")
    if not isinstance(descriptor, Mapping) or descriptor.get("schema_version") != SYNTHESIS_V2:
        return {}
    synthesis = hydrate_sidecar_ref(state_dir, request["synthesis_ref"]).payload
    if synthesis.get("schema_version") != SYNTHESIS_V2:
        return {}
    short = hydrate_sidecar_ref(state_dir, synthesis["short_flow_spec_ref"]).payload
    ref = short.get("program_ref")
    if not ref:
        return {}
    if ref.get("kind") == "software_run_program":
        from zf.runtime.software_program_proposal import read_software_program
        frozen = read_software_program(state_dir,ref,request_id=request["request_id"],revision=request["revision"],
                                       requirement_digest=request["requirement_spec_digest"])
        return {"reference":ref,**frozen,"initial_frontier":{"status":"waiting","next_owner":"planner",
                                                            "reason":"formal_plan_required"}}
    from zf.core.workflow.run_program_frontier import project_frontier
    frozen = read_program(state_dir, ref, request=request)
    preview = project_frontier(frozen["ir"], frozen["draft"]["inputs"], run_id="proposal-preview")
    return {"reference": ref, **frozen, "initial_frontier": preview}
