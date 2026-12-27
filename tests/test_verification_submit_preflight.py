"""Verifier schema repair must not consume the live submit capability."""
from copy import deepcopy
from types import SimpleNamespace
import json

import pytest

from tests.test_product_acceptance import _package, _report, RUN_ID, GENERATION, TARGET, CANDIDATE
from tests.test_result_submit import _runtime
from tests.test_typed_result_admission import _contract, _verification_result
from zf.runtime.call_result_envelope import canonical_json_sha256
from zf.runtime.candidate_reader_assignments import candidate_acceptance_id
from zf.runtime.result_submit import (
    SemanticResultSubmitService, provision_role_submit_credential, bind_operation_submit_capability,
)
from zf.runtime.workflow_operation import WorkflowOperationService
from zf.runtime.task_contract_snapshot import (
    write_task_contract_snapshot, build_target_snapshot, write_target_snapshot,
)


def _running_verify(tmp_path, profile, owner="task_verify", *, pipeline=False, assignments=None):
    runtime = _runtime(tmp_path)
    runtime.config.workflow.flow_metadata["result_protocol"]["semantic_submit_profiles"][profile] = "blocking"
    credential_path = provision_role_submit_credential(runtime.state_dir, "verify-1")
    package, spec = _package(runtime.state_dir)
    contract = _contract()
    contract.update(workflow_run_id=RUN_ID, task_map_generation=GENERATION)
    contract["verification_owner"] = owner
    contract["acceptance_criteria"][0]["verification_owner"] = owner
    request_scope = {}
    if assignments:
        assigned = assignments[0]
        ac = candidate_acceptance_id("TASK-1", "AC-1")
        contract["acceptance_criteria"][0]["acceptance_id"] = ac
        contract["verification_commands"][0]["acceptance_ids"] = [ac]
        request_scope = {"candidate_reader_scope": {
            "role_instance": assigned["role_instance"], "acceptance_ids": [ac],
            "journey_ids": assigned["journey_ids"], "candidate_event_id": "freeze",
            "target_commit": TARGET, "assignments_digest": canonical_json_sha256(assignments),
            "plan_artifact_package_digest": package["sha256"],
        }}
    if pipeline:
        contract["verification_commands"][0]["owner"] = owner
        contract["allowed_paths"] = []
        contract["evidence_contract"] = {"runtime_only": True, "write_free": True}
    descriptor = write_task_contract_snapshot(runtime.state_dir, contract)
    target = write_target_snapshot(runtime.state_dir, build_target_snapshot(
        descriptor, target_commit=TARGET, contract_snapshot=contract,
    ))
    semantic = _verification_result(contract, descriptor, target)
    semantic["requirement_results"][0]["acceptance_id"] = contract["acceptance_criteria"][0]["acceptance_id"]
    semantic["verification_owner"] = owner
    semantic["requirement_results"][0]["verification_owner"] = owner
    semantic.update(workflow_run_id=RUN_ID, task_map_generation=GENERATION,
                    target_commit=TARGET, candidate_ref=CANDIDATE)
    semantic["probe_receipts"][0]["target_commit"] = TARGET
    if profile in {"candidate-verify", "workflow-read"}:
        semantic["product_acceptance_report"] = _report(spec)
    success_event = "flow.discovery.child.completed" if profile == "workflow-read" else "verify.child.completed"
    failure_event = "flow.discovery.child.failed" if profile == "workflow-read" else "verify.child.failed"
    payload = {
        **{k: semantic[k] for k in (
            "workflow_run_id", "task_id", "contract_revision", "task_map_generation",
            "base_commit", "task_ref", "contract_snapshot_ref", "contract_snapshot_digest",
            "target_snapshot_ref", "target_snapshot_digest", "target_commit", "candidate_ref",
        )},
        "plan_artifact_package_ref": package["ref"],
        "plan_artifact_package_digest": package["sha256"],
        "role_instance": "verify-1", "fanout_id": "verify", "child_id": "verify-1",
        "stage_id": "verify", "run_id": "attempt-verify",
        "output_profile_id": profile, "output_profile_revision": "1",
        "canonical_success_event": success_event,
        "canonical_failure_event": failure_event,
    }
    operations = WorkflowOperationService(
        state_dir=runtime.state_dir, event_log=runtime.event_log, event_writer=runtime.event_writer,
    )
    prepared = SimpleNamespace(operation_id="op-verify")
    pipeline_identity = ({"task_pipeline_stage": "verify", "operation_generation": 1,
                          "task_map_generation": GENERATION} if pipeline else {})
    payload.update(pipeline_identity)
    ensured = operations.ensure_operation(
        workflow_run_id=RUN_ID, operation_id=prepared.operation_id,
        operation_type="task-stage" if pipeline else "fanout_reader_child", task_id="TASK-1",
        role_instance="verify-1", active_attempt_id="attempt-verify", lease_id="lease-verify",
        request={**pipeline_identity, **request_scope, "fanout_id": "verify", "output_profile_id": profile, "output_profile_revision": "1",
                 "semantic_result_submit_mode": "blocking", "result_identity": payload,
                 "result_scratch_ref": "tmp/result-submit/op-verify/result.json",
                 "canonical_success_event": success_event,
                 "canonical_failure_event": failure_event},
    )
    operations.mark_started(
        workflow_run_id=RUN_ID, operation_id=prepared.operation_id,
        request_hash=ensured.request_hash, task_id="TASK-1", dispatch_id="attempt-verify",
        role_instance="verify-1", active_attempt_id="attempt-verify", lease_id="lease-verify",
    )
    bind_operation_submit_capability(runtime.state_dir, operation_id=prepared.operation_id,
        role_instance="verify-1", attempt_id="attempt-verify", lease_id="lease-verify")
    service = SemanticResultSubmitService(
        state_dir=runtime.state_dir, event_log=runtime.event_log, event_writer=runtime.event_writer,
    )
    if profile == "workflow-read":
        semantic = {"execution_status": "completed", "status": "passed", "recommendation": "approve",
                    "summary": "Product independently assessed", "findings": [],
                    "product_acceptance_report": semantic["product_acceptance_report"]}
    return runtime, prepared, service, credential_path, semantic


def test_discovery_preflight_rejects_missing_report_without_consuming_submission(tmp_path):
    runtime, prepared, service, credential, semantic = _running_verify(tmp_path, "workflow-read")
    args = dict(operation_id=prepared.operation_id, role_instance="verify-1", credential=credential.read_text().strip())
    before = {p.relative_to(runtime.state_dir): p.read_bytes() for p in runtime.state_dir.rglob("*") if p.is_file()}
    bad = {k: v for k, v in semantic.items() if k != "product_acceptance_report"}
    failed = service.validate_plan_candidate(**args, semantic_result=bad)
    assert failed["status"] == "failed"
    assert any(i["code"] == "product_acceptance_invalid" for i in failed["errors"])
    assert service.validate_plan_candidate(**args, semantic_result=semantic)["status"] == "passed"
    assert before == {p.relative_to(runtime.state_dir): p.read_bytes() for p in runtime.state_dir.rglob("*") if p.is_file()}
    submission = service.submit(**args, semantic_result=semantic)
    assert submission.canonical_event_type == "flow.discovery.child.completed"
    from zf.runtime.goal_closure_identity import _current_product_acceptance_identity

    events = runtime.event_log.read_all()
    result = _current_product_acceptance_identity(
        events, state_dir=runtime.state_dir, workflow_run_id=RUN_ID, task_map_generation=GENERATION,
        candidate_head_commit=TARGET, package_identity={},
    )
    admitted = next(event for event in events if event.id == submission.admitted_event_id)
    assert result["product_acceptance_report_digest"] == admitted.payload["product_acceptance_report_digest"]
    assert _current_product_acceptance_identity(
        [e for e in events if e.id != submission.canonical_event_id], state_dir=runtime.state_dir,
        workflow_run_id=RUN_ID, task_map_generation=GENERATION, candidate_head_commit=TARGET, package_identity={},
    ) == {}


def test_discovery_output_card_supplies_product_contract_and_atomic_preflight(tmp_path):
    from zf.runtime.stage_execution_card import prepare_profiled_stage_result
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    from zf.runtime.workflow_operation import load_workflow_operation

    runtime, prepared, service, credential, semantic = _running_verify(tmp_path, "workflow-read")
    operation = load_workflow_operation(runtime.event_log, prepared.operation_id)
    request = hydrate_sidecar_ref(runtime.state_dir, operation["request_ref"]).payload["request"]
    child = {**request, **request["result_identity"], "operation_id": prepared.operation_id,
             "attempt_id": operation["active_attempt_id"]}
    command, lines = prepare_profiled_stage_result(state_dir=runtime.state_dir, child_payload=child,
        success_payload={"report": {"summary": "pending", "status": "passed", "findings": []}},
        run_id="attempt-verify", cli_command="zf")
    assert "result validate" in command and "--submit" in command
    scratch = json.loads((runtime.state_dir / request["result_scratch_ref"]).read_text())
    assert scratch["product_acceptance_report"]["journey_results"][0]["journey_id"] == "journey-create"
    assert "mandatory product journey/assertion" in "\n".join(lines)
    assert service.validate_plan_candidate(operation_id=prepared.operation_id, role_instance="verify-1",
        credential=credential.read_text().strip(), use_operation_scratch=True)["status"] == "failed"


@pytest.mark.parametrize("profile", ["task-verify", "candidate-verify"])
def test_verifier_preflight_repairs_schema_without_using_capability(tmp_path, profile):
    runtime, prepared, service, credential_path, semantic = _running_verify(tmp_path, profile)
    before = {p.relative_to(runtime.state_dir): p.read_bytes()
              for p in runtime.state_dir.rglob("*") if p.is_file()}
    bad = deepcopy(semantic)
    bad["verdict"] = "blocked"  # All owned requirements passed: cannot claim blocked.
    args = dict(operation_id=prepared.operation_id, role_instance="verify-1",
                credential=credential_path.read_text().strip())
    failed = service.validate_plan_candidate(**args, semantic_result=bad)
    assert failed["status"] == "failed"
    assert any("blocked requirement" in x["message"] for x in failed["errors"])
    passed = service.validate_plan_candidate(**args, semantic_result=semantic)
    assert passed["status"] == "passed", passed
    after = {p.relative_to(runtime.state_dir): p.read_bytes()
             for p in runtime.state_dir.rglob("*") if p.is_file()}
    assert before == after
    submitted = service.submit(**args, semantic_result=semantic)
    assert submitted.canonical_event_type == "verify.child.completed"


@pytest.mark.parametrize("error", ["evidence", "missing_journey", "wrong_target", "missing_report"])
def test_candidate_preflight_uses_full_product_contract(tmp_path, error):
    runtime, prepared, service, credential_path, semantic = _running_verify(tmp_path, "candidate-verify")
    report = semantic["product_acceptance_report"]
    if error == "evidence":
        report["journey_results"][0]["evidence_refs"] = ["event:test"]
    elif error == "missing_journey":
        report["journey_results"] = []
    elif error == "wrong_target":
        report["target_commit"] = "wrong-target"
    else:
        semantic.pop("product_acceptance_report")
    before = [e.id for e in runtime.event_log.read_all()]
    result = service.validate_plan_candidate(
        operation_id=prepared.operation_id, semantic_result=semantic,
        role_instance="verify-1", credential=credential_path.read_text().strip(),
    )
    assert result["status"] == "failed"
    assert any(x["code"] == "product_acceptance_invalid" for x in result["errors"])
    assert before == [e.id for e in runtime.event_log.read_all()]
    assert not (runtime.state_dir / "product-acceptance/reports").exists()


@pytest.mark.parametrize("profile", ["task-verify", "candidate-verify"])
def test_failed_candidate_execution_can_abstain_without_product_report(tmp_path, profile):
    runtime, prepared, service, credential_path, semantic = _running_verify(
        tmp_path, profile, owner="candidate_verify",
    )
    # A task-stage caller can also carry the candidate verification owner.
    semantic.update(execution_status="failed", verdict="abstained",
                    verification_owner="candidate_verify", failure_class="runner_environment")
    semantic.pop("product_acceptance_report", None)
    args = dict(operation_id=prepared.operation_id, role_instance="verify-1",
                credential=credential_path.read_text().strip())
    before = {p.relative_to(runtime.state_dir): p.read_bytes()
              for p in runtime.state_dir.rglob("*") if p.is_file()}
    result = service.validate_plan_candidate(**args, semantic_result=semantic)
    assert result["status"] == "passed", result
    assert before == {p.relative_to(runtime.state_dir): p.read_bytes()
                      for p in runtime.state_dir.rglob("*") if p.is_file()}
    submitted = service.submit(**args, semantic_result=semantic)
    assert submitted.canonical_event_type == "verify.child.failed"
    assert not any(e.type == "verify.child.completed" for e in runtime.event_log.read_all())
    assert not (runtime.state_dir / "product-acceptance/reports").exists()


@pytest.mark.parametrize("error", ["report", "ref", "invalid_status", "product_rejection"])
def test_candidate_abstention_does_not_bypass_supplied_report_or_verdict_checks(tmp_path, error):
    runtime, prepared, service, credential_path, semantic = _running_verify(tmp_path, "candidate-verify")
    semantic.update(execution_status="failed", verdict="abstained", failure_class="runner_environment")
    semantic.pop("product_acceptance_report")
    if error == "report":
        semantic["product_acceptance_report"] = {}
    elif error == "ref":
        semantic.update(product_acceptance_report_ref="missing.json", product_acceptance_report_digest="a" * 64)
    elif error == "invalid_status":
        semantic["execution_status"] = "blocked"
    else:
        semantic.update(execution_status="completed", verdict="rejected")
    before = [e.id for e in runtime.event_log.read_all()]
    result = service.validate_plan_candidate(
        operation_id=prepared.operation_id, semantic_result=semantic,
        role_instance="verify-1", credential=credential_path.read_text().strip(),
    )
    assert result["status"] == "failed"
    assert before == [e.id for e in runtime.event_log.read_all()]


@pytest.mark.parametrize("submit_immediately", [False, True])
def test_verifier_preflight_cli_keeps_binding_for_corrected_submit(tmp_path, monkeypatch, capsys, submit_immediately):
    from zf.cli.main import build_parser

    runtime, prepared, service, credential_path, semantic = _running_verify(tmp_path, "candidate-verify")
    (runtime.project_root / "zf.yaml").write_text(
        'version: "1.0"\nproject: {name: verifier-preflight, state_dir: .zf}\nroles: []\n'
    )
    monkeypatch.chdir(runtime.project_root)
    monkeypatch.setenv("ZF_ROLE_INSTANCE", "verify-1")
    monkeypatch.setenv("ZF_RESULT_SUBMIT_TOKEN_FILE", str(credential_path))
    monkeypatch.delenv("ZF_RESULT_SUBMIT_TOKEN", raising=False)
    scratch = runtime.state_dir / "tmp/result-submit/op-verify/result.json"
    scratch.parent.mkdir(parents=True)
    bad = deepcopy(semantic)
    bad["product_acceptance_report"]["journey_results"] = []
    scratch.write_text(json.dumps(bad))
    args = build_parser().parse_args([
        "result", "validate", "--operation", prepared.operation_id,
        "--scratch", "--state-dir", str(runtime.state_dir),
        *(["--submit"] if submit_immediately else []),
    ])
    before = [e.id for e in runtime.event_log.read_all()]
    assert args.func(args) == 1
    captured = capsys.readouterr()
    assert captured.out, captured.err
    assert json.loads(captured.out)["status"] == "failed"
    assert before == [e.id for e in runtime.event_log.read_all()]
    scratch.write_text(json.dumps(semantic))
    assert args.func(args) == 0
    output = json.loads(capsys.readouterr().out)
    if submit_immediately:
        assert output["status"] == "admitted"
        assert output["canonical_event_type"] == "verify.child.completed"
        assert len([e for e in runtime.event_log.read_all() if e.type == "verify.child.completed"]) == 1
        assert args.func(args) == 1  # Consumed capability cannot double-admit.
        return
    assert output["status"] == "passed"
    assert before == [e.id for e in runtime.event_log.read_all()]
    submitted = service.submit(operation_id=prepared.operation_id, use_operation_scratch=True,
        role_instance="verify-1", credential=credential_path.read_text().strip())
    assert submitted.canonical_event_type == "verify.child.completed"


def test_failed_execution_diagnostic_names_exact_legal_fields(tmp_path):
    from zf.runtime.verification_result import validate_verification_result, VerificationResultError
    with pytest.raises(VerificationResultError, match="allowed: completed, failed"):
        result = {key: "bound" for key in (
            "workflow_run_id", "task_id", "contract_revision", "task_map_generation",
            "base_commit", "task_ref", "contract_snapshot_ref", "contract_snapshot_digest",
            "target_snapshot_ref", "target_commit", "target_snapshot_digest",
            "verification_owner", "verification_tier")}
        result.update(schema_version="verification-result.v1", execution_status="blocked", verdict="inconclusive")
        validate_verification_result(result)
    result.update(execution_status="failed")
    with pytest.raises(VerificationResultError, match='verdict="abstained"'):
        validate_verification_result(result)


def test_bounded_candidate_reader_preflight_and_live_submit_use_frozen_request(tmp_path, monkeypatch):
    from tests import test_product_acceptance as product
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    spec = product._spec()
    assignments = spec["candidate_reader_assignments"] = [
        {"role_instance": "verify-1", "acceptance": [{"task_id": "TASK-1", "acceptance_id": "AC-1"}],
         "journey_ids": []},
        {"role_instance": "journey-reader", "acceptance": [{"task_id": "TASK-1", "acceptance_id": "AC-1"}],
         "journey_ids": ["journey-create"]},
    ]
    monkeypatch.setattr(product, "_spec", lambda **_: spec)
    runtime, prepared, service, credential, semantic = _running_verify(
        tmp_path, "candidate-verify", owner="candidate_verify", assignments=assignments,
    )
    args = dict(operation_id=prepared.operation_id, role_instance="verify-1",
                credential=credential.read_text().strip())
    denied = service.validate_plan_candidate(**args, semantic_result=semantic)
    assert denied["status"] == "failed" and "unknown journey" in str(denied["errors"])
    semantic.pop("product_acceptance_report")
    assert service.validate_plan_candidate(**args, semantic_result=semantic)["status"] == "passed"
    submission = service.submit(**args, semantic_result=semantic)
    assert submission.canonical_event_type == "verify.child.completed"
    admitted = next(e for e in runtime.event_log.read_all() if e.id == submission.admitted_event_id)
    assert admitted.type == "workflow.call.result.admitted"
    stored = hydrate_sidecar_ref(runtime.state_dir, admitted.payload["control_result_ref"]).payload
    assert stored["candidate_reader_scope"]["role_instance"] == "verify-1"
    assert stored["candidate_reader_journeys"] == {}
    assert "product_acceptance_report_ref" not in stored


def test_discovery_gap_plan_preflight_reports_invalid_criteria_without_consuming_attempt(tmp_path):
    runtime, prepared, service, credential, semantic = _running_verify(tmp_path, "workflow-read")
    args = dict(operation_id=prepared.operation_id, role_instance="verify-1", credential=credential.read_text().strip())
    semantic["gap_tasks"] = [{
        "task_id": "TASK-08-R1", "claim_paths": ["src/metrics.py"],
        "source_refs": ["src/metrics.py:5"], "verify_commands": ["pytest tests/test_metrics.py"],
        "acceptance_criteria": [{"id": "AC-13-A", "acceptance_id": "AC-13",
                                 "summary": "Unique metrics", "verification_command_ids": ["unit"]}],
    }]
    initial = deepcopy(semantic)
    before = runtime.event_log.read_all()
    result = service.validate_plan_candidate(**args, semantic_result=semantic)
    assert result["status"] == "failed"
    assert any(e["code"] == "discovery_gap_task_invalid" and "TASK-08-R1.acceptance is required" in e["message"]
               for e in result["errors"])
    assert semantic == initial
    semantic["gap_tasks"][0]["acceptance_criteria"][0]["acceptance_id"] = "AC-13-A"
    assert service.validate_plan_candidate(**args, semantic_result=semantic)["status"] == "passed"
    assert runtime.event_log.read_all() == before
