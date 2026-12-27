"""A Plan with assigned Readers must be executable at Candidate freeze."""

import json
from pathlib import Path

import pytest
import yaml

from tests.test_plan_candidate_preflight import _product_acceptance_spec, _source_index, _task_map
from tests.test_product_acceptance_plan_replay import _admit
from zf.core.config.workflow_profiles import expand_prd_flow
from zf.runtime.candidate_reader_assignments import validate_plan_assignment_coverage
from zf.runtime.plan_artifact_package import PlanArtifactPackageError, admit_plan_artifact_package_for_payload
from zf.runtime.plan_candidate_preflight import evaluate_plan_candidate_preflight
from zf.runtime.task_map_mechanical_gate import should_skip_post_verify_discovery


def _suite():
    return {"id": "frozen-suite", "command": "python -m unittest discover -s tests -v",
            "owner": "candidate_verify", "tier": "e2e", "acceptance_ids": []}


def _readers(task_id="TASK-1", journey="journey-cli"):
    return [{"role_instance": "verify-lane-0", "journey_ids": [journey],
             "acceptance": [{"task_id": task_id, "acceptance_id": "AC-1"}]}]


def _preflight(tmp_path, task_map, **metadata):
    spec = {**_product_acceptance_spec(), "candidate_reader_assignments": _readers()}
    return evaluate_plan_candidate_preflight(
        state_dir=tmp_path / "state", project_root=tmp_path,
        metadata={"flow_kind": "prd", **metadata},
        manifest={"stage_id": "prd-plan", "workflow_run_id": "cli", "trigger_payload": {"flow_kind": "prd", "prd_ref": "docs/requirement.md"}},
        reports=[{"report": {"task_map": task_map, "source_index": _source_index(),
                             "plan_md": "# CLI plan", "plan_ports": [
                                 {"logical_name": "product_acceptance_spec", "body": spec}]}}],
    )["errors"]


def test_preflight_points_oa_to_the_unbound_candidate_command(tmp_path):
    task_map = _task_map()
    suite = _suite()
    task_map["tasks"][0]["validation"]["commands"].append(suite)
    errors = _preflight(tmp_path, task_map)
    assert any("TASK-1" in e["message"] and "frozen-suite" in e["message"]
               and "acceptance_ids" in e["message"] for e in errors), errors
    assert suite["acceptance_ids"] == []
    suite["acceptance_ids"] = ["AC-1"]
    task_map["tasks"][0]["acceptance_criteria"][0]["verification_command_ids"].append("frozen-suite")
    assert not _preflight(tmp_path, task_map)


def test_package_cannot_bypass_the_reader_command_preflight(tmp_path):
    service, payload, kwargs, _ = _admit(tmp_path)
    path = service.state_dir / payload["task_map_ref"]
    task_map = json.loads(path.read_text())
    task_map["tasks"][0]["validation"] = {"commands": [_suite()]}
    path.write_text(json.dumps(task_map))
    spec = payload["plan_ports"][0]["body"]
    spec["candidate_reader_assignments"] = _readers("TASK-ASSEMBLY", "journey-create")
    before = service.writer.event_log.read_all()
    with pytest.raises(PlanArtifactPackageError, match="frozen-suite"):
        admit_plan_artifact_package_for_payload(events=[], **kwargs)
    assert [e.type for e in service.writer.event_log.read_all()[len(before):]] == [
        "plan.artifact_package.rejected"
    ]


def test_scoped_commands_match_frozen_bindings_and_command_tiers():
    task_map = _task_map()
    task = task_map["tasks"][0]
    suite = _suite()
    task["validation"]["commands"].append(suite)
    spec = {"candidate_reader_assignments": _readers()}
    validate_plan_assignment_coverage({}, task_map)
    suite["acceptance_ids"] = ["unknown"]
    with pytest.raises(ValueError, match="frozen-suite"):
        validate_plan_assignment_coverage(spec, task_map)
    suite["acceptance_ids"] = []
    task["acceptance_criteria"][0]["verification_command_ids"].append("frozen-suite")
    validate_plan_assignment_coverage(spec, task_map)
    task["validation"]["commands"].append({**suite, "id": "same-suite"})
    validate_plan_assignment_coverage(spec, task_map)
    task["validation"]["commands"][-1]["tier"] = "runtime"
    with pytest.raises(ValueError, match="same-suite"):
        validate_plan_assignment_coverage(spec, task_map)


@pytest.mark.parametrize("surface", ["library", "backend_library"])
def test_blocking_prd_keeps_report_owner_for_library_readers(tmp_path, surface):
    flow, _ = yaml.safe_load_all((Path(__file__).parents[1] / "zf-prd-v5.2.yaml").read_text())
    expanded = expand_prd_flow({**flow["spec"], "changeSurface": surface})
    metadata = expanded["metadata"]
    assert metadata["post_verify_discovery"] == "product_completeness"
    assert metadata["task_pipeline"]["candidate"]["verify_width"] == 1
    stage = next(s for s in expanded["stages"] if s["id"] == "prd-post-verify-discovery")
    assert stage["trigger"] == "flow.discovery.requested"
    assert stage["roles"] == ["product-acceptance"]
    assert stage["roles"][0] == metadata["product_acceptance"]["independent_role"]
    assert not should_skip_post_verify_discovery(
        state_dir=tmp_path / "state", project_root=tmp_path, metadata=metadata, payload={},
    )


def test_explicitly_disabled_aggregation_rejects_scoped_blocking_plan(tmp_path):
    errors = _preflight(tmp_path, _task_map(), post_verify_discovery="",
                        product_acceptance={"mode": "blocking"})
    assert any("product_completeness" in e["message"] for e in errors), errors
