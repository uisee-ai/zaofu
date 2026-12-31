"""Operator-selected resource budgets for production workflows and existing Runs."""

import argparse
from pathlib import Path

import pytest

from tests.test_workflow_budget_guard import _runtime, _start_operation
from zf.cli import goal
from zf.core.config.loader import load_config
from zf.core.config.schema import ExecutionProfileLimitsConfig, WorkflowRunLimitsConfig
from zf.core.events import ZfEvent
from zf.runtime.workflow_budget_guard import enforce_active_workflow_budgets, usage_meter_snapshot
from zf.runtime.workflow_budget_status import effective_operation_limits, operation_budget_status
from zf.runtime.workflow_operation import WorkflowOperationService, load_workflow_operation


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("template", [
    "zf.yaml", "zf-prd-v5.yaml", "zf-prd-v5.2.yaml", "zf-prd-light-v5.yaml",
    "zf-prd-light-v5.2.yaml", "zf-issue-v5.yaml", "zf-issue-v5.2.yaml",
    "controllers/refactor-lane-v3.yaml", "controllers/refactor-lane-v3-claude.yaml",
    "controllers/general-workflow-v3.yaml", "controllers/general-workflow-v3-claude.yaml",
])
def test_template_budgets_require_explicit_selection(template):
    cfg = load_config(ROOT / template)
    assert cfg.workflow.run_limits == WorkflowRunLimitsConfig()
    assert cfg.workflow.execution_profiles["bounded-direct-v1"].limits == ExecutionProfileLimitsConfig()
    assert cfg.global_budget_usd is None and all(role.budget_usd is None for role in cfg.roles)
    assert cfg.budget_enforcement_enabled


@pytest.fixture
def active(tmp_path, monkeypatch):
    rt, transport = _runtime(
        tmp_path, operation_limits=ExecutionProfileLimitsConfig(cost_budget_usd=8, token_budget=900),
    )
    rt.event_writer.append(ZfEvent(
        type="run.admission.admitted", actor="orchestrator", origin="kernel", correlation_id="run",
        payload={"run_id": "run", "workflow_run_id": "run", "budget_snapshot": usage_meter_snapshot(rt)},
    ))
    oid, _ = _start_operation(rt, run_id="run")
    monkeypatch.setattr(goal, "_context", lambda args: rt)
    return rt, transport, oid


def _set(*args):
    parser = argparse.ArgumentParser()
    goal.register(parser.add_subparsers())
    opts = parser.parse_args(["goal", "set", *args])
    return opts.func(opts)


def _amend(value="0", run="run", reason="Owner approval", *extra):
    return _set("--run-id", run, "--all-run-operations", "--operation-cost-budget-usd", value,
                "--reason", reason, *extra)


def test_live_amendment_survives_replay_and_applies_to_later_operations(active):
    rt, transport, oid = active
    before = load_workflow_operation(rt.event_log, oid)
    assert effective_operation_limits(rt.state_dir, rt.event_log, oid)["cost_budget_usd"] == 8
    rt.cost_tracker.record_usage("dev", 7, 2, instance_id="dev", provider_cost_usd=7)
    assert _amend() == 0
    assert _amend() == 0
    rt.cost_tracker.record_usage("dev", 7, 2, instance_id="dev", provider_cost_usd=2)
    assert not enforce_active_workflow_budgets(rt) and not transport.terminated
    assert load_workflow_operation(rt.event_log, oid) == before
    status = operation_budget_status(rt.state_dir, rt.config, oid)
    assert status["limits"]["cost_budget_usd"] == 0
    assert status["limits"]["token_budget"] == 900
    assert status["measurement"]["total_usd"] == 9
    assert "usd" not in status["dimensions"]
    service = WorkflowOperationService(state_dir=rt.state_dir, event_log=rt.event_log, event_writer=rt.event_writer)
    for run, name, expected in [("run", "later", 0), ("other", "other", 8)]:
        service.ensure_operation(
            workflow_run_id=run, operation_id=name, operation_type="task-stage", task_id=name,
            request={"task_pipeline_stage": "impl", "operation_limits": {"cost_budget_usd": 8}},
        )
        assert effective_operation_limits(rt.state_dir, rt.event_log, name)["cost_budget_usd"] == expected
    assert _amend("12") == 0
    assert effective_operation_limits(rt.state_dir, rt.event_log, oid)["cost_budget_usd"] == 12
    rt.cost_tracker.record_usage("dev", 7, 2, instance_id="dev", provider_cost_usd=3)
    assert any(e.type == "workflow.budget.exceeded" for e in enforce_active_workflow_budgets(rt))
    assert transport.terminated


@pytest.mark.parametrize("args", [
    ("-1",), ("nan",), ("inf",), ("10001",), ("0", "foreign"), ("0", "run", "  "),
    ("0", "run", "owner", "--status", "active"), ("0", "run", "owner", "--token-budget", "0"),
    ("0", "run", "owner", "--operation", "foreign"),
])
def test_invalid_operation_amendments_write_nothing(active, args):
    rt, _, _ = active
    assert _amend(*args) != 0
    assert not rt.event_log.query(type="run.goal.updated")


@pytest.mark.parametrize("kind", ["run.paused", "run.goal.blocked", "run.completed"])
def test_cost_change_cannot_reactivate_an_inactive_run(active, kind):
    rt, _, _ = active
    rt.event_writer.append(ZfEvent(type=kind, origin="kernel", payload={"workflow_run_id": "run"}))
    assert _amend() != 0
    assert not rt.event_log.query(type="run.goal.updated")


@pytest.mark.parametrize("field,value", [
    ("origin", "worker"), ("actor", "worker"), ("causation_id", "old-admission"),
    ("correlation_id", "other"), ("source", "worker"), ("reason", ""),
    ("run_id", "other"), ("operation_budget_scope", "single"),
    ("operation_limits_patch", {"cost_budget_usd": False}),
    ("operation_limits_patch", {"cost_budget_usd": 0, "token_budget": 0}),
])
def test_untrusted_or_stale_patch_cannot_remove_cost_cap(active, field, value):
    from zf.runtime.workflow_budget_guard import _operation_limits

    rt, _, oid = active
    assert _amend() == 0
    events = rt.event_log.read_all()
    event = next(e for e in events if e.type == "run.goal.updated")
    if field in ("origin", "actor", "causation_id", "correlation_id"):
        setattr(event, field, value)
    else:
        event.payload[field] = value
    assert _operation_limits(rt.state_dir, load_workflow_operation(rt.event_log, oid), events=events)["cost_budget_usd"] == 8


def test_named_blocked_cost_amendment_requires_recovery(tmp_path, monkeypatch):
    from tests.test_workflow_operation_resume import _config, _seed_budget_blocked_task_pipeline_operation
    from zf.runtime.workflow_resume import build_workflow_resume_projection
    from zf.runtime.workflow_resume_apply import apply_workflow_resume

    state, log, _ = _seed_budget_blocked_task_pipeline_operation(tmp_path, dimension="usd")
    monkeypatch.setattr(goal, "_context", lambda args: argparse.Namespace(state_dir=state, config=_config()))
    oid = "op-budget-impl"
    assert _set("--operation", oid, "--status", "active", "--operation-cost-budget-usd", "0",
                "--reason", "approved") == 0
    assert effective_operation_limits(state, log, oid)["cost_budget_usd"] == 8
    checkpoint, = build_workflow_resume_projection(state, _config())["operation_checkpoints"]
    assert apply_workflow_resume(state, _config(), checkpoint_id=checkpoint["checkpoint_id"])["applied"] == 1
    limits = effective_operation_limits(state, log, oid)
    assert limits["cost_budget_usd"] == 0 and limits["max_usage_samples"] == 60


def test_untrusted_named_budget_cannot_release_a_blocked_operation(tmp_path):
    from tests.test_workflow_operation_resume import _seed_budget_blocked_task_pipeline_operation
    from zf.runtime.workflow_operation_task_pipeline import find_task_pipeline_budget_amendment

    _, log, _ = _seed_budget_blocked_task_pipeline_operation(tmp_path, dimension="usd")
    op = load_workflow_operation(log, "op-budget-impl")
    body = {"operation_budget_id": "op-budget-impl", "status": "active", "source": "zf_goal_cli",
            "reason": "approval", "workflow_run_id": "run-budget-1", "operation_limits_patch": {"cost_budget_usd": 0}}
    fake = ZfEvent(type="run.goal.updated", origin="worker", actor="operator", payload=body)
    assert find_task_pipeline_budget_amendment([*log.read_all(), fake], op) is None


def test_new_admission_cannot_inherit_a_previous_admissions_cost_change(active):
    from zf.runtime.workflow_budget_guard import _operation_limits

    rt, _, oid = active
    assert _amend() == 0
    events = rt.event_log.read_all()
    replacement = ZfEvent(
        type="run.admission.admitted", origin="kernel", actor="orchestrator",
        payload={"run_id": "run", "workflow_run_id": "run"},
    )
    op = load_workflow_operation(rt.event_log, oid)
    assert _operation_limits(rt.state_dir, op, events=[*events, replacement])["cost_budget_usd"] == 8
