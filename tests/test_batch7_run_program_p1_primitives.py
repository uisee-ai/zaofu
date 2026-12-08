"""Batch 7 (P1) tests: phase, pipeline, inline schema, and stateful agent sessions."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.workflow.generic_workflow_catalog import GenericWorkflowError
from zf.core.workflow.run_program import READ_OPERATIONS, compile_run_program
from zf.core.workflow.run_program_frontier import project_frontier
from zf.core.workflow.run_program_graph import stage_graph
from zf.core.workflow.run_program_schema import RunProgramError, digest
from zf.runtime.workflow_program_dispatch import briefing, pin_program_step, semantic_issues
from zf.runtime.workflow_program_proposal import freeze_program


def _receipt(call: dict, value: object) -> dict:
    return {
        k: call[k]
        for k in ("workflow_run_id", "compiled_sha256", "invocation_key", "input_digest")
    } | {"value": value, "result_ref": "receipt-" + call["invocation_key"]}


def test_p1_pipeline_executes_strictly_sequentially_with_phase_and_inline_schema():
    source = """async def main(run, request):
    run.phase("Discover")
    plan = await run.agent(
        "agent.read",
        step="discover",
        task="List modules to audit",
        inputs=[request["scope"]],
        schema={
            "type": "object",
            "properties": {
                "modules": {
                    "type": "array",
                    "items": {"type": "object", "properties": {"id": {"type": "string"}}},
                    "maxItems": 4,
                }
            },
        },
    )
    run.phase("SequentialAudit")
    audits = await run.pipeline(
        "agent.read",
        step="audit_mod",
        task="Audit one module in sequence",
        items=plan["modules"],
        item_key="id",
        inputs=[request["scope"]],
        schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
    )
    run.phase("Verify")
    verdict = await run.agent(
        "agent.verify",
        step="verify",
        task="Verify all module audits",
        inputs=[plan, audits],
        schema={"type": "object", "properties": {"verdict": {"type": "string"}}},
    )
    return {"plan": plan, "audits": audits, "verdict": verdict}
"""
    contract = {
        "request": {"type": "object", "properties": {"scope": {"type": "string"}}},
        "outputs": {},
        "max_operations": 10,
        "max_members": 4,
    }
    ir = compile_run_program(source, contract)
    assert ir["phases"] == ["Discover", "SequentialAudit", "Verify"]
    assert ir["max_operations"] == 6  # 1 + 4 + 1
    assert [s["phase"] for s in ir["steps"]] == ["Discover", "SequentialAudit", "Verify"]
    assert set(ir["contract"]["outputs"]) == {"discover", "audit_mod", "verify"}

    req = {"scope": "src/zf"}
    history: list[dict] = []

    # Turn 0: only discover ready in phase Discover
    f0 = project_frontier(ir, req, run_id="run-pipe", admissions=history)
    assert f0["phases"] == [{"name": "Discover", "path": []}]
    assert len(f0["ready"]) == 1
    assert f0["ready"][0]["step"] == "discover"
    assert f0["ready"][0]["phase"] == "Discover"

    # Admit 3 modules -> pipeline must expose ONLY module "m1" first (strictly sequential!)
    history.append(_receipt(f0["ready"][0], {"modules": [{"id": "m1"}, {"id": "m2"}, {"id": "m3"}]}))
    f1 = project_frontier(ir, req, run_id="run-pipe", admissions=history)
    assert len(f1["ready"]) == 1
    c1 = f1["ready"][0]
    assert c1["step"] == "audit_mod"
    assert c1["member"] == {"id": "m1"}
    assert c1["phase"] == "SequentialAudit"

    # Admit m1 -> now ONLY m2 is ready, and m2 depends on m1's invocation_key!
    history.append(_receipt(c1, {"ok": True}))
    f2 = project_frontier(ir, req, run_id="run-pipe", admissions=history)
    assert len(f2["ready"]) == 1
    c2 = f2["ready"][0]
    assert c2["member"] == {"id": "m2"}
    assert c1["invocation_key"] in c2["depends_on"]

    # Invalid value violating inline schema -> rejected by frontier validation
    with pytest.raises(RunProgramError, match="boolean"):
        project_frontier(ir, req, run_id="run-pipe", admissions=[*history, _receipt(c2, {"ok": "yes"})])

    # Admit m2 then m3 -> verify becomes ready with ordered [True, False, True]
    history.append(_receipt(c2, {"ok": False}))
    f3 = project_frontier(ir, req, run_id="run-pipe", admissions=history)
    c3, = f3["ready"]
    assert c3["member"] == {"id": "m3"}
    assert c2["invocation_key"] in c3["depends_on"]

    history.append(_receipt(c3, {"ok": True}))
    f4 = project_frontier(ir, req, run_id="run-pipe", admissions=history)
    v_call, = f4["ready"]
    assert v_call["step"] == "verify"
    assert v_call["phase"] == "Verify"
    assert v_call["inputs"][1] == [{"ok": True}, {"ok": False}, {"ok": True}]

    # Replay with reversed admissions still reaches exact same returned result
    history.append(_receipt(v_call, {"verdict": "passed"}))
    done = project_frontier(ir, req, run_id="run-pipe", admissions=list(reversed(history)))
    assert done["status"] == "returned"
    assert done["result"]["audits"] == [{"ok": True}, {"ok": False}, {"ok": True}]
    assert [p["name"] for p in done["phases"]] == ["Discover", "SequentialAudit", "Verify"]


def test_p1_stateful_agent_session_chains_turns_and_enforces_same_role_binding(tmp_path: Path):
    source = """async def main(run, request):
    reviewer = run.session("agent.read", task="You review code for correctness.")
    run.phase("FindBugs")
    bugs = await reviewer(
        step="find_bugs",
        task="Find bugs in target",
        inputs=[request["target"]],
        schema={"type": "object", "properties": {"count": {"type": "integer"}}},
    )
    run.phase("Recheck")
    summary = await reviewer(
        step="recheck_bugs",
        task="Confirm whether bugs are resolved",
        inputs=[bugs],
        schema={"type": "object", "properties": {"clean": {"type": "boolean"}}},
    )
    run.phase("Verify")
    verdict = await run.agent(
        "agent.verify",
        step="verify",
        task="Independent verification",
        inputs=[summary],
        schema={"type": "object", "properties": {"verdict": {"type": "string"}}},
    )
    return {"summary": summary, "verdict": verdict}
"""
    contract = {
        "request": {"type": "object", "properties": {"target": {"type": "string"}}},
        "outputs": {},
        "max_operations": 6,
        "max_members": 4,
    }
    ir = compile_run_program(source, contract)
    find_step, recheck_step, verify_step = ir["steps"]
    assert find_step["session_affinity_key"] == "reviewer"
    assert find_step["session_turn"] == 1
    assert recheck_step["session_affinity_key"] == "reviewer"
    assert recheck_step["session_turn"] == 2
    assert "session_affinity_key" not in verify_step

    # Frontier chains turn 1 into turn 2 via prior_session_invocation_key + depends_on
    req = {"target": "src/app.py"}
    f0 = project_frontier(ir, req, run_id="run-sess")
    t1, = f0["ready"]
    assert t1["session_affinity_key"] == "reviewer"
    assert t1["session_turn"] == 1
    assert "prior_session_invocation_key" not in t1
    assert "You review code for correctness." in t1["task"]
    assert "Find bugs in target" in t1["task"]

    f1 = project_frontier(ir, req, run_id="run-sess", admissions=[_receipt(t1, {"count": 2})])
    t2, = f1["ready"]
    assert t2["session_affinity_key"] == "reviewer"
    assert t2["session_turn"] == 2
    assert t2["prior_session_invocation_key"] == t1["invocation_key"]
    assert t1["invocation_key"] in t2["depends_on"]

    # Policy + stage_graph + freeze_program enforce same-role binding for session turns
    policy = {
        "interface": ir["interface"],
        "compiler": ir["compiler"],
        "operations": dict(READ_OPERATIONS),
        "host_verification": {},
        "reader_roles": ["reader-a", "reader-b", "verifier-1"],
        "policy_digest": "p1",
    }
    request_meta = {"request_id": "req-1", "revision": 1, "requirement_spec_digest": "d1"}
    completion = {"id": "artifact_delivery", "required_artifacts": ["summary"]}

    # Binding turn 1 and turn 2 to DIFFERENT readers must be rejected!
    bad_draft = {
        "source": source,
        "contract": contract,
        "inputs": req,
        "roles": {"find_bugs": "reader-a", "recheck_bugs": "reader-b", "verify": "verifier-1"},
    }
    with pytest.raises(RunProgramError, match="same reader instance"):
        freeze_program(
            bad_draft,
            policy=policy,
            request=request_meta,
            completion=completion,
            roles=["reader-a", "reader-b", "verifier-1"],
            state_dir=tmp_path,
        )

    # Binding turn 1 and turn 2 to SAME reader succeeds and compiles cleanly through stage_graph
    good_draft = {
        "source": source,
        "contract": contract,
        "inputs": req,
        "roles": {"find_bugs": "reader-a", "recheck_bugs": "reader-a", "verify": "verifier-1"},
    }
    desc = freeze_program(
        good_draft,
        policy=policy,
        request=request_meta,
        completion=completion,
        roles=["reader-a", "verifier-1"],
        state_dir=tmp_path,
    )
    frozen = json.loads((tmp_path / desc["ref"]).read_text(encoding="utf-8"))
    graph, steps = stage_graph(frozen)
    assert [t["name"] for t in graph["tasks"]] == ["find_bugs", "recheck_bugs", "verify"]
    assert steps["recheck_bugs"]["instruction"]["session_affinity_key"] == "reviewer"
    assert steps["recheck_bugs"]["instruction"]["session_turn"] == 2
    assert steps["recheck_bugs"]["instruction"]["phase"] == "Recheck"

    # Also validate stage_graph rejects forged split roles directly
    forged = {**frozen, "draft": bad_draft}
    with pytest.raises(GenericWorkflowError, match="same Reader role"):
        stage_graph(forged)

    # Briefing renders phase and stateful session turn clearly
    from zf.runtime.call_result_envelope import write_immutable_json_sidecar
    step_ref = write_immutable_json_sidecar(
        tmp_path,
        {
            "schema_version": "workflow-program-step.v1",
            "workflow_run_id": "run-sess",
            "stage_id": "recheck_bugs",
            "operation_id": "op-2",
            "attempt_id": "att-2",
            "source_sha256": ir["source_sha256"],
            "compiled_sha256": ir["compiled_sha256"],
            "capability": "agent.read",
            "task": t2["task"],
            "inputs": [{"count": 2}],
            "phase": "Recheck",
            "session_affinity_key": "reviewer",
            "session_turn": 2,
            "evidence": [],
            "output_schema": ir["contract"]["outputs"]["recheck_bugs"],
        },
        root="workflow/program/steps",
        kind="program_step",
        schema_version="workflow-program-step.v1",
        created_by="test",
    )
    rendered = "\n".join(briefing(tmp_path, step_ref))
    assert "Phase: Recheck" in rendered
    assert "Stateful session: reviewer (turn 2)" in rendered
    assert semantic_issues(tmp_path, step_ref, {"outputs": {"result": {"clean": True}}}) == []
    assert semantic_issues(tmp_path, step_ref, {"outputs": {"result": {"clean": "not-bool"}}})


@pytest.mark.parametrize("source,match", [
    (
        'async def main(run, request):\n    h = run.session("host.probe")\n    return {}\n',
        "registered agent capability",
    ),
    (
        'async def main(run, request):\n    if True:\n        h = run.session("agent.read")\n    return {}\n',
        "top level",
    ),
    (
        'async def main(run, request):\n    run.phase("")\n    return {}\n',
        "nonempty literal string",
    ),
    (
        'async def main(run, request):\n'
        '    x = await run.agent("agent.read", step="s1", task="t", output="out", schema={"type": "string"})\n'
        '    return {"x": x}\n',
        "either output or inline schema",
    ),
    (
        'async def main(run, request):\n'
        '    x = await run.agent("agent.read", step="s1", task="t", schema=request)\n'
        '    return {"x": x}\n',
        "literal JSON schema dict",
    ),
])
def test_p1_compiler_rejects_invalid_constructs_statically(source: str, match: str):
    contract = {
        "request": {"type": "object", "properties": {}},
        "outputs": {"out": {"type": "string"}},
        "max_operations": 4,
        "max_members": 4,
    }
    with pytest.raises(RunProgramError, match=match):
        compile_run_program(source, contract)
