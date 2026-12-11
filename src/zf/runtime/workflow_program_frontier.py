"""Consume frozen program instructions using the WRC tick, normal fanout and operation ledger."""

from zf.core.events.model import ZfEvent
from zf.core.state.locks import locked_path
from zf.core.workflow.flow_metadata import flow_metadata_for
from zf.core.workflow.run_program import READONLY_HOST_TOOLS
from zf.core.workflow.run_program_frontier import project_frontier
from zf.core.workflow.run_program_schema import RunProgramError, digest
from zf.core.workflow.run_program_stages import READY
from zf.runtime.call_result_envelope import hydrate_call_result_envelope
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_operation import reduce_workflow_operations
from zf.runtime.workflow_program_dispatch import read_step, require_approved_program
from zf.runtime.workflow_runtime_types import WorkflowRuntimeDecision


def _history(runtime, events, run_id, control, contract_digest):
    ops = reduce_workflow_operations(events,workflow_run_id=run_id)
    records = {}
    for e in events:
        p = e.payload
        if e.origin != "kernel" or not isinstance(p, dict) or p.get("workflow_run_id") != run_id:
            continue
        if e.type == "runtime.action.attempt.completed" and e.actor == "workflow-host" and p.get("invocation_key"):
            expected = control.get("step_versions",{}).get(p.get("stage_id"),control["ir"]["compiled_sha256"])
            if p.get("compiled_sha256") != expected or p.get("contract_digest") != contract_digest:
                continue
            desc = p["receipt_ref"]
            op = ops.get(p["operation_id"]) or {}
            raw = hydrate_sidecar_ref(runtime.state_dir,desc).payload
            if (op.get("status") != "settled" or raw["execution"].get("source_stable") is not True
                    or raw["execution"].get("output_truncated") or raw["execution"].get("evidence_status") != "collected"
                    or any(raw.get(k) != p[k] for k in ("workflow_run_id","operation_id","request_hash","attempt_id","invocation_key"))):
                continue
            value = {**raw["result"], "receipt": desc["ref"]} if isinstance(raw.get("result"), dict) else {"receipt": desc["ref"]}
            row = {**p, "value": value, "result_ref": desc["ref"], "evidence": [desc], "envelope": ""}
        elif e.type == "workflow.call.result.admitted" and p.get("admission_status") == "admitted" and p.get("mode") == "blocking":
            desc = p["envelope_ref"]
            env = hydrate_call_result_envelope(runtime.state_dir,desc)
            if env["identity"].get("generic_workflow_contract_digest") != contract_digest:
                continue
            op = ops.get(p["operation_id"]) or {}
            if not op.get("request_ref"):
                continue
            req = hydrate_sidecar_ref(runtime.state_dir,op["request_ref"]).payload["request"]
            pin = (req.get("result_identity") or {}).get("program_step_ref")
            if not pin:
                continue
            step = read_step(runtime.state_dir,pin)
            expected = control.get("step_versions",{}).get(step.get("stage_id"),control["ir"]["compiled_sha256"])
            if step.get("compiled_sha256") != expected or not step.get("invocation_key"):
                continue
            if (step["operation_id"] != p["operation_id"] or step["attempt_id"] != p["attempt_id"]
                    or step["workflow_run_id"] != run_id):
                raise RunProgramError("scope mismatch in admitted program result")
            result = hydrate_sidecar_ref(runtime.state_dir,env["control_result"]).payload
            if result.get("execution_status") == "failed" or result.get("verdict") not in {"passed","advisory"}:
                raise RunProgramError("a program operation requires recovery: "+step["stage_id"])
            row = {**step,"value":result["outputs"]["result"],"result_ref":desc["ref"],
                   "evidence":result.get("output_artifacts",[]),"envelope":desc["ref"]}
        else:
            continue
        key = row["invocation_key"]
        if key in records and row["result_ref"] != records[key]["result_ref"]:
            raise RunProgramError("two different results admitted for one program invocation")
        records[key] = row
    return records


def _snapshot(runtime, events, run_id, control, contract_digest):
    records = _history(runtime,events,run_id,control,contract_digest)
    frontier = project_frontier(control["ir"],control["request"],run_id=run_id,admissions=records.values(),
                                step_versions=control.get("step_versions"))
    return frontier, records


def dynamic_assignment(runtime, payload, run_id, step, control, contract_digest):
    events = runtime.event_log.read_all()
    key = payload.get("program_invocation_key")
    frontier, records = _snapshot(runtime,events,run_id,control,contract_digest)
    call = next((c for c in frontier["ready"] if c["invocation_key"] == key and c["step"] == step["instruction"]["step"]), None)
    if not call or not any(e.type == READY and e.origin == "kernel" and e.actor == "wrc"
            and e.payload.get("workflow_run_id") == run_id and e.payload.get("program_invocation_key") == key
            and e.payload.get("program_input_digest") == call["input_digest"] for e in events):
        raise RunProgramError("no ready invocation of this stage for the current Run")
    evidence = {a["ref"]:a for dep in call["depends_on"] for a in records[dep]["evidence"]}
    inputs = call["inputs"]
    if call["member"] is not None:
        inputs = {"member":call["member"],"inputs":inputs}
    payload["input_result_refs"] = [records[d]["envelope"] for d in call["depends_on"] if records[d]["envelope"]]
    meta = {"invocation_key": key, "input_digest": call["input_digest"], "member_path": call["member_path"]}
    if call.get("phase"):
        meta["phase"] = call["phase"]
    if call.get("session_affinity_key"):
        meta["session_affinity_key"] = call["session_affinity_key"]
        meta["session_turn"] = call["session_turn"]
        if call.get("prior_session_invocation_key"):
            meta["prior_session_invocation_key"] = call["prior_session_invocation_key"]
    return inputs, list(evidence.values()), meta


def _emit(runtime, event_type, run_id, identity, payload, cause):
    event_id = "evt-program-" + digest([run_id,event_type,identity])[:32]
    existing = next((e for e in reversed(runtime.event_log.read_all()) if e.id == event_id), None)
    if existing:
        return existing
    return runtime.event_writer.append(ZfEvent(id=event_id,type=event_type,actor="wrc",origin="kernel",
        payload=payload,correlation_id=run_id,causation_id=cause))


def reconcile(runtime, metadata):
    control = metadata["program_control"]
    actions = []
    current = runtime.event_log.read_all()
    runs = build_run_admission_projection(current).runs
    for run_id, entry in runs.items():
        if entry.status != "running" or not entry.admitted_event_id:
            continue
        from zf.runtime.workflow_program_run_binding import admitted_program_sources
        source = admitted_program_sources(current).get(run_id)
        if source is None or source.payload.get("generic_workflow_contract_digest") != metadata["generic_workflow_contract_digest"]:
            continue
        with locked_path(runtime.state_dir/"locks"/("program-frontier-"+digest(run_id)[:24])):
            try:
                actions.extend(_advance(runtime,source,run_id,control,metadata["generic_workflow_contract_digest"]))
            except (OSError, ValueError) as exc:
                _emit(runtime,"workflow.program.blocked",run_id,[control["ir"]["compiled_sha256"],str(exc)],
                      {"workflow_run_id":run_id,"reason":str(exc)},source.id)
    return actions


def _advance(runtime, source, run_id, control, contract_digest):
    events = runtime.event_log.read_all()
    approved = require_approved_program(runtime,source.payload,run_id,events)
    if approved.get("program_control") != control:
        raise RunProgramError("approved Run program differs from the active control instructions")
    from zf.runtime.workflow_program_revisions import active_revision
    control = active_revision(runtime.state_dir,events,run_id,control,contract_digest)
    base = {**source.payload, "workflow_run_id":run_id, "flow_kind":"workflow"}
    actions = []
    max_sync_passes = max(1, int(control["ir"].get("max_operations") or 1))
    for _ in range(max_sync_passes):
        events = runtime.event_log.read_all()
        frontier, _ = _snapshot(runtime, events, run_id, control, contract_digest)
        for branch in frontier["branches"]:
            _emit(runtime, "workflow.program.branch.selected", run_id, [control["ir"]["compiled_sha256"], branch],
                  {"workflow_run_id": run_id, "compiled_sha256": control["ir"]["compiled_sha256"], **branch}, source.id)
        if frontier["status"] == "returned":
            _emit(runtime, "workflow.program.returned", run_id, control["ir"]["compiled_sha256"],
                  {"workflow_run_id": run_id, "compiled_sha256": control["ir"]["compiled_sha256"],
                   "return_digest": digest(frontier["result"])}, source.id)
            break
        used_roles = {op["role_instance"] for op in reduce_workflow_operations(events).values()
                      if op.get("operation_type") == "fanout_reader_child" and op.get("status") in {"started", "running", "reserved"}}
        ran_readonly_tool = False
        for call in frontier["ready"]:
            if call["capability"] == "host.probe":
                from zf.runtime.workflow_program_host import fulfil
                step = {"host_policy_digest": control["host_policy_digest"], "request": control["request"],
                        "compiled_sha256": call["compiled_sha256"]}
                fulfil(runtime, base, run_id=run_id, step=step, call=call,
                       arguments=call["member"] if call["member"] is not None else call["inputs"])
                continue
            if call["capability"] in READONLY_HOST_TOOLS:
                from zf.runtime.workflow_program_readonly_tools import fulfil_readonly_tool
                step = {
                    "readonly_host_policy": control.get("readonly_host_policy") or {},
                    "request": control["request"],
                    "compiled_sha256": call["compiled_sha256"],
                }
                fulfil_readonly_tool(
                    runtime,
                    base,
                    run_id=run_id,
                    step=step,
                    call=call,
                    arguments=call["member"] if call["member"] is not None else call["inputs"],
                )
                ran_readonly_tool = True
                continue
            role = control["roles"][call["step"]]
            if role in used_roles:
                continue
            slot = control.get("stage_aliases", {}).get(call["step"], call["step"])
            body = {**base, "program_invocation_key": call["invocation_key"], "program_input_digest": call["input_digest"],
                    "program_logical_step": call["step"], "stage_id": slot, "pattern_id": slot}
            if call.get("phase"):
                body["program_phase"] = call["phase"]
            if call.get("session_affinity_key"):
                body["program_session_affinity_key"] = f"{run_id}:session:{call['session_affinity_key']}"
                body["program_session_turn"] = call["session_turn"]
            dispatch = _emit(runtime, READY, run_id, call["invocation_key"], body, source.id)
            if runtime._maybe_start_reader_fanout(dispatch):
                used_roles.add(role)
                actions.append(WorkflowRuntimeDecision(action="dispatch", task_id=str(base.get("task_id") or ""),
                                                       reason="WRC dispatched program step " + call["step"]))
        if not ran_readonly_tool:
            break
    return actions
