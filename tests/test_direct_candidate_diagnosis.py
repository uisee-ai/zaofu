"""A frozen diagnosis must never become an executable Plan without a Critic."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from tests.test_diagnosis_critic_handoff import ready
from zf.runtime.orchestrator_fanout import FanoutCoordinationMixin


@pytest.fixture
def direct(ready, monkeypatch):
    runtime, manifest, report, admit = ready
    child = runtime.event_log.read_all()[-1]
    manifest["aggregate_config"]["synth_role"] = ""
    manifest["children"] = [
        {**child.payload, "status": "completed", "result_event_id": child.causation_id, "report": report}
    ]
    manifest["workflow_run_id"] = manifest["trace_id"]
    runtime._fanout_manifest = lambda _: manifest
    runtime._cancel_candidate_superseded_replan_fanout = lambda _: False
    runtime._fanout_identity_stale_reason = lambda _: ("", "")
    runtime._project_refactor_success_artifacts = lambda **kwargs: None
    runtime._generic_fanout_success_payload = lambda **kwargs: pytest.fail(
        f"Diagnosis entered generic {kwargs['success_event']} handoff"
    )
    runtime._consume_durable_fanout_aggregate_result = lambda _: None

    # OA emits a correlated trigger. The fanout and signed request pin the run.
    read = runtime.event_log.read_all

    def correlated():
        rows = read()
        for i, row in enumerate(rows):
            if row.id == manifest["trigger_event_id"]:
                body = dict(row.payload)
                run = body.pop("workflow_run_id")
                rows[i] = replace(row, correlation_id=run, payload={**body, "trace_id": run})
        return rows

    monkeypatch.setattr(runtime.event_log, "read_all", correlated)
    return runtime, manifest, admit


def evaluate(runtime, manifest):
    FanoutCoordinationMixin._evaluate_reader_fanout(runtime, manifest["fanout_id"])


def test_direct_diagnosis_records_only_the_admitted_planner_once(direct):
    runtime, manifest, admit = direct
    before = len(runtime.event_log.read_all())
    evaluate(runtime, manifest)
    evaluate(runtime, manifest)
    receipt, = runtime.event_log.read_all()[before:]
    assert receipt.type == "fanout.aggregate.completed"
    assert receipt.origin == "kernel" and receipt.causation_id == admit.id
    p = receipt.payload
    assert p["status"] == "completed" and p["recommendation"] == "abstain"
    assert not p["success_event"] and not p["failure_event"]
    assert "task_map_ref" not in p and "candidate_diagnosis_review" not in p
    diagnosis = p["candidate_diagnosis"]
    assert diagnosis["planner_admitted_event_id"] == admit.id
    assert diagnosis["planner_result_ref"] == admit.payload["control_result_ref"]
    assert diagnosis["candidate_event_id"] == manifest["trigger_payload"]["candidate_event_id"]
    assert diagnosis["execution_ready"] is False


@pytest.mark.parametrize("fault", [
    "worker", "trace", "missing-admission", "stale-freeze", "wrong-child",
    "changed-request", "missing-report", "missing-scope", "different-stage", "wrong-trace", "wrong-trigger",
])
def test_unverified_direct_diagnosis_holds_for_owner_without_dispatch(direct, fault, monkeypatch):
    runtime, manifest, admit = direct
    rows = runtime.event_log.read_all()
    i = next(i for i, e in enumerate(rows) if e.id == manifest["trigger_event_id"])
    child, = manifest["children"]
    if fault == "worker":
        rows[i] = replace(rows[i], origin="worker")
    elif fault == "trace":
        rows[i] = replace(rows[i], correlation_id="another-run")
    elif fault == "missing-admission":
        rows = [e for e in rows if e.id != admit.id]
    elif fault == "stale-freeze":
        rows.append(replace(rows[0], id="evt-new", payload={**rows[0].payload, "candidate_head_commit": "c" * 40}))
    elif fault == "wrong-child":
        child["result_event_id"] = "other"
    elif fault == "changed-request":
        manifest["trigger_payload"]["rework_of"] = "evt-other-failure"
    elif fault == "missing-report":
        (runtime.state_dir / admit.payload["control_result_ref"]["ref"]).unlink()
    elif fault == "missing-scope":
        manifest["trigger_payload"].pop("resume_scope")
    elif fault == "different-stage":
        manifest["stage_id"] = "different"
    elif fault == "wrong-trace":
        manifest["trace_id"] = "different"
    elif fault == "wrong-trigger":
        start = next(e for e in rows if e.type == "fanout.started")
        start.payload["trigger_event_id"] = "different"
    read = runtime.event_log.read_all
    before = len(read())
    monkeypatch.setattr(runtime.event_log, "read_all", lambda: rows + read()[before:])
    evaluate(runtime, manifest)
    evaluate(runtime, manifest)
    hold, receipt = read()[before:]
    assert hold.type == "human.escalate" and hold.payload["recovery_owner"] == "operator"
    assert hold.payload["max_auto_attempts"] == 0 and hold.payload["recoverable"] is False
    assert receipt.type == "fanout.aggregate.completed" and receipt.causation_id == hold.id
    assert receipt.payload["status"] == "failed" and "candidate_diagnosis" not in receipt.payload


def test_diagnosis_owner_hold_survives_interrupted_aggregate(direct, monkeypatch):
    runtime, manifest, _ = direct
    manifest["children"][0]["operation_id"] = "other"
    before = len(runtime.event_log.read_all())
    append = runtime.event_writer.append

    def interrupt(event):
        if event.type == "fanout.aggregate.completed":
            raise OSError("interrupted")
        return append(event)

    monkeypatch.setattr(runtime.event_writer, "append", interrupt)
    with pytest.raises(OSError, match="interrupted"):
        evaluate(runtime, manifest)
    monkeypatch.setattr(runtime.event_writer, "append", append)
    evaluate(runtime, manifest)
    hold, receipt = runtime.event_log.read_all()[before:]
    assert [hold.type, receipt.type] == ["human.escalate", "fanout.aggregate.completed"]
    assert receipt.causation_id == hold.id


def test_configured_critic_still_gets_the_diagnosis(direct):
    runtime, manifest, _ = direct
    manifest["aggregate_config"]["synth_role"] = "plan-critic"
    dispatched = []
    runtime._fanout_synth_dispatched = lambda _: False
    runtime._dispatch_fanout_synth = lambda *args: dispatched.append(args[-1])
    evaluate(runtime, manifest)
    assert dispatched == ["plan-critic"]


def test_pinned_diagnosis_recovery_uses_the_existing_admission(direct, monkeypatch):
    runtime, manifest, admit = direct
    read = runtime.event_log.read_all
    before = len(read())

    def pinned():
        rows = read()
        trigger = next(e for e in rows if e.id == manifest["trigger_event_id"])
        trigger.payload["workflow_run_id"] = manifest["workflow_run_id"]
        return rows

    monkeypatch.setattr(runtime.event_log, "read_all", pinned)
    manifest["topology"] = "fanout_reader"
    runtime._evaluate_reader_fanout = lambda _: evaluate(runtime, manifest)

    snapshot = SimpleNamespace(manifests=[(manifest["fanout_id"], manifest)])
    for expected in (True, False):
        assert FanoutCoordinationMixin._recover_incomplete_reader_fanout_aggregates(
            runtime, pinned(), recovery_snapshot=snapshot,
        ) is expected
    receipt, = read()[before:]
    assert receipt.type == "fanout.aggregate.completed" and receipt.causation_id == admit.id
