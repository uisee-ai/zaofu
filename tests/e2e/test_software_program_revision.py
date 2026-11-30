"""The revisable PRD arm adds a real independent WRC review on the original Run."""

import json
import subprocess
from types import SimpleNamespace

import pytest

from tests.e2e.generic_workflow_complex_support import _RecordingTransport
from tests.e2e.test_product_milestone_handoff import evidence, product_spec, put, submit
from tests.e2e.test_software_program_wait_handoff import (
    bind_software_plan,
    submitted_software_program,
)
from tests.test_software_program_pipeline import SOURCE
from tests.test_workflow_registered_controller import assembly
from zf.core.workflow.run_program_schema import RunProgramError
from zf.core.workflow.software_run_program import compile_software_program
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.result_submit import provision_role_submit_credential
from zf.runtime.software_program_wait import reconcile
from zf.runtime.workflow_program_revision_request import revise


class OA:
    def __init__(self, source):
        self.calls = 0
        self.source = source

    def run_turn(self, **kwargs):
        self.calls += 1
        return SimpleNamespace(
            ok=True,
            reply=json.dumps(
                {"source": self.source, "impact": "within_contract", "roles": {}}
            ),
        )


def test_frozen_software_revision_never_dispatches_an_author(assembly, monkeypatch):
    _, run, _, runtime, _ = submitted_software_program(assembly, monkeypatch)
    agent = OA(SOURCE)
    with pytest.raises(RunProgramError, match="frozen"):
        revise(
            runtime,
            run_id=run,
            parent=compile_software_program(SOURCE)["compiled_sha256"],
            feedback="Check A",
            agent=agent,
        )
    assert not agent.calls


def test_bounded_software_revision_preserves_program_and_awaits_new_receipt(
    assembly, monkeypatch
):
    monkeypatch.setattr(
        _RecordingTransport, "spawn", lambda self, role, argv, cwd: None, raising=False
    )
    monkeypatch.setattr(Orchestrator, "_wait_role_ready", lambda *_: True)
    state, run, source, runtime, base = submitted_software_program(
        assembly, monkeypatch, allow_revision=True
    )
    for role in ("verify-lane-0", "verify-lane-1"):
        from zf.runtime.artifact_read_capability import provision_role_artifact_read_credential
        provision_role_artifact_read_credential(state, role, role_name=role, provider="mock", rotate=False)
        provision_role_submit_credential(state, role, rotate=False)
    spec = product_spec(run)
    port = {
        **put(state, spec, "product_acceptance_spec"),
        "logical_name": "product_acceptance_spec",
        "artifact_kind": "product_acceptance_spec",
        "producer_stage_id": "prd-plan",
    }
    bind_software_plan(runtime, source, [{"task_id": "A"}, {"task_id": "B"}], [port])

    def revise_with(parent, feedback, agent):
        return revise(
            runtime, run_id=run, parent=parent, feedback=feedback, agent=agent
        )

    line = '    audit = await run.tool("software.review-milestone", step="confirm-A", inputs=[generation, "A"], output="generation")\n'
    future = SOURCE.replace("    candidate =", line + "    candidate =")
    parent = compile_software_program(SOURCE)["compiled_sha256"]
    agent = OA(future)
    new = revise_with(
        parent, "Independently confirm A again before candidate review", agent
    )
    assert new["status"] == "admitted" and agent.calls == 1
    assert (
        new
        == revise_with(
            parent, "Independently confirm A again before candidate review", agent
        )
        and agent.calls == 1
    )
    with pytest.raises(RunProgramError, match="stale"):
        revise_with(parent, "feedback against stale parent", agent)
    invalid = OA(future.replace('"A"', '"unknown"'))
    assert (
        revise_with(new["successor"], "Unapproved scope", invalid)["status"]
        == "needs_decision"
    )
    head = subprocess.check_output(
        ["git", "-C", str(base.parent), "rev-parse", "HEAD"], text=True
    ).strip()
    requests = lambda: [
        e
        for e in runtime.event_log.query(
            type="workflow.program.milestone.review_requested"
        )
    ]
    evidence(runtime, run, "A", head)
    reconcile(runtime)
    assert len(requests()) == 1
    submit(runtime, requests()[-1], "passed")
    reconcile(runtime)
    assert len(requests()) == 2 and requests()[-1].payload["milestone_id"] == "A"
    assert requests()[-1].id != requests()[0].id
    submit(runtime, requests()[-1], "passed")
    reconcile(runtime)
    assert not runtime.event_log.query(type="workflow.program.candidate.bound")
    evidence(runtime, run, "B", head)
    reconcile(runtime)
    assert len(requests()) == 3 and requests()[-1].payload["milestone_id"] == "B"
    submit(runtime, requests()[-1], "passed")
    reconcile(runtime)
    reconcile(runtime)
    assert len(requests()) == 3
    events = [
        e
        for e in runtime.event_log.query(type="workflow.program.milestones.updated")
        if e.payload.get("step_id") == "confirm-A"
    ]
    assert (
        events[-1].payload["step_id"] == "confirm-A"
        and events[-1].payload["status"] == "ready"
    )
    assert not runtime.event_log.query(type="run.goal.completed")
