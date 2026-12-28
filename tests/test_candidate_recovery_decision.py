"""Web owner decisions, Run Manager restart, Plan binding and progress."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tests.test_candidate_anchor_owner_wait import _mixed_history
from tests.test_run_manager import _config, _state
from zf.core.events import EventWriter, ZfEvent
from zf.runtime import candidate_recovery_plan as plans
from zf.runtime.candidate_recovery_decision import recovery_view
from zf.runtime.candidate_recovery_resume import APPLIED, reconcile_candidate_recovery
from zf.runtime.long_run_truth import _current_gate
from zf.runtime.operator_inbox import build_runtime_requests
from zf.runtime.supervisor_human_decisions import applied_human_decisions
from zf.runtime.recovery_case import build_recovery_case_projection
from zf.runtime.replan_resynth import plan_missing_replan_resynth_events
from zf.runtime.run_manager import _pending_human_decisions, run_manager_tick
from zf.runtime.workflow_activity import project_workflow_activity
from zf.web.projections.workspace import _project_action_envelope
from zf.web.server import _web_action


def _event(kind, key, cause=None, task=None, actor="zf-cli", **body):
    return ZfEvent(type=kind, id=key, actor=actor, origin="kernel", causation_id=cause, task_id=task,
                   correlation_id="R1", payload={"workflow_run_id": "R1", **body})


def _setup(tmp_path, monkeypatch):
    state, log, writer = _state(tmp_path)
    config = _config()
    config.workflow.admission_replan.enabled = True
    config.workflow.admission_replan.resynth_trigger = "prd.requested"
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "local-test-action")
    freeze, start, aggregate, failure, marker, result, action, recommendation, gate = _mixed_history()
    finding = {"finding_id": "F", "task_ids": ["A"], "product_repair_eligible": True,
               "evidence": {"allowed_scope": ["owned", "extra"]}}
    unknown = {"finding_id": "U", "operation_id": "reader", "task_ids": [], "product_repair_eligible": False, "evidence": {}}
    dispositions = [{"finding_id": k, "owner": "tester", "rationale": "check product", "next_action": "verify",
                     "classification": kind} for k, kind in (("F", "product_defect"), ("U", "execution_unknown"))]
    _, rows = plans.partition_product_tasks([finding, unknown], dispositions)
    shared = {**marker.payload, "feature_id": "root", "target_ref": freeze.payload["candidate_ref"],
              "flow_kind": "prd", "task_map_ref": "map", "plan_artifact_package_digest": "digest",
              "plan_artifact_package_ref": "package", "source_commit": "a" * 40,
              "rework_of": failure.id, "rework_attempt": 1, "task_ids": ["A"], "resume_scope": "failed_children_only"}
    ref = {"ref": "decision", "sha256": "digest"}
    marker = _event(marker.type, "marker", "prior", "root", **shared, orchestrator_operation_id="oa",
                    orchestrator_decision_ref=ref, rework_summary={"candidate_obligations": rows})
    rows = [
        _event("run.admission.admitted", "run"), freeze, start, aggregate, failure,
        _event("orchestrator.semantic.decision.admitted", "admit", "prior", operation_id="oa",
               decision="return_to_plan", checkpoint="semantic_failure", decision_ref=ref),
        marker, _event("prd.requested", "old", **shared, orchestrator_decision_ref=ref),
        _event("fanout.started", "plan-start", trigger_event_id="old", fanout_id="plan"),
        _event("fanout.aggregate.completed", "plan-end", status="failed", fanout_id="plan"),
        _event(result.type, result.id, "plan-end", **shared, fanout_id="plan"),
        action, recommendation,
        replace(gate, payload={**gate.payload, "action": "agent-recommendation",
                               "safe_resume_action": "agent_recommendation"}),
        _event("orchestrator.semantic.failure.requested", "duty", marker.id, "root", actor="run-manager",
               reader_marker_id=marker.id, reader_unresolved_finding_ids=["U"], reader_evidence_unresolved=True,
               task_map_generation="generation", target_stage_id="reader-obligation-followup",
               authorizes_delivery=False, reader_report_ref={"ref": "report", "sha256": "report"}),
        _event("orchestrator.semantic.decision.submitted", "submission", operation_id="review", source_event_id="duty"),
        _event("orchestrator.semantic.decision.admitted", "review", "submission", operation_id="review",
               decision="escalate", checkpoint="semantic_failure", decision_ref=ref),
        _event("human.escalate", "reader", "submission", orchestrator_operation_id="review",
               orchestrator_decision_ref=ref),
        _event("task.orphan_warning", "warning", task="root"),
        _event("task.orphaned", "orphan", "warning", "root"),
        ZfEvent(type="human.escalate", id="legacy", actor="orchestrator", task_id="root",
                payload={"reason": "orphaned", "failure_class": "orphaned_task"}),
    ]
    for row in rows:
        log.append(row)
    monkeypatch.setattr(plans, "_git_commit", lambda *args: "a" * 40)
    monkeypatch.setattr(plans, "aggregate_candidate_binding", lambda *_a, **_kw: {
        **shared, "candidate_ref": freeze.payload["candidate_ref"], "findings": [finding, unknown]})
    monkeypatch.setattr(plans, "hydrate_sidecar_ref", lambda *_a: SimpleNamespace(payload={"decision": "return_to_plan"}))
    monkeypatch.setattr(plans, "scope_review_options", lambda *_a: {
        "F": {"task_ids": ["A", "B"], "path_owners": {"owned": "B"}}})
    return state, log, writer, config


@pytest.fixture
def scene(tmp_path, monkeypatch):
    state, log, writer, config = _setup(tmp_path, monkeypatch)

    def view():
        return recovery_view(state, tmp_path, config, log.read_all(), "R1")

    def submit(v, decision="approve", token="local-test-action", **payload):
        envelope = _project_action_envelope("project", {"actor": "web", "project_id": "project", "payload": {
            "workflow_run_id": "R1", "plan_id": v["plan_id"], "revision": v["revision"],
            "decision": decision, "task_ids": ["A", "B"] if decision == "approve" else [],
            "reason": "Plan the scoped repair", **payload}})
        return _web_action(state, plans.ACTION, config=config, project_id="project", project_root=tmp_path,
                           authorization=None, x_zf_web_token=token, payload=envelope["payload"])

    def replay(sink=writer):
        return reconcile_candidate_recovery(state, tmp_path, sink, config, log.read_all(), None)

    return SimpleNamespace(**locals())


def test_owner_reviews_current_evidence_and_must_explicitly_decide(scene):
    v = scene.view()
    assert v["status"] == "waiting_human", v
    assert [g["event_id"] for g in v["gates"]] == ["gate", "reader", "legacy"]
    assert v["unassigned_paths"] == ["extra"]
    assert "owner-test" not in str(v)
    assert not scene.submit(v, token="wrong")["ok"]
    for change in [{"task_ids": ["A"]}, {"task_ids": ["B"]}, {"task_ids": ["A", "X"]},
                   {"task_ids": ["A", "B", "B"]}, {"reason": ""}, {"authorizes_delivery": True}]:
        assert not scene.submit(v, **change)["ok"]
    for action in ("pause", "decline", "rediagnose"):
        assert scene.submit(v, action)["ok"]
        assert not scene.submit(v)["ok"]
        v = scene.view()
        assert v["status"] == action
        assert not scene.replay()
        assert len(_pending_human_decisions(scene.log.read_all())) == 3
    response = scene.submit(v)
    assert response["event_id"] == scene.submit(v)["event_id"]
    assert not scene.submit(v, "pause")["ok"]
    assert scene.view()["status"] == "approved"
    assert project_workflow_activity(scene.log.read_all(), "R1")[0]["phase"] == "recovering"


@pytest.mark.parametrize("cut", ["orchestrator.replan_requested", "prd.requested", APPLIED])
def test_restart_at_each_boundary_with_single_trigger_and_exact_effect(scene, cut):
    class Crash(EventWriter):
        def append(self, event, **kwargs):
            event = super().append(event, **kwargs)
            if event.type == cut:
                raise RuntimeError("interrupt")
            return event

    assert scene.submit(scene.view())["ok"]
    with pytest.raises(RuntimeError, match="interrupt"):
        scene.replay(Crash(scene.log))
    assert not plan_missing_replan_resynth_events(scene.log.read_all(), config=scene.config)
    assert scene.replay()
    assert not scene.replay()
    rows = scene.log.read_all()
    assert not _pending_human_decisions(rows)
    assert _current_gate(rows, generation="", run_status="running")["status"] == "clear"
    assert set(applied_human_decisions(rows)) == {"gate", "reader", "legacy"}
    assert len([e for e in rows if e.type == APPLIED]) == 3
    trigger, = [e for e in rows if e.type == "prd.requested" and e.id != "old"]
    assert trigger.payload["rework_of"] == "plan-failed"
    assert trigger.payload["task_ids"] == ["A", "B"] and trigger.payload["rework_attempt"] == 2
    assert len(trigger.payload["rework_summary"]["candidate_obligations"]) == 2
    assert not trigger.payload.get("orchestrator_decision_ref")
    assert scene.view()["status"] == "executing"
    scene.writer.append(_event("fanout.started", "new", trigger_event_id=trigger.id, fanout_id="next"))
    scene.writer.append(_event("task_map.ready", "unrelated", fanout_id="other"))
    assert scene.view()["status"] == "verifying"
    scene.writer.append(_event("task_map.ready", "ready", fanout_id="next"))
    scene.writer.append(_event("task.pipeline.generation.admitted", "accepted",
                               trigger_event_id="ready", task_map_generation="new"))
    assert scene.view()["status"] == "recovered"
    assert build_recovery_case_projection(scene.log.read_all())["cases"][0]["status"] == "resolved"


@pytest.mark.parametrize("change", ["head", "new_plan", "unrelated_gate", "foreign_orphan", "disabled"])
def test_revalidates_before_consumption_without_dismissing_gates(scene, change, monkeypatch):
    assert scene.submit(scene.view())["ok"]
    if change == "head":
        monkeypatch.setattr(plans, "_git_commit", lambda *args: "b" * 40)
    elif change == "new_plan":
        scene.writer.append(_event("task_map.ready", "replacement"))
    elif change == "unrelated_gate":
        scene.writer.append(_event("human.escalate", "hold", decision_token="other", blocking_scope="run"))
    elif change == "foreign_orphan":
        scene.writer.append(ZfEvent(type="human.escalate", actor="orchestrator", task_id="root",
                                    payload={"failure_class": "orphaned_task", "reason": "other"}))
    else:
        scene.config.workflow.admission_replan.enabled = False
    assert scene.replay()
    assert not scene.replay()
    assert scene.view()["status"] == "failed"
    assert not any(e.type == APPLIED or e.payload.get("candidate_recovery_decision_id") for e in scene.log.read_all())


def test_registered_run_manager_tick_consumes_owner_decision(scene):
    assert scene.submit(scene.view())["ok"]
    run_manager_tick(state_dir=scene.state, writer=scene.writer, config=scene.config,
                     project_root=scene.tmp_path, spawn_repairs=False, action_filter={plans.ACTION})
    assert scene.view()["trigger_id"]


@pytest.mark.parametrize("status", ["blocked", "failed"])
def test_generic_failed_action_keeps_gate_retryable_without_false_applied(tmp_path, monkeypatch, status):
    state, log, writer = _state(tmp_path)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test")
    writer.emit("human.escalate", actor="run-manager", payload={"decision_token": "test", "blocking_scope": "run",
                "checkpoint_id": "check", "action": "workflow-batch-resume", "reason": "gate"})

    def approve():
        return _web_action(state, "human-decision-approve-controlled-action", payload={"decision_token": "test"},
                           authorization=None, x_zf_web_token="test", config=_config(), project_id="project")
    assert approve()["ok"]
    with patch("zf.runtime.run_manager._execute_controlled_run_action", return_value=status) as effect:
        for _ in range(2):
            run_manager_tick(state_dir=state, writer=writer, config=_config(), spawn_repairs=False, auto_execute=False)
        effect.assert_called_once()
    events = log.read_all()
    assert not any(e.type == APPLIED for e in events)
    assert len(_pending_human_decisions(events)) == 1
    assert _current_gate(events, generation="", run_status="running")["status"] == "blocked"
    assert [r["status"] for r in build_runtime_requests(state, events) if r["kind"] == "human_decision"] == ["pending"]
    assert approve()["ok"]


def test_interrupted_marker_cannot_publish_after_gate_change_and_can_be_reviewed_again(scene):
    class StopAfterMarker(EventWriter):
        def append(self, event, **kwargs):
            event = super().append(event, **kwargs)
            if event.type == "orchestrator.replan_requested":
                raise RuntimeError("interrupted")
            return event

    assert scene.submit(scene.view())["ok"]
    with pytest.raises(RuntimeError):
        scene.replay(StopAfterMarker(scene.log))
    scene.writer.append(_event("human.escalate", "hold", decision_token="extra", blocking_scope="run"))
    assert scene.replay()
    assert scene.view()["status"] == "failed"
    assert len(_pending_human_decisions(scene.log.read_all())) == 4
    scene.writer.append(_event(APPLIED, "resolved", actor="run-manager", decision_token="extra"))
    assert scene.submit(scene.view(), "rediagnose")["ok"]
    assert scene.submit(scene.view())["ok"]
    assert scene.replay()
    assert len([e for e in scene.log.read_all() if e.type == "prd.requested" and e.id != "old"]) == 1


def test_failure_after_dispatch_cannot_be_reported_as_recovered(scene):
    assert scene.submit(scene.view())["ok"]
    scene.replay()
    trigger = scene.view()["trigger_id"]
    scene.writer.append(_event("fanout.started", "start2", trigger_event_id=trigger, fanout_id="second"))
    scene.writer.append(_event("prd.plan.failed", "failed2", fanout_id="second", reason="remaining conflict"))
    assert scene.view()["status"] == "failed" and scene.view()["blocker"] == "remaining conflict"
    assert not scene.replay()
