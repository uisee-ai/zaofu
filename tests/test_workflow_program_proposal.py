from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_workflow_synthesis import _context, _result
from zf.core.config.loader import load_config
from zf.core.workflow.run_program_schema import RunProgramError
from zf.runtime.sidecar_refs import hydrate_sidecar_ref, SidecarRefError
from zf.runtime.workflow_program_proposal import DRAFT_REF, SYNTHESIS_V2, read_program, review_program
from zf.runtime.workflow_proposal import materialize_synthesized_workflow_candidate
from zf.runtime.workflow_requests import load_workflow_request
from zf.runtime.workflow_synthesis import run_workflow_synthesis, WorkflowSynthesisError


SOURCE = '''async def main(run, request):
    findings = await run.agent("agent.read", step="assess", task="Inspect the specified interface", inputs=[request["objective"]], output="report")
    verdict = await run.agent("agent.verify", step="review", task="Open the report and verify the requirement", inputs=[findings], output="assessment")
    return {"report": findings, "verdict": verdict}
'''


def candidate(request):
    record = {"type": "object", "properties": {"text": {"type": "string"}}}
    program = {"source": SOURCE, "inputs": {"objective": "Inspect calendar export"},
               "roles": {"assess": "scoper", "review": "verifier"},
               "contract": {"request": {"type":"object", "properties":{"objective":{"type":"string"}}},
                            "outputs": {"report": record, "assessment": record}, "max_members": 4, "max_operations": 8}}
    return _result(request, "Workflow", schema_version=SYNTHESIS_V2,
                   short_flow_spec={"flow_family":"Workflow", "intent":"artifact_delivery", "program_ref":DRAFT_REF},
                   returned_program=program, requested_roles=["scoper","verifier"], requested_skills=[],
                   completion_profile={"id":"artifact_delivery", "required_artifacts":["report"]})


def setup(tmp_path):
    config, state, writer, request = _context(tmp_path, kind="workflow")
    return state, request, dict(state_dir=state, writer=writer, project_root=tmp_path, config=config,
        request_id=request["request_id"], actor="test", operation_context={"author_program": True})


def test_synthesis_review_freezes_source_and_roundtrips_native_candidate(tmp_path):
    state, request, kwargs = setup(tmp_path)
    original = (tmp_path / "zf.yaml").read_bytes()
    result = run_workflow_synthesis(**kwargs, candidate_result=candidate(request))
    current = load_workflow_request(state, request["request_id"])
    projected = review_program(state, current)
    assert projected["draft"]["source"] == SOURCE
    assert projected["ir"]["max_operations"] == 2
    assert projected["requirement_digest"] == request["requirement_spec_digest"]
    assert projected["policy"]["interface"] == "run-program-api.v1"
    generated = materialize_synthesized_workflow_candidate(state, request=current, base_config_path=tmp_path/"zf.yaml",
                                        synthesis_result_ref=result.result_ref, flow_kind="workflow")
    effective = load_config(generated)
    assert (tmp_path / "zf.yaml").read_bytes() == original
    graph = effective.workflow.generic_workflows[0]
    assert [t["name"] for t in graph["tasks"]] == ["assess", "review"]
    assert graph["program_steps"]["assess"]["instruction"]["task"] == "Inspect the specified interface"
    assert graph["completion_profile"]["required_artifacts"] == ["assess.result"]
    assert not kwargs["writer"].event_log.query(type="workflow.invoke.requested")
    with pytest.raises(RunProgramError, match="revision"):
        read_program(state, projected["reference"], request={**current, "revision": 9})
    descriptor = projected["reference"]
    (state / descriptor["ref"]).write_text("{}")
    with pytest.raises(SidecarRefError):
        review_program(state, current)


@pytest.mark.parametrize("bad", ["both", "none", "reference", "role", "self-review", "unregistered", "undeclared", "host", "v1"])
def test_invalid_program_cannot_be_approved(tmp_path, bad):
    state, request, kwargs = setup(tmp_path)
    body = candidate(request)
    short, draft = body["short_flow_spec"], body["returned_program"]
    if bad == "both":
        short["template"] = "bounded-agent-v1"
    if bad == "none":
        short.pop("program_ref")
    if bad == "reference":
        short["program_ref"] = "/untrusted/file"
    if bad == "role":
        draft["roles"]["review"] = "unknown"
    if bad == "self-review":
        draft["roles"]["review"] = "scoper"
    if bad == "unregistered":
        draft["source"] = SOURCE.replace("agent.read", "agent.write")
    if bad == "undeclared":
        body["completion_profile"]["required_artifacts"] = ["imaginary"]
    if bad == "host":
        draft["source"] = SOURCE.replace('run.agent("agent.read"', 'run.tool("host.probe"')
    if bad == "v1":
        body["schema_version"] = "workflow-synthesis-result.v1"
    with pytest.raises((WorkflowSynthesisError, ValueError)):
        run_workflow_synthesis(**kwargs, candidate_result=body)
    assert not kwargs["writer"].event_log.query(type="workflow.synthesis.admitted")


def test_provider_repairs_only_program_and_restarts_from_recorded_reply(tmp_path, monkeypatch):
    state, request, kwargs = setup(tmp_path)
    valid = candidate(request)
    invalid = deepcopy(valid)
    invalid["returned_program"]["source"] = SOURCE.replace("agent.read", "not-a-capability")
    calls = []
    class Author:
        def run_turn(self, **args):
            calls.append(args)
            body = invalid if len(calls) == 1 else {"returned_program": valid["returned_program"]}
            return SimpleNamespace(ok=True, reply=json.dumps(body))
    kwargs.update(agent=Author(), backend="codex")
    from zf.core.events.writer import EventWriter
    original = EventWriter.append
    class Restart(BaseException):
        pass
    def crash_once(self, event):
        result = original(self, event)
        if event.type == "workflow.synthesis.input_correction.returned":
            raise Restart()
        return result
    monkeypatch.setattr(EventWriter, "append", crash_once)
    with pytest.raises(Restart):
        run_workflow_synthesis(**kwargs)
    monkeypatch.setattr(EventWriter, "append", original)
    result = run_workflow_synthesis(**kwargs, resume_running=True)
    assert len(calls) == 2
    assert "run-program" in calls[0]["message"] and "not-a-capability" in calls[1]["message"]
    assert result.result["schema_version"] == SYNTHESIS_V2
    assert len(kwargs["writer"].event_log.query(type="workflow.synthesis.input_correction.requested")) == 1


def test_formal_intake_synthesis_proposal_pins_frozen_body(tmp_path, monkeypatch):
    from tests.e2e.generic_workflow_complex_support import _write_base_config
    from zf.cli.flow import build_flow_intake, build_flow_submit_preview
    from zf.core.events.log import EventLog
    from zf.core.events.writer import EventWriter
    from zf.runtime.workflow_requests import revise_workflow_request

    monkeypatch.chdir(tmp_path)
    path = tmp_path / "zf.yaml"
    _write_base_config(path)
    state = tmp_path / ".zf"
    state.mkdir()
    writer = EventWriter(EventLog(state / "events.jsonl"))
    intake = build_flow_intake(kind="workflow", objective="Check the calendar export", project_id="demo",
        request_id="req-calendar", output=tmp_path / "docs/intake/calendar.md", backend="mock")
    current = revise_workflow_request(state, Path(intake["workflow_input_manifest_ref"]), actor="test",
                                      confirm=True, writer=writer)
    envelope = candidate(current)
    # The program source and typed request carry a literal accepted from the user.
    monkeypatch.setenv("ZF_PROGRAM_TEST_LITERAL", "environment must never enter the candidate")
    envelope["returned_program"]["inputs"]["objective"] = "${ZF_PROGRAM_TEST_LITERAL}"
    result = run_workflow_synthesis(state_dir=state, writer=writer, project_root=tmp_path, config=load_config(path),
                 request_id=current["request_id"], actor="test", candidate_result=envelope,
                 operation_context={"author_program": True})
    preview = build_flow_submit_preview(config_path=path, intake_path=Path(intake["intake_ref"]), flow_kind="workflow",
                                        pattern_id="assess", requested_by="test", allow_missing_env=True,
                                        synthesis_result_ref=result.result_ref)
    assert preview["status"] in {"GO", "WARN"}, preview.get("blockers")
    proposal = preview["proposal"]
    assert proposal["approval_status"] == "approvable" and proposal["request_revision"] == current["revision"]
    assert len(proposal["stage_graph"]["nodes"]) == 2
    artifact = hydrate_sidecar_ref(state, proposal["effective_config_ref"]).payload
    assert "environment must never enter the candidate" not in json.dumps(artifact)
    assert not writer.event_log.query(type="workflow.invoke.requested")
