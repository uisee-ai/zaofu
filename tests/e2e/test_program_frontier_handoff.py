"""Replay the actual WRC/operation path with zero or three independent map members."""

import json
from pathlib import Path

import pytest

from tests.e2e.generic_workflow_complex_support import REQUEST_ID, _RecordingTransport, _submit_proposal, _write_base_config
from tests.test_workflow_program_proposal import candidate
from zf.cli.flow import build_flow_intake, build_flow_submit_preview
from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.artifact_read_ledger import read_attempt_artifact
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.result_submit import provision_role_submit_credential, SemanticResultSubmitService
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_requests import revise_workflow_request
from zf.runtime.workflow_synthesis import run_workflow_synthesis


SOURCE = '''async def main(run, request):
    diff = await run.agent("agent.read", step="inventory", task="Open the interface inventory", inputs=[request["objective"]], output="delta")
    reviews = []
    if diff["changes"]:
        reviews = await run.map("agent.read", step="review-change", items=diff["changes"], item_key="id", task="Read the actual changed entry", output="note")
    report = await run.agent("agent.synthesize", step="report", task="Check all reviewed changes", inputs=[diff, reviews], output="note")
    verdict = await run.agent("agent.verify", step="verify", task="Open the complete independent report", inputs=[report], output="note")
    return {"report": report, "verdict": verdict}
'''


def setup(root, *, revisable=False, origin=None):
    path = root/"zf.yaml"
    _write_base_config(path)
    if revisable:
        import yaml
        doc = yaml.safe_load(path.read_text())
        doc["spec"]["roles"].append({"name":"orchestrator","instance_id":"orchestrator","backend":"mock","role_kind":"reader"})
        doc["spec"]["workflow"]["orchestration"]={"oa_profile":"orchestrator"}
        path.write_text(yaml.safe_dump(doc))
    state=root/".zf"
    state.mkdir()
    for p in ("kanban.json","feature_list.json"):
        (state/p).write_text("[]")
    writer=EventWriter(EventLog(state/"events.jsonl"))
    intake=build_flow_intake(kind="workflow",objective="Compare the interface changes",project_id="demo",request_id=REQUEST_ID,
                             acceptance=["Assess every difference"],output=root/"docs/intake.md",backend="mock",**(origin or {}))
    current=revise_workflow_request(state,Path(intake["workflow_input_manifest_ref"]),actor="test",confirm=True,writer=writer)
    body=candidate(current)
    draft=body["returned_program"]
    draft["source"]=SOURCE
    text={"type":"string"}
    draft["roles"]={"inventory":"scoper","review-change":"collector-a","report":"synthesizer","verify":"verifier"}
    body["requested_roles"]=list(draft["roles"].values())
    draft["contract"]["outputs"]={"delta":{"type":"object","properties":{"changes":{"type":"array","maxItems":3,
                "items":{"type":"object","properties":{"id":text}}}}},"note":{"type":"object","properties":{"text":text}}}
    result=run_workflow_synthesis(state_dir=state,writer=writer,project_root=root,config=load_config(path),request_id=REQUEST_ID,
                 actor="test",candidate_result=body,operation_context={"author_program":True,"allow_program_revision":revisable})
    preview=build_flow_submit_preview(config_path=path,intake_path=Path(intake["intake_ref"]),flow_kind="workflow",
                          requested_by="test",pattern_id="inventory",allow_missing_env=True,synthesis_result_ref=result.result_ref)
    assert preview["status"] in {"GO","WARN"},preview.get("blockers")
    svc=ControlledActionService(state,writer,config=load_config(path),project_root=root,actor="fixture-owner",source="test",surface="test")
    _submit_proposal(service=svc,writer=writer,preview=preview,intake_ref=Path(intake["intake_ref"]))
    keys={role:provision_role_submit_credential(state,role).read_text().strip() for role in draft["roles"].values()}
    return state,path,writer,keys


def answer(state,writer,child,count,keys):
    p=child["payload"]
    manifest=hydrate_sidecar_ref(state,p["attempt_source_manifest"]).payload
    for row in p["required_reads"]:
        read_attempt_artifact(state,manifest=manifest,source_id=row["source_id"],artifact_id=row["artifact_id"],
                              json_path=row["json_path"],actor=child["role_instance"],role=child["role_instance"],provider="mock")
    assignment=hydrate_sidecar_ref(state,p["program_step_ref"]).payload
    stage=assignment["stage_id"]
    if stage=="inventory":
        value={"changes":[{"id":str(i)} for i in range(count)]}
    elif stage=="review-change":
        value={"text":"reviewed "+assignment["inputs"]["member"]["id"]}
    elif stage=="extra":
        assert assignment["inputs"] == [{"changes":[]}]
        value={"text":"independently rechecked inventory"}
    elif stage=="report":
        reviews=assignment["inputs"][1]
        assert [v["text"] for v in reviews]==["reviewed "+str(n) for n in range(count)]
        value={"text":f"{count} differences checked"}
    else:
        assert assignment["inputs"] == [{"text":f"{count} differences checked"}]
        value={"text":"verified"}
    result=json.loads((state/p["result_scratch_ref"]).read_text())
    result.update(summary="Checked all bound inputs",outputs={"result":value})
    if stage=="verify":
        refs=[d["ref"] for d in result["artifacts"]]
        claims=json.loads((state/p["goal_claim_set_ref"]).read_text())["claims"]
        result.update(verification_evidence_refs=refs,goal_coverage=[{"goal_claim_id":c["goal_claim_id"],
                           "status":"closed","supporting_artifact_refs":refs} for c in claims])
    service=SemanticResultSubmitService(state_dir=state,event_log=writer.event_log,event_writer=writer)
    service.submit(operation_id=child["operation_id"],semantic_result=result,role_instance=child["role_instance"],
                   credential=keys[child["role_instance"]])
    return stage


@pytest.mark.parametrize("count,interrupt", [(0,"none"),(3,"restart"),(3,"missing"),(3,"cancel")])
def test_data_dependent_wrc_dispatch(tmp_path,monkeypatch,count,interrupt):
    monkeypatch.chdir(tmp_path)
    state,path,writer,keys=setup(tmp_path)
    def engine():
        return Orchestrator(state,load_config(path),_RecordingTransport(),project_root=tmp_path)
    runtime=engine()
    invoke=writer.event_log.query(type="workflow.invoke.requested")[-1]
    assert runtime._on_workflow_invoke_requested(invoke)
    assert not writer.event_log.query(type="fanout.child.dispatched")
    stages=[]
    answered=set()
    cursor=len(writer.event_log.read_all())
    for _ in range(30):
        events=writer.event_log.read_all()
        batch,cursor=events[cursor:],len(events)
        runtime.run_once(events=batch)
        for event in writer.event_log.query(type="fanout.child.dispatched"):
            p=event.payload
            if p["operation_id"] in answered:
                continue
            manifest=json.loads((state/"fanouts"/p["fanout_id"]/"manifest.json").read_text())
            child=manifest["children"][0]
            stage=manifest["stage_id"]
            if interrupt in {"missing","cancel"} and stage=="review-change" and stages.count(stage) == 1:
                if interrupt=="cancel":
                    stopped=writer.append(ZfEvent(type="run.cancelled",actor="fixture-owner",origin="kernel",
                                    payload={"workflow_run_id":invoke.payload["workflow_run_id"]},correlation_id=invoke.correlation_id))
                    runtime.run_once(events=[stopped])
                before = len(writer.event_log.query(type="fanout.child.dispatched"))
                for _ in range(3):
                    runtime.run_once(events=[])
                assert len(writer.event_log.query(type="fanout.child.dispatched")) == before
                assert not writer.event_log.query(type="artifact.delivery.verified")
                assert not writer.event_log.query(type="workflow.program.returned")
                return
            answered.add(p["operation_id"])
            stages.append(answer(state,writer,child,count,keys))
            if interrupt=="restart" and stages.count("review-change")==1 and stage=="review-change":
                runtime=engine()
        if writer.event_log.query(type="artifact.delivery.verified"):
            break
    assert stages == ["inventory",*(["review-change"]*count),"report","verify"], [
        (e.type,str(e.payload.get("reason",""))[:180]) for e in writer.event_log.read_all()[-15:]]
    assert len(writer.event_log.query(type="artifact.delivery.verified")) == 1
    runtime.run_once(events=[])
    assert len(writer.event_log.query(type="workflow.program.returned")) == 1
    assert len(writer.event_log.query(type="fanout.child.dispatched"))==len(answered)
    for _ in range(2):
        runtime.run_once(events=[])
    terminal, = writer.event_log.query(type="run.goal.completed")
    assert terminal.payload["workflow_run_id"] == invoke.payload["workflow_run_id"]
    assert len(writer.event_log.query(type="run.goal.completion.claimed")) == 1
