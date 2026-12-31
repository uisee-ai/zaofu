"""Bind authored Agent inputs to the current Run's admitted result envelopes."""

from __future__ import annotations

import json
from pathlib import Path

from zf.core.workflow.flow_metadata import flow_metadata_for
from zf.core.workflow.run_program import READONLY_HOST_TOOLS
from zf.core.workflow.run_program_frontier import expression_value
from zf.core.workflow.run_program_schema import RunProgramError, validate_value
from zf.runtime.call_result_envelope import hydrate_call_result_envelope, write_immutable_json_sidecar
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def _prior_outputs(runtime, refs, *, run_id, contract_digest, required):
    if not required:
        return {}, []
    accepted = {}
    for event in runtime.event_log.query(type="workflow.call.result.admitted"):
        record = event.payload
        if (event.origin == "kernel" and record.get("workflow_run_id") == run_id
                and record.get("mode") == "blocking" and record.get("admission_status") == "admitted"):
            ref = record["envelope_ref"]
            accepted[ref["ref"]] = ref
    available = {}
    for ref in dict.fromkeys(refs):
        descriptor = accepted.get(ref)
        if not descriptor:
            raise RunProgramError("an input has no blocking admission for this Run")
        envelope = hydrate_call_result_envelope(runtime.state_dir, descriptor)
        identity = envelope["identity"]
        if identity.get("workflow_run_id") != run_id or identity.get("generic_workflow_contract_digest") != contract_digest:
            raise RunProgramError("program input belongs to a different Run or contract")
        result = hydrate_sidecar_ref(runtime.state_dir, envelope["control_result"]).payload
        for artifact in result.get("output_artifacts", []):
            source = artifact.get("source_ref")
            if source not in required:
                continue
            if (source != identity["producer_stage_id"] + ".result" or artifact.get("name") != "result"
                    or artifact.get("kind") != required[source]["kind"]):
                raise RunProgramError("program input does not match its producer port")
            if source in available and available[source]["sha256"] != artifact["sha256"]:
                raise RunProgramError("conflicting admitted values for the same input")
            available[source] = artifact
    if set(available) != set(required):
        raise RunProgramError("missing admitted program inputs: " + ", ".join(sorted(set(required) - set(available))))
    values, evidence = {}, []
    for source, port in required.items():
        artifact = available[source]
        value = hydrate_sidecar_ref(runtime.state_dir, artifact).payload
        if not isinstance(value, dict) or value.get("schema_version") != "program-output.v1" or "value" not in value:
            raise RunProgramError("missing typed program output")
        values[port["name"]] = value["value"]
        evidence.append(artifact)
    return values, evidence


def require_approved_program(runtime, payload, run_id, events):
    from zf.runtime.artifact_delivery_result import load_bound_run_contract
    from zf.runtime.pause_lifecycle import is_dispatch_paused
    from zf.runtime.run_admission import build_run_admission_projection

    entry = build_run_admission_projection(events).runs.get(run_id)
    if not entry or entry.status != "running" or not entry.admitted_event_id or is_dispatch_paused(runtime.state_dir, events=events):
        raise RunProgramError("program dispatch requires an active admitted Run")
    admitted = next(e for e in events if e.id == entry.admitted_event_id)
    if (admitted.origin != "kernel" or admitted.actor != "orchestrator"
            or not payload.get("run_contract_digest") or admitted.payload.get("run_contract_digest") != payload["run_contract_digest"]):
        raise RunProgramError("program dispatch is not bound to this Run contract")
    contract = load_bound_run_contract(runtime.state_dir, payload)
    workflow = contract["workflow"]
    if (not workflow.get("proposal_digest") or workflow.get("proposal_digest") != payload.get("workflow_generation")
            or workflow.get("generic_workflow_contract_digest") != payload.get("generic_workflow_contract_digest")
            or Path(contract["project"]["root"]).resolve() != Path(runtime.project_root).resolve()):
        raise RunProgramError("program proposal, registered contract or project changed")
    return workflow["generic_workflow_contract"]


def pin_program_step(runtime, payload, *, run_id, stage_id, operation_id, attempt_id):
    payload.pop("program_step_ref", None)
    if payload.get("flow_kind") != "workflow":
        return
    metadata = flow_metadata_for(runtime.config, "workflow")
    steps = metadata.get("program_steps") or {}
    if not steps:
        return
    if stage_id not in steps or payload.get("generic_workflow_contract_digest") != metadata["generic_workflow_contract_digest"]:
        raise RunProgramError("program dispatch does not match the approved stage or contract")
    step = steps[stage_id]
    approved = require_approved_program(runtime, payload, run_id, runtime.event_log.read_all())
    if approved.get("program_steps", {}).get(stage_id) != step:
        raise RunProgramError("stage differs from its signed program")
    ins = step["instruction"]
    if metadata.get("program_control"):
        from zf.runtime.workflow_program_frontier import dynamic_assignment
        from zf.runtime.workflow_program_revisions import active_revision, lookup_step
        control = active_revision(runtime.state_dir,runtime.event_log.read_all(),run_id,metadata["program_control"],
                                  metadata["generic_workflow_contract_digest"])
        logical = payload.get("program_logical_step") or stage_id
        if control.get("stage_aliases",{}).get(logical,logical) != stage_id:
            raise RunProgramError("Program step is not bound to this execution seat")
        if control.get("step_versions"):
            step = lookup_step(control,logical)
            ins = step["instruction"]
        stage_id = logical
        inputs, evidence, invocation = dynamic_assignment(runtime,payload,run_id,step,control,
                                                          metadata["generic_workflow_contract_digest"])
    else:
        required = {p["source"]: p for p in payload["workflow_input_ports"] if p["source"] != "external.request"}
        values, evidence = _prior_outputs(runtime, payload.get("input_result_refs") or [], run_id=run_id,
                                          contract_digest=metadata["generic_workflow_contract_digest"], required=required)
        values["request"] = step["request"]
        for call in step.get("host_calls", []):
            call_args = expression_value(call.get("inputs", {"list": []}), values)
            if call.get("capability") in READONLY_HOST_TOOLS:
                from zf.runtime.workflow_program_readonly_tools import fulfil_readonly_tool
                body, receipt = fulfil_readonly_tool(
                    runtime, payload, run_id=run_id, step=step, call=call, arguments=call_args
                )
            else:
                from zf.runtime.workflow_program_host import fulfil
                body, receipt = fulfil(
                    runtime, payload, run_id=run_id, step=step, call=call, arguments=call_args
                )
            values[call["bind"]] = body
            evidence.append(receipt)
        inputs, invocation = expression_value(ins.get("inputs", {"list": []}), values), {}
        if ins.get("phase"):
            invocation["phase"] = ins["phase"]
        if ins.get("session_affinity_key"):
            invocation["session_affinity_key"] = ins["session_affinity_key"]
            invocation["session_turn"] = ins["session_turn"]
    bound = {"schema_version": "workflow-program-step.v1", "workflow_run_id": run_id, "stage_id": stage_id,
             "operation_id": operation_id, "attempt_id": attempt_id, "source_sha256": step["source_sha256"],
             "compiled_sha256": step["compiled_sha256"], "capability": ins["capability"], "task": ins.get("task", ""),
             "inputs": inputs, **invocation,
             "evidence": evidence, "output_schema": step["result_schema"]}
    if bound.get("phase"):
        payload["program_phase"] = bound["phase"]
    if bound.get("session_affinity_key"):
        affinity_ref = f"{run_id}:session:{bound['session_affinity_key']}"
        payload["program_session_affinity_key"] = affinity_ref
        payload["program_session_turn"] = bound.get("session_turn", 1)
        payload.setdefault("session_binding_key", affinity_ref)
    ref = write_immutable_json_sidecar(runtime.state_dir, bound, root="workflow/program/steps", kind="program_step",
                     schema_version=bound["schema_version"], created_by="workflow-operation")
    payload["program_step_ref"] = ref
    controlled = [p for p in payload.get("input_refs") or [] if not (
        isinstance(p, dict) and (p.get("source_id") == "program-step" or str(p.get("source_id","")).startswith("program-output-")))]
    payload["input_refs"] = [*controlled, {**ref, "source_id": "program-step", "artifact_id": "assignment.json",
                                          "allowed_paths": ["$"]},
                             *({**item, "source_id": f"program-output-{i}", "artifact_id": f"output-{i}.json",
                                "allowed_paths": ["$"]} for i, item in enumerate(evidence, 1))]


def read_step(state_dir: Path, ref: dict) -> dict:
    item = hydrate_sidecar_ref(state_dir, ref).payload
    if not isinstance(item, dict) or item.get("schema_version") != "workflow-program-step.v1":
        raise RunProgramError("invalid program step reference")
    return item


def authorized_host_receipts(state_dir, result, events):
    from zf.runtime.workflow_operation import reduce_workflow_operations
    ref, op = result.get("program_step_ref"), result.get("operation_id")
    if not ref or not op:
        return set()
    operation = reduce_workflow_operations(events).get(op) or {}
    if not operation.get("request_ref") or operation.get("workflow_run_id") != result.get("workflow_run_id"):
        return set()
    request = hydrate_sidecar_ref(state_dir, operation["request_ref"]).payload["request"]
    if (request.get("result_identity") or {}).get("program_step_ref") != ref:
        return set()
    bound = read_step(state_dir, ref)
    receipts = {a["ref"]:a["sha256"] for a in bound["evidence"] if a["kind"] == "program_host_receipt"}
    if not receipts:
        return set()
    # The kernel pins evidence only after replaying the certified per-step versions.
    # A supplemental Reader can legitimately have a later version than its host probe.
    expected_contract = (request.get("result_identity") or {}).get("generic_workflow_contract_digest")
    return {receipt["ref"] for event in events if event.type == "runtime.action.attempt.completed"
            and event.origin == "kernel" and event.actor == "workflow-host"
            and event.payload.get("workflow_run_id") == bound["workflow_run_id"]
            and (event.payload.get("compiled_sha256") == bound["compiled_sha256"]
                 or expected_contract and event.payload.get("contract_digest") == expected_contract)
            and isinstance(receipt := event.payload.get("receipt_ref"),dict)
            and receipt.get("sha256") and receipts.get(receipt.get("ref")) == receipt["sha256"]}


def semantic_issues(state_dir, ref, result):
    try:
        step = read_step(state_dir, ref)
        outputs = result.get("outputs")
        if not isinstance(outputs, dict) or set(outputs) != {"result"}:
            raise RunProgramError("return the single declared outputs.result field")
        validate_value(outputs["result"], step["output_schema"], step["stage_id"] + ".result")
        receipts = {a["ref"] for a in step["evidence"] if a["kind"] == "program_host_receipt"}
        field = "verification_evidence_refs" if step["capability"] == "agent.verify" else "evidence_refs"
        cited = result.get(field, [])
        if receipts and (not isinstance(cited, list) or not receipts <= {x for x in cited if isinstance(x, str)}):
            raise RunProgramError(f"open and cite the bound raw host receipts in {field}")
    except (OSError, ValueError) as exc:
        return [{"field": "outputs.result", "code": "program_output_invalid", "message": str(exc)}]
    return []


def briefing(state_dir, ref):
    bound = read_step(state_dir, ref)
    inputs = json.dumps(bound["inputs"], ensure_ascii=False)
    if len(inputs.encode()) > 8192:
        inputs = "Open the program step reference for the complete typed inputs."
    lines = ["## Assigned program step"]
    if bound.get("phase"):
        lines.append("Phase: " + str(bound["phase"]))
    if bound.get("session_affinity_key"):
        lines.append(
            f"Stateful session: {bound['session_affinity_key']} "
            f"(turn {bound.get('session_turn', 1)}) — continue with prior session context."
        )
    lines.extend([
        bound["task"],
        "Inputs: " + inputs,
        "Frozen assignment: " + ref["ref"],
        "Admitted input evidence: " + json.dumps([a["ref"] for a in bound["evidence"]], ensure_ascii=False),
        *(["Open each raw host receipt and cite it in " + ("verification_evidence_refs" if
            bound["capability"] == "agent.verify" else "evidence_refs") + "."] if
            any(a["kind"] == "program_host_receipt" for a in bound["evidence"]) else []),
        "Return outputs.result with this exact schema: " + json.dumps(bound["output_schema"], ensure_ascii=False),
    ])
    return lines
