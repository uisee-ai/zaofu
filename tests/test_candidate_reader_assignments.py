from copy import deepcopy
from types import SimpleNamespace

import pytest

from tests import test_product_acceptance as product
from tests.test_candidate_verification_authority import _runtime, _seed_frozen_candidate
from zf.runtime.call_result_runtime import prepare_call_operation
from zf.runtime.candidate_reader_assignments import (
    candidate_acceptance_id, validate_plan_assignment_coverage, validate_reader_assignments,
)
from zf.core.events.model import ZfEvent
from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package, package_event_payload
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_contract_snapshot import hydrate_task_contract_snapshot
from zf.runtime.task_pipeline_candidate_readers import candidate_reader_stages
from zf.runtime.workflow_operation import load_workflow_operation
from zf.core.config.schema import FanoutAggregateConfig, WorkflowStageConfig


def _assignments():
    return [
        {"role_instance": "reader-a", "acceptance": [{"task_id": "TASK-1", "acceptance_id": "AC-1"}],
         "journey_ids": ["journey-create"], "plan_reads": {"task_map": ["$.value"]}},
        {"role_instance": "reader-b", "acceptance": [{"task_id": "TASK-1", "acceptance_id": "AC-2"}],
         "journey_ids": [], "plan_reads": {"task_map": []}},
    ]


def _scoped_project(tmp_path, monkeypatch, *, team=None, seed_options=None, runtime=None, assignments=None):
    runtime = runtime or _runtime(tmp_path)
    spec = product._spec()
    spec["candidate_reader_assignments"] = assignments or _assignments()
    if team:
        from zf.runtime.candidate_reader_assignments import bind_reader_obligations
        spec = bind_reader_obligations(spec, team)
    monkeypatch.setattr(product, "_spec", lambda **kw: spec)
    package, _ = product._package(runtime.state_dir)
    admitted = package_event_payload(hydrate_plan_artifact_package(runtime.state_dir, package), package,
                                     status="admitted")
    runtime.event_log.append(ZfEvent(id="evt-package", type="plan.artifact_package.admitted",
                                     correlation_id=product.RUN_ID, payload=admitted))
    binding = {}
    if team:
        from zf.runtime.call_result_envelope import canonical_json_sha256, write_immutable_json_sidecar
        ident = {"workflow_run_id": product.RUN_ID, "task_map_generation": product.GENERATION,
                 "plan_artifact_package_ref": package["ref"], "plan_artifact_package_digest": package["sha256"]}
        digest = canonical_json_sha256(spec["candidate_reader_assignments"])
        plan = write_immutable_json_sidecar(runtime.state_dir,
            {"schema_version": "orchestrator-execution-plan.v1", "identity": ident,
             "candidate_reader_assignments_digest": digest}, root="fixtures/execution-plans",
            kind="orchestrator_execution_plan", schema_version="orchestrator-execution-plan.v1", created_by="test")
        binding = {"candidate_reader_assignments_digest": digest, "execution_plan_ref": plan}
        runtime.event_writer.append(ZfEvent(type="orchestrator.run_plan.admitted", origin="kernel",
                                           payload={**binding, **ident}))
        runtime.config.workflow.flow_metadata.update({"stage_teams": {"candidate_verify": team},
            "task_pipeline": {"pools": {"verify": {"role_instances": [m["role"] for m in team["members"]]}}}})
    _seed_frozen_candidate(runtime, **(seed_options or {}), run_id=product.RUN_ID, generation=product.GENERATION,
                           additional_checks=[("AC-2", "cmd-extra", "pytest tests/test_other.py")],
                           package_fields={**({"candidate_reader_approval": binding} if binding else {}),
                                           "task_id": "FLOW-ANCHOR", "plan_artifact_package_id": package["package_id"],
                                           "plan_artifact_package_ref": package["ref"],
                                           "plan_artifact_package_digest": package["sha256"]})
    stage = WorkflowStageConfig(id="prd-lanes-verify", trigger="candidate.ready", topology="fanout_reader",
                               roles=["reader-a", "reader-b", "reader-idle"],
                               aggregate=FanoutAggregateConfig(success_event="test.passed"))
    discovery = WorkflowStageConfig(id="prd-post-verify-discovery", trigger="flow.discovery.requested",
                                    topology="fanout_reader", roles=["discovery"],
                                    aggregate=FanoutAggregateConfig(success_event="flow.discovery.completed",
                                    child_success_event="flow.discovery.child.completed"))
    runtime.config.workflow.flow_metadata.update({"flow_kind": "prd", "post_verify_discovery": "product_completeness"})
    runtime.config.workflow.flow_metadata["result_protocol"]["semantic_submit_profiles"]["workflow-read"] = "blocking"
    runtime.config.workflow.stages = [stage, discovery]
    runtime._fanout_stage_matches_trigger_event = lambda stage, event: True
    runtime._fanout_roles = lambda roles: [SimpleNamespace(instance_id=r) for r in roles]
    return runtime


def test_frozen_dispatch_pins_only_assigned_commands_reads_and_result_identity(tmp_path, monkeypatch):
    runtime = _scoped_project(tmp_path, monkeypatch)
    candidate = runtime.event_log.read_all()[-1]
    stage, = candidate_reader_stages(runtime, candidate)
    assert stage.roles == ["reader-a", "reader-b"]
    for index, role in enumerate(stage.roles, 1):
        payload = {"workflow_run_id": product.RUN_ID, "task_id": "FLOW-ANCHOR", "fanout_id": "fanout-1",
                   "child_id": role, "role_instance": role, "stage_id": stage.id,
                   "output_profile_id": "candidate-verify", "target_commit": candidate.payload["target_commit"],
                   "artifact_package_mode": "shadow", "canonical_success_event": "test.passed",
                   "canonical_failure_event": "test.failed"}
        prepared = prepare_call_operation(runtime, payload=payload, operation_type="fanout_reader_child",
                               operation_key=role, stage_id=stage.id, task_id="FLOW-ANCHOR",
                               dispatch_id="dispatch-" + role, causation_id=candidate.id)
        op = load_workflow_operation(runtime.event_log, prepared.operation_id)
        request = hydrate_sidecar_ref(runtime.state_dir, op["request_ref"]).payload["request"]
        scope = request["candidate_reader_scope"]
        assert scope["role_instance"] == role
        assert scope["acceptance_ids"] == [candidate_acceptance_id("TASK-1", f"AC-{index}")]
        contract = hydrate_task_contract_snapshot(runtime.state_dir, {
            "ref": payload["contract_snapshot_ref"], "sha256": payload["contract_snapshot_digest"]})
        assert contract["candidate_reader_scope"] == scope
        assert [c["acceptance_id"] for c in contract["acceptance_criteria"]] == scope["acceptance_ids"]
        assert [c["command"] for c in contract["verification_commands"]] == [
            "pytest -q tests/test_pulse.py" if index == 1 else "pytest tests/test_other.py"]
        required = {(r["source_id"], r["json_path"]) for r in payload["required_reads"]}
        assert ("plan-port-task_map", "$") not in required
        assert (("plan-port-task_map", "$.value") in required) == (index == 1)
        assert (("plan-port-product_acceptance_spec", "$.user_journeys[0]") in required) == (index == 1)


@pytest.mark.parametrize("fault", ["missing_ac", "wrong_task", "duplicate", "missing_journey"])
def test_plan_rejects_incomplete_or_duplicate_reader_assignments(fault):
    spec = product._spec()
    spec["candidate_reader_assignments"] = rows = _assignments()
    task_map = {"tasks": [{"task_id": "TASK-1", "acceptance_criteria": [{"id": "AC-1"}, {"id": "AC-2"}]}]}
    if fault == "missing_ac":
        rows.pop()
    elif fault == "wrong_task":
        rows[0]["acceptance"][0]["task_id"] = "foreign"
    elif fault == "duplicate":
        rows[0]["acceptance"] *= 2
    else:
        rows[0]["journey_ids"] = []
    with pytest.raises(ValueError):
        validate_reader_assignments(spec)
        validate_plan_assignment_coverage(spec, task_map)


def test_independent_second_owner_is_allowed_and_discovery_is_required(tmp_path, monkeypatch):
    spec = product._spec()
    spec["candidate_reader_assignments"] = rows = _assignments()
    rows[1]["acceptance"].extend(deepcopy(rows[0]["acceptance"]))
    rows[1]["journey_ids"] = rows[0]["journey_ids"][:]
    validate_reader_assignments(spec)
    validate_plan_assignment_coverage(spec, {"tasks": [
        {"task_id": "TASK-1", "acceptance_criteria": [{"id": "AC-1"}, {"id": "AC-2"}]}]})
    runtime = _scoped_project(tmp_path, monkeypatch)
    runtime.config.workflow.stages.pop()
    trigger = runtime.event_log.read_all()[-1]
    for _ in range(2):
        assert candidate_reader_stages(runtime, trigger) == []
    rejected, = [e for e in runtime.event_log.read_all() if e.type == "task.fanout.rejected"]
    assert rejected.payload["recovery_owner"] == "run_manager"
    assert "product_completeness" in rejected.payload["error"]


def test_redrive_preserves_roster_from_original_freeze(tmp_path, monkeypatch):
    runtime = _scoped_project(tmp_path, monkeypatch)
    native = runtime.event_log.read_all()[-1]
    event = ZfEvent(id="evt-retrigger", type="candidate.ready", origin="kernel",
                    correlation_id=product.RUN_ID, causation_id=native.id,
                    payload={"candidate_snapshot_event_id": native.id, "workflow_run_id": product.RUN_ID})
    runtime.event_log.append(event)
    stage, = candidate_reader_stages(runtime, event)
    assert stage.roles == ["reader-a", "reader-b"]


@pytest.mark.parametrize("preview_stage", [None, "candidate_verify", "product-acceptance"])
def test_orchestrator_dispatches_only_approved_seats_with_bounded_briefings(tmp_path, monkeypatch, preview_stage):
    from tests.test_reader_fanout_runtime import _config, _RecordingTransport
    from zf.core.config.schema import RoleConfig
    from zf.runtime.orchestrator import Orchestrator

    templates = []
    if preview_stage:
        from tests.test_product_acceptance_agent import current_spec
        from zf.runtime import product_acceptance

        original = product_acceptance.product_acceptance_report_template

        def collect_template(**kw):
            template = original(**kw)
            templates.append(template)
            return template

        monkeypatch.setattr(product_acceptance, "product_acceptance_report_template", collect_template)

        spec = current_spec()
        url = "http://127.0.0.1:48153/handover.html"
        spec["independent_checks"]["browser_url"] = url
        spec["entrypoints"][0].update(stage=preview_stage, start_owner="external_qa", browser_url=url)
        journey = spec["user_journeys"][0]
        journey.update(entrypoint_id="web", verification_owner="candidate_verify")
        for row in journey["assertions"]:
            row["stage"] = "candidate_verify"
        journey["assertions"].append({**journey["assertions"][0], "assertion_id": "qa-live-only",
                                      "stage": "product-acceptance"})
        monkeypatch.setattr(product, "_spec", lambda **kw: spec)
    seeded = _scoped_project(tmp_path, monkeypatch)
    config = _config()
    config.roles = [RoleConfig(name=role, backend="mock", role_kind="reader") for role in
                    ["reader-a", "reader-b", "reader-idle", "discovery"]]
    config.workflow.stages = seeded.config.workflow.stages
    config.workflow.flow_metadata = seeded.config.workflow.flow_metadata
    stage = config.workflow.stages[0]
    stage.aggregate.child_success_event = "test.child.passed"
    stage.aggregate.child_failure_event = "test.child.failed"
    stage.aggregate.failure_event = "test.failed"
    transport = _RecordingTransport()
    runtime = Orchestrator(seeded.state_dir, config, transport)
    trigger = seeded.event_log.read_all()[-1]
    runtime.run_once(events=[trigger])
    assert {role for role, *_ in transport.sent} == {"reader-a", "reader-b"}
    for role, briefing_path, *_ in transport.sent:
        briefing = briefing_path.read_text()
        assert "Approved Candidate Reader assignment" in briefing
        assigned = candidate_acceptance_id("TASK-1", "AC-1" if role == "reader-a" else "AC-2")
        assert "Acceptance: " + assigned in briefing
        assert ("Product journeys: journey-create" in briefing) == (role == "reader-a")
        later = preview_stage == "product-acceptance" and role == "reader-a"
        assert ("Do not start, probe or wait for the external QA preview" in briefing) == later
        if preview_stage and role == "reader-a":
            assert ("qa-live-only" in str(templates)) == (not later)
            assert "dom-result" in str(templates)
        if later:
            assert "current Candidate browser evidence remains mandatory" in briefing
            assert "missing current evidence" in briefing
            assert "independent Reader must repeat the interaction" in briefing
            assert "product_preview.py" not in briefing
    runtime.run_once(events=[trigger])
    assert len(transport.sent) == 2


def test_candidate_preview_requires_the_exact_external_journey():
    from tests.test_product_acceptance_agent import current_spec
    from zf.runtime.candidate_reader_assignments import candidate_preview_lines

    spec = current_spec()
    entry = spec["entrypoints"][0]
    entry.update(stage="product-acceptance", start_owner="external_qa", url=spec["independent_checks"]["browser_url"])
    assert candidate_preview_lines(spec)
    assert not candidate_preview_lines({**spec, "user_journeys": []})
    assert not candidate_preview_lines({**spec, "entrypoints": [entry, entry]})
    for change in ({"start_owner": "worker"}, {"browser_url": "http://other.test"}, {"entrypoint_id": "other"}):
        assert not candidate_preview_lines({**spec, "entrypoints": [{**entry, **change}]})


def test_scoped_readers_require_blocking_discovery_admission(tmp_path, monkeypatch):
    runtime = _scoped_project(tmp_path, monkeypatch)
    runtime.config.workflow.flow_metadata["result_protocol"]["semantic_submit_profiles"]["workflow-read"] = "shadow"
    assert candidate_reader_stages(runtime, runtime.event_log.read_all()[-1]) == []
    assert "blocking" in runtime.event_log.read_all()[-1].payload["error"]

def test_legacy_frozen_reader_contract_can_replay_its_pre_oa_optional_coverage():
    from zf.runtime.candidate_reader_assignments import scope_reader_contract

    spec = {"candidate_reader_assignments": _assignments()}
    criteria = [{"source_task_id": "TASK-1", "source_acceptance_id": ac,
                 "acceptance_id": candidate_acceptance_id("TASK-1", ac), "mandatory": ac != "legacy-optional"}
                for ac in ("AC-1", "AC-2", "legacy-optional")]
    frozen = {"acceptance_criteria": criteria, "candidate_event_id": "freeze", "plan_artifact_package_digest": "a"*64,
              "contract_revision": "legacy", "verification_commands": []}
    with pytest.raises(ValueError, match="coverage mismatch"):
        scope_reader_contract(dict(frozen), spec, role="reader-a", target="a"*40)
    scope = scope_reader_contract(frozen, spec, role="reader-a", target="a"*40, all_declared=False)
    assert scope["acceptance_ids"] == [candidate_acceptance_id("TASK-1", "AC-1")]


@pytest.mark.parametrize(("update", "error_field"), [
    ({"observable_assertion": "unexpected"}, "unexpected fields: observable_assertion"),
    ({"assertion": None}, ".assertion"),
    ({"check_id": " "}, ".check_id"),
    ({"task_ids": ["T1"]}, "at least two distinct tasks"),
    ({"task_ids": ["T1", "T1"]}, "duplicate task IDs"),
    ({"task_ids": ["T1", 2]}, ".task_ids"),
])
def test_candidate_integration_errors_identify_the_actual_field(update, error_field):
    from zf.runtime.candidate_reader_assignments import integration_checks

    row = {"check_id": "C1", "assertion": "A consumer reads the created output.",
           "task_ids": ["T1", "T2"], **update}
    with pytest.raises(ValueError) as failure:
        integration_checks({"integration_checks": [row]})
    assert "integration_checks[0]" in str(failure.value)
    assert error_field in str(failure.value)


def test_candidate_integration_error_distinguishes_missing_fields_and_duplicate_checks():
    from zf.runtime.candidate_reader_assignments import integration_checks

    row = {"check_id": "C1", "assertion": "Read created output.", "task_ids": ["T1", "T2"]}
    assert integration_checks({"integration_checks": [row]}) == {"C1": row}
    with pytest.raises(ValueError, match="missing fields: assertion"):
        integration_checks({"integration_checks": [{k:v for k,v in row.items() if k!="assertion"}]})
    with pytest.raises(ValueError, match="duplicate check ID"):
        integration_checks({"integration_checks": [row, row]})


def test_wrong_reader_assignment_fields_do_not_report_duplicate_unique_roles():
    rows = _assignments()
    rows[1] = {
        "assignment_id": "reader-b", "role_instance": "reader-b",
        "task_qualified_acceptance_ids": ["AC-2"], "mandatory_journey_ids": [],
        "required_plan_reads": ["task_map"], "integration_check_ids": [],
    }
    with pytest.raises(ValueError) as failure:
        validate_reader_assignments({**product._spec(), "candidate_reader_assignments": rows})
    message = str(failure.value)
    assert "candidate_reader_assignments[1]" in message
    assert "missing fields: acceptance, journey_ids" in message
    assert "unexpected fields: assignment_id, mandatory_journey_ids, required_plan_reads, task_qualified_acceptance_ids" in message
    assert "duplicate" not in message and "unique role" not in message


@pytest.mark.parametrize(("change", "expected"), [
    ("duplicate", "duplicate role_instance 'reader-a'"),
    ("blank", ".role_instance must be a nonempty trimmed string"),
    ("missing", "missing fields: role_instance"),
    ("not_object", "must be an object"),
])
def test_reader_role_errors_name_only_the_failing_row(change, expected):
    rows = _assignments()
    if change == "not_object":
        rows[1] = "reader-b"
    elif change == "missing":
        del rows[1]["role_instance"]
    else:
        rows[1]["role_instance"] = "reader-a" if change == "duplicate" else " "
    with pytest.raises(ValueError) as failure:
        validate_reader_assignments({**product._spec(), "candidate_reader_assignments": rows})
    assert "candidate_reader_assignments[1]" in str(failure.value)
    assert expected in str(failure.value)


def test_plan_reads_rejects_all_invalid_selections_without_echoing_document_values():
    rows = _assignments()
    rows[0]["plan_reads"] = {
        "task_map": "private selector text",
        "test_matrix": ["$.tasks[*]", {"private": "document"}, "$.a", "$.a"],
        " invalid body ": {},
    }
    rows[1]["plan_reads"] = []
    with pytest.raises(ValueError) as rejected:
        validate_reader_assignments({**product._spec(), "candidate_reader_assignments": rows})
    message = str(rejected.value)
    for word in ("candidate_reader_assignments[0].plan_reads", "reader-a", "task_map",
                 "test_matrix[0]", "test_matrix[1]", "duplicate JSONPath", "test_matrix[3]",
                 "port at index 2", "candidate_reader_assignments[1].plan_reads", "reader-b",
                 '{"task_map":["$.tasks[0]"]}'):
        assert word in message
    for private in ("private selector text", "invalid body", "document", "$.tasks[*]"):
        assert private not in message
    rows[0]["plan_reads"] = {"task_map": ["$", "$.tasks[0]", "$.a-b_c"], "test_matrix": []}
    rows[1]["plan_reads"] = {}
    validate_reader_assignments({**product._spec(), "candidate_reader_assignments": rows})


def test_scope_reader_contract_binds_task_scoped_static_commands_without_ac_ids():
    from zf.runtime.candidate_reader_assignments import scope_reader_contract

    criteria = [
        {"source_task_id": "TASK-1", "source_acceptance_id": "AC-1",
         "acceptance_id": candidate_acceptance_id("TASK-1", "AC-1"), "mandatory": True},
        {"source_task_id": "TASK-2", "source_acceptance_id": "AC-2",
         "acceptance_id": candidate_acceptance_id("TASK-2", "AC-2"), "mandatory": True},
    ]
    static_cmd = {
        "command_id": "candidate-cmd-static",
        "command": "python3 -m compileall -q src tests",
        "command_digest": "a" * 64,
        "acceptance_ids": [],
        "source_task_ids": ["TASK-1"],
        "tier": "static",
    }
    unit_cmd = {
        "command_id": "candidate-cmd-unit",
        "command": "pytest -q",
        "command_digest": "b" * 64,
        "acceptance_ids": [candidate_acceptance_id("TASK-1", "AC-1")],
        "source_task_ids": ["TASK-1"],
        "tier": "runtime",
    }
    spec = {
        "candidate_reader_assignments": [
            {"role_instance": "reader-a", "acceptance": [{"task_id": "TASK-1", "acceptance_id": "AC-1"}], "journey_ids": ["j1"]},
            {"role_instance": "reader-b", "acceptance": [{"task_id": "TASK-2", "acceptance_id": "AC-2"}], "journey_ids": []},
        ]
    }
    agg_a = {"acceptance_criteria": criteria, "candidate_event_id": "freeze", "plan_artifact_package_digest": "c" * 64,
             "contract_revision": "r1", "verification_commands": [static_cmd, unit_cmd]}
    scope_reader_contract(agg_a, spec, role="reader-a", target="d" * 40)
    assert [c["command_id"] for c in agg_a["verification_commands"]] == ["candidate-cmd-static", "candidate-cmd-unit"]

    agg_b = {"acceptance_criteria": criteria, "candidate_event_id": "freeze", "plan_artifact_package_digest": "c" * 64,
             "contract_revision": "r1", "verification_commands": [static_cmd, unit_cmd]}
    scope_reader_contract(agg_b, spec, role="reader-b", target="d" * 40)
    assert agg_b["verification_commands"] == []

    # Without source_task_ids across multiple readers, unbound command still fails closed.
    orphan_cmd = {k: v for k, v in static_cmd.items() if k != "source_task_ids"}
    agg_orphan = {"acceptance_criteria": criteria, "candidate_event_id": "freeze", "plan_artifact_package_digest": "c" * 64,
                  "contract_revision": "r1", "verification_commands": [orphan_cmd]}
    with pytest.raises(ValueError, match="scoped Candidate commands require an explicit AC binding"):
        scope_reader_contract(agg_orphan, spec, role="reader-a", target="d" * 40)


@pytest.mark.parametrize("fault", ["", "no_bridge", "no_parity", "no_judge", "shared_role", "shadow", "wrong_kind"])
def test_refactor_candidate_needs_independent_module_parity_and_final_judge(tmp_path, monkeypatch, fault):
    from zf.core.config.workflow_profiles import expand_refactor_flow_v3
    from zf.runtime import candidate_reader_assignments

    runtime = _scoped_project(tmp_path, monkeypatch)
    candidate = runtime.event_log.read_all()[-1]
    assigned = candidate_reader_assignments.assigned_spec(runtime.state_dir, candidate.payload)
    monkeypatch.setattr(candidate_reader_assignments, "assigned_spec", lambda *_: {**assigned, "flow_kind": "refactor"})
    metadata = runtime.config.workflow.flow_metadata
    metadata.update(flow_kind="refactor", controller_profile="refactor-flow-v4-task-pipeline",
                    post_verify_discovery="module_parity")
    stages = runtime.config.workflow.stages[:1]
    stages[0].id = "flow-lanes-verify"
    compiled = expand_refactor_flow_v3({"lanes": 2, "assembly": "none"})
    for stage in compiled["stages"][-3:]:
        stages.append(WorkflowStageConfig(
            id=stage["id"], trigger=stage["trigger"], topology=stage["topology"],
            roles=stage["roles"], aggregate=FanoutAggregateConfig(**stage["aggregate"])))
    if fault.startswith("no_"):
        stages.pop({"no_bridge": 1, "no_parity": 2, "no_judge": 3}[fault])
    elif fault == "shared_role":
        stages[2].roles = ["reader-a"]
    elif fault == "shadow":
        metadata["result_protocol"]["semantic_submit_profiles"]["workflow-read"] = "shadow"
    elif fault == "wrong_kind":
        metadata["flow_kind"] = "prd"
    runtime.config.workflow.stages = stages
    selected = candidate_reader_stages(runtime, candidate)
    assert [s.roles for s in selected] == ([] if fault else [["reader-a", "reader-b"]])


@pytest.mark.parametrize("restricted", [False, True])
def test_candidate_verifier_gets_its_assigned_optional_matrix_only(tmp_path, monkeypatch, restricted):
    from zf.runtime.call_result_envelope import write_immutable_json_sidecar
    from zf.runtime import candidate_reader_assignments

    if restricted:
        from zf.runtime import task_scoped_plan_inputs
        from zf.runtime.artifact_read_ledger import ArtifactReadError

        original_paths = task_scoped_plan_inputs.task_input_paths

        def deny_first_command(body, **kwargs):
            if isinstance(body, dict) and body.get("schema_version") == "test_matrix.v1":
                return ["$.commands[1]"]
            return original_paths(body, **kwargs)

        monkeypatch.setattr(task_scoped_plan_inputs, "task_input_paths", deny_first_command)

    original = product.build_plan_artifact_package
    assignments = _assignments()
    assignments[0]["plan_reads"]["test_matrix"] = ["$.commands[0]"]
    runtime = _runtime(tmp_path)

    def with_matrix(**kwargs):
        ref = write_immutable_json_sidecar(
            runtime.state_dir, {"schema_version": "test_matrix.v1", "commands": ["first", "second"]},
            root="fixtures/matrix", kind="test_matrix", schema_version="test_matrix.v1", created_by="test")
        kwargs["produced"].append(dict(logical_name="test_matrix", artifact_kind="test_matrix",
                                       schema_version="test_matrix.v1", producer_stage_id="prd-plan",
                                       ref=ref["ref"], sha256=ref["sha256"]))
        return original(**kwargs)

    monkeypatch.setattr(product, "build_plan_artifact_package", with_matrix)
    _scoped_project(tmp_path, monkeypatch, runtime=runtime, assignments=assignments)
    candidate = runtime.event_log.read_all()[-1]
    stage, = candidate_reader_stages(runtime, candidate)
    for role in stage.roles:
        payload = dict(workflow_run_id=product.RUN_ID, task_id="FLOW-ANCHOR", fanout_id="fanout-1",
                       child_id=role, role_instance=role, stage_id=stage.id, output_profile_id="candidate-verify",
                       target_commit=candidate.payload["target_commit"], artifact_package_mode="shadow",
                       canonical_success_event="test.passed", canonical_failure_event="test.failed")
        def prepare():
            prepare_call_operation(runtime, payload=payload, operation_type="fanout_reader_child",
                                   operation_key=role, stage_id=stage.id, task_id="FLOW-ANCHOR",
                                   dispatch_id="dispatch-" + role, causation_id=candidate.id)

        if restricted and role == "reader-a":
            with pytest.raises(ArtifactReadError, match="exceed the candidate input policy"):
                prepare()
            continue
        prepare()
        matrix_reads = [r["json_path"] for r in payload["required_reads"] if r["source_id"] == "plan-port-test_matrix"]
        assert matrix_reads == (["$.commands[0]"] if role == "reader-a" else [])
    with pytest.raises(ValueError, match="unbound"):
        candidate_reader_assignments.scope_plan_reads([], assignments[0], runtime.state_dir)


@pytest.mark.parametrize("case", ["issue", "missing", "overlap", "prd", "unknown"])
def test_issue_candidate_accepts_compiled_regression_reader_only_when_independent(tmp_path, monkeypatch, case):
    from pathlib import Path
    from zf.core.config.loader import load_config
    from zf.runtime import candidate_reader_assignments

    runtime = _scoped_project(tmp_path, monkeypatch)
    trigger = runtime.event_log.read_all()[-1]
    kind = "prd" if case == "prd" else "issue"
    runtime.config = load_config(Path(__file__).resolve().parents[1] / f"zf-{kind}-v5.yaml")
    meta = runtime.config.workflow.flow_metadata
    if kind == "issue":
        assert meta["post_verify_discovery"] == "regression_impact"
    else:
        meta["post_verify_discovery"] = "regression_impact"
    if case == "unknown":
        meta["post_verify_discovery"] = "custom"
    discovery = next(s for s in runtime.config.workflow.stages if s.id == f"{kind}-post-verify-discovery")
    if case == "missing":
        runtime.config.workflow.stages.remove(discovery)
    if case == "overlap":
        discovery.roles = ["verify-lane-0"]
    spec = {"flow_kind": kind, "candidate_reader_assignments": [{"role_instance": "verify-lane-0"}]}
    monkeypatch.setattr(candidate_reader_assignments, "assigned_spec", lambda *_: spec)
    stages = candidate_reader_stages(runtime, trigger)
    assert [s.roles for s in stages] == ([["verify-lane-0"]] if case == "issue" else [])
