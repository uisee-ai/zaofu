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


@pytest.mark.parametrize("action,accepted", [
    ("Clicked a[download] twice.\nprobe [download] handover.csv", True),
    ("probe a[download] clicked [download] handover.csv", True),
    ("[download] handover.csv", True),
    ("点击 a[download] 并检查结果\n探测 [download] handover.csv", True),
    ("probe a[download] handover.csv", False),
    ("probe [download] handover.csv\nrepeat [download] handover.csv", False),
    ("probe [download] unexpected.csv\nrepeat [download] handover.csv", False),
    ("probe [download] unexpected.csv [download] handover.csv", False),
    ("probe [download] handover.csv\nrepeat [download]", False),
    ("[download] handover.csv extra", False),
    ("Clicked a[download] twice.", False),
])
def test_only_standalone_action_labels_count_as_boundary_evidence(tmp_path, action, accepted):
    policy = planned()
    check = policy["independent_checks"]["boundary_cases"][0]
    check.update(case_id="download", expected="handover.csv")

    def observe(checks):
        for row in checks["boundary_results"]:
            row["actual"] = "handover.csv" if row["case_id"] == "download" else "Lemon,Olive"

    submitted, operation, events = _case(tmp_path, "", plan=policy, observe=observe,
                                         actions=[action, "probe [html-order] Lemon,Olive"])
    for persist in (False, True):
        result = bind_product_acceptance_report(
            submitted, state_dir=tmp_path, operation=operation, source_event_id="report",
            events=events, persist=persist,
        )
        if accepted:
            assert not result.issues, result.issues
        else:
            assert result.issues and "[download]" in str(result.issues)
            assert "product_acceptance_report_ref" not in result.payload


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


@pytest.mark.parametrize("value", [
    "API_KEY=private-value", "shared_secret=0", "password=false",
    "OPENAI_API_KEY_IN_SANDBOX_ENV=real-value", "exported_secrets_leases_pending_approvals=0extra",
    "openai_api_key_in_sandbox_env=false, OTHER_TOKEN=private-value",
    "openai_api_key_in_sandbox_env='false'", "Bearer private-value", "sk-" + "A" * 26,
])
def test_new_plan_rejects_unpublishable_expectations_without_echoing_them(value):
    policy = planned()
    policy["independent_checks"]["boundary_cases"][0]["expected"] = value
    errors = preflight(policy, _task_map())
    assert errors and "json-order" in str(errors)
    assert value not in str(errors)


def test_safe_boundary_measurements_do_not_change_diagnostic_redaction():
    from zf.core.security.redaction import redact_text

    policy = planned()
    for case, metric in zip(policy["independent_checks"]["boundary_cases"], [
        "openai_api_key_in_sandbox_env=false", "exported_secrets_leases_pending_approvals=0",
    ], strict=True):
        case["expected"] = metric
        assert redact_text(metric) != metric
    assert not preflight(policy, _task_map())


def test_observation_must_fit_a_completed_action():
    policy = planned()
    policy["independent_checks"]["boundary_cases"][0]["expected"] = "x" * 1024
    assert "publishable" in str(preflight(policy, _task_map()))


def test_product_file_and_nested_report_keep_only_derived_measurements(tmp_path):
    import json

    from zf.runtime.work_record import _read_scoped

    path = tmp_path / "record.json"
    metric = "session_api_key_in_worker_env=false, exported_secrets_leases_pending_approvals=0"
    body = {"completed_actions": [f"[example] {metric}"], "report_draft": json.dumps({"actual": metric})}
    path.write_text(json.dumps(body))
    with pytest.raises(ValueError, match="sensitive"):
        _read_scoped(tmp_path, path, 16384)
    assert json.loads(_read_scoped(tmp_path, path, 16384, product_observations=True)) == body
    for secret in ("password=false", "api_key=0", "access_token=0", "real_token_value=private",
                   "session_api_key_in_worker_env=false-positive", "session_api_key_in_worker_env='true'"):
        path.write_text(json.dumps({**body, "completed_actions": [f"[example] {metric}, {secret}"]}))
        with pytest.raises(ValueError, match="sensitive"):
            _read_scoped(tmp_path, path, 16384, product_observations=True)
