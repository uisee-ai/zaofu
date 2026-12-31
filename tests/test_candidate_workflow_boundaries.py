"""Reproduce the mixed Candidate evidence shape without project data or credentials."""
import json
from types import SimpleNamespace

import pytest

from tests.test_candidate_plan_recovery import _incident
from tests.test_web_workflow_proposals import _client
from tests.test_workflow_owner_wait import history
from zf.core.events import EventLog, EventWriter
from zf.runtime.candidate_finding_partition import (
    candidate_findings, partition_candidate_findings, partition_product_tasks,
)
from zf.runtime.candidate_reader_assignments import integration_acceptance_id, validate_plan_assignment_coverage
from zf.runtime.candidate_scope_review import validate_replan_paths
from zf.runtime.typed_result_admission import typed_result_admission_issues
from zf.web.headless_agent import HeadlessTurnResult
from zf.web.main_bot_prd_actions import register_headless_prd
from zf.web.projections.common import normalize_proposed_task_contract


def test_replan_preserves_six_integration_failures_and_four_unassigned_items(monkeypatch, tmp_path):
    matrix, claims, items = [], [], []
    for i in range(20):
        check = "integration-" + str(i)
        ac = integration_acceptance_id(check) if i < 6 else str(i)
        claims.append({"acceptance_id": ac, **(
            {"verification_tier": "integration", "integration_check_id": check, "task_ids": ["A", "B"]}
            if i < 6 else {"source_task_id": "A"})})
        matrix.append({"acceptance_id": ac, "status": "failed"})
        if i < 4 or i >= 6:
            items.append({"acceptance_id": ac, "status": "incorrect"})
    items.extend([{"acceptance_id": "10", "status": "incomplete"} for _ in range(6)])
    result = {"contract_snapshot_ref": "snapshot", "contract_snapshot_digest": "digest",
              "requirement_results": matrix, "rework_items": items}
    monkeypatch.setattr("zf.runtime.candidate_finding_partition.hydrate_sidecar_ref",
        lambda _, ref: SimpleNamespace(payload=result if ref["ref"] == "result" else {"acceptance_criteria": claims}))
    member = {"operation_id": "reader", "control_result_ref": {"ref": "result"},
              "execution_status": "completed", "verdict": "rejected"}
    findings = candidate_findings(tmp_path, [member], [], [])
    decisions = [{"finding_id": f["finding_id"], "classification": "product_defect", "owner": "planner",
                  "next_action": "review", "rationale": "failed acceptance"} for f in findings]
    affected, obligations = partition_candidate_findings(findings, decisions, for_replan=True)
    assert len(obligations) == 44 and affected == {"A"}
    assert len([o for o in obligations if o.get("replan_task_ids") == ["A", "B"] and not o["task_ids"]]) == 10
    with pytest.raises(ValueError, match="cannot authorize"):
        partition_product_tasks(findings, decisions)
    for change in [{"execution_status": "failed"}, {"verdict": "blocked"}]:
        blocked = candidate_findings(tmp_path, [{**member, **change}], [], [])
        with pytest.raises(ValueError, match="cannot authorize"):
            partition_candidate_findings(blocked, decisions, for_replan=True)
    claims[0]["integration_check_id"] = "forged"
    with pytest.raises(ValueError, match="cannot authorize"):
        partition_candidate_findings(candidate_findings(tmp_path, [member], [], []), decisions, for_replan=True)


@pytest.mark.parametrize("paths", ["a.py,b.py", [False], [" "], [None]])
def test_repair_scope_rejected_at_candidate_submission(tmp_path, paths):
    rt, _, _, child = _incident(tmp_path, blocked=True)
    result = child["verification_result"]
    result["rework_items"][0]["allowed_scope"] = paths
    issues = typed_result_admission_issues(
        rt.state_dir, schema_version=result["schema_version"], result=result, semantic_submit=True)
    assert any("allowed_scope" in i["message"] for i in issues), issues


def test_plan_requires_unique_responsibility_for_regressions():
    tasks = [{"task_id": k, "acceptance_criteria": [{"id": "AC"}]} for k in ["A", "B", "C"]]
    spec = {"candidate_reader_assignments": [{"acceptance": [
        {"task_id": k, "acceptance_id": "AC"} for k in ["A", "B", "C"]]}],
        "integration_checks": [{"check_id": "I", "task_ids": ["A", "B"], "assertion": "upgrade",
                                "regression_paths": ["tests/legacy.py"]}]}
    for owner in [None, "C"]:
        if owner:
            tasks[-1]["allowed_paths"] = ["tests/**"]
        with pytest.raises(ValueError, match="tests/legacy.py"):
            validate_plan_assignment_coverage(spec, {"tasks": tasks})
    tasks[-1].pop("allowed_paths")
    tasks[1]["verification_read_paths"] = ["tests/legacy.py"]
    validate_plan_assignment_coverage(spec, {"tasks": tasks})
    assert "allowed_paths" not in tasks[1]
    trigger = {"resume_scope": "failed_children_only", "rework_summary": {"candidate_obligations": [
        {"disposition": {"classification": "contract_question"},
         "evidence": {"allowed_scope": ["tests/legacy.py", "tests/old.py"]}}]}}
    with pytest.raises(ValueError, match="tests/old.py"):
        validate_replan_paths(trigger, {"tasks": tasks})
    tasks[1]["verification_read_paths"].append("tests/old.py")
    validate_replan_paths(trigger, {"tasks": tasks})
    evidence = trigger["rework_summary"]["candidate_obligations"][0]["evidence"]
    evidence.update(status="incomplete", required_delta="Update the test double")
    with pytest.raises(ValueError, match="authorized Writer"):
        validate_replan_paths(trigger, {"tasks": tasks})
    tasks[0]["allowed_paths"] = ["tests/legacy.py", "tests/old.py"]
    validate_replan_paths(trigger, {"tasks": tasks})


@pytest.mark.parametrize("message,ok", [
    ('{"prd_draft":{"markdown":"a "quoted" example"}}', False),
    ('{"prd_draft":{"markdown":123}}', False),
    ('Discussion of {"prd_draft": ...} without a proposal.', True),
])
def test_malformed_prd_is_an_explicit_failure(tmp_path, message, ok):
    result = HeadlessTurnResult(True, "completed", "mock", "t", "", message, [], {})
    reply = register_headless_prd(result, state_dir=tmp_path, project_root=tmp_path, writer=None,
                                  turn_started=None, message="PRD", payload={})
    assert reply.ok is ok and (ok or reply.status == "failed" and "PRD" in reply.error)
    for key, value in [("work_item_kind", "feat"), ("task_type", "issue")]:
        normalized = normalize_proposed_task_contract({"contract": {key: value}})
        assert normalized["contract"]["work_item_kind"] == value and "notes" not in normalized


def test_request_activity_and_count_use_the_same_owner_wait(tmp_path, monkeypatch):
    client, state = _client(tmp_path, monkeypatch)
    requests = state / "workflow-requests"
    requests.mkdir()
    (requests / "req.json").write_text(json.dumps({"request_id": "req", "run_id": "R", "status": "running"}))
    writer = EventWriter(EventLog(state / "events.jsonl"))
    for e in history():
        writer.append(e)
    base = "/api/projects/default"
    item, = client.get(base + "/workflow-requests").json()["items"]
    assert item["status"] == "running" and item["activity_phase"] == "waiting_human"
    summary = client.get(base + "/operator/inbox", headers={"X-ZF-View": "count"}).json()["summary"]
    assert summary["action_required_pending"] == 0 and summary["workflow_waits"] == 1


def test_actual_owner_wait_wins_over_earlier_approved_recovery():
    from tests.test_workflow_owner_wait import event
    from zf.runtime.workflow_activity import project_workflow_activity

    events = history()
    approval = event("candidate.recovery.decided", "approved", actor="web",
                     recovery_case_id="old", decision="approve", reason="review", task_ids=[],
                     review={"mode": "review_only", "workflow_run_id": "R",
                             "plan_failure_id": "past", "task_map_generation": "rev"})
    events.insert(1, approval)
    activity, _ = project_workflow_activity(events, "R")
    assert activity["owner_waits"] and activity["phase"] == "waiting_human"
