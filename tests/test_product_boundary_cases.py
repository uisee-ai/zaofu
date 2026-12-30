"""Boundary probes must cover the approved task map and match the frozen Reader work record."""

from pathlib import Path

import pytest

from tests.test_plan_candidate_preflight import _task_map
from tests.test_product_acceptance_agent import _case, spec
from zf.core.config.loader import load_config
from zf.runtime.plan_candidate_preflight import _product_acceptance_spec_errors
from zf.runtime.product_acceptance import bind_product_acceptance_report
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def planned():
    value = spec()
    value["independent_checks"]["boundary_cases"] = [
        {"case_id": name, "input": "older=.123001Z, newer=.123999Z, same severity",
         "expected": "Lemon,Olive", "acceptance_refs": [{"task_id": "TASK-1", "acceptance_id": "AC-1"}]}
        for name in ["json-order", "html-order"]
    ]
    return value


def preflight(value, task_map):
    config = load_config(Path(__file__).parents[1] / "zf-prd-v5.2.yaml")
    return _product_acceptance_spec_errors(value, task_map=task_map, manifest={}, flow_kind="prd",
                                           flow_metadata=config.workflow.flow_metadata)


def test_new_production_plan_requires_all_mandatory_task_criteria():
    task_map = _task_map()
    assert not preflight(planned(), task_map)
    assert preflight(spec(), task_map)
    criteria = task_map["tasks"][0]["acceptance_criteria"]
    criteria.append({**criteria[0], "id": "AC-ORDER"})
    assert "AC-ORDER" in str(preflight(planned(), task_map))
    criteria[-1]["mandatory"] = False
    assert not preflight(planned(), task_map)


@pytest.mark.parametrize("fault", ["duplicate", "missing", "foreign", "empty", "repeated", "blank"])
def test_invalid_plan_cases_fail_preflight(fault):
    value = planned()
    rows = value["independent_checks"]["boundary_cases"]
    if fault == "duplicate":
        rows[1]["case_id"] = rows[0]["case_id"]
    elif fault == "missing":
        rows[0].pop("input")
    elif fault == "foreign":
        rows[0]["acceptance_refs"][0]["task_id"] = "OTHER"
    elif fault == "empty":
        rows.clear()
    elif fault == "repeated":
        rows[0]["acceptance_refs"] *= 2
    else:
        rows[0]["expected"] = " "
    assert preflight(value, _task_map())


@pytest.mark.parametrize("fault", ["", "missing", "duplicate", "unknown", "html-order", "json-order",
                                   "empty", "unpublished", "extra", "conflict", "unrelated"])
def test_boundary_observations_are_bound_to_current_candidate(tmp_path, fault):
    def observe(checks):
        rows = checks.get("boundary_results", [])
        assert rows == [{"case_id": key, "actual": ""} for key in ["json-order", "html-order"]]
        for row in rows:
            row["actual"] = "Olive,Lemon" if fault == row["case_id"] else "Lemon,Olive"
        if fault == "missing":
            checks.pop("boundary_results")
        elif fault == "duplicate":
            rows[1] = rows[0]
        elif fault == "unknown":
            rows[0]["case_id"] = "other"
        elif fault == "empty":
            rows.clear()
        elif fault == "extra":
            rows.append({"case_id": "extra", "actual": "OK"})

    actions = ["node probe [json-order] Lemon,Olive", "read page [html-order] Lemon,Olive"]
    if fault == "conflict":
        actions.append("second read [json-order] Olive,Lemon")
    elif fault == "unrelated":
        actions[1] = "expected Lemon,Olive but observed [html-order] Olive,Lemon"
    if fault in ("json-order", "html-order"):
        actions = [s.replace("Lemon,Olive", "Olive,Lemon") if f"[{fault}]" in s else s for s in actions]
    submitted, operation, events = _case(tmp_path, "", plan=planned(), observe=observe,
                                         actions=actions[:1] if fault == "unpublished" else actions)
    args = dict(state_dir=tmp_path, operation=operation, source_event_id="report", events=events)
    for persist in [False, True]:
        result = bind_product_acceptance_report(submitted, persist=persist, **args)
        assert bool(result.issues) == bool(fault), result.issues
    if fault:
        assert "product_acceptance_report_ref" not in result.payload
    else:
        saved = hydrate_sidecar_ref(tmp_path, {"ref": result.payload["product_acceptance_report_ref"],
                                    "sha256": result.payload["product_acceptance_report_digest"]}).payload
        assert len(saved["independent_checks"]["boundary_results"]) == 2
        assert not bind_product_acceptance_report(result, **args).issues


def test_production_package_admission_enforces_task_boundaries(tmp_path):
    from tests.test_product_acceptance_plan_replay import _admit
    from zf.runtime.plan_artifact_package import PlanArtifactPackageError, admit_plan_artifact_package_for_payload

    service, payload, kwargs, _ = _admit(tmp_path)
    kwargs["metadata"]["product_acceptance"] = load_config(
        Path(__file__).parents[1] / "zf-prd-v5.2.yaml"
    ).workflow.flow_metadata["product_acceptance"]
    checks = planned()["independent_checks"]
    payload["plan_ports"][0]["body"]["independent_checks"] = checks
    with pytest.raises(PlanArtifactPackageError, match="unknown or duplicate"):
        admit_plan_artifact_package_for_payload(events=[], **kwargs)
    for case in checks["boundary_cases"]:
        case["acceptance_refs"][0]["task_id"] = "TASK-ASSEMBLY"
    assert admit_plan_artifact_package_for_payload(events=[], **kwargs)["plan_artifact_package_digest"]
    checks.pop("boundary_cases")
    with pytest.raises(PlanArtifactPackageError, match="boundary_cases"):
        admit_plan_artifact_package_for_payload(events=[], **kwargs)
