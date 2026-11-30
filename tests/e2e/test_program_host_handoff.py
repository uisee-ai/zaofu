"""Exercise an isolated approved proposal and the production host-probe/Reader handoff."""

import json
from pathlib import Path
import subprocess

import pytest
import yaml

from tests.e2e.generic_workflow_complex_support import REQUEST_ID, _RecordingTransport, _submit_proposal, _write_base_config
from tests.test_workflow_program_proposal import candidate
from zf.cli.flow import build_flow_intake, build_flow_submit_preview
from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.core.events.writer import EventWriter
from zf.core.workflow.run_program_schema import RunProgramError
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.generic_workflow_fanout import apply_generic_workflow_stage_payload
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_program_dispatch import pin_program_step
from zf.runtime.workflow_requests import revise_workflow_request
from zf.runtime.workflow_synthesis import run_workflow_synthesis


COMMAND = "cat calendar.txt"
SOURCE = '''async def main(run, request):
    raw = await run.tool("host.probe", step="calendar-probe", inputs=[request["probe"]], output="receipt")
    report = await run.agent("agent.read", step="assess", task="Read the original host output about the public interface.", inputs=[raw], output="report")
    verdict = await run.agent("agent.verify", step="review", task="Independently verify target and report against the original receipt.", inputs=[report, raw], output="assessment")
    return {"report":report, "verdict":verdict}
'''


def submit_reader(runtime, writer, stage, credentials):
    from zf.runtime.artifact_read_ledger import read_attempt_artifact
    from zf.runtime.result_submit import SemanticResultSubmitService

    manifests = [json.loads(p.read_text()) for p in (runtime.state_dir/"fanouts").glob("*/manifest.json")]
    child = next(m["children"][0] for m in manifests if m["stage_id"] == stage)
    payload = child["payload"]
    manifest = hydrate_sidecar_ref(runtime.state_dir, payload["attempt_source_manifest"]).payload
    role = child["role_instance"]
    received = {}
    for read in payload["required_reads"]:
        seen = read_attempt_artifact(runtime.state_dir, manifest=manifest, source_id=read["source_id"],
                  artifact_id=read["artifact_id"], artifact_sha256=read["artifact_sha256"],json_path=read["json_path"],
                  actor=role,role=role,provider="mock",purpose="independent calendar check")
        received[read["source_id"]] = seen["content"]
    raw = next(json.loads(c) for c in received.values() if '"program-host-receipt.v1"' in c and '"execution"' in c)
    assert raw["output"].strip() == "timestamp is optional"
    scratch = json.loads((runtime.state_dir/payload["result_scratch_ref"]).read_text())
    scratch["outputs"] = {"result":{"text":raw["output"].strip()}}
    assignment = hydrate_sidecar_ref(runtime.state_dir, payload["program_step_ref"]).payload
    receipt = next(a["ref"] for a in assignment["evidence"] if a["kind"] == "program_host_receipt")
    if stage == "assess":
        scratch["summary"] = "Read the signed stdout and identified the optional calendar field."
        scratch["evidence_refs"] = [receipt]
    else:
        assert any('"program-output.v1"' in c and "timestamp is optional" in c for c in received.values())
        scratch["summary"] = "Independently confirmed the optional field from the raw host evidence."
        claims = json.loads((runtime.state_dir / payload["goal_claim_set_ref"]).read_text())["claims"]
        assert all("calendar" in str(c).lower() or "verified report" in str(c).lower() for c in claims)
        scratch["goal_coverage"] = [{"goal_claim_id":c["goal_claim_id"],"status":"closed",
                     "supporting_artifact_refs":[scratch["artifacts"][0]["ref"]]} for c in claims]
        scratch["verification_evidence_refs"] = [receipt]
        scratch["open_gap_refs"] = []
    service = SemanticResultSubmitService(state_dir=runtime.state_dir,event_log=writer.event_log,event_writer=writer)
    return service.submit(operation_id=child["operation_id"],semantic_result=scratch,role_instance=role,
                          credential=credentials[role])


def scenario(tmp_path, image):
    (tmp_path / "calendar.txt").write_text("timestamp is optional\n")
    subprocess.run(["git","init","-q",str(tmp_path)],check=True)
    subprocess.run(["git","-C",str(tmp_path),"add","calendar.txt"],check=True)
    subprocess.run(["git","-C",str(tmp_path),"-c","user.name=Test","-c","user.email=test@example.invalid",
                    "commit","-qm","Calendar receipt fixture"],check=True)
    revision = subprocess.check_output(["git","-C",str(tmp_path),"rev-parse","HEAD"],text=True).strip()
    path = tmp_path / "zf.yaml"
    _write_base_config(path)
    config = yaml.safe_load(path.read_text())
    config["spec"]["runtime"] = {"host_verification":{"enabled":True,"image":image,"approval_ref":"fixture-owner:calendar",
              "max_executions_per_run":1,"commands":[COMMAND],"timeout_seconds":40}}
    path.write_text(yaml.safe_dump(config,sort_keys=False))
    state = tmp_path / ".zf"
    state.mkdir()
    for filename in ("kanban.json", "feature_list.json"):
        (state/filename).write_text("[]")
    writer = EventWriter(EventLog(state/"events.jsonl"))
    intake = build_flow_intake(kind="workflow", objective="Inspect the committed public calendar interface",
                backend="mock", project_id="calendar", request_id=REQUEST_ID, output=tmp_path/"docs/intake.md",
                acceptance=["Deliver a verified report and cite the host evidence"])
    req = revise_workflow_request(state,Path(intake["workflow_input_manifest_ref"]),actor="test",confirm=True,writer=writer)
    body = candidate(req)
    draft = body["returned_program"]
    draft["source"] = SOURCE
    scalar = {"type":"string"}
    draft["contract"]["request"]={"type":"object","properties":{"target_commit":scalar,
        "probe":{"type":"object","properties":{"version":scalar,"command":scalar,"probe_id":scalar}}}}
    draft["contract"]["outputs"]["receipt"]={"type":"object","properties":{"receipt":scalar}}
    draft["inputs"]={"target_commit":revision, "probe":{"version":revision,"command":COMMAND,"probe_id":"calendar"}}
    result = run_workflow_synthesis(state_dir=state, writer=writer, project_root=tmp_path, config=load_config(path),
                  request_id=REQUEST_ID, actor="test",candidate_result=body,operation_context={"author_program":True})
    preview = build_flow_submit_preview(config_path=path,intake_path=Path(intake["intake_ref"]),flow_kind="workflow",
                    requested_by="test",pattern_id="assess",allow_missing_env=True,synthesis_result_ref=result.result_ref)
    assert preview["status"] in {"GO","WARN"},preview.get("blockers")
    assert not writer.event_log.query(type="runtime.action.attempt.started",actor="workflow-host")
    svc = ControlledActionService(state,writer,config=load_config(path),project_root=tmp_path,actor="fixture-owner",
                                  source="generic-workflow-e2e",surface="test")
    _submit_proposal(service=svc,writer=writer,preview=preview,intake_ref=Path(intake["intake_ref"]))
    invoke = writer.event_log.query(type="workflow.invoke.requested")[-1]
    from zf.runtime.result_submit import provision_role_submit_credential
    credentials = {role:provision_role_submit_credential(state,role).read_text().strip() for role in ("scoper","verifier")}
    transport = _RecordingTransport()
    runtime = Orchestrator(state,load_config(path),transport,project_root=tmp_path)
    # Control acquisition independently so the negative pre-admission case exercises the same dispatch.
    run_id = str(invoke.payload.get("workflow_run_id") or invoke.correlation_id)
    def pin():
        child = type("Child", (), {"payload":dict(invoke.payload)})()
        apply_generic_workflow_stage_payload(runtime.config,next(s for s in runtime.config.workflow.stages if s.id=="assess"),[child])
        pin_program_step(runtime,child.payload,run_id=run_id,stage_id="assess",operation_id="reader-op",attempt_id="reader-a1")
        return hydrate_sidecar_ref(state,child.payload["program_step_ref"]).payload
    with pytest.raises(RunProgramError, match="active admitted"):
        pin()
    assert runtime._on_workflow_invoke_requested(invoke)
    for _ in range(3):
        if transport.sent:
            break
        runtime.run_once(events=[])
    assert transport.sent, [(e.type,e.payload.get("reason","")) for e in writer.event_log.read_all()[-15:]]
    bound = pin()
    raw = hydrate_sidecar_ref(state,bound["evidence"][0]).payload
    assert raw["target_commit"] == revision and raw["execution"]["exit_code"] == 0
    assert raw["workflow_run_id"] == run_id and raw["operation_id"] != bound["operation_id"] and raw["attempt_id"]
    assert raw["output"].strip() == "timestamp is optional"
    assert pin()["evidence"] == bound["evidence"]
    assert len(writer.event_log.query(type="runtime.action.attempt.started",actor="workflow-host")) == 1
    for stage, next_role in (("assess", "verifier"), ("review", "")):
        cursor = len(writer.event_log.read_all())
        submit_reader(runtime, writer, stage, credentials)
        for _ in range(8):
            events = writer.event_log.read_all()
            batch, cursor = events[cursor:], len(events)
            runtime.run_once(events=batch)
            if (next_role and any(row[0] == next_role for row in transport.sent)
                    or not next_role and writer.event_log.query(type="artifact.delivery.verified")):
                break
        if next_role:
            assert any(row[0] == next_role for row in transport.sent), [(e.type,e.payload.get("reason")) for e in events[-12:]]
    from zf.runtime.run_contract import load_run_contract
    from zf.runtime.run_manager import run_goal_completion_claim_event, run_goal_completion_gate_event
    verified = writer.event_log.query(type="artifact.delivery.verified")[-1]
    claim = run_goal_completion_claim_event(writer.event_log.read_all(), cause=verified)
    assert claim is not None
    writer.append(claim)
    terminal = run_goal_completion_gate_event(writer.event_log.read_all(), claim=claim, run_contract=load_run_contract(state))
    assert terminal is not None and terminal.type == "run.goal.completed", terminal
    writer.append(terminal)
    assert run_goal_completion_gate_event(writer.event_log.read_all(), claim=claim, run_contract=load_run_contract(state)) is None
    return raw


def test_only_authorized_probe_creates_one_receipt(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    from zf.runtime import host_verification
    def fake_docker(command, *, timeout):
        assert command[0:4] == ["docker","run","--pull=never","--rm"]
        return subprocess.CompletedProcess(command,0,stdout="timestamp is optional\n",stderr="")
    monkeypatch.setattr(host_verification,"_run_container",fake_docker)
    scenario(tmp_path, "sha256:"+"4"*64)


@pytest.mark.host
def test_actual_project_host_runner(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    image = subprocess.check_output(["docker","image","inspect","mcp/playwright:latest","--format","{{.Id}}"],text=True).strip()
    scenario(tmp_path,image)
