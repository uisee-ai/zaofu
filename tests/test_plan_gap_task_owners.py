from copy import deepcopy
from dataclasses import replace

import pytest

from tests.test_plan_package_matrix_admission import case, _admit, _ready, _rejections
from zf.core.events import ZfEvent
from zf.runtime.module_gap_plan import build_gap_task_map_amend
from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_scoped_plan_inputs import task_input_paths


def _successor(case, *, discovery=False, fault=""):
    original = case.body["tasks"][0]
    original["source_ref"] = "requirement.md"
    case.ports[1]["body"]["acceptance"][0]["statement"] = "Historical TASK-1 behavior"
    case.ports[2]["body"].setdefault("tests", []).append({
        "test_id": "recorded-test", "commands": ["test-command"], "task_id": "TASK-1",
    })
    for name in ("execution_spec", "task_execution_input"):
        case.ports.append({"logical_name": name, "artifact_kind": name,
                           "body": {"schema_version": "task-scoped-plan-input.v1", "shared": {"units": "bytes"},
                                    "tasks": [{"task_id": t["task_id"], "body": {"identity_example": t["task_id"]}}
                                              for t in case.body["tasks"]]}})
        case.body["required_plan_ports"].append(name)
    admitted = _admit(case, _ready(case))
    assert admitted is not None, _rejections(case)
    prior = hydrate_plan_artifact_package(case.state, {"ref": admitted.payload["plan_artifact_package_ref"],
                                                       "sha256": admitted.payload["plan_artifact_package_digest"]})
    ports = {p["logical_name"]: p for p in prior["produced"] + prior["inherited"]}
    parent_ref = ports["task_map"]["ref"]
    gap = {**deepcopy(original), "task_id": "TASK-REPAIR", "supersedes_task_ids": ["TASK-1"], "base_commit": "a"*40}
    if discovery:
        gap.update(claim_paths=original["allowed_paths"], source_refs=["requirement.md", "git:" + "a"*40],
                   acceptance=["Exercise the repaired command."], verify_commands=["pytest -q tests/test_command.py"])
        gap["acceptance_criteria"][0]["statement"] = "Exercise the repaired command."
        source = case.runtime.event_writer.append(ZfEvent(type="flow.gap_plan.ready", actor="zf-cli",
            origin="kernel", correlation_id="matrix-run", payload={
                "workflow_run_id": "other" if fault == "run" else "matrix-run", "flow_kind": "prd",
                "task_map_generation": prior["task_map_generation"], "task_map_ref": parent_ref,
                "source_commit": "a"*40, "gap_tasks": [gap], "supersedes_task_ids": ["TASK-1"],
                "source": "flow_discovery_bridge",
            }))
        new = build_gap_task_map_amend(case.body, gap_tasks=[gap], supersedes_task_map_ref=parent_ref,
                                       successor_base_commit="a"*40)
        assert new["tasks"][-1]["payload"]["supersedes_task_ids"] == ["TASK-1"]
        if fault == "body":
            new["tasks"][-1]["title"] = "Unapproved scope"
        evt = _ready(case, body=new, ports=[], revision="discovery")
        return replace(evt, payload={**evt.payload, "source_commit": "a"*40, "resume_scope": "gap_tasks_only",
            "task_ids": [] if fault == "scope" else ["TASK-REPAIR"], "gap_task_ids": ["TASK-REPAIR"], "amend_of": parent_ref,
            "supersedes_task_map_generation": prior["task_map_generation"], "superseded_task_ids": ["TASK-1"],
            "source_event_id": "missing" if fault == "source" else source.id,
            "source": "gap_plan_bridge", "gap_event_type": source.type}), ports
    new = build_gap_task_map_amend(case.body, gap_tasks=[gap], supersedes_task_map_ref=parent_ref,
                                   successor_base_commit="a"*40, preserve_task_rows=True)
    evt = _ready(case, body=new, ports=[], revision="repair")
    return replace(evt, payload={**evt.payload, "source_commit": "a"*40, "resume_scope": "gap_tasks_only",
        "task_ids": ["TASK-REPAIR"], "gap_task_ids": ["TASK-REPAIR"], "amend_of": parent_ref,
        "supersedes_task_map_generation": prior["task_map_generation"],
        "rework_summary": {"preserve_task_rows": True, "gap_tasks": [gap], "supersedes_task_ids": ["TASK-1"]}}), ports


def test_exact_gap_rebinds_current_owner_and_preserves_source_and_predecessor(case):
    evt, parents = _successor(case)
    admitted = _admit(case, evt)
    assert admitted is not None, _rejections(case)
    descriptor = {"ref": admitted.payload["plan_artifact_package_ref"], "sha256": admitted.payload["plan_artifact_package_digest"]}
    new = hydrate_plan_artifact_package(case.state, descriptor)
    ports = {p["logical_name"]: p for p in new["produced"] + new["inherited"]}
    for name, collection, key in [("acceptance_matrix", "acceptance", "task_id"), ("capability_matrix", "capabilities", "task_ids"),
                                  ("test_matrix", "tests", "task_id"), ("execution_spec", "tasks", "task_id"),
                                  ("task_execution_input", "tasks", "task_id")]:
        port = ports[name]
        old = hydrate_sidecar_ref(case.state, parents[name]).payload
        assert port["sha256"] != parents[name]["sha256"]
        body = hydrate_sidecar_ref(case.state, port).payload
        assert body[collection][-1][key] == (["TASK-REPAIR"] if key == "task_ids" else "TASK-REPAIR")
        assert old[collection][-1][key] == (["TASK-1"] if key == "task_ids" else "TASK-1")
        if name in {"execution_spec", "task_execution_input"}:
            assert task_input_paths(body, task_id="TASK-REPAIR") == ["$.shared", "$.tasks[0]"]
            assert body["tasks"][0]["body"]["identity_example"] == "TASK-1"
    assert hydrate_sidecar_ref(case.state, ports["acceptance_matrix"]).payload["acceptance"][0]["statement"] == "Historical TASK-1 behavior"
    assert _admit(case, evt).payload["plan_artifact_package_digest"] == descriptor["sha256"]


@pytest.mark.parametrize("discovery", [False, True])
def test_replacement_rebinds_candidate_reader_without_changing_frozen_contract(case, discovery):
    from tests.test_product_acceptance import _spec

    other = deepcopy(case.body["tasks"][0])
    other.update(task_id="TASK-2", title="Second command", allowed_paths=["src/second.py"])
    other["validation"]["commands"][0].update(id="test-2", command="pytest -q tests/test_second.py", acceptance_ids=["AC-2"])
    other["acceptance_criteria"][0].update(id="AC-2", verification_command_ids=["test-2"])
    case.body["tasks"].append(other)
    case.ports[0]["body"]["capabilities"].append({"id": "CAP-2", "task_ids": ["TASK-2"], "acceptance_ids": ["AC-2"]})
    case.ports[1]["body"]["acceptance"].append({"id": "AC-2", "capability_id": "CAP-2", "task_id": "TASK-2",
                                               "verification_command_ids": ["test-2"]})
    case.ports[2]["body"]["commands"].append(other["validation"]["commands"][0])
    spec = _spec()
    spec["assembly_owner"] = "TASK-1"
    spec["entrypoints"][0]["owner"] = "TASK-1"
    spec["user_journeys"][0]["assertions"][0]["statement"] = "Preserve literal TASK-1."
    spec["integration_checks"] = [{"check_id": "connected", "task_ids": ["TASK-2", "TASK-1"], "assertion": "TASK-1 output"}]
    spec["candidate_reader_assignments"] = [{
        "role_instance": "verify-lane-0", "integration_check_ids": ["connected"],
        "acceptance": [{"task_id": "TASK-1", "acceptance_id": "AC-1"}, {"task_id": "TASK-2", "acceptance_id": "AC-2"}],
        "journey_ids": ["journey-create"], "plan_reads": {"real_e2e_matrix": ["$.scenarios[0]"]},
    }]
    spec["task_input_policy"] = {
        "schema_version": "task-input-policy.v1",
        "shared_paths": [f"$.{key}" for key in spec if key != "user_journeys"],
        "tasks": [{"task_id": "TASK-1", "paths": ["$.user_journeys[0]"]}],
    }
    case.ports.append({"logical_name": "product_acceptance_spec", "body": spec})
    case.ports.append({"logical_name": "real_e2e_matrix", "body": {"schema_version": "real-e2e-matrix.v1",
        "scenarios": [{"task_id": "TASK-1", "expected": "TASK-1 output"}]}})
    evt, parents = _successor(case, discovery=discovery)
    parent = parents["product_acceptance_spec"]
    before = hydrate_sidecar_ref(case.state, parent).payload
    admitted = _admit(case, evt)
    assert admitted is not None, _rejections(case)
    package = hydrate_plan_artifact_package(case.state, {"ref": admitted.payload["plan_artifact_package_ref"],
                                                         "sha256": admitted.payload["plan_artifact_package_digest"]})
    port = next(p for p in package["produced"] if p["logical_name"] == "product_acceptance_spec")
    after = hydrate_sidecar_ref(case.state, port).payload
    expected = deepcopy(before)
    expected["assembly_owner"] = expected["entrypoints"][0]["owner"] = "TASK-REPAIR"
    expected["candidate_reader_assignments"][0]["acceptance"][0]["task_id"] = "TASK-REPAIR"
    expected["integration_checks"][0]["task_ids"] = ["TASK-2", "TASK-REPAIR"]
    expected["task_input_policy"]["tasks"].append({"task_id": "TASK-REPAIR", "paths": ["$.user_journeys[0]"]})
    expected.update(plan_revision=package["plan_revision"], task_map_generation=package["task_map_generation"])
    assert after == expected
    scenario_port = next(p for p in package["produced"] if p["logical_name"] == "real_e2e_matrix")
    assert hydrate_sidecar_ref(case.state, scenario_port).payload["scenarios"] == [
        {"task_id": "TASK-REPAIR", "expected": "TASK-1 output"}]
    assert (port["rebound_from_ref"], port["rebound_from_digest"]) == (parent["ref"], parent["sha256"])
    assert hydrate_sidecar_ref(case.state, parent).payload == before
    assert _admit(case, evt).payload["plan_artifact_package_digest"] == admitted.payload["plan_artifact_package_digest"]


@pytest.mark.parametrize("fault", ["changed_contract", "changed_parent"])
def test_changed_contract_or_parent_cannot_inherit_owner_bindings(case, fault):
    evt, _ = _successor(case)
    if fault == "changed_contract":
        evt.payload["rework_summary"]["gap_tasks"][0]["acceptance_criteria"][0]["statement"] = "Changed."
    else:
        evt.payload["amend_of"] = "different-parent.json"
    assert _admit(case, evt) is None
    assert _rejections(case)


@pytest.mark.parametrize("fault", ["run", "source", "body", "scope"])
def test_discovery_owner_binding_requires_exact_kernel_gap_and_rebuilt_map(case, fault):
    evt, _ = _successor(case, discovery=True, fault=fault)
    assert _admit(case, evt) is None
    assert "replacement" in _rejections(case)[-1].payload["reason"]


@pytest.mark.parametrize("discovery", [False, True])
def test_replacement_rebinds_independent_probes_and_preserves_original_package(case, discovery):
    from tests.test_product_boundary_cases import planned

    case.runtime.config.workflow.flow_metadata["product_acceptance"] = {
        "independent_role": "product-reader", "boundary_cases_required": True,
    }
    spec = planned()
    spec["assembly_owner"] = spec["entrypoints"][0]["owner"] = "TASK-1"
    spec["independent_checks"]["boundary_cases"][0]["input"] = "Retain the literal TASK-1"
    case.ports.append({"logical_name": "product_acceptance_spec", "body": spec})
    event, parents = _successor(case, discovery=discovery)
    parent = parents["product_acceptance_spec"]
    before = hydrate_sidecar_ref(case.state, parent).payload
    admitted = _admit(case, event)
    assert admitted is not None, _rejections(case)
    package = hydrate_plan_artifact_package(case.state, {"ref": admitted.payload["plan_artifact_package_ref"],
                                                         "sha256": admitted.payload["plan_artifact_package_digest"]})
    port = next(p for p in package["produced"] if p["logical_name"] == "product_acceptance_spec")
    checks = deepcopy(before["independent_checks"])
    for probe in checks["boundary_cases"]:
        probe["acceptance_refs"][0]["task_id"] = "TASK-REPAIR"
    assert hydrate_sidecar_ref(case.state, port).payload["independent_checks"] == checks
    assert hydrate_sidecar_ref(case.state, parent).payload == before
    assert _admit(case, event).payload["plan_artifact_package_digest"] == admitted.payload["plan_artifact_package_digest"]
