"""Exercise the signed legacy Plan event route and the package boundary."""
import json
from copy import deepcopy

import pytest

from tests.test_call_result_runtime import _runtime
from tests.test_plan_acceptance_rework import _prepare
from tests.test_plan_candidate_preflight import _source_index, _task_map
from zf.core.events.model import ZfEvent
from zf.runtime.call_result_runtime import admit_runtime_call_result, prepare_call_operation
from zf.runtime.plan_artifact_package import admit_plan_artifact_package_for_payload
from zf.runtime.plan_candidate_submit_validation import legacy_plan_candidate_issues
from zf.runtime.task_map_mechanical_gate import materialize_inline_plan_outputs


@pytest.mark.parametrize("case,expected", [
    ("inline", ""), ("pinned", "task_map_unreadable"), ("other-ref", "task_map_unreadable"),
    ("reviewed", "task_map_unreadable"), ("no-map", "task_map_unreadable"),
    ("conflict", "task_map_producer_mismatch"), ("invalid", "task_map_invalid"),
    ("generation", "task_map_unreadable"), ("port-digest", "task_map_unreadable"),
    ("missing-index", "required_plan_port_missing"),
])
def test_legacy_inline_task_map_prefill_matches_materializer(tmp_path, case, expected):
    state = tmp_path / "state"
    state.mkdir()
    mode = "targeted" if case == "reviewed" else "none"
    operation = {"project_root": tmp_path, "plan_candidate_validation": {
        "manifest": {"stage_id": "prd-plan", "trigger_payload": {"flow_kind": "prd", "prd_ref": "docs/prd.md"}},
        "metadata": {"flow_kind": "prd", "plan_mode": "task_map_only", "plan_review": {"mode": mode}},
    }}
    task_map = _with_human_review(0 if case == "invalid" else 120)
    report = {"task_map_ref": "artifacts/plan/task_map.json", "verdict": "passed",
              "plan_md": "# Plan", "plan_ports": [
                  {"logical_name": "task_map", "schema_version": "task-map.v1", "body": task_map},
                  {"logical_name": "source_index", "schema_version": "source-index.v1", "body": _source_index()},
              ]}
    if case == "pinned":
        report["task_map_digest"] = "d" * 64
    elif case == "port-digest":
        report["plan_ports"][0]["sha256"] = "e" * 64
    elif case == "generation":
        report["task_map_generation"] = "g-old"
    elif case == "other-ref":
        report["task_map_ref"] = "other/map.json"
    elif case == "no-map":
        report["plan_ports"].pop(0)
    elif case == "missing-index":
        report["plan_ports"].pop()
    elif case == "conflict":
        path = tmp_path / report["task_map_ref"]
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(_task_map()))
    original = deepcopy(report)
    issues = legacy_plan_candidate_issues(state, operation, report)
    assert report == original
    assert not (state / "artifacts/fanouts").exists()
    if expected:
        assert expected in {i["code"] for i in issues}, issues
        return
    assert not issues
    materialized = materialize_inline_plan_outputs(state_dir=state, project_root=tmp_path,
        fanout_id="F", artifact_payload=report, report=report)
    assert materialized["task_map_ref"] == "artifacts/fanouts/F/task_map.json"
    assert json.loads((state / materialized["task_map_ref"]).read_text()) == task_map
    assert json.loads((state / materialized["source_index_ref"]).read_text()) == _source_index()


@pytest.mark.parametrize("case,expected", [
    ("pinned", "task_map_unreadable"), ("conflicting-ref", "task_map_producer_mismatch"),
    ("legacy", ""), ("inline", ""),
])
def test_legacy_plan_event_preserves_top_level_pin_before_materialization(tmp_path, case, expected):
    runtime = _runtime(tmp_path)
    ref = "artifacts/plan/task_map.json"
    payload = {
        "workflow_run_id": "run", "fanout_id": "F", "child_id": "planner",
        "role_instance": "planner", "stage_id": "prd-plan", "output_profile_id": "workflow-read",
        "canonical_success_event": "prd.plan.child.completed",
        "canonical_failure_event": "prd.plan.child.failed",
        "plan_candidate_validation": {
            "manifest": {"trigger_payload": {"flow_kind": "prd", "prd_ref": "requirements.md"}},
            "metadata": {"flow_kind": "prd", "plan_mode": "task_map_only", "plan_review": {"mode": "none"}},
        },
    }
    prepare_call_operation(runtime, payload=payload, operation_type="fanout_reader_child",
                           operation_key="planner", stage_id="prd-plan", task_id="", dispatch_id="A")
    event = ZfEvent(type="prd.plan.child.completed", actor="planner", correlation_id="run", payload={
        "task_map_ref": "separate.json" if case == "conflicting-ref" else ref,
        **({"task_map_sha256": "a" * 64} if case == "pinned" else {}),
        "plan_ports": [{"logical_name": "task_map", "body": _task_map()},
                       {"logical_name": "source_index", "body": _source_index()}],
        "report": {"task_map_ref": ref, "plan_md": "# Plan", "status": "passed",
                   "recommendation": "approve", "summary": "plan ready"},
    })
    if case == "inline":
        event.payload.pop("task_map_ref")
        event.payload["report"].pop("task_map_ref")
    runtime.event_log.append(event)
    result = admit_runtime_call_result(runtime, event, merged_payload=payload,
                                       mode="blocking", dispatch_correction=False)
    if expected:
        assert result.repair_requested
        assert expected in {i["code"] for i in result.issues}
    else:
        assert result.admitted, result.issues


def _with_human_review(timeout):
    task_map = _task_map()
    task = task_map["tasks"][0]
    task["acceptance_criteria"].append({
        "id": "AC-H", "statement": "Manual check", "mandatory": True,
        "verification_owner": "human", "verification_tier": "manual_evidence",
        "verification_command_ids": ["owner-browser"],
    })
    task["validation"]["commands"].append({
        "id": "owner-browser", "command": "open browser", "owner": "human",
        "tier": "manual_evidence", "acceptance_ids": ["AC-H"],
        **({"timeout_seconds": timeout} if timeout is not None else {}),
    })
    return task_map


@pytest.mark.parametrize("fault", ["timeout", "downstream", "frozen"])
def test_legacy_planner_corrects_same_operation_before_dispatch(tmp_path, fault):
    runtime = _runtime(tmp_path)
    payload = {
        "workflow_run_id": "run", "fanout_id": "F", "child_id": "planner",
        "role_instance": "planner", "stage_id": "prd-plan", "output_profile_id": "workflow-read",
        "canonical_success_event": "prd.plan.child.completed",
        "canonical_failure_event": "prd.plan.child.failed",
        "plan_candidate_validation": {
            "manifest": {"trigger_payload": {"flow_kind": "prd", "prd_ref": "requirements.md"}},
            "metadata": {"flow_kind": "prd"}, "writer_policy": {},
        },
    }
    prepare_call_operation(runtime, payload=payload, operation_type="fanout_reader_child",
                           operation_key="planner", stage_id="prd-plan", task_id="", dispatch_id="A")

    def submit(task_map):
        event = ZfEvent(type="prd.plan.child.completed", actor="planner", correlation_id="run", payload={
            "report": {"task_map": task_map, "source_index": _source_index(),
                       "source_index_ref": "inline:source-index", "plan_md": "# Plan",
                       "status": "passed", "recommendation": "approve", "summary": "plan ready"},
        })
        runtime.event_log.append(event)
        return admit_runtime_call_result(runtime, event, merged_payload=payload,
                                         mode="blocking", dispatch_correction=False)

    task_map = _with_human_review(0 if fault == "timeout" else 120)
    task = task_map["tasks"][0]
    if fault == "downstream":
        task["acceptance_criteria"][0]["verification_command_ids"] = ["owner-browser"]
    if fault == "frozen":
        task["evidence_contract"] = {"frozen_candidate_acceptance_ids": ["AC-1"]}
    rejected = submit(task_map)
    assert rejected.repair_requested, rejected
    errors = str(rejected.issues)
    assert {"timeout": "owner-browser", "downstream": "AC-1",
            "frozen": "frozen_candidate_acceptance_ids"}[fault] in errors
    assert not any(e.type == "workflow.call.result.admitted" for e in runtime.event_log.read_all())
    corrected = submit(_with_human_review(120))
    assert corrected.admitted, corrected.issues
    assert corrected.operation_id == rejected.operation_id
    assert sum(e.type == "workflow.operation.requested" for e in runtime.event_log.read_all()) == 1


@pytest.mark.parametrize("timeout", [0, None, 120])
def test_shadow_package_does_not_pin_invalid_manual_command(tmp_path, timeout):
    from zf.core.events.log import EventLog
    from zf.core.events.writer import EventWriter

    args, event, payload, _ = _prepare(tmp_path)
    state = args["state_dir"]
    task_map = json.loads((state / "r2.json").read_text())
    task_map["tasks"][0]["validation"] = _with_human_review(timeout)["tasks"][0]["validation"]
    (state / "r2.json").write_text(json.dumps(task_map))
    args["metadata"]["artifact_package"]["mode"] = "shadow"
    log = EventLog(state / "events.jsonl")
    identity = admit_plan_artifact_package_for_payload(
        event_writer=EventWriter(log), events=[event], payload=payload, **args,
    )
    if timeout == 0:
        assert identity["artifact_package_status"] == "rejected"
        assert "owner-browser" in identity["artifact_package_diagnostic"]
        assert not any(e.type in {"goal.claim_set.pinned", "plan.artifact_package.admitted"}
                       for e in log.read_all())
    else:
        assert identity["artifact_package_status"] == "admitted", identity
