"""A Run-wide circuit breaker cancels in-flight stages instead of blocking them."""
from argparse import Namespace

import pytest

from tests.test_workflow_budget_guard import _runtime
from zf.cli.goal import _run_set
from zf.core.config.schema import ExecutionProfileLimitsConfig, WorkflowRunLimitsConfig
from zf.core.events import ZfEvent
from zf.runtime.workflow_budget_guard import enforce_active_workflow_budgets, usage_meter_snapshot
from zf.runtime.workflow_operation import WorkflowOperationService, load_workflow_operation
from zf.runtime.workflow_resume import build_workflow_operation_resume_checkpoints
from zf.runtime.workflow_resume_apply import apply_workflow_resume


def _admit(writer, generation, task):
    return writer.append(ZfEvent(type="task.pipeline.generation.admitted", origin="kernel", payload={
        "workflow_run_id": "run", "task_map_generation": generation,
        "schema_version": "task-pipeline-generation.v1", "task_ids": [task],
    }))


@pytest.fixture
def stopped(tmp_path):
    rt, transport = _runtime(tmp_path, operation_limits=ExecutionProfileLimitsConfig(cost_budget_usd=8),
                             run_limits=WorkflowRunLimitsConfig(cost_budget_usd=40))
    writer = rt.event_writer
    writer.append(ZfEvent(type="run.admission.admitted", actor="orchestrator", origin="kernel",
                          correlation_id="run", task_id="parent", payload={
        "run_id": "run", "workflow_run_id": "run", "task_id": "parent",
        "budget_snapshot": usage_meter_snapshot(rt), "run_limits": {"cost_budget_usd": 40},
    }))
    bound = _admit(writer, "M1", "A")
    _admit(writer, "M2", "other")
    rt.cost_tracker.record_usage("dev", 100, 10, provider_cost_usd=39)
    service = WorkflowOperationService(state_dir=rt.state_dir, event_log=rt.event_log, event_writer=writer)
    identity = dict(workflow_run_id="run", operation_id="operation", task_id="A")
    ensured = service.ensure_operation(**identity, operation_type="task-stage", causation_id=bound.id, request={
        "task_pipeline_stage": "impl", "operation_generation": 1, "task_map_generation": "M1",
        "operation_limits": {"cost_budget_usd": 8},
    })
    service.mark_started(**identity, request_hash=ensured.request_hash, dispatch_id="dispatch",
                         active_attempt_id="attempt", role_instance="dev", causation_id=bound.id,
                         budget_snapshot=usage_meter_snapshot(rt))
    rt.cost_tracker.record_usage("dev", 110, 8, provider_cost_usd=1.1)
    emitted = enforce_active_workflow_budgets(rt)
    assert [e.type for e in emitted] == ["workflow.budget.exceeded", "workflow.operation.cancelled", "run.goal.blocked"]
    assert emitted[0].payload["scope"] == "run" and transport.terminated == ["dev"]
    assert load_workflow_operation(rt.event_log, "operation")["status"] == "cancelled"
    return rt


def _checkpoints(rt):
    return build_workflow_operation_resume_checkpoints(rt.state_dir, events=rt.event_log.read_all())


def _amend(rt, **overrides):
    update = {"run_id": "run", "workflow_run_id": "run", "source": "zf_goal_cli", "status": "active",
              "reason": "Approved change", "run_limits_patch": {"cost_budget_usd": 0}, **overrides}
    return rt.event_writer.append(ZfEvent(type="run.goal.updated", actor="operator", origin="kernel",
                                        correlation_id=update["workflow_run_id"], payload=update))


@pytest.mark.parametrize("approved_limit", [0, 55])
def test_goal_change_reopens_only_the_cancelled_current_stage_once(stopped, monkeypatch, approved_limit):
    rt = stopped
    assert not _checkpoints(rt)
    old = load_workflow_operation(rt.event_log, "operation")
    monkeypatch.setattr("zf.cli.goal._context", lambda _: Namespace(state_dir=rt.state_dir, config=rt.config))
    assert _run_set(Namespace(status="active", objective="", cost_budget_usd=approved_limit,
                              reason="Resume the original run after owner review")) == 0
    checkpoint, = _checkpoints(rt)
    assert checkpoint.safe_resume_action == "redrive_budget_amended_task_pipeline_operation"
    result = apply_workflow_resume(rt.state_dir, rt.config, checkpoint_id=checkpoint.checkpoint_id)
    assert result["applied"] == 1
    new = load_workflow_operation(rt.event_log, "operation")
    assert new["status"] == "requested" and new["redrive_count"] == 1
    assert new["redrive_source_attempt_ids"] == ["attempt"] and not new["active_attempt_id"]
    waiting, = _checkpoints(rt)
    assert waiting.safe_resume_action == "no_action"
    assert new["budget_snapshot"] == old["budget_snapshot"] and new["request_hash"] == old["request_hash"]
    assert apply_workflow_resume(rt.state_dir, rt.config, checkpoint_id=checkpoint.checkpoint_id)["applied"] == 0
    assert len(rt.event_log.query(type="workflow.operation.redrive_admitted")) == 1
    assert not any(e.type == "workflow.budget.exceeded" for e in enforce_active_workflow_budgets(rt))


@pytest.mark.parametrize("bad", [
    {"run_id": "foreign", "workflow_run_id": "foreign"}, {"run_limits_patch": {"cost_budget_usd": 40}},
    {"run_limits_patch": {"token_budget": 0}}, {"run_limits_patch": {"cost_budget_usd": -1}},
    {"status": "paused"}, {"source": "other"}, {"reason": ""},
])
def test_unrelated_or_insufficient_changes_do_not_restore_cancelled_work(stopped, bad):
    _amend(stopped, **bad)
    assert not _checkpoints(stopped)


@pytest.mark.parametrize("fence", ["paused", "cancelled", "reblocked", "replaced", "retired", "lowered"])
def test_stale_amendment_is_rejected_even_after_preview(stopped, fence):
    rt = stopped
    _amend(rt)
    checkpoint, = _checkpoints(rt)
    if fence == "replaced":
        _admit(rt.event_writer, "M3", "A")
    elif fence == "lowered":
        _amend(rt, run_limits_patch={"cost_budget_usd": 5})
    else:
        kind = {"paused": "run.paused", "cancelled": "run.cancelled", "reblocked": "run.goal.blocked",
                "retired": "task.superseded"}[fence]
        rt.event_writer.append(ZfEvent(type=kind, origin="kernel", task_id="A",
                                       payload={"workflow_run_id": "run", "status": "cancelled"}))
    assert not _checkpoints(rt)
    assert apply_workflow_resume(rt.state_dir, rt.config, checkpoint_id=checkpoint.checkpoint_id)["applied"] == 0
    assert not rt.event_log.query(type="workflow.operation.redrive_admitted")
