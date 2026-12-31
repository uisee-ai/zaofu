from __future__ import annotations

from dataclasses import replace

import pytest

from zf.core.events import ZfEvent
from zf.runtime.run_scope import events_for_run, resolve_run_id, run_aliases


def _review_receipts():
    runs = [ZfEvent(type="run.goal.started", origin="kernel", payload={"run_id": name})
            for name in ("run-a", "run-b")]
    escalation = ZfEvent(type="human.escalate", actor="run-manager", origin="kernel",
                         payload={"workflow_run_id": "run-a", "decision_token": "review-a"})
    ack = ZfEvent(type="human.escalation.acknowledged", actor="web",
                  payload={"decision": "dismissed", "decision_token": "review-a"})
    applied = ZfEvent(type="run.manager.human_decision.applied", actor="run-manager", origin="kernel",
        causation_id=ack.id, payload={**ack.payload, "source_event_id": ack.id,
                                     "source_escalation_event_id": escalation.id})
    return runs, escalation, ack, applied


def test_acknowledged_review_resolves_only_the_original_run():
    from zf.runtime.run_manager import _pending_human_decisions

    runs, escalation, ack, applied = _review_receipts()
    events = [*runs, escalation, ack, applied]
    assert _pending_human_decisions(events_for_run(events[:-1], run_id="run-a"))
    resolved = events_for_run(events, run_id="run-a")
    assert applied in resolved
    assert not _pending_human_decisions(resolved)
    assert applied not in events_for_run(events, run_id="run-b")


@pytest.mark.parametrize("defect", ["foreign_ack", "other_token", "missing_ack", "other_escalation",
                                      "wrong_origin", "wrong_cause", "unapplied", "reordered"])
def test_unbound_review_cannot_resolve_a_run(defect):
    runs, escalation, ack, applied = _review_receipts()
    if defect == "foreign_ack":
        ack = replace(ack, payload={**ack.payload, "workflow_run_id": "run-b"})
    elif defect == "other_token":
        ack = replace(ack, payload={**ack.payload, "decision_token": "review-b"})
    elif defect == "other_escalation":
        applied = replace(applied, payload={**applied.payload, "source_escalation_event_id": runs[0].id})
    elif defect == "wrong_origin":
        applied = replace(applied, origin="external")
    elif defect == "wrong_cause":
        applied = replace(applied, causation_id=runs[1].id)
    elif defect == "unapplied":
        applied = replace(applied, type="run.manager.human_decision.rejected")
    events = [*runs, escalation, *([] if defect == "missing_ack" else [ack]), applied]
    if defect == "reordered":
        events[-2:] = [applied, ack]
    assert applied not in events_for_run(events, run_id="run-a")


def test_approved_run_anchor_outranks_pre_run_synthesis_namespace() -> None:
    run_id = "prd-e2e-closure"
    synthesis_id = "workflow-request:prd-e2e-closure:r2"
    events = [
        ZfEvent(
            type="workflow.operation.requested",
            correlation_id=run_id,
            payload={"workflow_run_id": synthesis_id},
        ),
        ZfEvent(
            type="run.goal.started",
            correlation_id=run_id,
            payload={
                "run_id": run_id,
                "workflow_run_id": synthesis_id,
                "objective": "Ship greeting",
            },
        ),
        ZfEvent(
            type="workflow.invoke.requested",
            correlation_id=run_id,
            payload={
                "run_id": run_id,
                "workflow_run_id": run_id,
            },
        ),
        ZfEvent(
            type="run.goal.completed",
            correlation_id=run_id,
            payload={
                "run_id": synthesis_id,
                "workflow_run_id": synthesis_id,
                "claim_id": "claim-1",
                "target_commit": "a" * 40,
            },
        ),
    ]

    aliases = run_aliases(events)

    assert aliases[run_id] == run_id
    assert aliases[synthesis_id] == run_id
    assert resolve_run_id(events, run_id) == run_id
    assert resolve_run_id(events, synthesis_id) == run_id
    assert events_for_run(events, run_id=run_id) == events


def test_pre_run_operation_keeps_legacy_identity_without_approved_anchor() -> None:
    request_id = "request-only"
    synthesis_id = "workflow-request:request-only:r1"
    events = [
        ZfEvent(
            type="workflow.operation.requested",
            correlation_id=request_id,
            payload={"workflow_run_id": synthesis_id},
        ),
    ]

    aliases = run_aliases(events)

    assert aliases[synthesis_id] == synthesis_id
    assert aliases[request_id] == synthesis_id


def test_conflicting_event_does_not_union_two_canonical_runs() -> None:
    events = [
        ZfEvent(
            type="run.goal.started",
            correlation_id="workflow-A",
            payload={"run_id": "workflow-A"},
        ),
        ZfEvent(
            type="run.goal.started",
            correlation_id="workflow-B",
            payload={"run_id": "workflow-B"},
        ),
        ZfEvent(
            type="goal.closure.synthesized",
            correlation_id="workflow-A",
            payload={"workflow_run_id": "workflow-B"},
        ),
    ]

    aliases = run_aliases(events)

    assert aliases["workflow-A"] == "workflow-A"
    assert aliases["workflow-B"] == "workflow-B"


def test_goal_projection_reuses_identity_mapping_without_cross_call_cache(monkeypatch) -> None:
    from zf.runtime import run_scope
    from zf.runtime.run_manager import build_run_goal_projection

    original = run_scope.run_aliases
    calls = []
    def count(rows):
        calls.append(True)
        return original(rows)
    monkeypatch.setattr(run_scope, "run_aliases", count)
    events = [ZfEvent(type="run.goal.started", correlation_id="run-a",
                      payload={"run_id": "run-a", "objective": "ship"})]
    result = build_run_goal_projection(events, run_id="run-a")
    assert result["run_id"] == "run-a"
    assert result["status"] == "active"
    assert len(calls) == 1
    events.append(ZfEvent(type="run.goal.completed", correlation_id="run-a",
                          payload={"run_id": "run-a"}))
    assert build_run_goal_projection(events, run_id="run-a")["status"] == "complete"
    assert len(calls) == 2


def test_correlation_without_explicit_identity_requires_anchor_or_existing_alias() -> None:
    events = [
        ZfEvent(type="worker.heartbeat", correlation_id="unrelated"),
        ZfEvent(type="run.goal.started", correlation_id="run-a"),
        ZfEvent(type="worker.heartbeat", correlation_id="run-a"),
        ZfEvent(type="task.dispatched", correlation_id="trace-a",
                payload={"workflow_run_id": "run-a"}),
        ZfEvent(type="worker.heartbeat", correlation_id="trace-a"),
        ZfEvent(type="worker.heartbeat", correlation_id="unrelated-2",
                payload={"run_id": "  "}),
    ]
    assert run_aliases(events) == {"run-a": "run-a", "trace-a": "run-a"}


def test_late_trace_merges_flatten_every_alias_and_preserve_conflicting_runs() -> None:
    rows = [
        ZfEvent(type="worker.active", correlation_id=f"worker-{i}", payload={"trace_id": f"trace-{i}"})
        for i in range(256)
    ]
    # Each join picks the first known identity. The oldest worker's trace is
    # several links from the final root until the map is flattened.
    rows.extend(
        ZfEvent(type="task.dispatched", correlation_id=f"trace-{i - 1}", payload={"trace_id": f"trace-{i}"})
        for i in range(1, 256)
    )
    rows.extend([
        ZfEvent(type="run.started", correlation_id="trace-255", payload={"run_id": "A"}),
        ZfEvent(type="run.started", correlation_id="other", payload={"run_id": "B"}),
        ZfEvent(type="worker.active", correlation_id="worker-0", payload={"trace_id": "other"}),
    ])
    aliases = run_aliases(iter(rows))
    assert aliases == {
        "A": "A", "B": "B", "other": "B",
        **{f"{prefix}-{i}": "A" for prefix in ("trace", "worker") for i in range(256)},
    }
