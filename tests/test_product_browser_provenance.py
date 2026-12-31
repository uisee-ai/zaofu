"""The protected Verify probe cannot double as an independent Reader session."""

import hashlib
from copy import deepcopy

import pytest

from tests.test_product_acceptance_agent import _case, spec
from tests.test_product_acceptance_plan_replay import _admit
from zf.core.config.product_acceptance_agent import PRODUCT_AGENT
from zf.runtime.plan_artifact_package import PlanArtifactPackageError, admit_plan_artifact_package_for_payload
from zf.runtime.plan_candidate_preflight import _product_acceptance_spec_errors
from zf.runtime.product_acceptance import bind_product_acceptance_report
from zf.runtime.product_preview import preview_guidance
from zf.runtime.sidecar_refs import hydrate_sidecar_ref

URL = "http://127.0.0.1:19748/attention"


def _web_plan():
    plan = spec()
    plan["entrypoints"][0].update(start_owner="container_check", start_command="node qa/screen.cjs")
    plan["independent_checks"].update(browser_url=URL, resource_scope="process")
    return plan


@pytest.mark.parametrize("declared", ["", URL])
def test_protected_probe_ownership_stops_before_plan_approval(tmp_path, declared):
    service, payload, kwargs, _ = _admit(tmp_path)
    kwargs["metadata"]["product_acceptance"] = {"independent_role": PRODUCT_AGENT}
    body = payload["plan_ports"][0]["body"]
    plan = _web_plan()
    entry = plan["entrypoints"][0]
    if declared:
        entry["browser_url"] = declared
    body.update(entrypoints=[entry], independent_checks=plan["independent_checks"])

    def preflight():
        return _product_acceptance_spec_errors(
            body, task_map={}, manifest={"workflow_run_id": kwargs["workflow_run_id"]},
            flow_kind="prd", flow_metadata=kwargs["metadata"], state_dir=service.state_dir,
        )

    errors = preflight()
    assert errors and "start_owner" in errors[0]["message"]
    with pytest.raises(PlanArtifactPackageError, match="start_owner"):
        admit_plan_artifact_package_for_payload(events=[], **kwargs)
    lines = "\n".join(preview_guidance(body))
    assert "verdict=blocked" in lines and "product_preview.py" not in lines
    entry.update(start_owner="external_qa", browser_url=URL, start_command="npm run dev")
    assert not preflight()
    assert admit_plan_artifact_package_for_payload(events=[], **kwargs)["plan_artifact_package_digest"]
    assert "product_preview.py" in "\n".join(preview_guidance(body))


def test_stale_container_owned_plan_cannot_pass_independent_acceptance(tmp_path):
    result, operation, events = _case(
        tmp_path, "", plan=_web_plan(), observe=lambda checks: checks["browser"].update(url=URL),
    )
    bound = bind_product_acceptance_report(result, state_dir=tmp_path, operation=operation,
                                           source_event_id="report", events=events)
    assert bound.issues and "start_owner" in bound.issues[-1]["message"]


def test_independent_p95_is_bound_to_current_reader_not_shared_probe(tmp_path):
    plan = _web_plan()
    plan["entrypoints"][0].update(start_owner="external_qa", browser_url=URL, start_command="npm run dev")

    def observe(checks):
        checks["browser"]["url"] = URL
        checks["performance"]["samples_ms"] = [89, 57.54, 43.34]

    result, operation, events = _case(tmp_path, "", plan=plan, observe=observe)
    output = tmp_path / "verify-output.txt"
    output.write_text('{"sample":[85.7,54.58,74.1],"p95":85.7}')

    previous = {"ref": output.name, "sha256": hashlib.sha256(output.read_bytes()).hexdigest()}
    current = {k: events[-1].payload["work_record_ref"][k] for k in ("ref", "sha256")}
    result.payload["e2e_refs"] = [current, previous]
    result.payload["evidence_refs"] = [previous]
    args = dict(state_dir=tmp_path, operation=operation, source_event_id="report", events=events)
    assert not bind_product_acceptance_report(result, persist=False, **args).issues
    bound = bind_product_acceptance_report(result, **args)
    assert not bound.issues
    assert bound.payload["e2e_refs"] == [current]
    assert previous in bound.payload["evidence_refs"]
    report = hydrate_sidecar_ref(tmp_path, {"ref": bound.payload["product_acceptance_report_ref"],
                                             "sha256": bound.payload["product_acceptance_report_digest"]}).payload
    assert report["independent_checks"]["p95_ms"] == 89
    assert report["measurement_source"]["work_record_ref"] == current
    assert report["measurement_source"]["attempt_id"] == operation["active_attempt_id"]
    assert report["measurement_source"]["authorizes_execution"] is False
    replay = bind_product_acceptance_report(bound, **args)
    assert replay.payload == bound.payload
    result.payload["product_acceptance_report"]["measurement_source"] = {"work_record_ref": previous}
    forged = bind_product_acceptance_report(result, persist=False, **args)
    assert forged.issues and "measurement_source" in forged.issues[0]["message"]


def test_container_route_cannot_be_relabelled_as_an_independent_preview(tmp_path):
    from tests.test_plan_container_coverage import BROWSER, LOCAL, _plan, _preflight
    from tests.test_plan_candidate_preflight import _product_acceptance_spec

    harness = _plan(tmp_path)
    harness.config.runtime.host_verification.commands.append(LOCAL)
    body = _product_acceptance_spec()
    entry = body["entrypoints"][0]
    entry.update(start_command=BROWSER, start_owner="external_qa", browser_url=URL)
    body["independent_checks"] = {"entrypoint_id": entry["entrypoint_id"], "browser_url": URL}
    harness.reports[0]["report"]["plan_ports"] = [{"logical_name": "product_acceptance_spec", "body": body}]
    preflight = _preflight(harness)
    assert [e["code"] for e in preflight["errors"]] == ["independent_preview_scope_conflict"]
    entry["start_command"] = "npm run dev"
    assert _preflight(harness)["status"] == "passed"


def test_signed_container_route_is_checked_during_package_admission(tmp_path):
    from zf.core.events import ZfEvent
    from zf.runtime.call_result_envelope import write_immutable_json_sidecar

    service, payload, kwargs, _ = _admit(tmp_path)
    kwargs["metadata"]["product_acceptance"] = {"independent_role": PRODUCT_AGENT}
    plan = _web_plan()
    entry = plan["entrypoints"][0]
    entry.update(start_owner="external_qa", browser_url=URL)
    payload["plan_ports"][0]["body"].update(entrypoints=[entry], independent_checks=plan["independent_checks"])
    snapshot = write_immutable_json_sidecar(
        service.state_dir, {"schema_version": "effective-config-snapshot.v1", "config": {"runtime": {
            "execution_preflight": {"container_commands": [entry["start_command"]]},
        }}}, root="fixtures/config", kind="effective_config_snapshot",
        schema_version="effective-config-snapshot.v1", created_by="test",
    )
    event = ZfEvent(type="workflow.invoke.accepted", origin="kernel", payload={
        "workflow_run_id": kwargs["workflow_run_id"], "effective_config_ref": snapshot,
        "effective_config_digest": snapshot["sha256"],
    })
    with pytest.raises(PlanArtifactPackageError, match="start_owner"):
        admit_plan_artifact_package_for_payload(events=[event], **kwargs)
    entry.update(start_command="npm run dev", browser_url="http://127.0.0.1:19749/attention")
    with pytest.raises(PlanArtifactPackageError, match="browser_url"):
        admit_plan_artifact_package_for_payload(events=[event], **kwargs)
    entry["browser_url"] = URL
    assert admit_plan_artifact_package_for_payload(events=[event], **kwargs)["plan_artifact_package_digest"]


def test_other_journey_evidence_is_preserved_separately_from_current_measurements(tmp_path):
    plan = spec()
    other = deepcopy(plan["user_journeys"][0])
    other["journey_id"] = "other"
    plan["user_journeys"].append(other)
    result, operation, events = _case(tmp_path, "", plan=plan)
    report = result.payload["product_acceptance_report"]
    other_result = deepcopy(report["journey_results"][0])
    extra = {"ref": "artifacts/e2e/other.json", "sha256": "d" * 64}
    other_result.update(journey_id="other", evidence_refs=[extra])
    report["journey_results"].append(other_result)
    result.payload["e2e_refs"] = [extra]
    bound = bind_product_acceptance_report(result, state_dir=tmp_path, operation=operation,
                                           source_event_id="report", events=events)
    assert not bound.issues
    assert extra in bound.payload["e2e_refs"]


@pytest.mark.parametrize("host", [
    "localhost", "LOCALHOST.", "qa.localhost", "%6cocalhost", "127.0.0.2", "127.1", "2130706433",
    "0x7f000001", "１２７。０。０。２", "ｌｏｃａｌｈｏｓｔ", "[0:0:0:0:0:0:0:1]", "[::ffff:127.0.0.1]",
])
def test_protected_local_alias_cannot_bypass_preview_preflight(tmp_path, host):
    from tests.test_plan_container_coverage import LOCAL, _plan, _preflight
    from tests.test_plan_candidate_preflight import _product_acceptance_spec
    from zf.runtime.product_preview import preview_endpoint

    harness = _plan(tmp_path)
    harness.config.runtime.host_verification.commands.append(LOCAL)
    body = _product_acceptance_spec()
    entry = body["entrypoints"][0]
    url = f"http://{host}:19748/attention"
    entry.update(start_owner="external_qa", browser_url=url)
    body["independent_checks"] = {
        "entrypoint_id": entry["entrypoint_id"], "browser_url": url, "resource_scope": "process",
    }
    harness.reports[0]["report"]["plan_ports"] = [{"logical_name": "product_acceptance_spec", "body": body}]
    assert preview_endpoint(body) is None
    assert [e["code"] for e in _preflight(harness)["errors"]] == ["independent_preview_scope_conflict"]


@pytest.mark.parametrize("host", ["qa.example.org", "localhost.qa.example.org", "192.0.2.8", "[2001:db8::1]"])
def test_protected_external_preview_remains_compatible_without_local_probe(host):
    from zf.runtime.product_preview import preview_endpoint, preview_scope_conflict

    plan = _web_plan()
    url = f"https://{host}/preview"
    plan["independent_checks"]["browser_url"] = url
    plan["entrypoints"][0].update(start_owner="external_qa", browser_url=url, start_command="npm run dev")
    assert not preview_scope_conflict(plan, container_commands=["node qa/screen.cjs"])
    assert preview_endpoint(plan) is None
