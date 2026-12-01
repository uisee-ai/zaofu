"""Admitted OA assignments drive actual WRC workdirs, transports and receipts."""
from dataclasses import replace
from pathlib import Path

import pytest

from tests.e2e.test_verification_eight_slots_mock_e2e import _runtime
from zf.core.config.schema import RoleConfig, WorkflowStageConfig
from zf.core.events import ZfEvent
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.task_contract_snapshot import effective_contract_revision
from zf.runtime.task_pipeline_runtime import reconcile_task_pipeline_runtime

pytestmark = pytest.mark.mock_e2e


def team_runtime(tmp_path, monkeypatch, *, specialist):
    runtime, deliveries, target = _runtime(tmp_path, monkeypatch, "verify", task_count=8)
    policy = runtime.config.workflow.flow_metadata["task_pipeline"]
    policy["verify_assignment_mode"] = "oa_run_plan"
    policy["pools"]["verify"]["capacity"] = 3
    generation = runtime.event_log.query(type="task.pipeline.generation.admitted")[0]
    tasks = runtime.task_store.list_all()
    revisions = {t.id: effective_contract_revision(t) for t in tasks}
    runtime.event_writer.append(replace(generation, id="generation-with-bindings", payload={
        **generation.payload, "task_contract_revisions": revisions}))
    body = generation.payload
    identity = {name: body[name] for name in ("workflow_run_id", "task_map_generation",
                "plan_artifact_package_ref", "plan_artifact_package_digest")}
    unit = {"work_unit_id": "checks", "task_ids": list(revisions), "stage_ids": ["verify"],
            "verification_scope": {"acceptance_ids": ["*"], "required_evidence": ["independent fixture result"]}}
    units = [unit]
    if specialist:
        monkeypatch.setattr(runtime.transport, "is_alive", lambda instance: instance == "auditor")
        runtime.config.roles.append(RoleConfig(name="auditor", role_kind="reader", backend="mock"))
        runtime.config.workflow.stages.append(WorkflowStageConfig(id="audit", trigger="workflow.invoke.requested",
            topology="fanout_reader", roles=["auditor"]))
        unit["task_ids"] = [t for t in unit["task_ids"] if t != "TASK-0"]
        units.append({**unit, "work_unit_id": "audit-check", "task_ids": ["TASK-0"],
            "specialists": [{"obligation_id": "audit", "role": "auditor", "input_refs": ["contract:$.acceptance_criteria"],
                             "question": "Does the fixture meet the task's criterion?", "expected_output": "fixture finding"}]})
    plan = {"schema_version": "orchestrator-execution-plan.v1", "identity": identity, "work_units": units,
        "delegation": [{"work_unit_id": u["work_unit_id"], "preferred_role_refs": [f"verify-{i}" for i in range(8)]}
                       for u in units]}
    descriptor = write_immutable_json_sidecar(runtime.state_dir, plan, root="fixtures/oa", kind="execution_plan",
                                             schema_version=plan["schema_version"], created_by="mock-oa")
    runtime.event_writer.append(ZfEvent(type="orchestrator.run_plan.admitted", origin="kernel", actor="orchestrator",
        payload={**identity, "execution_plan_ref": descriptor}))
    return runtime, deliveries, target


def test_eight_tasks_dispatch_three_actual_oa_verifiers_and_resume_once(tmp_path, monkeypatch):
    runtime, deliveries, target = team_runtime(tmp_path, monkeypatch, specialist=False)
    reconcile_task_pipeline_runtime(runtime)
    sent = runtime.event_log.query(type="task.pipeline.stage.dispatched")
    assert len(deliveries) == len(sent) == 3
    assert len({e.payload["role_instance"] for e in sent}) == 3
    assert len({e.payload["workdir"] for e in sent}) == 3
    assert all(e.payload["target_commit"] == target and e.payload["orchestration_assignment"]["work_unit_id"] == "checks"
               for e in sent)
    reconcile_task_pipeline_runtime(runtime)
    assert len(deliveries) == 3


@pytest.mark.parametrize("aggregate_case", ["completed", "failed", "stale_package"])
def test_specialist_reaches_fanout_and_signer_reads_independent_result(tmp_path, monkeypatch, aggregate_case):
    from tests.e2e.test_agent_owned_verification_mock_e2e import _record_required_reads
    from zf.runtime.result_submit import ResultSubmitError, SemanticResultSubmitService, provision_role_submit_credential
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    from zf.runtime.workflow_operation import reduce_workflow_operations

    runtime, _, target = team_runtime(tmp_path, monkeypatch, specialist=True)
    credential = provision_role_submit_credential(runtime.state_dir, "auditor").read_text().strip()
    runtime.config.verification.report_evidence_gate = "fail_closed"
    runtime.config.workflow.flow_metadata["result_protocol"]["semantic_submit_profiles"]["workflow-read"] = "blocking"
    package, = runtime.event_log.query(type="plan.artifact_package.admitted")
    runtime.event_writer.append(replace(package, id="blocking-plan-package", origin="kernel",
                                        payload={**package.payload, "mode": "blocking"}))
    runtime.event_writer.append(ZfEvent(type="run.admission.admitted", origin="kernel", actor="zf-cli",
        task_id="PRD-ROOT", correlation_id="run-8", payload={"workflow_run_id": "run-8", "task_id": "PRD-ROOT"}))
    # Leave a free seat for the formal signer once the independent opinion arrives.
    for task in runtime.task_store.list_all():
        if task.id != "TASK-0":
            runtime.task_store.update(task.id, status="done")
    for _ in range(2):
        reconcile_task_pipeline_runtime(runtime)
    requests = runtime.event_log.query(type="workflow.invoke.requested")
    assert len(requests) == 1 and not runtime.event_log.query(type="task.pipeline.stage.dispatched")
    runtime.run_once(events=requests)
    runtime.run_once(events=runtime.event_log.query(type="task.fanout.requested"))
    child, = runtime.event_log.query(type="fanout.child.dispatched")
    assert child.payload["task_id"] == "TASK-0" and child.payload["parent_task_id"] == "PRD-ROOT"
    from zf.runtime.run_admission import build_run_admission_projection
    assert build_run_admission_projection(runtime.event_log.read_all()).runs["run-8"].task_id == "PRD-ROOT"
    payload = child.payload["payload"]
    _record_required_reads(runtime.state_dir, payload)
    generation = runtime.event_log.query(type="task.pipeline.generation.admitted")[-1].payload
    expected = {key: generation[key] for key in ("plan_artifact_package_id", "plan_artifact_package_ref",
                                                  "plan_artifact_package_digest", "task_map_generation")}
    expected.update(task_id="TASK-0", attempt_domain="task", target_commit=target)
    ops = reduce_workflow_operations(runtime.event_log.read_all())
    reader = next(op for op in ops.values() if op.get("parent_operation_id") == requests[0].payload["workflow_operation_id"])
    service = SemanticResultSubmitService(state_dir=runtime.state_dir, event_log=runtime.event_log, event_writer=runtime.event_writer)
    auth = dict(operation_id=reader["operation_id"], role_instance="auditor", credential=credential)
    draft = {"status": "passed", "summary": "Independent fixture observation", "recommendation": "approve", "findings": []}
    invalid = service.validate_plan_candidate(**auth, semantic_result=draft)
    assert {error["code"] for error in invalid["errors"]} == {"specialist_evidence_required"}
    with pytest.raises(ResultSubmitError) as missing:
        service.submit(**auth, semantic_result=draft)
    assert missing.value.code == "specialist_evidence_required" and missing.value.details["status"] == "repair_required"
    assert not runtime.event_log.query(type="workflow.call.result.admitted")
    draft["evidence_refs"] = [f"{target}:README.md:1"]
    assert service.validate_plan_candidate(**auth, semantic_result=draft)["status"] == "passed"
    result = service.submit(**auth, semantic_result=draft)
    event = next(e for e in runtime.event_log.read_all() if e.id == result.canonical_event_id)
    if aggregate_case != "completed":
        from zf.runtime import call_result_runtime
        admit = call_result_runtime.admit_runtime_call_result
        def aggregate_receipt(runtime, event, **kwargs):
            if event.type == "fanout.aggregate.completed":
                change = ({"status": "failed"} if aggregate_case == "failed"
                          else {"plan_artifact_package_digest": "a" * 64})
                kwargs["merged_payload"] = {**kwargs["merged_payload"], **change}
            return admit(runtime, event, **kwargs)
        monkeypatch.setattr(call_result_runtime, "admit_runtime_call_result", aggregate_receipt)
    runtime.run_once(events=[event])
    ops = reduce_workflow_operations(runtime.event_log.read_all())
    if aggregate_case != "completed":
        parent = ops[reader["parent_operation_id"]]
        if aggregate_case == "stale_package":
            assert parent["status"] == "blocked" and parent["reason"] == "stale_call_result_superseded"
        else:
            sealed = hydrate_sidecar_ref(runtime.state_dir, parent["admitted_call_result_ref"]).payload
            assert hydrate_sidecar_ref(runtime.state_dir, sealed["control_result"]).payload["verdict"] == "rejected"
        corrections = []
        monkeypatch.setattr("zf.runtime.oa_task_verify_assignment.request_specialist_correction",
                            lambda runtime, **kwargs: corrections.append(kwargs["incident"]))
        reconcile_task_pipeline_runtime(runtime)
        assert corrections[-1]["operation_id"] == parent["operation_id"]
        assert not runtime.event_log.query(type="task.pipeline.stage.dispatched")
        return
    for operation_id in (reader["operation_id"], reader["parent_operation_id"]):
        envelope = hydrate_sidecar_ref(runtime.state_dir, ops[operation_id]["admitted_call_result_ref"]).payload
        assert {key: envelope["identity"][key] for key in expected} == expected
    reconcile_task_pipeline_runtime(runtime)
    signed, = runtime.event_log.query(type="task.pipeline.stage.dispatched")
    assert signed.payload["target_commit"] == target and signed.payload["role_instance"] != "auditor"
    read, = [r for r in signed.payload["required_reads"] if r["source_id"] == "specialist-audit"]
    assert read["artifact_sha256"] == result.control_result_ref["sha256"]
    assert len(runtime.event_log.query(type="workflow.invoke.requested")) == 1
    from zf.runtime.artifact_read_ledger import seal_read_ledger
    from zf.runtime.goal_task_team_evidence import _opinion

    _record_required_reads(runtime.state_dir, signed.payload)
    signoff = ZfEvent(type="workflow.call.result.admitted", origin="kernel",
        payload={"attempt_id": signed.payload["attempt_id"], "read_ledger_ref": seal_read_ledger(runtime.state_dir, signed.payload["attempt_id"])})
    history = runtime.event_log.read_all()
    before = history[:next(i for i,e in enumerate(history) if e.id == signed.id)]
    assignment = signed.payload["orchestration_assignment"]
    member, = assignment["specialists"]
    args = (runtime.state_dir, before, reduce_workflow_operations(before), signed, signoff)
    opinion, descriptor = _opinion(*args, member, assignment)
    assert opinion["status"] == "read" and descriptor["sha256"] == result.control_result_ref["sha256"]
    with pytest.raises(ValueError):
        _opinion(*args, {**member, "role": signed.payload["role_instance"]}, assignment)
    with pytest.raises(ValueError):
        _opinion(*args, member, {**assignment, "work_unit_id": "changed"})
    with pytest.raises(ValueError):
        _opinion(*args[:-1], replace(signoff, payload={**signoff.payload, "attempt_id": "other-attempt"}), member, assignment)


def test_conflicting_run_roots_block_the_specialist_and_request_an_oa_correction(tmp_path, monkeypatch):
    from zf.runtime.workflow_operation import reduce_workflow_operations

    runtime, _, _ = team_runtime(tmp_path, monkeypatch, specialist=True)
    for event_type, task in (("run.admission.admitted", "PRD-ROOT"), ("workflow.invoke.accepted", "OTHER-ROOT")):
        runtime.event_writer.append(ZfEvent(type=event_type, origin="kernel", actor="zf-cli", task_id=task,
                                           correlation_id="run-8", payload={"workflow_run_id": "run-8", "task_id": task}))
    for task in runtime.task_store.list_all():
        if task.id != "TASK-0":
            runtime.task_store.update(task.id, status="done")
    corrections = []
    monkeypatch.setattr("zf.runtime.oa_task_verify_assignment.request_specialist_correction",
                        lambda runtime, **kwargs: corrections.append(kwargs["incident"]))
    reconcile_task_pipeline_runtime(runtime)
    request, = runtime.event_log.query(type="workflow.invoke.requested")
    runtime.run_once(events=[request])
    runtime.run_once(events=runtime.event_log.query(type="task.fanout.requested"))
    reconcile_task_pipeline_runtime(runtime)
    oid = request.payload["workflow_operation_id"]
    op = reduce_workflow_operations(runtime.event_log.read_all())[oid]
    assert op["status"] == "blocked" and corrections[-1]["operation_id"] == oid
    blocked, = [e for e in runtime.event_log.query(type="workflow.operation.blocked") if e.payload["operation_id"] == oid]
    assert corrections[-1]["source_event_id"] == blocked.id
    assert blocked.payload["reason"] == "workflow_lineage_invalid" and not runtime.event_log.query(type="fanout.child.dispatched")


def test_public_pause_holds_approved_task_verify_until_resume(tmp_path, monkeypatch):
    from tests.test_run_admission import _control
    from zf.runtime.task_pipeline_projection import read_task_pipeline_projection

    runtime, deliveries, _ = team_runtime(tmp_path, monkeypatch, specialist=False)
    generation = runtime.event_log.query(type="task.pipeline.generation.admitted")[-1]
    run = generation.payload["workflow_run_id"]
    runtime.event_writer.append(ZfEvent(type="run.goal.started", actor="zf-cli", payload={"run_id": run, "status": "active"}))
    assert _control(runtime, action="run-pause", run_id=run)["status"] == "paused"
    for _ in range(2):
        reconcile_task_pipeline_runtime(runtime)
    assert not deliveries and not runtime.event_log.query(type="task.pipeline.stage.dispatched")
    visible = read_task_pipeline_projection(runtime.state_dir, project_root=runtime.project_root, config=runtime.config)
    assert {row["pipeline_stage"] for row in visible["tasks"]} == {"run_paused"}
    assert _control(runtime, action="run-resume", run_id=run)["status"] == "running"
    for _ in range(2):
        reconcile_task_pipeline_runtime(runtime)
    assert len(deliveries) == len(runtime.event_log.query(type="task.pipeline.stage.dispatched")) == 3
