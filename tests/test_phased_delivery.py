"""Exercise the boundary between a verified candidate and signed local delivery."""
from pathlib import Path

import pytest

from tests.test_goal_closure_result import _result
from tests.test_goal_delivery_recovery import _pending
from tests.test_ship import _candidate_branch, _candidate_ready, _git, _init_repo, _state
from zf.core.events import EventWriter, ZfEvent
from zf.runtime.delivery_phase import delivery_claims, phase_issues
from zf.runtime.goal_closure_result import GoalClosureResultError, validate_goal_closure_result
from zf.runtime.goal_judge_admissions import JudgeAdmissionError
from zf.runtime.run_manager import run_goal_completion_gate_event


def test_bind_by_exact_excerpt_and_keep_scope_in_qa():
    criteria = [{"id": "DEL", "verification_owner": "human", "verification_tier": "manual_evidence",
                 "evidence_stage": "post_delivery", "statement": "Inspect local delivery"},
                {"id": "SCOPE", "verification_owner": "candidate_verify", "parent_acceptance_id": "DEL"},
                {"id": "DESIGN", "verification_owner": "human", "verification_tier": "manual_evidence"}]
    plan = {"tasks": [{"acceptance_criteria": criteria}]}
    matrix = {"acceptance": criteria}
    sources = {"acceptance": [{"acceptance_id": "DEL", "source_excerpt": "Local only", "verification_owner": "human"}]}
    claims = [{"goal_claim_id": "OBJECTIVE-AC3-aaa", "text": "Local only"},
              {"goal_claim_id": "OBJECTIVE-AC1-bbb", "text": "Review design"}]
    claims.extend({"goal_claim_id": c["id"]} for c in criteria)
    assert set(delivery_claims(claims, plan, matrix, sources)) == {"DEL", "OBJECTIVE-AC3-aaa"}
    sources["acceptance"][0]["source_excerpt"] = "Local"
    assert set(delivery_claims(claims, plan, matrix, sources)) == {"DEL"}
    with pytest.raises(JudgeAdmissionError):
        delivery_claims(claims, plan, {"acceptance": []}, sources)
    criteria[0]["verification_owner"] = "candidate_verify"
    with pytest.raises(JudgeAdmissionError):
        delivery_claims(claims, plan, matrix, sources)


def test_deferral_is_explicit_and_cannot_forge_a_pass_or_waiver():
    result = _result()
    current = {"post_delivery_claims": {"DEL": {"owner": "human"}}}
    assert phase_issues(result, current)
    check = {"goal_claim_id": "DEL", "status": "open", "evidence_stage": "post_delivery", "supporting_result_refs": []}
    result["goal_coverage"].append(check)
    validate_goal_closure_result(result)
    assert not phase_issues(result, current)
    assert phase_issues(result, {})
    check["supporting_result_refs"] = ["call-results/verify.json"]
    with pytest.raises(GoalClosureResultError):
        validate_goal_closure_result(result)
    check["status"] = "closed"
    assert phase_issues(result, current)


@pytest.mark.parametrize("isolated", [True, False])
@pytest.mark.parametrize("fault", ["", "diverged", "changed"])
def test_exact_candidate_delivery(tmp_path: Path, isolated: bool, fault: str):
    base = _init_repo(tmp_path)
    _, config, log, service = _state(tmp_path)
    config.runtime.git.landing_use_isolated_worktree = isolated
    target = _candidate_branch(tmp_path, "demo", "work", "checked")
    _candidate_ready(log, "demo")
    if fault == "diverged":
        _git(tmp_path, "checkout", "main")
        _git(tmp_path, "commit", "--allow-empty", "-m", "other")
        _git(tmp_path, "checkout", "candidate/demo")
    old = _git(tmp_path, "rev-parse", "main")

    def ship():
        return service.ship(pdd_id="demo", event_writer=EventWriter(log), require_exact_head=True,
                            expected_source_commit=base if fault == "changed" else target)

    result = ship()
    assert result.ok == (not fault), result.payload
    assert _git(tmp_path, "rev-parse", "main") == (old if fault else target)
    if fault:
        assert not any(e.type == "ship.started" for e in log.read_all())
    else:
        assert result.payload["source_commit"] == result.payload["final_commit"] == target
        assert ship().payload["idempotent"]
        _git(tmp_path, "checkout", "main")
        _git(tmp_path, "commit", "--allow-empty", "-m", "later")
        assert not ship().ok


def test_completion_requires_matching_human_confirmation(tmp_path):
    _, log, _ = _pending(tmp_path)
    events = log.read_all()
    claim = next(e for e in events if e.type == "run.goal.completion.claimed")
    closure = next(e for e in events if e.type == "flow.goal.closed")
    closure.payload["post_delivery_claims"] = {"DEL": {"owner": "human"}}
    claim.payload["goal_coverage"] = [{"goal_claim_id": "DEL", "status": "open", "evidence_stage": "post_delivery"}]
    p = claim.payload
    events = events[:-1]

    def gate(policy="ship_candidate"):
        return run_goal_completion_gate_event(events, claim=claim, delivery_policy=policy)

    assert gate("report_only").payload["blockers"] == ["post_delivery_requires_shipment"]
    request = gate()
    assert request.type == "run.delivery.requested"
    ship = {"source_commit": p["target_commit"], "final_commit": "other", "target_branch": "main"}
    settlement = ZfEvent(type="run.delivery.settled", origin="kernel", causation_id=request.id,
                         payload={**request.payload, "ship_result": ship, "ship_event_type": "ship.completed"})
    events.extend([request, settlement])
    assert gate().payload["blockers"] == ["delivery_commit_mismatch"]
    ship["final_commit"] = p["target_commit"]
    assert gate().payload["blockers"] == ["post_delivery_human_review"]
    review = ZfEvent(type="run.delivery.reviewed", actor="web", origin="worker", causation_id=settlement.id,
                     payload={**request.payload, "reviewed_claim_ids": ["DEL"], "delivery_event_id": settlement.id,
                              "evidence": "audit-42"})
    events.append(review)
    assert gate().type == "run.goal.completion.blocked"
    review.origin = "kernel"
    review.payload["target_commit"] = "other"
    assert gate().type == "run.goal.completion.blocked"
    review.payload["target_commit"] = p["target_commit"]
    completed = gate()
    assert completed.type == "run.goal.completed"
    assert completed.payload["delivery_review_event_id"] == review.id
    assert completed.payload["goal_coverage"][0]["status"] == "closed"
    assert p["goal_coverage"][0]["status"] == "open"


def test_inbox_only_links_the_latest_unsigned_human_delivery(tmp_path):
    from zf.runtime.operator_inbox import build_operator_inbox

    _, log, _ = _pending(tmp_path)
    events = log.read_all()
    claim = next(e for e in events if e.type == "run.goal.completion.claimed")
    closure = next(e for e in events if e.type == "flow.goal.closed")
    closure.payload["post_delivery_claims"] = {"DEL": {"owner": "human"}}
    claim.payload["goal_coverage"] = [{"goal_claim_id": "DEL", "status": "open", "evidence_stage": "post_delivery"}]
    run = claim.payload["run_id"]
    request = events[-1]
    target = claim.payload["target_commit"]
    ship = {"source_commit": target, "final_commit": target, "target_branch": "dev"}
    settlement = ZfEvent(type="run.delivery.settled", origin="kernel", causation_id=request.id,
                         payload={**request.payload, "ship_result": ship, "ship_event_type": "ship.completed"})
    events.append(settlement)
    hold = run_goal_completion_gate_event(events, claim=claim, delivery_policy="ship_candidate")
    hold.origin = "kernel"
    events.append(hold)

    def pending():
        items = build_operator_inbox(tmp_path, events=events)["items"]
        return [item for item in items if item.get("owner_route") == "delivery_review"]

    assert not pending()
    events.insert(0, ZfEvent(type="workflow.invoke.accepted", origin="kernel",
                            payload={"workflow_run_id": run, "request_id": "request & 1"}))
    item, = pending()
    assert item["deep_link"] == "?page=workflows&request=request+%26+1&expected_run=RUN-RECOVER"
    assert item["actions"] == [] and item["reviewable"] and "DEL" in item["summary"]
    ship["final_commit"] = "other"
    assert not pending()
    ship["final_commit"] = target
    hold.origin = "worker"
    assert not pending()
    hold.origin = "kernel"
    for kind in ("run.goal.completed", "run.cancelled", "run.delivery.reviewed", "run.delivery.requested"):
        events.append(ZfEvent(type=kind, origin="kernel", payload={"run_id": run}))
        assert not pending()
        events.pop()
