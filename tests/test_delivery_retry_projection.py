"""Late semantic success must not retire an outstanding delivery failure."""

import pytest

from zf.core.events.model import ZfEvent
from zf.runtime.run_manager import _pending_semantic_event_actions


@pytest.mark.parametrize("failure", ["run.delivery.failed", "run.delivery.blocked"])
@pytest.mark.parametrize(
    ("success", "run_id", "claim", "retry_pending"),
    [
        ("judge.passed", "run-1", "", True),
        ("judge.passed", "run-1", "claim-1", True),
        ("run.delivery.settled", "run-1", "", True),
        ("run.delivery.settled", "run-1", "claim-2", True),
        ("run.delivery.settled", "run-2", "claim-1", True),
        ("run.delivery.settled", "run-1", "claim-1", False),
        ("run.goal.completed", "run-1", "claim-1", False),
    ],
)
def test_delivery_retry_requires_a_matching_terminal(failure, success, run_id, claim, retry_pending):
    failed = ZfEvent(
        id="failed", type=failure, correlation_id="run-1",
        payload={
            "workflow_run_id": "run-1", "run_id": "run-1", "goal_id": "goal",
            "claim_id": "claim-1", "delivery_operation_id": "delivery-1",
            "candidate_ref": "candidate/goal", "target_commit": "a" * 40,
            "reason": "working tree is dirty",
        },
    )
    later = ZfEvent(
        id="later", type=success, correlation_id=run_id,
        payload={"run_id": run_id, "claim_id": claim, "goal_id": "goal"},
    )
    actions = _pending_semantic_event_actions([failed, later])
    retry = [a for a in actions if a.get("action") == "ship-retry"]
    assert len(retry) == int(retry_pending)
    if retry:
        assert retry[0]["policy_decision"]["decision"] == "needs_approval"


def test_retry_preflight_and_approval_keep_the_exact_failed_delivery():
    from zf.runtime.run_manager import (
        _action_payload, _human_decision_action, _operator_controlled_action_payload,
    )
    from zf.runtime.run_manager_router import preflight_action

    scope = dict(run_id="run", claim_id="claim", delivery_operation_id="delivery",
                 candidate_ref="refs/heads/candidate/task", target_commit="a" * 40)
    failed = ZfEvent(id="f", type="run.delivery.failed", correlation_id="run",
                     payload={**scope, "reason": "temporary failure"})
    action, = _pending_semantic_event_actions([failed])
    assert action["preflight"]["status"] == "passed"
    assert action["policy_decision"]["decision"] == "needs_approval"
    assert "run.delivery.settled" in action["expected_downstream_events"]
    for key in scope:
        result = preflight_action(action="ship-retry", payload={**action, key: ""})
        assert result["status"] == "blocked"
    approval = _human_decision_action({k: "other" for k in scope}, _action_payload(action))
    assert _operator_controlled_action_payload(approval) == scope


@pytest.mark.parametrize("legacy", [False, True])
def test_delivery_approval_uses_durable_blocked_action(tmp_path, legacy):
    from zf.core.events.log import EventLog
    from zf.core.events.writer import EventWriter
    from zf.runtime.run_manager import (
        _emit_blocked_action, _human_escalations_by_token, _human_decision_action,
        _operator_controlled_action_payload,
    )

    scope = dict(run_id="run", claim_id="claim", delivery_operation_id="delivery",
                 candidate_ref="refs/heads/candidate/task", target_commit="a" * 40)
    failed = ZfEvent(id="f", type="run.delivery.failed", correlation_id="run",
                     payload={**scope, "reason": "temporary failure"})
    action, = _pending_semantic_event_actions([failed])
    log = EventLog(tmp_path / "events.jsonl")
    _emit_blocked_action(EventWriter(log), action, causation_id="f", reason="review", human=True)
    events = log.read_all()
    if legacy:
        for event in events[1:]:
            for key in ("target_commit", "claim_id", "delivery_operation_id"):
                event.payload.pop(key, None)
    else:
        assert events[1].payload["claim_id"] == "claim"
    approval, = _human_escalations_by_token(events).values()
    assert _operator_controlled_action_payload(_human_decision_action({}, approval)) == scope
    if legacy:
        events[0].payload["checkpoint_id"] = "different"
        crossed, = _human_escalations_by_token(events).values()
        assert not crossed.get("claim_id")
