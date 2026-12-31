"""Verify a real local Git delivery settles its admitted bootstrap parent."""

from pathlib import Path

from tests import test_goal_delivery_recovery as delivery
from tests.e2e.observe_delivery import same_delivery_tree
from tests.test_goal_completion_gate_runtime import _Transport, _orchestrator
from tests.test_ship import _candidate_branch, _git, _init_repo
from zf.core.config.schema import WorkflowStageConfig
from zf.runtime.orchestrator import Orchestrator


def test_bootstrap_parent_receipt_follows_real_git_delivery(tmp_path: Path, monkeypatch):
    base = _init_repo(tmp_path)
    target = _candidate_branch(tmp_path, "recover", "result.txt", "verified product\n")
    _git(tmp_path, "checkout", "-q", "main")
    runtime, log = _orchestrator(tmp_path)
    runtime.config.runtime.git.ship_target_branch = "main"
    runtime.config.workflow.stages = [
        WorkflowStageConfig(id="prd-plan", topology="fanout_reader", trigger="prd.requested"),
    ]
    run, parent = "RUN-RECOVER", "PRD-RUN-RECOVER"
    invoke = runtime.event_writer.emit(
        "workflow.invoke.requested", actor="zf-cli", task_id=parent, correlation_id=run,
        payload={"workflow_run_id": run, "pattern_id": "prd-plan", "request_id": "REQ-7",
                 "request_revision": 2, "workflow_input_manifest_ref": "artifacts/input.json"},
    )
    decision = runtime._on_workflow_invoke_requested(invoke)
    assert decision.action == "workflow_invoke", decision
    accepted, = log.query(type="workflow.invoke.accepted")
    assert accepted.task_id == parent and accepted.payload["topology"] == "fanout_reader"
    assert accepted.causation_id == invoke.id and accepted.origin == "kernel"
    assert runtime.task_store.get(parent).status == "backlog"

    # Reuse the existing mock candidate verification and pending delivery request
    # on this admitted Run. All Git effects and terminal events use the kernel.
    with monkeypatch.context() as setup:
        setup.setattr(delivery, "_orchestrator", lambda _: (runtime, log))
        _, _, request = delivery._pending(tmp_path, target=target)
    assert request.correlation_id == run
    assert _git(tmp_path, "rev-parse", "main") == base

    runtime._reconcile_run_goal_completion()
    settlement, = log.query(type="run.delivery.settled")
    runtime.run_once(events=[settlement])
    goal, = log.query(type="run.goal.completed")
    runtime.run_once(events=[goal])
    assert runtime.task_store.get(parent).status == "done"
    first_receipt, = [e for e in log.query(type="task.done.evidence") if e.task_id == parent]

    restarted = Orchestrator(runtime.state_dir, runtime.config, _Transport(), project_root=tmp_path)
    restarted.run_once(events=[goal])
    restarted._reconcile_run_goal_completion()

    shipment, = log.query(type="ship.completed")
    settlement, = log.query(type="run.delivery.settled")
    assert len(log.query(type="run.delivery.requested")) == len(log.query(type="run.goal.completed")) == 1
    assert len(log.query(type="ship.started")) == 1
    assert not any(log.query(type=kind) for kind in ("fanout.child.dispatched", "task.pipeline.stage.dispatched",
                                                      "worker.respawned"))
    assert settlement.causation_id == request.id
    assert settlement.payload["delivery_operation_id"] == request.payload["delivery_operation_id"]
    assert goal.payload["claim_id"] == settlement.payload["claim_id"] == request.payload["claim_id"]
    assert request.payload["target_commit"] == settlement.payload["target_commit"] == target
    assert goal.payload["target_commit"] == shipment.payload["source_commit"] == target
    landed = _git(tmp_path, "rev-parse", "main")
    assert shipment.payload["target_branch"] == "main"
    assert landed == shipment.payload["final_commit"]
    assert same_delivery_tree(tmp_path, target, landed, "main")
    assert _git(tmp_path, "rev-list", "--first-parent", "--count", f"{base}..main") == "1"
    assert restarted.task_store.get(parent).status == "done"
    transition, = [e for e in log.query(type="task.status_changed")
                   if e.task_id == parent and e.payload["to"] == "done"]
    proof, = [e for e in log.query(type="task.done.evidence") if e.task_id == parent]
    assert proof.id == first_receipt.id
    assert transition.causation_id == goal.id and proof.causation_id == transition.id
    assert goal.id in proof.payload["evidence_refs"]
    for event in transition, proof:
        assert event.origin == "kernel"
        assert event.payload["source"] == "workflow_run_terminal"
        assert event.payload["workflow_run_id"] == run
        assert event.payload["trigger_event_id"] == goal.id
