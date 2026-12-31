"""Independent product gate from compiled Reader through scratch and admission."""

import json
from pathlib import Path

import pytest

from tests.test_product_acceptance import CANDIDATE, GENERATION, RUN_ID, TARGET, _package, _report, _spec
from tests.test_scoped_candidate_verify import _discovery_operation, _discovery_result
from zf.core.config.loader import load_config
from zf.core.config.product_acceptance_agent import PRODUCT_AGENT
from zf.core.events import ZfEvent
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.plan_candidate_preflight import _product_acceptance_spec_errors
from zf.runtime.product_acceptance import bind_product_acceptance_report
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.stage_execution_card import prepare_profiled_stage_result
from zf.runtime.work_record import SCHEMA


def spec():
    return {**_spec(), "independent_checks": {
        "entrypoint_id": "web", "journey_id": "journey-create", "resource_scope": "tenant",
        "modules": ["workspace", "gateway", "worker"], "metric": "first_reply",
        "p95_budget_ms": 1000, "min_samples": 3, "browser_url": "http://example.test/workspace",
        "visible_result": "Answer 42"}}


def current_spec():
    value = spec()
    value["independent_checks"]["boundary_cases"] = [{
        "case_id": "last-item", "input": "Submit the last remaining item",
        "expected": "Answer 42", "acceptance_refs": [{"task_id": "TASK-1", "acceptance_id": "AC-1"}],
    }]
    return value


def test_production_controller_registers_one_independent_product_gate():
    from tests.test_plan_candidate_preflight import _task_map

    config = load_config(Path(__file__).parents[1] / "zf-prd-v5.2.yaml")
    stages = config.workflow.stages
    reader, = [s for s in stages if PRODUCT_AGENT in s.roles]
    assert reader.id == "prd-post-verify-discovery" and reader.topology == "fanout_reader"
    assert reader.aggregate.success_event == "flow.discovery.completed"
    assert "agent-browser" in str(reader.criteria) and "work-record" in str(reader.criteria)
    agent, = [role for role in config.roles if role.instance_id == PRODUCT_AGENT]
    assert agent.lifecycle.mode == "on_demand" and "zf-goal-closure-replan-contract" in agent.skills
    metadata = config.workflow.flow_metadata
    assert metadata["product_acceptance"]["independent_role"] == PRODUCT_AGENT
    assert all(PRODUCT_AGENT not in pool["role_instances"] for pool in metadata["task_pipeline"]["pools"].values())

    def validate(value):
        return _product_acceptance_spec_errors(value, task_map=_task_map(), manifest={}, flow_kind="prd", flow_metadata=metadata)

    assert validate(_spec())
    assert validate(spec())  # New production plans must cover the task map with boundary probes.
    assert not validate(current_spec())
    invalid = current_spec()
    invalid["independent_checks"].pop("browser_url")
    invalid["independent_checks"]["browser_not_applicable"] = "skip UI"
    assert validate(invalid)


def _case(state, fault, *, plan=None, observe=None, actions=None):
    package, descriptor = _package(state, spec=plan or spec())
    op = {**_discovery_operation(package), "role_instance": PRODUCT_AGENT, "workflow_run_id": RUN_ID,
          "operation_id": "product-op", "active_attempt_id": "product-attempt", "output_profile_revision": "1",
          "request_hash": "hash", "lease_id": "lease", "operation_type": "fanout_reader_child"}
    scratch = "drafts/accept.json"
    prepare_profiled_stage_result(state_dir=state, child_payload={
        **op, **op["result_identity"], "candidate_ref": CANDIDATE, "target_commit": TARGET,
        "attempt_id": op["active_attempt_id"], "result_scratch_ref": scratch},
        success_payload={}, run_id=RUN_ID, cli_command="zf")
    checks = json.loads((state / scratch).read_text())["product_acceptance_report"]["independent_checks"]
    _observe(checks)
    if observe:
        observe(checks)
    return _submitted(state, fault, op, checks, descriptor, actions=actions)


def _observe(checks):
    checks["browser"].update(url="http://example.test/workspace", action="Submit", reloaded=False,
                             visible_text="Answer 42")
    checks["performance"].update(samples_ms=[101, 505, 231])
    checks["isolation"].update(principals=["alpha", "beta"], resources=["first", "second"],
        owner_access=True, cross_access=False, before=1, live=3, after_idle=1, observation="200 and 403")
    for row in checks["trace"]:
        row.update(trace_id="trace-x", observation=row["module"] + " processed message")


def _submitted(state, fault, op, checks, descriptor, *, actions=None):
    for key, changes in {
        "browser": {"reload": {"reloaded": True}, "origin": {"url": "http://localhost"},
                    "early": {"visible_text": "Queued"}, "runner": {"runner": "http"}},
        "isolation": {"access": {"cross_access": True}, "leak": {"after_idle": 2},
                      "shared": {"resources": ["id", "id"]}, "counters": {"live": 1}},
        "performance": {"slow": {"samples_ms": [1, 2, 1001]}, "few": {"samples_ms": [1]},
                        "invalid": {"samples_ms": [True, 2, 3]}},
    }.items():
        checks[key].update(changes.get(fault, {}))
    if fault == "trace":
        checks["trace"][-1]["trace_id"] = "other"
    if fault == "module":
        checks["trace"].pop()
    binding = dict(workflow_run_id=RUN_ID, actor=PRODUCT_AGENT, operation_id=op["operation_id"],
                   record_scope="reader_result_scratch", attempt_id=op["active_attempt_id"],
                   request_hash=op["request_hash"], lease_id="transport", dispatch_id="sent")
    dispatch = ZfEvent(type="fanout.child.dispatched", origin="kernel", payload=dict(
        operation_id=op["operation_id"], workflow_run_id=RUN_ID, run_id="sent", role_instance=PRODUCT_AGENT,
        lease_id="transport"))
    body = dict(schema_version=SCHEMA, binding=binding, report_draft=json.dumps(checks),
                completed_actions=actions or ["agent-browser snapshot"], claims_status="worker_report_unverified")
    ref = write_immutable_json_sidecar(state, body, root="work-records", kind="worker_work_record",
                                       schema_version=SCHEMA, created_by=PRODUCT_AGENT)
    event = ZfEvent(type="worker.work_record.published", actor=PRODUCT_AGENT, origin="kernel",
                    payload={**binding, "work_record_ref": ref})
    report = _report(descriptor)
    journey, = report["journey_results"]
    for row in [journey, *journey["assertion_results"]]:
        row["evidence_refs"] = [ref]
    if fault != "missing":
        report["independent_checks"] = checks
    if fault == "reused":
        op["active_attempt_id"] = "next"
    if fault == "forged":
        event.origin = "worker"
    if fault == "edit":
        checks["performance"]["samples_ms"][0] = 5
    if fault == "wrong_role":
        op["role_instance"] = "dev"
    if fault == "wrong_target":
        op["result_identity"]["target_commit"] = "b" * 40
    if fault == "wrong_package":
        op["result_identity"].pop("plan_artifact_package_ref")
    if fault == "lease":
        dispatch.payload["lease_id"] = "new"
    return _discovery_result(report), op, [dispatch, event]


@pytest.mark.parametrize("fault", ["", "missing", "reload", "origin", "early", "runner", "access", "leak",
                                   "shared", "counters", "slow", "few", "invalid", "trace", "module",
                                   "reused", "forged", "edit", "wrong_role", "wrong_target", "wrong_package", "lease"])
def test_product_gaps_cannot_pass_discovery(tmp_path, fault):
    submitted, operation, events = _case(tmp_path, fault)
    args = dict(state_dir=tmp_path, operation=operation, source_event_id="report", events=events)
    before = set(tmp_path.rglob("*"))
    check = bind_product_acceptance_report(submitted, persist=False, **args)
    assert set(tmp_path.rglob("*")) == before
    result = bind_product_acceptance_report(submitted, **args)
    assert bool(check.issues) == bool(result.issues) == bool(fault), result.issues
    if fault:
        assert "product_acceptance_report_ref" not in result.payload
    else:
        saved = hydrate_sidecar_ref(tmp_path, {"ref": result.payload["product_acceptance_report_ref"],
                                    "sha256": result.payload["product_acceptance_report_digest"]}).payload
        assert saved["independent_checks"]["p95_ms"] == 505
        assert not bind_product_acceptance_report(result, **args).issues



def _product_reader(tmp_path, observed, *, plan=None):
    from tests.test_module_gap_plan_runtime import _RecordingTransport
    from tests.test_candidate_verification_authority import _seed_frozen_candidate
    from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package, package_event_payload
    from zf.core.config.schema import ProjectConfig, RoleConfig, WorkflowConfig, ZfConfig
    from zf.core.events.log import EventLog
    from zf.runtime.orchestrator import Orchestrator
    from zf.runtime.result_submit import provision_role_submit_credential
    from zf.runtime.workflow_operation import reduce_workflow_operations

    state = tmp_path / "state"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    prod = load_config(Path(__file__).parents[1] / "zf-prd-v5.2.yaml")
    stage = next(s for s in prod.workflow.stages if PRODUCT_AGENT in s.roles)
    config = ZfConfig(
        project=ProjectConfig(name="product", state_dir=str(state)),
        roles=[RoleConfig(name=PRODUCT_AGENT, backend="mock", role_kind="reader")],
        workflow=WorkflowConfig(stages=[stage], flow_metadata={
            "flow_kind": "prd", "post_verify_discovery": "product_completeness",
            "result_protocol": {"mode": "blocking", "semantic_submit_profiles": {"workflow-read": "blocking"}},
            "artifact_package": {"mode": "blocking"},
        }),
    )
    approved = plan or current_spec()
    approved["independent_checks"]["boundary_cases"][0]["expected"] = observed
    package, descriptor = _package(state, spec=approved)
    task_map = state / "artifacts/task_map.json"
    task_map.parent.mkdir(exist_ok=True)
    task_map.write_text(json.dumps({"schema_version": "task-map.v1", "tasks": []}))
    trigger = ZfEvent(type="flow.discovery.requested", actor="zf-cli", origin="kernel",
                      correlation_id=RUN_ID, payload={
        **_discovery_operation(package)["result_identity"], "flow_kind": "prd",
        "discovery_profile": "product_completeness", "trace_id": RUN_ID,
        "task_map_ref": "artifacts/task_map.json", "pdd_id": "PRD-1", "feature_id": "PRD-1",
        "candidate_head_commit": TARGET, "plan_artifact_package_id": package["package_id"],
    })
    log = EventLog(state / "events.jsonl")
    runtime = Orchestrator(state, config, _RecordingTransport())
    token = provision_role_submit_credential(state, PRODUCT_AGENT, rotate=False).read_text().strip()
    log.append(ZfEvent(type="workflow.invoke.accepted", origin="kernel", task_id="FLOW-ANCHOR",
                       payload={"workflow_run_id": RUN_ID}))
    admitted = package_event_payload(hydrate_plan_artifact_package(state, package), package, status="admitted")
    log.append(ZfEvent(type="plan.artifact_package.admitted", origin="kernel", correlation_id=RUN_ID, payload=admitted))
    _seed_frozen_candidate(runtime, run_id=RUN_ID, generation=GENERATION, package_fields={
        **_discovery_operation(package)["result_identity"], "task_id": "FLOW-ANCHOR",
        "plan_artifact_package_id": package["package_id"]})
    log.append(trigger)
    runtime.run_once(events=[trigger])
    events = log.read_all()
    from tests.test_controller_rendered_fanout_runtime import _record_required_reads

    child = next(e for e in events if e.type == "fanout.child.dispatched")
    _record_required_reads(state, child.payload["payload"])
    op, = reduce_workflow_operations(events).values()
    request = hydrate_sidecar_ref(state, op["request_ref"]).payload["request"]
    scratch = json.loads((state / request["result_scratch_ref"]).read_text())
    checks = scratch["product_acceptance_report"]["independent_checks"]
    _observe(checks)
    assert checks["boundary_results"] == [{"case_id": "last-item", "actual": ""}]
    checks["boundary_results"][0]["actual"] = observed
    return runtime, token, op, descriptor, checks


@pytest.mark.parametrize("observed", [
    "Answer 42",
    "openai_api_key_in_sandbox_env=false, exported_secrets_leases_pending_approvals=0",
])
def test_published_product_reader_observations_reach_discovery(tmp_path, observed):
    from zf.runtime.work_record import publish_work_record

    runtime, token, op, descriptor, checks = _product_reader(tmp_path, observed)
    state, log = runtime.state_dir, runtime.event_log
    receipt = publish_work_record(
        state_dir=state, event_log=log, operation_id=op["operation_id"], role=PRODUCT_AGENT,
        credential=token, request_id="proof", record_body={
            "completed_actions": [f"agent-browser snapshot [last-item] {observed}"], "pending": [], "next_step": "submit",
            "evidence_files": [], "report_draft": json.dumps(checks)},
    )
    report = _report(descriptor)
    report["independent_checks"] = checks
    journey, = report["journey_results"]
    for row in [journey, *journey["assertion_results"]]:
        row["evidence_refs"] = [receipt["work_record_ref"]]
    from zf.runtime.result_submit import SemanticResultSubmitService

    service = SemanticResultSubmitService(state_dir=state, event_log=log, event_writer=runtime.event_writer)
    args = dict(operation_id=op["operation_id"], role_instance=PRODUCT_AGENT, credential=token)
    result = {"execution_status": "completed", "status": "passed", "recommendation": "approve",
              "summary": "Product independently assessed", "findings": [], "product_acceptance_report": report}
    invalid = {**result, "product_acceptance_report": _report(descriptor)}
    rejected = service.validate_plan_candidate(**args, semantic_result=invalid)
    assert rejected["status"] == "failed"
    assert any(error["code"] == "product_acceptance_invalid" for error in rejected["errors"])
    validated = service.validate_plan_candidate(**args, semantic_result=result)
    assert validated["status"] == "passed", validated.get("errors")
    submission = service.submit(**args, semantic_result=result)
    assert submission.canonical_event_type == "flow.discovery.child.completed"
    admitted = next(e for e in log.read_all() if e.id == submission.admitted_event_id)
    evidence = hydrate_sidecar_ref(state, {"ref": admitted.payload["product_acceptance_report_ref"],
                                            "sha256": admitted.payload["product_acceptance_report_digest"]})
    assert evidence.payload["independent_checks"]["p95_ms"] == 505


@pytest.mark.parametrize("verdict, bound", [("abstained", False), ("blocked", True), ("blocked", False)])
def test_blocked_product_reassessment_requires_operator_and_preserves_abstention(tmp_path, monkeypatch, verdict, bound):
    from dataclasses import replace
    from fastapi.testclient import TestClient
    from tests.test_web_workflow_proposals import _action_body
    from zf.runtime.reader_rebuild_admission import reader_rebuild_error, reader_request_error
    from zf.runtime.result_submit import SemanticResultSubmitService
    from zf.runtime.workflow_operation import reduce_workflow_operations
    from zf.web.server import create_app

    plan = current_spec()
    if bound:
        url = "http://127.0.0.1:48153/app"
        plan["independent_checks"]["browser_url"] = plan["entrypoints"][0]["browser_url"] = url
    runtime, token, op, descriptor, checks = _product_reader(tmp_path, "Answer 42", plan=plan)
    state, log = runtime.state_dir, runtime.event_log
    briefing, = (state / "briefings").glob("product-acceptance*.md")
    assert ("product_preview.py" in briefing.read_text()) == bound
    runtime.event_writer.emit("run.started", payload={"workflow_run_id": RUN_ID})
    report = _report(descriptor)
    report.update(verdict="blocked", independent_checks=checks)
    journey, = report["journey_results"]
    for row in [journey, *journey["assertion_results"]]:
        row.update(status="blocked")
    service = SemanticResultSubmitService(state_dir=state, event_log=log, event_writer=runtime.event_writer)
    result = service.submit(operation_id=op["operation_id"], role_instance=PRODUCT_AGENT, credential=token,
        semantic_result={"execution_status": "completed", "status": "failed", "recommendation": "abstain",
                         **({"verdict": "blocked"} if verdict == "blocked" else {}),
                         "summary": "Preview unavailable", "findings": [{"message": "Evidence blocked"}],
                         "open_p0_p1_gap_count": 0, "gap_tasks": [], "product_acceptance_report": report})
    assert result.admitted_event_id
    runtime.run_once(events=[])
    failed = next(e for e in reversed(log.read_all()) if e.type == "fanout.child.failed")
    old = reduce_workflow_operations(log.read_all())[op["operation_id"]]
    assert old["semantic_verdict"] == verdict
    scope = dict(workflow_run_id=RUN_ID, fanout_id=failed.payload["fanout_id"], fanout_child_id=PRODUCT_AGENT,
                 target_operation_id=op["operation_id"], active_attempt_id=op["active_attempt_id"],
                 source_event_id=failed.id, reason="Retry the blocked independent product report")
    assert reader_rebuild_error(state, log.read_all(), scope)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")
    client = TestClient(create_app(state, config=runtime.config, project_root=runtime.project_root))
    url = "/api/projects/default/actions/child-rebuild"
    body = _action_body("blocked-product", scope)
    assert client.post(url, json=body).status_code == 403
    headers = {"X-ZF-Web-Token": "test-token"}
    reply = client.post(url, json=body, headers=headers)
    if verdict == "blocked" and not bound:
        assert reply.status_code == 409
        assert not any(e.type == "repair.action.requested" for e in log.read_all())
        return
    assert reply.status_code == 200, reply.text
    intent, = [e for e in log.read_all() if e.type == "repair.action.requested"]
    assert reader_request_error(state, log.read_all(), replace(intent, actor="run-manager"), runtime.config)
    assert reader_request_error(state, log.read_all(), replace(intent, causation_id="unknown"), runtime.config)
    events = log.read_all()
    original = next(e for e in events if e.type == "candidate.ready")
    changed = replace(original, payload={**original.payload, "target_commit": "f" * 40})
    assert reader_request_error(state, [changed if e is original else e for e in events], intent, runtime.config)
    if verdict == "blocked":
        # The same commit and task map may be reapproved with a different preview or acceptance spec.
        for field in ("plan_artifact_package_ref", "plan_artifact_package_digest", "plan_artifact_package_id"):
            for value in ("a" * 64, ""):
                stale = replace(original, payload={**original.payload, field: value})
                assert reader_request_error(
                    state, [stale if e is original else e for e in events], intent, runtime.config,
                ), field
    cancelled = ZfEvent(type="fanout.cancelled", origin="kernel", payload={"fanout_id": scope["fanout_id"]})
    assert reader_request_error(state, [*events, cancelled], intent, runtime.config)
    control = hydrate_sidecar_ref(state, old["admitted_control_result_ref"]).payload
    from zf.runtime.product_acceptance_recovery import blocked_product_retry

    for change in ({"product_acceptance_verdict": "rejected"}, {"verdict": "passed"},
                   {"failure_class": "semantic_rejection"}, {"subject_verdict": "rejected"},
                   {"open_p0_p1_gap_count": 1}, {"gap_tasks": ["unresolved"]}, {"target_commit": "other"}):
        assert not blocked_product_retry(state, events, old, failed, intent.causation_id, {**control, **change})
    path = state / control["product_acceptance_report_ref"]
    content = path.read_bytes()
    path.write_text("{}")
    assert reader_request_error(state, events, intent, runtime.config)
    path.write_bytes(content)
    assert not reader_request_error(state, events, intent, runtime.config)
    runtime.run_once(events=[intent])
    events = log.read_all()
    dispatched = [e for e in events if e.type == "fanout.child.dispatched"]
    assert len(dispatched) == 2
    assert dispatched[-1].payload["payload"]["retry_of_operation_id"] == old["operation_id"]
    assert dispatched[-1].payload["operation_id"] != old["operation_id"]
    assert reduce_workflow_operations(events)[old["operation_id"]] == old
    assert client.post(url, json=_action_body("stale", scope), headers=headers).status_code == 409
