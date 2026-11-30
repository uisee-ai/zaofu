from copy import deepcopy

import pytest
import yaml

from zf.core.workflow.product_milestone_policy import parse_policy
from zf.runtime.product_milestone_admission import approved_policy, validate_milestone_plan
from tests.e2e.test_product_milestone_handoff import product_spec
from tests.e2e.test_software_program_wait_handoff import submitted_software_program
from tests.test_workflow_registered_controller import assembly


POLICY = {"required_milestones": ["A", "B"], "independent": True, "retry_reader_execution_once": True}
META = {"task_pipeline": {"mode": "blocking", "pools": {"verify": {"role_instances": ["verify-lane-0", "verify-lane-1"]}}}}


def task(name):
    return {"task_id": name, "acceptance_criteria": [{"id": name, "verification_command_ids": [name]}],
            "validation": {"commands": [{"id": name, "command": "python -m unittest", "acceptance_ids": [name],
                                        "tier": "runtime", "rolling_smoke": True}]}}


@pytest.mark.parametrize("raw", [{"independent": True}, {"required_milestones": ["x", "x"]},
                                 {"retry_reader_execution_once": "yes"}, {"minimum_milestones": True}, {"surprise": 1}])
def test_invalid_policy(raw):
    with pytest.raises(ValueError):
        parse_policy(raw)


def test_signed_gate_scopes_and_dependencies():
    policy = {**POLICY, "independent_milestones": ["A", "B"]}
    spec = product_spec("run")
    plan = {"tasks": [task("A"), task("B")]}
    a = plan["tasks"][0]
    for owner in ("human", "candidate_verify"):
        a["acceptance_criteria"].append({"id": owner, "verification_owner": owner})
    a["acceptance_criteria"].append({"id": "informational", "mandatory": False})
    validate_milestone_plan(policy, spec, plan, META)
    validate_milestone_plan({}, {}, {}, {})
    with pytest.raises(ValueError, match="required"):
        validate_milestone_plan(policy, {}, plan, META)
    without = {k: v for k, v in spec.items() if k != "product_milestones"}
    with pytest.raises(ValueError, match="at least 2, found 0"):
        validate_milestone_plan({"minimum_milestones": 2}, without, plan, META)
    with pytest.raises(ValueError, match="registered independent Reader"):
        validate_milestone_plan(policy, spec, plan, {})
    a["validation"]["commands"][0]["rolling_smoke"] = False
    b = plan["tasks"][1]
    b["validation"]["commands"][0]["acceptance_ids"].append("A")
    with pytest.raises(ValueError, match="A.A.A lacks"):
        validate_milestone_plan(policy, spec, plan, META)
    a["validation"]["commands"][0]["rolling_smoke"] = True
    a["blocked_by"] = ["middle"]
    plan["tasks"].append({**task("middle"), "blocked_by": ["B"]})
    with pytest.raises(ValueError, match="cross-slice"):
        validate_milestone_plan(policy, spec, plan, META)


def test_milestone_assertions_cannot_request_assembled_evidence_on_a_partial_target():
    from zf.runtime.product_milestones import milestones

    spec = product_spec("run")
    plan = {"tasks": [task("A"), task("B")]}
    final = {"task_id": "B", "acceptance_id": "assembled"}
    plan["tasks"][1]["acceptance_criteria"].append({"id": "assembled", "verification_owner": "candidate_verify"})
    journey = deepcopy(spec["user_journeys"][1])
    journey["journey_id"] = "assembled-product"
    assertion = journey["assertions"][0]
    assertion.update(assertion_id="full-product-observation", acceptance_refs=[final])
    spec["user_journeys"].append(journey)
    spec["candidate_reader_assignments"][1]["journey_ids"].append(journey["journey_id"])
    spec["candidate_reader_assignments"][1]["acceptance"].append(final)
    spec["product_milestones"][1]["journey_ids"].append(journey["journey_id"])
    with pytest.raises(ValueError, match="outside the milestone's mandatory stage evidence"):
        validate_milestone_plan(POLICY, spec, plan, META)

    journey["verification_owner"] = "candidate_verify"
    with pytest.raises(ValueError, match="outside product_milestones"):
        validate_milestone_plan(POLICY, spec, plan, META)
    spec["product_milestones"][1]["journey_ids"].remove(journey["journey_id"])
    validate_milestone_plan(POLICY, spec, plan, META)
    assert milestones(spec)["B"]["journey_ids"] == ["JB"]
    assert journey["mandatory"] and journey["journey_id"] in spec["candidate_reader_assignments"][1]["journey_ids"]

    local = spec["user_journeys"][0]["assertions"][0]
    local["assertion_id"] = "distinct-observation-id"
    with pytest.raises(ValueError, match="acceptance_refs"):
        validate_milestone_plan(POLICY, spec, plan, META)
    local["acceptance_refs"] = [{"task_id": "B", "acceptance_id": "B"}]
    with pytest.raises(ValueError, match="outside the milestone"):
        validate_milestone_plan(POLICY, spec, plan, META)
    local["acceptance_refs"] = [{"task_id": "A", "acceptance_id": "A"}]
    validate_milestone_plan(POLICY, spec, plan, META)
    spec["candidate_reader_assignments"][1]["journey_ids"].remove(journey["journey_id"])
    with pytest.raises(ValueError, match="needs a final Candidate Reader"):
        validate_milestone_plan(POLICY, spec, plan, META)


def test_registered_policy_binds_the_unchanged_project_baseline(assembly):
    from zf.runtime.software_program_proposal import freeze_software_program
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    from zf.runtime.workflow_registered_controller import controller_catalog
    from tests.test_software_program_pipeline import SOURCE

    _, state, request, body, _ = assembly
    parameters = body["short_flow_spec"]["parameters"]
    controllers = controller_catalog()
    controllers[parameters["controller_id"]]["product_milestone_policy"] = POLICY
    result = {**body, "returned_program": {"source": SOURCE}}
    catalog = {"registered_controllers": controllers, "effective_policy_digest": "fixture"}
    def freeze():
        return freeze_software_program(state, result, request=request, parameters=parameters, catalog=catalog)
    assert hydrate_sidecar_ref(state, freeze()).payload["product_milestone_policy"] == POLICY
    catalog["run_program"] = {"product_milestone_policy": {"minimum_milestones": 1}}
    with pytest.raises(ValueError, match="conflicts"):
        freeze()


def test_approved_software_policy_and_preflight_survive_config_change(assembly, monkeypatch):
    from zf.runtime.plan_candidate_preflight import evaluate_plan_candidate_preflight
    from zf.runtime.plan_artifact_package import admit_plan_artifact_package_for_payload, PlanArtifactPackageError
    base, _, _, _, writer = assembly
    docs = list(yaml.safe_load_all(base.read_text()))
    config = next(d["spec"] for d in docs if d.get("kind") == "ZfConfig") if "kind" in docs[0] else docs[0]
    config.setdefault("workflow", {})["product_milestone_policy"] = deepcopy(POLICY)
    base.write_text(yaml.safe_dump_all(docs, sort_keys=False))
    state, run, source, runtime, _ = submitted_software_program(assembly, monkeypatch)
    root = approved_policy(state, run)
    assert root["required_milestones"] == ["A", "B"] and root["retry_reader_execution_once"] is True
    assert root["program_ref"] == source.payload["software_program_ref"]
    assert not approved_policy(state, run + "-other")
    for kind in ("prd", "issue", "refactor"):
        flow = {"flow_kind": kind, "artifact_package": {"mode": "blocking"}}
        result = evaluate_plan_candidate_preflight(state_dir=state, project_root=base.parent, reports=[],
                    manifest={"workflow_run_id": run}, metadata=flow)
        assert any(e["code"] == "product_milestone_obligation" for e in result["errors"])
    with pytest.raises(PlanArtifactPackageError, match="blocking"):
        admit_plan_artifact_package_for_payload(state_dir=state, project_root=base.parent, event_writer=writer,
            events=runtime.event_log.read_all(), payload={}, workflow_run_id=run, flow_kind="prd",
            producer_stage_id="plan", goal_id="goal", metadata={"artifact_package": {"mode": "off"}})
