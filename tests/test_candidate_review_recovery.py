"""A received OA decision is not a recovery receipt. Exercise the original handoff."""

from dataclasses import replace

import pytest

from tests.test_candidate_aggregate_review import _mixed
from tests.test_orchestrator_agent_semantic_failure import _submit_rework
from zf.core.events import EventWriter, ZfEvent
from zf.runtime.candidate_aggregate_review import candidate_review_binding
from zf.runtime.candidate_recovery_decision import recovery_view
from zf.runtime.candidate_recovery_plan import ACTION, DECISION
from zf.runtime.candidate_recovery_resume import APPLIED, reconcile_candidate_recovery
from zf.runtime.candidate_rejected_review import REQUEST
from zf.runtime.candidate_review_effect import review_effect
from zf.runtime.orchestrator_agent_decision_apply import apply_orchestrator_agent_decision
from zf.runtime.orchestrator_agent_semantic_failure import request_semantic_failure_checkpoint
from zf.runtime.recovery_case import build_recovery_case_projection
from zf.runtime.run_manager import _settle_pending_action_effects, run_manager_tick
from zf.runtime.workflow_activity import project_workflow_activity
from zf.web.projections.workspace import _project_action_envelope
from zf.web.server import _web_action

RUN = "run-semantic-1"


def _request(tmp_path):
    rt, failure, _ = _mixed(tmp_path)
    rt.event_writer.default_origin = "kernel"
    rt.event_writer.emit("run.admission.admitted", payload={"workflow_run_id": RUN})
    run_manager_tick(state_dir=rt.state_dir, writer=rt.event_writer, config=rt.config,
                     project_root=tmp_path, event_log=rt.event_log, spawn_repairs=False)
    events = rt.event_log.read_all()
    req, = [e for e in events if e.type == REQUEST]
    pending, = [e for e in events if e.type == "run.manager.action.effect.pending"]
    checkpoint = request_semantic_failure_checkpoint(rt, req)
    bound = candidate_review_binding(rt.state_dir, rt.config, events, failure)
    rows = [{"finding_id": f["finding_id"],
             "classification": "product_defect" if f["product_repair_eligible"] else "execution_unknown",
             "owner": "planner", "next_action": "verify", "rationale": "Same frozen candidate"}
            for f in bound["findings"]]
    decision = _submit_rework(rt, checkpoint, action="return_to_plan", directive_fields={"finding_dispositions": rows})
    return rt, pending, decision, rows


def test_review_receipt_requires_scope_and_published_replan(tmp_path):
    rt, pending, decision, _ = _request(tmp_path)
    assert apply_orchestrator_agent_decision(rt, decision)["applied"]
    events = rt.event_log.read_all()
    assert review_effect(events, pending.payload)[1]
    assert review_effect(events, {**pending.payload, "task_map_generation": "stale"}) == (None, False)
    assert review_effect(events, {**pending.payload, "effect_request_event_id": "foreign"}) == (None, False)
    without_marker = [e for e in events if e.type != "orchestrator.replan_requested"]
    assert not review_effect(without_marker, pending.payload)[1]
    assert _settle_pending_action_effects(events, rt.event_writer) == 1
    assert _settle_pending_action_effects(rt.event_log.read_all(), rt.event_writer) == 0
    assert rt.event_log.read_all()[-1].payload["observed_event_type"] == "orchestrator.semantic.decision.applied"

    def case_status():
        cases = build_recovery_case_projection(rt.event_log.read_all())["cases"]
        return next(c["status"] for c in cases if c["recovery_case_id"] == pending.payload["recovery_case_id"])

    def active_review():
        observed = [replace(e, origin="") if e.type == "orchestrator.semantic.decision.submitted" else e
                    for e in rt.event_log.read_all()]
        activity, _ = project_workflow_activity(observed, RUN)
        return pending.payload["recovery_case_id"] in activity["recovery_case_ids"]

    assert case_status() == "verifying"
    assert active_review()
    plan, = [e for e in events if e.type in {"prd.requested", "prd.plan.requested"}]
    for source in ["unrelated", plan.id]:
        rt.event_writer.emit("fanout.started", actor="zf-cli", payload={
            "workflow_run_id": RUN, "fanout_id": source, "trigger_event_id": source})
        ready = rt.event_writer.emit("task_map.ready", actor="zf-cli", payload={
            "workflow_run_id": RUN, "fanout_id": source})
        rt.event_writer.emit("task.pipeline.generation.admitted", actor="zf-cli", payload={
            "workflow_run_id": RUN, "trigger_event_id": ready.id, "task_map_generation": "new"})
        assert (case_status() == "resolved") == (source == plan.id)
        assert not active_review()  # Both supersession and resolution end the previous recovery.


@pytest.fixture
def rejected(tmp_path, monkeypatch):
    rt, pending, decision, rows = _request(tmp_path)

    def legacy(*args, **kw):
        raise ValueError("unknown or blocked execution cannot authorize product repair")

    with monkeypatch.context() as old:
        old.setattr("zf.runtime.candidate_finding_partition.partition_candidate_findings", legacy)
        assert apply_orchestrator_agent_decision(rt, decision)["applied"] is False
    refused, = [e for e in rt.event_log.read_all() if e.type == "orchestrator.semantic.rework.rejected"]
    monkeypatch.setattr("zf.runtime.candidate_rejected_review._git_commit", lambda *_: "c" * 40)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "token")
    return rt, pending, refused, rows


def test_no_false_success_from_admission_or_rejected_application(rejected):
    rt, pending, refused, _ = rejected
    events = rt.event_log.read_all()
    admitted = next(e for e in events if e.type == "orchestrator.semantic.decision.admitted")
    assert review_effect(events[:events.index(admitted)+1], pending.payload) == (None, False)
    assert review_effect(events, pending.payload) == (refused, False)
    assert not review_effect([e for e in events if e.id not in (admitted.id, refused.id)], pending.payload)[1]
    legacy = replace(pending, type="run.manager.action.effect.passed", id="old-success",
                     payload={**pending.payload, "effect_pending_event_id": pending.id,
                              "observed_event_id": admitted.id, "status": "passed"})
    cases = build_recovery_case_projection([*events, legacy])["cases"]
    case = next(c for c in cases if c["recovery_case_id"] == pending.payload["recovery_case_id"])
    assert case["status"] == "open" and case["effect_recheck"] == refused.id
    assert _settle_pending_action_effects(events, rt.event_writer) == 1
    assert rt.event_log.read_all()[-1].type == "run.manager.action.effect.failed"


def _offer(rt, refused):
    common = {"workflow_run_id": RUN, "failure_class": "orchestrator_semantic_rework_rejected"}
    writer = rt.event_writer
    prompt = writer.emit("run.manager.action.planned", actor="run-manager", payload={
        **common, "source_event_ids": [refused.id], "request_id": "diagnose", "recovery_case_id": "reason"})
    rec = writer.append(ZfEvent(type="run.manager.agent.recommendation", actor="run-manager", origin="worker",
        payload={**prompt.payload}))
    writer.emit("human.escalate", actor="run-manager", payload={
        **common, "blocking_scope": "run", "action": "agent-recommendation",
        "safe_resume_action": "agent_recommendation", "decision_token": "explicit",
        "checkpoint_id": "recommendation:" + rec.id, "source_event_ids": [rec.id]})
    return recovery_view(rt.state_dir, rt.project_root, rt.config, rt.event_log.read_all(), RUN)


def _submit(rt, view, **updates):
    payload = _project_action_envelope("fixture", {"actor": "web", "project_id": "fixture", "payload": {
        "workflow_run_id": RUN, "plan_id": view["plan_id"], "revision": view["revision"],
        "reason": "Review previously rejected evidence", "decision": "approve", "task_ids": [], **updates}})
    return _web_action(rt.state_dir, ACTION, config=rt.config, project_id="fixture", project_root=rt.project_root,
                       authorization=None, x_zf_web_token="token", payload=payload["payload"])


@pytest.mark.parametrize("fault", ["", "stale", "unexpected_gate", "crash", "direct_repair"])
def test_review_restarts_once_through_owner_action(rejected, monkeypatch, fault):
    rt, _, refused, rows = rejected
    view = _offer(rt, refused)
    assert view.get("mode") == "review_only" and not view["blocker"], view
    assert not _submit(rt, view, task_ids=["TASK-1"])["ok"]
    assert _submit(rt, view)["ok"]
    assert _submit(rt, view)["ok"]
    if fault == "stale":
        monkeypatch.setattr("zf.runtime.candidate_rejected_review._git_commit", lambda *_: "a" * 40)
    if fault == "unexpected_gate":
        rt.event_writer.emit("human.escalate", actor="run-manager", payload={
            "blocking_scope": "run", "workflow_run_id": RUN, "decision_token": "other"})

    def restart(writer):
        return reconcile_candidate_recovery(rt.state_dir, rt.project_root, writer, rt.config,
                                            rt.event_log.read_all(), None)

    if fault == "crash":
        class Interrupt(EventWriter):
            def append(self, e, **kwargs):
                stored = super().append(e, **kwargs)
                if e.type == REQUEST:
                    raise RuntimeError("exit before receipt")
                return stored

        with pytest.raises(RuntimeError, match="exit before receipt"):
            restart(Interrupt(rt.event_log))
    assert restart(rt.event_writer)
    assert not restart(rt.event_writer)
    events = rt.event_log.read_all()
    assert sum(e.type == DECISION for e in events) == 1
    triggers = [e for e in events if e.type == REQUEST and e.payload.get("candidate_recovery_decision_id")]
    if fault in {"stale", "unexpected_gate"}:
        assert not triggers and not any(e.type == APPLIED for e in events)
        return
    trigger, = triggers
    assert len([e for e in events if e.type == APPLIED]) == 1
    prepared = request_semantic_failure_checkpoint(rt, trigger)
    assert prepared.operation_id != refused.payload["operation_id"]
    if fault == "direct_repair":
        fresh = _submit_rework(rt, prepared, action="rework")
        denied = apply_orchestrator_agent_decision(rt, fresh)
        assert not denied["applied"] and "owner review" in denied["reason"]
        assert not any(e.type == "orchestrator.replan_requested" for e in rt.event_log.read_all())
        return
    fresh = _submit_rework(rt, prepared, action="return_to_plan", directive_fields={"finding_dispositions": rows})
    result = apply_orchestrator_agent_decision(rt, fresh)
    assert result["applied"], result
    assert apply_orchestrator_agent_decision(rt, fresh) == result
    assert sum(e.type == "orchestrator.replan_requested" for e in rt.event_log.read_all()) == 1
    def current():
        return recovery_view(rt.state_dir, rt.project_root, rt.config, rt.event_log.read_all(), RUN)

    assert current()["status"] == "verifying"
    plan_id = current()["plan_trigger_id"]
    for kind, body in (("fanout.started", {"trigger_event_id": plan_id}), ("task_map.ready", {})):
        ready = rt.event_writer.emit(kind, actor="zf-cli", payload={
            **body, "workflow_run_id": RUN, "fanout_id": "successor"})
    for key, generation in [("other", "new"), (ready.id, view["task_map_generation"]), (ready.id, "new")]:
        rt.event_writer.emit("task.pipeline.generation.admitted", actor="zf-cli", payload={
            "workflow_run_id": RUN, "trigger_event_id": key, "task_map_generation": generation})
        assert current()["status"] == ("recovered" if key == ready.id and generation == "new" else "verifying")
    rt.event_writer.emit("run.completed", actor="zf-cli", payload={"workflow_run_id": RUN})
    assert current()["status"] == "recovered"


@pytest.mark.parametrize("fault", ["", "wrong_run", "wrong_failure", "old_attempt", "wrong_scope",
                                  "wrong_baseline", "lost_evidence", "wrong_ready", "untrusted"])
def test_review_tracks_only_bound_kernel_retry_after_map_admission_failure(fault):
    from zf.runtime.candidate_review_effect import review_plan_progress

    def event(kind, key, cause=None, **fields):
        return ZfEvent(type=kind, id=key, actor="zf-cli", origin="kernel", causation_id=cause,
                       payload={"workflow_run_id": RUN, **fields})

    outcome = event("orchestrator.semantic.decision.applied", "effect", "submitted",
                    semantic_replan_event_ids=["marker", "first"], decision_ref="decision")
    scope = dict(task_map_generation="old", plan_artifact_package_digest="package",
                 task_ids=["A"], source_commit="frozen", resume_scope="failed_children_only",
                 rework_summary={"failure_fingerprint": "fp", "candidate_obligations": ["finding"]})
    events = [
        event("orchestrator.replan_requested", "marker", "submitted", candidate_failure_id="failed", **scope),
        event("prd.requested", "first", rework_of="failed", orchestrator_decision_ref="decision",
              rework_attempt=1, **scope),
        outcome,
        event("fanout.started", "start", trigger_event_id="first", fanout_id="one"),
        event("task_map.ready", "ready", fanout_id="one"),
        event("prd.plan.failed", "rejected", "ready", trigger_event_id="ready",
              failure_scope="plan_admission", reason="invalid package"),
    ]
    assert review_plan_progress(events, outcome)["status"] == "failed"
    retry = event("prd.requested", "second", "rejected", rework_of="ready", rework_attempt=2,
                  fanout_id="one", **scope)
    retry.payload.update({
        "wrong_run": {"workflow_run_id": "elsewhere"}, "old_attempt": {"rework_attempt": 1},
        "wrong_scope": {"task_ids": ["B"]}, "wrong_baseline": {"source_commit": "another"},
        "lost_evidence": {"rework_summary": {}}, "wrong_ready": {"rework_of": "unrelated"},
    }.get(fault, {}))
    if fault == "wrong_failure":
        retry.causation_id = "other"
    if fault == "untrusted":
        retry.origin = "agent"
    events.extend([retry, event("fanout.started", "again", trigger_event_id="second", fanout_id="two"),
                   event("task_map.ready", "ready2", fanout_id="two")])
    result = review_plan_progress(events, outcome)
    assert result["status"] == ("failed" if fault else "verifying")
    events.append(event("task.pipeline.generation.admitted", "new", trigger_event_id="ready2",
                        task_map_generation="new", fanout_id="two"))
    result = review_plan_progress(events, outcome)
    assert result["status"] == ("failed" if fault else "recovered")
    if not fault:
        assert result["fanout_id"] == "two" and "blocker" not in result
