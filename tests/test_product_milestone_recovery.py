from copy import deepcopy
from types import SimpleNamespace

from zf.core.events.model import ZfEvent
from zf.runtime.artifact_read_capability import bind_attempt_artifact_read_capability, provision_role_artifact_read_credential
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime import product_milestone_recovery as recovery


def test_replay_joins_wrc_authority_to_the_admitted_run():
    from zf.runtime.product_milestone_retry import _authorized_request

    program = {"ref": "artifacts/program.json", "sha256": "digest"}
    source = ZfEvent(type="workflow.invoke.requested", payload={"workflow_run_id": "run", "run_contract_digest": "root",
                                                               "software_program_ref": program})
    admitted = ZfEvent(type="run.admission.admitted", actor="orchestrator", origin="kernel", causation_id=source.id,
        payload={"workflow_run_id": "run", "run_contract_digest": "root", "source_event_id": source.id})
    event = ZfEvent(type="workflow.program.milestone.retry_requested", actor="wrc", origin="kernel",
        payload={"approval_ref": program["ref"], "program_ref": program, "run_contract_digest": "root",
                 "operation_id": "op", "repair_evidence": {"denial_event": "denied", "dispatch_event": "dispatched",
                         "binding": {"workflow_run_id": "run", "operation_id": "op"}}})
    assert _authorized_request(event, [source, admitted], "run")
    assert not _authorized_request(event, [source], "run")
    for field, changed in (("program_ref", {**program, "sha256": "wrong"}), ("run_contract_digest", "other"),
                           ("operation_id", "other"), ("repair_evidence", {})):
        copy = deepcopy(event)
        copy.payload[field] = changed
        assert not _authorized_request(copy, [source, admitted], "run")


def test_retry_needs_fresh_bound_repair_and_current_measured_budget(tmp_path, monkeypatch):
    op = {"workflow_run_id": "run", "operation_id": "op", "active_attempt_id": "attempt", "role_instance": "reader"}
    manifest = {"workflow_run_id": "run", "task_id": "task", "attempt_id": "attempt", "read_purpose": "workflow-review"}
    def put(body):
        return write_immutable_json_sidecar(tmp_path, body, root="proof", kind="test", schema_version="test.v1", created_by="test")
    ref = put(manifest)
    request = {"task_id": "task", "source_manifest_digest": ref["sha256"]}
    denied = ZfEvent(type="artifact.read.denied", origin="kernel", actor="kernel", task_id="task",
                     payload={"workflow_run_id": "run", "attempt_id": "attempt", "denial_code": "capability_unbound"})
    result = {"findings": [{"category": "artifact_read_binding_unavailable", "message": f"Missing binding [{denied.id}]"}]}
    envelope = {"identity": {"attempt_id": "attempt"}, "control_result": put(result)}
    monkeypatch.setattr(recovery, "hydrate_call_result_envelope", lambda *_: envelope)
    review = {"source_event_id": "failure", "envelope_ref": {}}
    dispatch = ZfEvent(type="fanout.child.dispatched", origin="kernel", actor="orchestrator", payload={
        **op, "attempt_id": "attempt", "attempt_source_manifest_ref": ref["ref"], "attempt_source_manifest_digest": ref["sha256"]})
    baseline = {"meter_available": True, "total_tokens": 10, "entries": 1}
    admitted = ZfEvent(type="run.admission.admitted", actor="orchestrator", origin="kernel", payload={
        "workflow_run_id": "run", "run_limits": {"token_budget": 100, "timeout_seconds": 100}, "budget_snapshot": baseline})
    failure = ZfEvent(id="failure", type="workflow.call.result.admitted", origin="kernel")
    events = [admitted, dispatch, denied, failure]
    args = (tmp_path, events, op, request, review)
    assert not recovery.recovered_binding(*args)
    provision_role_artifact_read_credential(tmp_path, "reader", role_name="verifier", provider="codex")
    bind_attempt_artifact_read_capability(tmp_path, operation_id="op", attempt_id="attempt", role_instance="reader", manifest=manifest)
    assert recovery.recovered_binding(*args)["denial_event"] == denied.id
    assert not recovery.recovered_binding(tmp_path, [admitted, dispatch, failure, denied], op, request, review)
    assert not recovery.recovered_binding(tmp_path, events, {**op, "role_instance": "other"}, request, review)
    assert not recovery.recovered_binding(tmp_path, events, op, {**request, "source_manifest_digest": "other"}, review)
    authority = {"program_ref": {"ref": "artifacts/approved.json", "sha256": "pinned"}, "run_contract_digest": "signed"}
    monkeypatch.setattr(recovery, "approved_policy", lambda *a, **k: authority)
    current = deepcopy(baseline)
    monkeypatch.setattr(recovery, "usage_meter_snapshot", lambda _: current)
    call = (SimpleNamespace(state_dir=tmp_path), events, op, request, review, SimpleNamespace(admitted_event_id=admitted.id))
    assert not recovery.retry_authority(*call)
    authority["retry_reader_execution_once"] = True
    assert recovery.retry_authority(*call)["run_contract_digest"] == "signed"
    current["total_tokens"] = 110
    assert not recovery.retry_authority(*call)
    current["meter_available"] = False
    assert not recovery.retry_authority(*call)
    envelope["control_result"] = put({"findings": [{"category": "product", "message": f"[{denied.id}]"}]})
    assert not recovery.recovered_binding(*args)
