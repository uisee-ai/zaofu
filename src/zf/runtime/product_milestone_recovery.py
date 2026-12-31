"""Authorize one fresh independent review after a measured Reader binding repair."""

from time import time

from zf.runtime.artifact_read_capability import restored_attempt_binding
from zf.runtime.call_result_envelope import hydrate_call_result_envelope
from zf.runtime.product_milestone_admission import approved_policy
from zf.runtime.run_scope import run_aliases
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_budget_guard import _effective_run_limits, _event_epoch, _measurement, usage_meter_snapshot
from zf.runtime.workflow_budget_status import budget_headroom


def recovered_binding(state, events, op, request, review):
    envelope = hydrate_call_result_envelope(state, review["envelope_ref"])
    result = hydrate_sidecar_ref(state, envelope["control_result"]).payload
    findings = result.get("findings") or []
    if not findings or any(f.get("category") != "artifact_read_binding_unavailable" for f in findings):
        return {}
    run, task = op["workflow_run_id"], request["task_id"]
    attempt = envelope["identity"]["attempt_id"]
    if op.get("active_attempt_id") != attempt:
        return {}
    denial = dispatch = None
    for e in events:
        if e.id == review["source_event_id"]:
            break
        p = e.payload
        if e.origin != "kernel" or p.get("workflow_run_id") != run or p.get("attempt_id") != attempt:
            continue
        if (e.type == "fanout.child.dispatched" and p.get("operation_id") == op["operation_id"]
                and p.get("attempt_source_manifest_digest") == request.get("source_manifest_digest")):
            dispatch = e
        if (e.type == "artifact.read.denied" and e.actor == "kernel" and e.task_id == task
                and p.get("denial_code") == "capability_unbound"
                and all(f"[{e.id}]" in f.get("message", "") for f in findings)):
            denial = e
    if not denial or not dispatch or not request.get("source_manifest_digest"):
        return {}
    manifest = hydrate_sidecar_ref(state, {"ref": dispatch.payload["attempt_source_manifest_ref"],
                                           "sha256": request["source_manifest_digest"]}).payload
    binding = restored_attempt_binding(state, manifest=manifest, operation_id=op["operation_id"],
                                       role=op["role_instance"], run=run, task=task, attempt=attempt)
    return {"binding": binding, "denial_event": denial.id, "dispatch_event": dispatch.id} if binding else {}


def retry_authority(runtime, events, op, request, review, admission):
    run = op["workflow_run_id"]
    policy = approved_policy(runtime.state_dir, run, events=events)
    if policy.get("retry_reader_execution_once") is not True:
        return {}
    proof = recovered_binding(runtime.state_dir, events, op, request, review)
    if not proof:
        return {}
    admitted = next(e for e in events if e.id == admission.admitted_event_id)
    limits, revision = _effective_run_limits(events, admitted_event=admitted, workflow_run_id=run,
                                               configured_run_limits={}, aliases=run_aliases(events))
    measured = _measurement(baseline=admitted.payload.get("budget_snapshot"), current=usage_meter_snapshot(runtime),
                            elapsed_seconds=max(0, time() - _event_epoch(admitted)))
    headroom = budget_headroom(limits, measured)
    dims = headroom["dimensions"]
    if (not measured["meter_available"] or not {"tokens", "wall_clock"} <= dims.keys()
            or any((v["remaining"] or 0) <= 0 for v in dims.values())):
        return {}
    return {"approval_ref": policy["program_ref"]["ref"], "program_ref": policy["program_ref"],
            "run_contract_digest": policy["run_contract_digest"], "repair_evidence": proof,
            "budget_revision": revision, "remaining_budget": headroom}
