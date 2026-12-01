from types import SimpleNamespace

import pytest

from tests.test_workflow_program_proposal import candidate, setup
from zf.core.config.loader import load_config
from zf.core.events.model import ZfEvent
from zf.core.workflow.flow_metadata import flow_metadata_for
from zf.core.workflow.run_program_schema import RunProgramError
from zf.runtime.call_result_adapters import ControlResultAdapterRegistry
from zf.runtime.call_result_envelope import normalize_call_result_envelope, write_immutable_json_sidecar
from zf.runtime.generic_workflow_fanout import apply_generic_workflow_stage_payload
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_program_dispatch import briefing, pin_program_step, semantic_issues
from zf.runtime.workflow_proposal import materialize_synthesized_workflow_candidate
from zf.runtime.workflow_requests import load_workflow_request
from zf.runtime.workflow_synthesis import run_workflow_synthesis


@pytest.fixture(autouse=True)
def compiled_authority(monkeypatch):
    # The formal approval and pre-admission denial are exercised through Orchestrator in the host E2E.
    monkeypatch.setattr("zf.runtime.workflow_program_dispatch.require_approved_program",
                        lambda runtime, *_: flow_metadata_for(runtime.config, "workflow"))


def workflow(tmp_path):
    state, req, args = setup(tmp_path)
    result = run_workflow_synthesis(**args, candidate_result=candidate(req))
    path = materialize_synthesized_workflow_candidate(state, request=load_workflow_request(state,req["request_id"]),
                    base_config_path=tmp_path/"zf.yaml", synthesis_result_ref=result.result_ref, flow_kind="workflow")
    config = load_config(path)
    return SimpleNamespace(config=config, state_dir=state, event_log=args["writer"].event_log), args["writer"]


def prepare(runtime, stage, refs=(), run="run-calendar"):
    stage_config = next(s for s in runtime.config.workflow.stages if s.id == stage)
    child = SimpleNamespace(payload={"workflow_run_id": run, "input_result_refs": list(refs)})
    apply_generic_workflow_stage_payload(runtime.config, stage_config, [child])
    pin_program_step(runtime, child.payload, run_id=run, stage_id=stage,
                     operation_id="op-" + stage, attempt_id="attempt-" + stage)
    return child.payload


def admitted(runtime, writer, src, value, *, append=True):
    identity = {**src, "workflow_run_id":"run-calendar", "stage_id":"assess", "role_instance":"scoper",
                "attempt_id":"attempt-assess", "operation_id":"op-assess"}
    event, adapted = ControlResultAdapterRegistry().adapt_semantic_result(runtime.state_dir,
         profile_id="workflow-read", revision="1", event_type="workflow.child.completed",
         semantic_result={"summary":"Read published calendar data", "recommendation":"accept",
                          "execution_status":"completed", "outputs":{"result":value}}, identity=identity,
         source_event_id="evt-test", actor="scoper", task_id="", correlation_id="run-calendar")
    env = normalize_call_result_envelope(source_payload=event.payload, control_result=adapted.descriptor,
        workflow_run_id="run-calendar", operation_id="op-assess", request_hash="a"*64,
        source_event_id=event.id, source_event_type=event.type, actor="scoper")
    ref = write_immutable_json_sidecar(runtime.state_dir, env, root="call-results/envelopes",
            kind="call_result_envelope", schema_version="call-result-envelope.v1", created_by="test")
    if append:
        writer.append(ZfEvent(type="workflow.call.result.admitted", actor="zf-cli", origin="kernel",
                 payload={"workflow_run_id":"run-calendar","mode":"blocking","admission_status":"admitted",
                          "envelope_ref":ref}))
    return adapted, ref["ref"]


def test_full_typed_handoff_and_stage_brief(tmp_path):
    runtime, writer = workflow(tmp_path)
    first = prepare(runtime, "assess")
    first_bound = hydrate_sidecar_ref(runtime.state_dir, first["program_step_ref"]).payload
    assert first_bound["inputs"] == ["Inspect calendar export"] and first_bound["evidence"] == []
    value = {"text":"Timezone is optional"}
    produced, ref = admitted(runtime, writer, first, value)
    assert not [i for i in produced.issues if i["code"] == "program_output_invalid"]
    review = prepare(runtime, "review", [ref])
    bound = hydrate_sidecar_ref(runtime.state_dir, review["program_step_ref"]).payload
    assert bound["inputs"] == [value]
    assert bound["evidence"] == produced.payload["output_artifacts"]
    assert bound["operation_id"] != first_bound["operation_id"]
    assert review["program_step_ref"] == prepare(runtime, "review", [ref])["program_step_ref"]
    instructions = "\n".join(briefing(runtime.state_dir, review["program_step_ref"]))
    assert "Open the report" in instructions and "Timezone is optional" in instructions
    assert bound["evidence"][0]["ref"] in instructions


@pytest.mark.parametrize("kind", ["not-admitted", "other-run", "empty", "wrong-contract"])
def test_reader_rejects_unbound_or_missing_inputs(tmp_path, kind):
    runtime, writer = workflow(tmp_path)
    first = prepare(runtime, "assess")
    if kind == "wrong-contract":
        first["generic_workflow_contract_digest"] = "0"*64
    _, ref = admitted(runtime, writer, first, {"text":"Evidence"}, append=kind != "not-admitted")
    with pytest.raises(RunProgramError, match="admission|missing admitted|different Run"):
        prepare(runtime, "review", [] if kind == "empty" else [ref], run="other" if kind == "other-run" else "run-calendar")


def test_ill_typed_result_cannot_become_artifact(tmp_path):
    runtime, writer = workflow(tmp_path)
    assignment = prepare(runtime, "assess")
    bad, _ = admitted(runtime, writer, assignment, {"text":False}, append=False)
    assert any(i["code"] == "program_output_invalid" for i in bad.issues)
    assert not bad.payload.get("output_artifacts")
    assert semantic_issues(runtime.state_dir, assignment["program_step_ref"], {"outputs": {}})
