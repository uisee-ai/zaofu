"""Task recovery readers share a Run, not one retry counter or terminal."""
from types import SimpleNamespace

import pytest
from pathlib import Path

from zf.core.events import ZfEvent
from zf.runtime.stage_failure_replan import STAGE_REPLAN_CAP, plan_reader_stage_replan
from zf.runtime.reader_task_recovery_scope import ReaderTaskRecoveryScopes


def config():
    return SimpleNamespace(workflow=SimpleNamespace(stages=[SimpleNamespace(
        id="prd-post-verify-discovery", attempt_domain="task", topology="fanout_reader",
        trigger="flow.discovery.requested", failure_event="",
        aggregate=SimpleNamespace(success_event="flow.discovery.completed", failure_event="flow.discovery.failed"),
    )]))


def chain(task="A", operation="impl-A", run="run", *, admitted=True):
    source = ZfEvent(type="dev.blocked", task_id=task, payload={
        "workflow_run_id": run, "operation_id": operation, "task_pipeline_stage": "impl",
    })
    admission = ZfEvent(type="workflow.call.result.admitted", payload={
        "workflow_run_id": run, "operation_id": operation, "source_event_id": source.id,
        "admission_status": "admitted", "semantic_verdict": "blocked",
    })
    trigger = ZfEvent(type="flow.discovery.requested", task_id=task, payload={
        "workflow_run_id": run, "task_id": task, "pdd_id": "PDD", "rework_of": source.id,
        "target_ref": "partial-" + task,
    })
    failure = ZfEvent(type="flow.discovery.failed", payload={
        "workflow_run_id": run, "pdd_id": "PDD", "rework_of": source.id,
        "affected_task_ids": [task], "reason": "bounded task issue",
    })
    return [source, *([admission] if admitted else []), trigger, failure]


@pytest.mark.parametrize("task,operation", [("B", "impl-B"), ("A", "impl-A-next")])
def test_other_task_or_failed_operation_does_not_consume_cap(task, operation):
    other = chain(task, operation)
    historical = other + [ZfEvent(type="flow.discovery.failed", payload=dict(other[-1].payload))
                          for _ in range(STAGE_REPLAN_CAP)]
    current = chain()
    retry, reason = plan_reader_stage_replan(config(), historical + current, current[-1])
    assert retry is not None, reason
    assert retry.payload["rework_attempt"] == 1
    assert retry.payload["task_id"] == "A"


def test_same_causal_chain_keeps_cap_after_new_reader_attempts():
    events = chain()
    for _ in range(STAGE_REPLAN_CAP):
        prior = events[-1]
        retry, _ = plan_reader_stage_replan(config(), events, prior)
        assert retry is not None
        events += [retry, ZfEvent(type="flow.discovery.failed", payload={
            "workflow_run_id": "run", "pdd_id": "PDD", "rework_of": prior.id,
        })]
    retry, reason = plan_reader_stage_replan(config(), events, events[-1])
    assert retry is None and reason == "cap_exhausted"


def _rejected_task_gap():
    source, admission, request, discovery = chain()
    stage = "prd-post-verify-discovery"
    request.payload.update(source="run_manager_semantic_replan", supersedes_task_ids=["A"],
                           task_map_ref="original", candidate_head_commit="partial-A",
                           task_map_generation="old", recovery_context_ref="context.json")
    start = ZfEvent(type="fanout.started", causation_id=request.id, payload={
        "trigger_event_id": request.id, "fanout_id": "reader", "stage_id": stage,
    })
    discovery.payload.update(fanout_id="reader", stage_id=stage, task_map_generation="old")
    gap = ZfEvent(type="flow.gap_plan.ready", causation_id=discovery.id,
                  payload={"source_event_id": discovery.id, "task_map_generation": "old"})
    ready = ZfEvent(type="task_map.ready", payload={
        "source": "gap_plan_bridge", "source_event_id": gap.id, "gap_event_type": gap.type,
        "resume_scope": "gap_tasks_only", "supersedes_task_map_generation": "old",
        "task_ids": ["FIX", "R1"], "task_map_ref": "rejected", "task_map_generation": "new",
    })
    failure = ZfEvent(type="flow.discovery.failed", causation_id=ready.id, payload={
        "stage_id": stage, "failure_scope": "plan_admission", "trigger_event_id": ready.id,
        "task_map_ref": "rejected", "resume_scope": "gap_tasks_only", "gap_event_type": gap.type,
        "reason": "partition missing",
    })
    for e in [request, start, discovery, gap, ready, failure]:
        e.origin = "kernel"
        e.actor = "run-manager" if e is request else "zf-cli"
        e.correlation_id = "semantic-scope"
        e.payload.update(pdd_id="PDD", trace_id=e.correlation_id, target_ref="partial-A")
        if e is not failure:
            e.payload["workflow_run_id"] = "run"
    return [source, admission, request, start, discovery, gap, ready, failure]


@pytest.mark.parametrize("legacy", [True, False])
def test_writer_rejection_replays_original_task_discovery_once(legacy):
    rows = _rejected_task_gap()
    if not legacy:
        rows[-1].payload["workflow_run_id"] = "run"
    retry, reason = plan_reader_stage_replan(config(), rows, rows[-1])
    assert retry, reason
    assert retry.type == "flow.discovery.requested"
    assert retry.causation_id == rows[-1].id
    assert retry.payload["workflow_run_id"] == "run"
    assert retry.payload["task_id"] == "A"
    assert retry.payload["task_map_ref"] == "original"
    assert retry.payload["task_map_generation"] == "old"
    assert retry.payload["recovery_context_ref"] == "context.json"
    assert retry.payload["supersedes_task_ids"] == ["A"]
    assert retry.payload["rework_feedback"][0]["message"] == "partition missing"
    assert "task_ids" not in retry.payload
    assert plan_reader_stage_replan(config(), rows + [retry], rows[-1])[0] is None


@pytest.mark.parametrize("variant", ["foreign", "actor", "no_cause", "other_head", "unadmitted", "other_map"])
def test_writer_discovery_recovery_requires_the_same_admitted_task_chain(variant):
    rows = _rejected_task_gap()
    if variant == "foreign":
        rows[-1].payload["workflow_run_id"] = "other-run"
    if variant == "actor":
        rows[-2].origin = "worker"
    if variant == "no_cause":
        rows[-1].causation_id = None
    if variant == "other_head":
        rows[2].payload["target_ref"] = "other"
    if variant == "unadmitted":
        rows.pop(1)
    if variant == "other_map":
        rows[-2].payload["supersedes_task_map_generation"] = "unrelated"
    assert plan_reader_stage_replan(config(), rows, rows[-1])[0] is None


@pytest.mark.parametrize("variant", ["web", "worker", "malformed", "changed", "wrong_action", "wrong_checkpoint"])
def test_operator_can_only_add_feedback_to_the_selected_stage_retry(tmp_path, monkeypatch, variant):
    from zf.core.events import EventLog, EventWriter
    from zf.runtime.control_actions import ControlledActionService
    from zf.runtime.workflow_resume import build_workflow_resume_checkpoints

    monkeypatch.setattr("zf.integrations.controller.execution.check_project", lambda _: None)
    log = EventLog(tmp_path / "events.jsonl")
    rows = _rejected_task_gap()
    for e in rows:
        log.append(e)
    from zf.core.config.schema import FanoutAggregateConfig, WorkflowStageConfig
    from tests.test_run_manager import _config

    cfg = _config()
    cfg.workflow.stages = [WorkflowStageConfig(
        id="prd-post-verify-discovery", trigger="flow.discovery.requested",
        topology="fanout_reader", attempt_domain="task",
        aggregate=FanoutAggregateConfig(success_event="flow.discovery.completed",
                                        failure_event="flow.discovery.failed"),
    )]
    checkpoints = build_workflow_resume_checkpoints(tmp_path, cfg, events=log.read_all(), tasks=[])
    selected = next(c for c in checkpoints if c.blocking_event_id == rows[-1].id)
    body = {"checkpoint_id": selected.idempotency_key, "safe_resume_action": "needs_stage_replan",
            "operator_feedback": ["Combine the fix and its independent checks."]}
    if variant == "malformed":
        body["operator_feedback"] = "unstructured"
    if variant == "wrong_action":
        body["safe_resume_action"] = "trigger_next_batch"
    if variant == "wrong_checkpoint":
        body["checkpoint_id"] = "missing"
    actor = "worker" if variant == "worker" else "web"
    name = "workflow-batch-resume"
    req = ZfEvent(type="web.action.requested", actor=actor, payload={"action": name, "request": body})
    log.append(req)
    if variant == "changed":
        body = {**body, "operator_feedback": ["Different guidance"]}
    service = ControlledActionService(tmp_path, EventWriter(log), config=cfg, actor=actor)
    result = service._workflow_batch_resume(requested=req, action=name, requested_action=name, payload=body)
    retries = [e for e in log.read_all() if e.type == "flow.discovery.requested" and e.causation_id == rows[-1].id]
    if variant != "web":
        assert not retries
        return
    assert result["ok"] and len(retries) == 1
    retry = retries[0]
    assert retry.payload["operator_feedback"] == body["operator_feedback"]
    assert retry.payload["rework_feedback"][0]["message"] == "partition missing"
    assert retry.payload["rework_feedback"][-1]["source_event_id"] == req.id
    assert retry.payload["supersedes_task_ids"] == ["A"]


@pytest.mark.parametrize("case", [
    "web", "missing", "duplicate", "wrong_run", "worker", "wrong_result",
    "too_late", "other_failure", "unbound", "wrong_incident",
])
def test_task_discovery_checks_the_specific_web_resume_receipt(case):
    rows = _rejected_task_gap()
    trigger = rows[2]
    trigger.origin = ""
    trigger.actor = "zf-cli"
    prior = ZfEvent(
        type="flow.discovery.failed", actor="zf-cli", origin="kernel",
        correlation_id=trigger.correlation_id, causation_id="previous-ready",
        payload={"failure_scope": "plan_admission", "workflow_run_id": "run",
                 "trigger_event_id": "previous-ready", "plan_admission_incident_id": "incident",
                 "source_event_id": rows[0].id, "pdd_id": "PDD", "target_ref": "partial-A"},
    )
    trigger.payload.update(plan_admission_incident_id="incident", rework_of=prior.causation_id)
    trigger.causation_id = prior.id
    receipt = ZfEvent(
        type="workflow.resume.applied", actor="zf-cli", causation_id=prior.id,
        correlation_id=trigger.correlation_id,
        payload={"workflow_run_id": "run", "mode": "stage_replan_trigger",
                 "safe_resume_action": "needs_stage_replan", "blocking_event_id": prior.id,
                 "replan_event_type": trigger.type, "replan_event_id": trigger.id},
    )
    rows.insert(2, prior)
    if case != "missing":
        rows.insert(5 if case == "too_late" else 4, receipt)
    if case == "duplicate":
        from dataclasses import replace
        rows.insert(4, replace(receipt, id="another-receipt"))
    if case == "wrong_run":
        receipt.payload["workflow_run_id"] = "another"
    if case == "worker":
        trigger.origin = "worker"
    if case == "wrong_result":
        receipt.payload["mode"] = "stage_replan_noop"
    if case == "other_failure":
        receipt.causation_id = "different"
    if case == "unbound":
        prior.origin = ""
    if case == "wrong_incident":
        trigger.payload["plan_admission_incident_id"] = "different"
    rows.insert(2, ZfEvent(
        id="previous-ready", type="task_map.ready", origin="kernel", actor="zf-cli",
        correlation_id=trigger.correlation_id, payload={
            "source_event_id": rows[0].id, "pdd_id": "PDD", "target_ref": "partial-A",
            "workflow_run_id": "run", "supersedes_task_map_generation": "old",
        },
    ))
    result, reason = plan_reader_stage_replan(config(), rows, rows[-1])
    if case == "web":
        assert result, reason
        assert result.payload["supersedes_task_ids"] == ["A"]
        assert result.payload["task_map_ref"] == "original"
    else:
        assert result is None


def test_other_task_success_cannot_reset_failed_chain():
    current = chain()
    events = current + [ZfEvent(type="flow.discovery.failed", payload=dict(current[-1].payload))]
    other = chain("B", "impl-B")
    events += other[:-1] + [ZfEvent(type="flow.discovery.completed", payload=dict(other[-1].payload))]
    failure = ZfEvent(type="flow.discovery.failed", payload=dict(current[-1].payload))
    retry, reason = plan_reader_stage_replan(config(), events + [failure], failure)
    assert retry is None and reason == "cap_exhausted"


def test_affected_task_claim_alone_does_not_create_local_authority():
    events = chain(admitted=False)
    events += [ZfEvent(type="flow.discovery.failed", payload={**events[-1].payload,
               "affected_task_ids": ["invented-" + str(n)]}) for n in range(STAGE_REPLAN_CAP)]
    retry, reason = plan_reader_stage_replan(config(), events, events[-1])
    assert retry is None and reason == "cap_exhausted"


@pytest.mark.parametrize("field,value", [
    ("operation_id", "unrelated-operation"),
    ("workflow_run_id", "unrelated-run"),
    ("admission_status", "rejected"),
    ("semantic_verdict", "passed"),
])
def test_mismatched_or_unadmitted_root_does_not_create_scope(field, value):
    events = chain()
    events[1].payload[field] = value
    assert ReaderTaskRecoveryScopes(events).get(events[-1]) is None


def test_cross_run_child_cannot_poison_valid_ancestor_scope():
    events = chain()
    child = ZfEvent(type="flow.discovery.failed", payload={
        "workflow_run_id": "another-run", "rework_of": events[-1].id,
    })
    scopes = ReaderTaskRecoveryScopes(events + [child])
    assert scopes.get(child) is None
    assert scopes.get(events[-1]) == ("run", "A", "impl-A")


def test_cycle_has_no_local_authority():
    events = chain()
    a = ZfEvent(type="flow.discovery.failed", payload={})
    b = ZfEvent(type="flow.discovery.requested", payload={"rework_of": a.id})
    a.payload["rework_of"] = b.id
    scopes = ReaderTaskRecoveryScopes(events + [a, b])
    assert scopes.get(a) is None
    assert scopes.get(b) is None


def test_aggregate_uses_unique_fanout_origin_without_freeform_task_claim():
    events = chain()
    started = ZfEvent(type="fanout.started", payload={
        "fanout_id": "reader-1", "trigger_event_id": events[-2].id,
    })
    aggregate = ZfEvent(type="flow.discovery.failed", payload={
        "fanout_id": "reader-1", "workflow_run_id": "run",
    })
    assert ReaderTaskRecoveryScopes(events + [started, aggregate]).get(aggregate) == (
        "run", "A", "impl-A",
    )
    ambiguous = ZfEvent(type="fanout.started", payload={
        "fanout_id": "reader-1", "trigger_event_id": "different-trigger",
    })
    assert ReaderTaskRecoveryScopes(events + [started, ambiguous, aggregate]).get(aggregate) is None


def test_task_reader_cap_through_runtime_keeps_run_and_other_tasks_live(tmp_path: Path):
    from zf.core.config.schema import (
        FanoutAggregateConfig, ProjectConfig, RoleConfig, SessionConfig,
        WorkflowConfig, WorkflowStageConfig, ZfConfig,
    )
    from zf.core.events.log import EventLog
    from zf.core.state.session import SessionStore
    from zf.core.task.schema import Task
    from zf.core.task.store import TaskStore
    from zf.runtime.orchestrator import Orchestrator
    from zf.runtime.tmux import TmuxSession
    from zf.runtime.transport import TmuxTransport
    from zf.runtime.workflow_anchor import mark_workflow_managed_task
    from zf.runtime.escalation_terminal import converge_unrecoverable_escalations
    from zf.runtime.run_manager import _pending_human_decisions, _blocking_human_decisions

    state_dir = tmp_path / ".zf"
    (state_dir / "memory").mkdir(parents=True)
    SessionStore(state_dir / "session.yaml").create(project_root=str(tmp_path))
    store = TaskStore(state_dir / "kanban.json")
    for task_id in ("PDD", "A", "B"):
        store.add(mark_workflow_managed_task(Task(
            id=task_id, title=task_id, status="in_progress",
        )))
    log = EventLog(state_dir / "events.jsonl")
    log.append(ZfEvent(type="run.goal.started", task_id="PDD", correlation_id="run",
                       payload={"run_id": "run", "objective": "deliver"}))
    events = chain()
    for _ in range(STAGE_REPLAN_CAP):
        events.append(ZfEvent(type="flow.discovery.failed", payload=dict(events[-1].payload)))
    for event in events:
        log.append(event)
    cfg = ZfConfig(
        project=ProjectConfig(name="reader-cap"),
        session=SessionConfig(tmux_session="reader-cap"),
        roles=[RoleConfig(name="planner", backend="mock")],
        workflow=WorkflowConfig(stages=[WorkflowStageConfig(
            id="prd-post-verify-discovery", trigger="flow.discovery.requested",
            topology="fanout_reader", attempt_domain="task",
            aggregate=FanoutAggregateConfig(success_event="flow.discovery.completed",
                                            failure_event="flow.discovery.failed"),
        )]),
    )
    orch = Orchestrator(state_dir, cfg, TmuxTransport(
        TmuxSession(session_name="reader-cap", dry_run=True),
    ))
    orch.run_once(events=[events[-1]])
    # The periodic convergence path must also respect the task-local escalation.
    converge_unrecoverable_escalations(log.read_all(), writer=orch.event_writer,
                                       task_store=store, request_autoresearch=True)
    output = log.read_all()
    escalations = [event for event in output if event.type == "human.escalate"
                   and event.payload.get("source_event_id") == events[-1].id]
    assert len(escalations) == 1
    escalation = escalations[0]
    assert escalation.task_id == "A"
    assert escalation.payload["source_event_id"] == events[-1].id
    assert escalation.payload["failed_operation_id"] == "impl-A"
    assert escalation.payload["failure_scope"] == "task"
    assert escalation.payload["operator_required"] is True
    assert escalation.payload["max_auto_attempts"] == 0
    pending = _pending_human_decisions([escalation])
    assert len(pending) == 1 and pending[0]["task_id"] == "A"
    assert _blocking_human_decisions([escalation]) == []
    assert not any(event.type in {"run.goal.blocked", "run.manager.autoresearch.requested"}
                   for event in output)
    assert all(store.get(task_id).status == "in_progress" for task_id in ("PDD", "B"))


@pytest.mark.parametrize("case", ["current", "stale", "replaced", "foreign", "untrusted", "terminal"])
def test_recover_missed_task_cap_hands_off_only_current_failure(tmp_path, monkeypatch, case):
    from zf.core.config.schema import FanoutAggregateConfig, WorkflowStageConfig
    from zf.core.events import EventLog, EventWriter
    from zf.runtime.control_actions import ControlledActionService
    from zf.runtime.workflow_resume import build_workflow_resume_checkpoints
    from tests.test_run_manager import _config

    monkeypatch.setattr("zf.integrations.controller.execution.check_project", lambda _: None)
    log = EventLog(tmp_path / "events.jsonl")
    cfg = _config()
    cfg.workflow.stages = [WorkflowStageConfig(
        id="prd-post-verify-discovery", trigger="flow.discovery.requested",
        topology="fanout_reader", attempt_domain="task",
        aggregate=FanoutAggregateConfig(success_event="flow.discovery.completed",
                                        failure_event="flow.discovery.failed"),
    )]
    rows = _rejected_task_gap()
    rows[2].payload["rework_attempt"] = STAGE_REPLAN_CAP
    failure = rows[-1]
    if case == "untrusted":
        failure.actor = "worker"
    if case == "foreign":
        rows[-2].payload["workflow_run_id"] = "other"
    if case in {"stale", "terminal", "replaced"}:
        kind = {"stale": "task_map.ready", "terminal": "run.goal.completed",
                "replaced": "flow.discovery.requested"}[case]
        rows.append(ZfEvent(type=kind, payload={"workflow_run_id": "run", "task_id": "A"}))
    for event in rows:
        log.append(event)

    def handoffs():
        return [row for row in build_workflow_resume_checkpoints(tmp_path, cfg, events=log.read_all(), tasks=[])
                if row.blocking_event_id == failure.id and row.safe_resume_action == "handoff_exhausted_task_replan"]

    if case != "current":
        assert not handoffs()
        return
    assert plan_reader_stage_replan(cfg, rows, failure) == (None, "cap_exhausted")
    checkpoint, = handoffs()
    assert (checkpoint.task_id, checkpoint.workflow_run_id) == ("A", "run")
    assert not any(e.type == "human.escalate" for e in log.read_all())
    service = ControlledActionService(tmp_path, EventWriter(log), config=cfg, actor="web")
    name = "workflow-batch-resume"
    body = {"checkpoint_id": checkpoint.idempotency_key, "safe_resume_action": checkpoint.safe_resume_action,
            "workflow_run_id": "run"}
    for _ in range(2):
        req = ZfEvent(type="web.action.requested", actor="web", payload={"action": name, "request": body})
        log.append(req)
        result = service._workflow_batch_resume(requested=req, action=name, requested_action=name, payload=body)
        assert result["ok"]
    assert not handoffs()
    added = log.read_all()[len(rows):]
    cap, = (e for e in added if e.type == "human.escalate")
    assert cap.causation_id == cap.payload["source_event_id"] == failure.id
    assert cap.payload["failed_operation_id"] == "impl-A"
    assert cap.payload["failure_class"] == "stage_replan_cap_exhausted"
    assert cap.payload["blocking_scope"] == "side" and cap.task_id == "A"
    assert not any(e.type.startswith(("run.goal.", "flow.discovery.", "task.attempt.")) for e in added)


def test_discovery_replan_includes_gap_contract_errors_with_original_findings():
    events = chain()
    error = "TASK-08-R1.acceptance is required"
    finding = {"severity": "high", "message": "Duplicate metric samples"}
    events[-1].payload.update(findings=[finding], gap_task_contract_errors=[error, error, None, " "])
    retry, reason = plan_reader_stage_replan(config(), events, events[-1])
    assert retry is not None, reason
    feedback = retry.payload["rework_feedback"]
    assert feedback[0]["category"] == "gap_task_contract"
    assert error in feedback[0]["message"]
    assert feedback[1:] == [finding]
    assert events[-1].payload["findings"] == [finding]
