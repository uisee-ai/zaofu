"""Bounded reader admission and the single full-product discovery handoff."""
from pathlib import Path

import pytest

from tests import test_product_acceptance as product
from tests.test_scoped_candidate_verify import _discovery_operation, _discovery_result
from zf.core.events.model import ZfEvent
from zf.runtime.call_result_envelope import canonical_json_sha256
from zf.runtime.candidate_reader_assignments import candidate_acceptance_id
from zf.runtime.flow_discovery_context import build_flow_discovery_context
from zf.runtime.product_acceptance import bind_product_acceptance_report
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


@pytest.fixture
def plan(tmp_path, monkeypatch):
    spec = product._spec()
    spec["candidate_reader_assignments"] = [
        {"role_instance": "behavior", "acceptance": [{"task_id": "T1", "acceptance_id": "AC-1"}],
         "journey_ids": ["journey-create"]},
        {"role_instance": "boundary", "acceptance": [{"task_id": "T1", "acceptance_id": "AC-1"}],
         "journey_ids": []},
    ]
    monkeypatch.setattr(product, "_spec", lambda **_: spec)
    package, descriptor = product._package(tmp_path)
    return spec, package, descriptor


def _event(kind, **payload):
    return ZfEvent(type=kind, origin="kernel", payload={"workflow_run_id": product.RUN_ID, **payload})


def _reader(plan, role, freeze_id):
    spec, package, descriptor = plan
    ac = candidate_acceptance_id("T1", "AC-1")
    journeys = next(row["journey_ids"] for row in spec["candidate_reader_assignments"]
                    if row["role_instance"] == role)
    scope = {"role_instance": role, "acceptance_ids": [ac], "journey_ids": journeys,
             "target_commit": product.TARGET, "candidate_event_id": freeze_id,
             "plan_artifact_package_digest": package["sha256"],
             "assignments_digest": canonical_json_sha256(spec["candidate_reader_assignments"])}
    op = {"output_profile_id": "candidate-verify", "candidate_reader_scope": scope, "role_instance": role}
    candidate = product._adapted(product._report(descriptor))
    candidate.payload.update(plan_artifact_package_ref=package["ref"], plan_artifact_package_digest=package["sha256"],
                             role_instance=role, fanout_id="readers", requirement_results=[
                                 {"acceptance_id": ac, "status": "passed", "evidence_refs": ["probe"]}])
    if not journeys:
        candidate.payload.pop("product_acceptance_report")
    return candidate, op


@pytest.mark.parametrize("fault,detail", [
    ("missing_ac", "exactly"), ("unverified", "passing evidence"),
    ("extra_journey", "unknown journey"), ("missing_assertion", "mandatory assertions"),
    ("wrong_actor", "owner"), ("forged_full_ref", "full-product"), ("wrong_sha", "frozen target"),
])
def test_reader_scoped_admission_rejects_wrong_scope_or_unverified_results(tmp_path, plan, fault, detail):
    result, op = _reader(plan, "behavior", "freeze")
    if fault == "missing_ac":
        result.payload["requirement_results"].clear()
    elif fault == "unverified":
        result.payload["requirement_results"][0]["status"] = "not_applicable"
    elif fault == "extra_journey":
        result.payload["product_acceptance_report"]["journey_results"].append({"journey_id":"other","status":"passed"})
    elif fault == "missing_assertion":
        result.payload["product_acceptance_report"]["journey_results"][0]["assertion_results"].pop()
    elif fault == "wrong_actor":
        op["role_instance"] = "other"
    elif fault == "forged_full_ref":
        result.payload["product_acceptance_report_ref"] = "artifacts/fake.json"
    elif fault == "wrong_sha":
        op["candidate_reader_scope"]["target_commit"] = "f" * 40
    admission = bind_product_acceptance_report(result, state_dir=tmp_path, operation=op, source_event_id="test")
    assert detail in admission.issues[-1]["message"]


@pytest.mark.parametrize("status,owner,pinned,allowed", [
    ("not_applicable", "human", True, True),
    ("not_applicable", "human", False, False),
    ("not_applicable", "candidate_verify", True, False),
    ("passed", "human", True, False),
    ("waived", "human", True, False),
    ("blocked", "human", True, False),
])
def test_only_frozen_human_rows_can_be_deferred(tmp_path, plan, status, owner, pinned, allowed):
    result, op = _reader(plan, "boundary", "freeze")
    scope = op["candidate_reader_scope"]
    claim = {"human_acceptance_ids": scope["acceptance_ids"]}
    if pinned:
        scope.update(claim)
    result.payload["candidate_reader_scope"] = {**scope, **claim}
    result.payload["requirement_results"][0].update(status=status, verification_owner=owner, evidence_refs=[])
    admission = bind_product_acceptance_report(result, state_dir=tmp_path, operation=op, source_event_id="test")
    if allowed:
        assert not admission.issues
        assert admission.payload["requirement_results"][0]["status"] == "not_applicable"
    else:
        assert "passing evidence" in admission.issues[-1]["message"]


@pytest.mark.parametrize("fault", ["", "missing_owner", "stale_freeze", "pending_input", "unadmitted",
                                    "wrong_role_verdict", "global_assertion_missing", "duplicate", "valid_redrive",
                                    "stall_after_verification", "new_freeze_after_stall", "seat_used_stall"])
def test_only_full_current_scoped_group_reaches_discovery_report(tmp_path: Path, plan, fault: str):
    spec, package, descriptor = plan
    freeze = _event("candidate.ready", schema_version="candidate-freeze-receipt.v1", status="frozen",
                    candidate_head_commit=product.TARGET, plan_artifact_package_digest=package["sha256"])
    freeze.payload["freeze_id"] = "original-freeze"
    events = [freeze]
    if fault == "valid_redrive":
        events.append(_event("candidate.ready", candidate_snapshot_event_id=freeze.id))
    trigger = events[-1]
    seat_freeze = freeze
    if fault == "seat_used_stall":
        seat_freeze = _event("candidate.ready", **freeze.payload, original_trigger_event_id=freeze.id,
                             redispatch_attempt=1, redispatch_fingerprint="stall")
        seat_freeze.actor = "zf-stall-redispatch"
        events.append(seat_freeze)
    events.append(_event("fanout.started", fanout_id="readers", trigger_event_id=trigger.id))
    for role in ("behavior", "boundary"):
        if fault == "missing_owner" and role == "boundary":
            continue
        child = _event("verify.child.completed", fanout_id="readers", target_commit=product.TARGET,
                       task_map_generation=product.GENERATION)
        result, op = _reader(plan, role, seat_freeze.id)
        if fault == "wrong_role_verdict" and role == "boundary":
            result.payload.update(verdict="rejected", requirement_results=[
                {**result.payload["requirement_results"][0], "status":"failed"}])
        out = bind_product_acceptance_report(result, state_dir=tmp_path, operation=op, source_event_id=child.id)
        assert not out.issues
        stored = hydrate_sidecar_ref(tmp_path, out.descriptor).payload
        assert stored["candidate_reader_scope"]["role_instance"] == role
        replay = bind_product_acceptance_report(out, state_dir=tmp_path, operation=op, source_event_id=child.id)
        assert not replay.issues and replay.descriptor["sha256"] == out.descriptor["sha256"]
        assert "product_acceptance_report_ref" not in stored
        assert bool(stored["candidate_reader_journeys"]) == (role == "behavior")
        admission = _event("workflow.call.result.admitted", source_event_id=child.id,
                           control_result_schema="verification-result.v1", control_result_ref=out.descriptor)
        if fault == "unadmitted" and role == "boundary":
            admission.origin = "worker"
        events.extend([child, admission])
        if fault == "duplicate" and role == "behavior":
            copy = _event("verify.child.completed", **child.payload)
            result.payload["attempt_id"] = "second"
            duplicate = bind_product_acceptance_report(result, state_dir=tmp_path, operation=op, source_event_id=copy.id)
            events.extend([copy, _event("workflow.call.result.admitted", source_event_id=copy.id,
                                        control_result_schema="verification-result.v1", control_result_ref=duplicate.descriptor)])
    success = _event("test.passed", fanout_id="readers", candidate_head_commit=product.TARGET,
                     task_map_generation=product.GENERATION)
    context = build_flow_discovery_context(events, event=success, payload=success.payload, fallback={}, metadata={},
                                          pdd_id="p", feature_id="p", trace_id=product.RUN_ID, flow_kind="prd",
                                          discovery_profile="product_completeness")
    discovery = _event("flow.discovery.requested", **context.request_payload)
    discovery.causation_id = success.id
    if fault == "pending_input":
        discovery.payload["result_refs"] = []
    events.extend([success, discovery, _event("fanout.started", fanout_id="discovery", trigger_event_id=discovery.id)])
    if fault in {"stall_after_verification", "new_freeze_after_stall"}:
        copy = _event("candidate.ready", **freeze.payload, original_trigger_event_id=freeze.id,
                      redispatch_attempt=1, redispatch_fingerprint="stall")
        copy.actor = "zf-stall-redispatch"
        events.append(copy)
    if fault in {"stale_freeze", "new_freeze_after_stall"}:
        events.append(_event("candidate.ready", **freeze.payload))
    formal = bind_product_acceptance_report(
        _discovery_result(product._report(descriptor, include_visual=fault != "global_assertion_missing")),
        state_dir=tmp_path, operation={**_discovery_operation(package), "fanout_id": "discovery"},
        events=events, source_event_id="whole",
    )
    passed = fault in {"", "valid_redrive", "stall_after_verification", "seat_used_stall"}
    assert bool(formal.issues) != passed, formal.issues
    if passed:
        assert formal.payload["product_acceptance_report_digest"]
        assert formal.payload["product_acceptance_verdict"] == "passed"
        report = hydrate_sidecar_ref(tmp_path, {"ref": formal.payload["product_acceptance_report_ref"],
                                               "sha256": formal.payload["product_acceptance_report_digest"]}).payload
        refs = report["candidate_reader_result_refs"]
        assert {ref["role_instance"] for ref in refs} == {"behavior", "boundary"}
        assert all(hydrate_sidecar_ref(tmp_path, ref).payload["verdict"] == "passed" for ref in refs)

@pytest.mark.parametrize("fault", ["missing_optional_ac", "missing_roster", "unassigned_check", "unknown_task", "missing_receipt", "missing_integration_evidence", "success"])
def test_frozen_cross_task_check_requires_reader_assignment_and_own_receipt(tmp_path, monkeypatch, fault):
    from zf.runtime.candidate_reader_assignments import (integration_acceptance_id, scope_reader_contract,
                                                        validate_plan_assignment_coverage, validate_reader_assignments)
    spec = product._spec()
    spec["integration_checks"] = [{"check_id": "I-1", "task_ids": ["T1", "T2"], "assertion": "An item created by the CLI is readable by the API."}]
    spec["candidate_reader_assignments"] = rows = [
        {"role_instance": "behavior", "acceptance": [{"task_id": "T1", "acceptance_id": "AC-1"}],
         "journey_ids": ["journey-create"]},
        {"role_instance": "boundary", "acceptance": [{"task_id": "T2", "acceptance_id": "AC-2"}],
         "journey_ids": [], "integration_check_ids": ["I-1"]}]
    tasks = {"tasks": [{"task_id": "T1", "acceptance_criteria": [{"id": "AC-1"}]},
                       {"task_id": "T2", "acceptance_criteria": [{"id": "AC-2", "mandatory": False}]}]}
    if fault == "missing_roster":
        from zf.runtime.product_acceptance import validate_product_acceptance_spec
        del spec["candidate_reader_assignments"]
        with pytest.raises(ValueError, match="integration checks lack"):
            validate_product_acceptance_spec(spec)
        return
    if fault == "missing_optional_ac":
        rows[1]["acceptance"] = []
    elif fault == "unassigned_check":
        rows[1]["integration_check_ids"] = []
    elif fault == "unknown_task":
        spec["integration_checks"][0]["task_ids"][1] = "other"
    if fault in {"unassigned_check", "unknown_task", "missing_optional_ac"}:
        with pytest.raises(ValueError, match="integration|coverage"):
            validate_reader_assignments(spec)
            validate_plan_assignment_coverage(spec, tasks)
        return
    validate_reader_assignments(spec)
    validate_plan_assignment_coverage(spec, tasks)
    monkeypatch.setattr(product, "_spec", lambda **_: spec)
    package, descriptor = product._package(tmp_path)
    aggregate = {"contract_revision": "rv", "candidate_event_id": "freeze", "plan_artifact_package_digest": package["sha256"],
        "verification_commands": [], "acceptance_criteria": [{"acceptance_id": candidate_acceptance_id(t, a),
        "source_task_id": t, "source_acceptance_id": a} for t, a in [("T1", "AC-1"), ("T2", "AC-2")]]}
    scope = scope_reader_contract(aggregate, spec, role="boundary", target=product.TARGET)
    assert scope["integration_check_ids"] == ["I-1"] and scope["task_ids"] == ["T1", "T2"]
    assert aggregate["acceptance_criteria"][-1]["text"] == spec["integration_checks"][0]["assertion"]
    result, op = _reader((spec, package, descriptor), "boundary", "freeze")
    op["candidate_reader_scope"] = scope
    result.payload["requirement_results"] = [{"acceptance_id": candidate_acceptance_id("T2", "AC-2"), "status": "passed", "evidence_refs": ["T2-proof"]}]
    if fault in {"success", "missing_integration_evidence"}:
        result.payload["requirement_results"].append({"acceptance_id": integration_acceptance_id("I-1"), "status": "passed",
                                                     "evidence_refs": ["integration-proof"] if fault == "success" else []})
    bound = bind_product_acceptance_report(result, state_dir=tmp_path, operation=op, source_event_id="vote")
    assert bool(bound.issues) == (fault != "success")
    if fault == "success":
        assert bound.payload["candidate_reader_scope"] == scope


@pytest.mark.parametrize("fault", ["", "wrong-freeze", "stale-target", "duplicate", "missing",
                                    "nonpassing", "missing-journey", "wrong-plan", "other-flow", "providers"])
@pytest.mark.parametrize("flow_kind", ["refactor", "prd", "issue"])
def test_local_closure_unions_only_complete_frozen_reader_evidence(tmp_path, plan, fault, flow_kind):
    from zf.runtime.candidate_reader_report import local_reader_report

    spec, package, descriptor = plan
    spec["flow_kind"] = flow_kind
    expected = {k: v for k, v in product._report(descriptor).items() if k in (
        "workflow_run_id", "task_map_generation", "target_commit", "candidate_ref",
        "product_acceptance_spec_ref", "product_acceptance_spec_digest")}
    refs = []
    for role in ("behavior", "boundary"):
        result, op = _reader(plan, role, "freeze")
        result.payload["flow_kind"] = flow_kind
        result.payload["output_profile_id"] = "candidate-verify"
        if fault == "nonpassing" and role == "boundary":
            result.payload["verdict"] = "rejected"
        out = bind_product_acceptance_report(result, state_dir=tmp_path, operation=op, source_event_id=role)
        assert not out.issues
        refs.append(out.descriptor)
    if fault == "duplicate":
        refs.append(refs[0])
    if fault == "missing":
        refs.pop()
    if fault == "missing-journey":
        spec["user_journeys"].append(dict(spec["user_journeys"][0], journey_id="unseen"))
    if fault == "stale-target":
        expected["target_commit"] = "b" * 40
    if fault == "other-flow":
        spec["flow_kind"] = "prd" if flow_kind != "prd" else "refactor"
    if fault == "providers":
        spec["provider_qualification"]["required_for_goal"] = True
    def assemble():
        return local_reader_report(
            tmp_path, refs, spec=spec, expected=expected, flow_kind=flow_kind, freeze_id="other" if fault == "wrong-freeze" else "freeze",
            package_digest="x" if fault == "wrong-plan" else package["sha256"], fanout_id="readers",
        )
    if fault:
        with pytest.raises(ValueError):
            assemble()
    else:
        report = assemble()
        assert report["verdict"] == "passed"
        assert [r["journey_id"] for r in report["journey_results"]] == ["journey-create"]
        assert {r["sha256"] for r in report["candidate_reader_result_refs"]} == {r["sha256"] for r in refs}
        refs.reverse()
        assert assemble() == report


def _staged_plan(tmp_path, monkeypatch, *, separate=False):
    from tests.test_product_acceptance_agent import current_spec

    spec = current_spec()
    spec["entrypoints"][0].update(stage="product-acceptance", start_owner="external_qa",
                                  browser_url=spec["independent_checks"]["browser_url"])
    journey = spec["user_journeys"][0]
    journey.update(entrypoint_id="web", verification_owner="candidate_verify")
    if separate:
        later = {**journey, "journey_id": "live", "stage": "product-acceptance",
                 "assertions": [{**journey["assertions"][0], "assertion_id": "live-dom"}]}
        spec["user_journeys"].append(later)
        spec["independent_checks"]["journey_id"] = "live"
    else:
        for row in journey["assertions"]:
            row["stage"] = "candidate_verify"
        journey["assertions"].append({**journey["assertions"][0], "assertion_id": "live-dom",
                                      "stage": "product-acceptance"})
    spec["candidate_reader_assignments"] = [
        {"role_instance": "behavior", "acceptance": [{"task_id": "T1", "acceptance_id": "AC-1"}],
         "journey_ids": [j["journey_id"] for j in spec["user_journeys"]]},
    ]
    monkeypatch.setattr(product, "_spec", lambda **_: spec)
    return (spec, *product._package(tmp_path))


@pytest.mark.parametrize("separate", [True, False])
def test_only_the_candidate_partition_can_pass_before_live_qa(tmp_path, monkeypatch, separate):
    from copy import deepcopy
    from zf.runtime.candidate_reader_report import local_reader_report, scoped_journey_spec
    from zf.runtime.product_acceptance import validate_product_acceptance_report

    plan = _staged_plan(tmp_path, monkeypatch, separate=separate)
    spec, _, descriptor = plan
    original = deepcopy(spec)
    result, op = _reader(plan, "behavior", "freeze")
    result.payload.update(output_profile_id="candidate-verify", flow_kind="prd")
    admitted = bind_product_acceptance_report(result, state_dir=tmp_path, operation=op, source_event_id="check")
    assert not admitted.issues
    report = admitted.payload["candidate_reader_journeys"]
    assert report == product._report(descriptor)
    expected = {key: report[key] for key in ("workflow_run_id", "task_map_generation", "candidate_ref",
                                              "target_commit", "product_acceptance_spec_ref",
                                              "product_acceptance_spec_digest")}
    with pytest.raises(ValueError, match="misses mandatory"):
        validate_product_acceptance_report(report, spec=spec, expected=expected)
    with pytest.raises(ValueError, match="misses mandatory"):
        local_reader_report(tmp_path, [admitted.descriptor], spec=spec, expected=expected,
                            package_digest=plan[1]["sha256"], freeze_id="freeze", fanout_id="readers",
                            flow_kind="prd")
    for change in ("omit-current", "claim-later"):
        result, op = _reader(plan, "behavior", "freeze")
        assertions = result.payload["product_acceptance_report"]["journey_results"][0]["assertion_results"]
        if change == "omit-current":
            assertions.pop()
        else:
            assertions.append({**assertions[0], "assertion_id": "live-dom"})
        rejected = bind_product_acceptance_report(result, state_dir=tmp_path, operation=op, source_event_id="bad")
        assert "assertions" in rejected.issues[-1]["message"]
    assert spec == original
    assert [j["journey_id"] for j in scoped_journey_spec(spec, op["candidate_reader_scope"])["user_journeys"]] == [
        "journey-create"]


@pytest.mark.parametrize("fault", ["legacy", "wrong-url", "wrong-entry", "not-external", "no-browser",
                                    "no-checks", "no-candidate", "no-marker", "conflict"])
def test_ambiguous_live_stage_retains_every_assertion(tmp_path, monkeypatch, fault):
    from zf.runtime.candidate_reader_report import scoped_journey_spec

    spec, *_ = _staged_plan(tmp_path, monkeypatch)
    row = spec["user_journeys"][0]
    if fault == "legacy":
        spec["entrypoints"][0].pop("stage")
    elif fault == "wrong-url":
        spec["entrypoints"][0]["url"] = "http://other.test/"
    elif fault == "wrong-entry":
        row["entrypoint_id"] = "other"
    elif fault == "not-external":
        spec["entrypoints"][0]["start_owner"] = "worker"
    elif fault == "no-browser":
        for item in row["assertions"][:-1]:
            item["observation_kind"] = "state"
    elif fault == "no-checks":
        spec.pop("independent_checks")
    elif fault == "no-candidate":
        for item in row["assertions"][:-1]:
            item["mandatory"] = False
    elif fault == "no-marker":
        row["assertions"][-1].pop("stage")
        row["assertions"][-1]["statement"] = "Defer this to product-acceptance"
    elif fault == "conflict":
        row["stage"] = "product-acceptance"
    scoped = scoped_journey_spec(spec, {"journey_ids": ["journey-create"]})
    assert scoped["user_journeys"] == spec["user_journeys"]


@pytest.mark.parametrize("fault", ["other-seat", "other-entry", "no-coverage", "conflicting-stage"])
def test_whole_live_journey_needs_a_frozen_browser_observation_on_the_same_seat(tmp_path, monkeypatch, fault):
    from zf.runtime.candidate_reader_report import scoped_journey_spec

    spec, *_ = _staged_plan(tmp_path, monkeypatch, separate=True)
    current, live = spec["user_journeys"]
    assigned = ["journey-create", "live"]
    if fault == "other-seat":
        assigned.remove("journey-create")
    elif fault == "other-entry":
        current["entrypoint_id"] = "other"
    elif fault == "no-coverage":
        for row in current["assertions"]:
            row["mandatory"] = False
    else:
        live["assertions"][0]["stage"] = "candidate_verify"
    scoped = scoped_journey_spec(spec, {"journey_ids": assigned})
    assert live in scoped["user_journeys"]


@pytest.mark.parametrize("separate", [True, False])
@pytest.mark.parametrize("waive", ["journey", "assertion"])
def test_deferring_live_qa_requires_passing_frozen_observations(tmp_path, monkeypatch, separate, waive):
    approved = _staged_plan(tmp_path, monkeypatch, separate=separate)
    result, operation = _reader(approved, "behavior", "freeze")
    result.payload.update(output_profile_id="candidate-verify", flow_kind="prd")
    journey = result.payload["product_acceptance_report"]["journey_results"][0]
    row = journey if waive == "journey" else journey["assertion_results"][0]
    row["status"] = "waived"
    rejected = bind_product_acceptance_report(
        result, state_dir=tmp_path, operation=operation, source_event_id="waived",
    )
    assert rejected.issues and "frozen" in rejected.issues[-1]["message"]


def test_preflight_rejects_live_journey_without_same_reader_frozen_check(tmp_path, monkeypatch):
    from zf.runtime.plan_candidate_preflight import _product_acceptance_spec_errors

    spec, *_ = _staged_plan(tmp_path, monkeypatch, separate=True)

    def preflight():
        return _product_acceptance_spec_errors(
            spec, task_map={"tasks": [{"task_id": "T1", "acceptance": [{"id": "AC-1"}]}]},
            manifest={}, flow_kind="prd", state_dir=tmp_path, port_bodies={},
        )

    assert preflight() == []
    first, = spec["candidate_reader_assignments"]
    first["journey_ids"].remove("live")
    spec["candidate_reader_assignments"].append({**first, "role_instance": "preview", "journey_ids": ["live"]})
    failures = preflight()
    assert "same Reader" in str(failures) and "preview" in str(failures)
