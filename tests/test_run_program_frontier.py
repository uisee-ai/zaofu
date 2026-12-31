from copy import deepcopy
import json
from pathlib import Path

import pytest

from zf.core.workflow.run_program import compile_run_program
from zf.core.workflow.run_program_frontier import project_frontier
from zf.core.workflow.run_program_schema import RunProgramError


EXAMPLES = Path(__file__).resolve().parents[1]/"tests/fixtures/legacy/workflow-programs"
REQUEST = {"versions":["a","b"], "probe_scope":"public commands"}


def program():
    return compile_run_program((EXAMPLES/"cli-compatibility.py").read_text(),
                    json.loads((EXAMPLES/"cli-compatibility.contract.json").read_text()))


def receipt(call, value):
    return {k:call[k] for k in ("workflow_run_id","compiled_sha256","invocation_key","input_digest")} | {
        "value":value,"result_ref":"test-receipt-"+call["invocation_key"]}


@pytest.mark.parametrize("count", [0,3])
def test_same_ir_drives_observed_facts_and_survives_member_reordering(count):
    ir = program()
    history = []
    def frontier():
        return project_frontier(ir,REQUEST,run_id="run",admissions=history)
    inventory, = frontier()["ready"]
    history.append(receipt(inventory,{"probes":[{"probe_id":s,"version":"a","command":s} for s in ("foo","bar")]}))
    probes = frontier()["ready"]
    assert [p["member"]["probe_id"] for p in probes] == ["foo","bar"]
    history.append(receipt(probes[1],{"receipt":"bar-raw"}))
    assert frontier()["ready"] == [probes[0]]
    assert project_frontier(ir,REQUEST,run_id="run",admissions=history,cancelled=True)["ready"] == []
    history.append(receipt(probes[0],{"receipt":"foo-raw"}))
    compare, = frontier()["ready"]
    assert compare["inputs"][1] == [{"receipt":"foo-raw"},{"receipt":"bar-raw"}]
    history.append(receipt(compare,{"changes":[{"change_id":str(n),"evidence":"raw"} for n in range(count)]}))
    reviews = [r for r in frontier()["ready"] if r["step"] == "review"]
    assert len(reviews) == count
    if reviews:
        history.append(receipt(reviews[1],{"finding":"confirmed"}))
        restored = project_frontier(ir,REQUEST,run_id="run",admissions=list(reversed(history)))
        assert [row["invocation_key"] for row in restored["ready"]] == [reviews[0]["invocation_key"], reviews[2]["invocation_key"]]
        history.extend(receipt(r,{"finding":"confirmed"}) for r in restored["ready"])
    report, = frontier()["ready"]
    assert report["step"] == "report" and len(report["inputs"][-1]) == count
    history.append(receipt(report,{"artifact_ref":"file"}))
    verify, = frontier()["ready"]
    assert verify["step"] == "verify"
    history.append(receipt(verify,{"verdict":"passed","evidence":"checked both inventories"}))
    assert frontier()["status"] == "returned"
    assert frontier()["result"]["report"]["artifact_ref"] == "file"


def test_replay_rejects_mismatched_bindings_and_duplicates():
    ir = program()
    first, = project_frontier(ir,REQUEST,run_id="run")["ready"]
    row = receipt(first,{"probes":[]})
    for delta in ({"workflow_run_id":"other"},{"input_digest":"wrong"},{"compiled_sha256":"wrong"},
                  {"result_ref":""},{"value":{"probes":"wrong"}}):
        with pytest.raises(RunProgramError):
            project_frontier(ir,REQUEST,run_id="run",admissions=[row|delta])
    assert len(project_frontier(ir,REQUEST,run_id="run",admissions=[row,deepcopy(row)])["ready"]) == 1
    with pytest.raises(RunProgramError,match="conflicting"):
        project_frontier(ir,REQUEST,run_id="run",admissions=[row,row|{"result_ref":"second"}])
    member={"probe_id":"p","version":"a","command":"c"}
    with pytest.raises(RunProgramError,match="duplicate map"):
        project_frontier(ir,REQUEST,run_id="run",admissions=[row|{"value":{"probes":[member,member]}}])


def test_multiplicative_pure_work_rejected_before_preview():
    contract = {"request":{"type":"object","properties":{}},"outputs":{"report":{"type":"integer"}},
                "max_operations":1,"max_members":64}
    source = "async def main(run, request):\n    value = 0\n"
    for n in range(3):
        source += "    "*(n+1) + f"for member{n} in range(64):\n"
    source += ('                value = 1\n    final = await run.agent("agent.read", step="check", '
               'task="Check value", inputs=[value], output="report")\n    return {"report":final}\n')
    with pytest.raises(RunProgramError,match="control-step budget"):
        compile_run_program(source,contract)
