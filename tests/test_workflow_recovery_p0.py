"""Focused and caller-level verification for P0 recovery guards (AC-01..04, CD-06, CD-08)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from zf.core.config.loader import load_config
from zf.core.config.schema import (
    RuntimeConfig,
    RuntimeRunManagerConfig,
    RuntimeRunManagerSourceRepairConfig,
    WorkflowRunLimitsConfig,
)
from zf.core.cost.tracker import CostTracker
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.autoresearch_resident_sidecar import (
    stop_autoresearch_resident_sidecar_by_pidfile,
)
from zf.runtime.host_restart_guard import (
    HOST_AUTO_RESTART_ENV,
    HOST_SUPERVISOR_UNIT_ENV,
    is_automated_host_restart,
    should_clear_operator_park_on_init,
)
from zf.runtime.host_supervision import render_user_unit
from zf.runtime.owned_processes import (
    cleanup_owned_processes,
    find_owned_pids,
    owned_process_env,
)
from zf.runtime.recovery_authorization import checkpoint_grant_error
from zf.runtime.recovery_no_progress import outcome_no_progress_break
from zf.runtime.rework_triage import classify_rework_trigger
from zf.runtime.rsi_budget_ledger import (
    collect_hierarchical_budget,
    evaluate_hierarchical_budget,
)
from zf.runtime.run_manager import (
    HUMAN_ESCALATION_ACKNOWLEDGED,
    RUN_MANAGER_HUMAN_DECISION_APPLIED,
    RUN_MANAGER_HUMAN_DECISION_REJECTED,
    _consume_human_decisions,
    _emit_source_repair_not_allowed,
    _outcome_no_progress_break,
)
from zf.runtime.run_manager_watchdog import (
    RUN_MANAGER_RESIDENT_RESTART_EXHAUSTED,
    RUN_MANAGER_RESIDENT_RESTART_REQUESTED,
    RUN_MANAGER_UNHEALTHY,
    run_manager_watchdog_tick,
)
from zf.runtime.source_repair_recovery import probe_and_rollback_failed_boot
from zf.runtime.stillness_auditor import StillnessState, audit_stillness
from zf.runtime.workflow_budget_guard import enforce_active_workflow_budgets


# --- AC-01: Host-restart safety boundary -----------------------------------


def test_host_restart_guard_preserves_operator_park_under_automated_restart() -> None:
    assert should_clear_operator_park_on_init(control_plane_only=False, environ={}) is True
    assert should_clear_operator_park_on_init(control_plane_only=True, environ={}) is False
    assert should_clear_operator_park_on_init(
        control_plane_only=False, host_restart=True, environ={},
    ) is False
    assert should_clear_operator_park_on_init(
        control_plane_only=False, environ={HOST_AUTO_RESTART_ENV: "1"},
    ) is False
    assert should_clear_operator_park_on_init(
        control_plane_only=False, environ={HOST_SUPERVISOR_UNIT_ENV: "zf-prod.service"},
    ) is False
    assert is_automated_host_restart(environ={HOST_AUTO_RESTART_ENV: "true"}) is True


def test_orchestrator_init_preserves_blocked_human_and_remediation_pause_on_host_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from zf.core.config.schema import ProjectConfig, RoleConfig, ZfConfig
    from zf.runtime.orchestrator import Orchestrator
    from zf.runtime.transport import make_transport

    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True)
    log = EventLog(state_dir / "events.jsonl")
    log.append(ZfEvent(
        type="worker.state.changed",
        actor="dev-1",
        payload={"instance_id": "dev-1", "from": "idle", "to": "blocked_human"},
    ))
    log.append(ZfEvent(
        type="dispatch.paused",
        actor="zf-cli",
        payload={"source": "remediation_cascade", "reason": "safe halt"},
    ))
    config = ZfConfig(
        project=ProjectConfig(name="host-restart-test", state_dir=".zf"),
        roles=[RoleConfig(name="dev", backend="codex")],
    )

    monkeypatch.setenv(HOST_AUTO_RESTART_ENV, "1")
    orch = Orchestrator(
        state_dir,
        config,
        make_transport(config, dry_run=True),
        project_root=tmp_path,
        control_plane_only=False,
    )
    assert orch._last_worker_state.get("dev-1") == "blocked_human"
    assert not any(e.type == "dispatch.resumed" for e in log.read_all())

    # Explicit operator restart without host-restart markers clears both cleanly.
    monkeypatch.delenv(HOST_AUTO_RESTART_ENV, raising=False)
    monkeypatch.delenv(HOST_SUPERVISOR_UNIT_ENV, raising=False)
    orch_manual = Orchestrator(
        state_dir,
        config,
        make_transport(config, dry_run=True),
        project_root=tmp_path,
        control_plane_only=False,
    )
    assert orch_manual._last_worker_state.get("dev-1") == "idle"
    assert any(e.type == "dispatch.resumed" for e in log.read_all())


def test_host_supervision_unit_sets_host_auto_restart_env(tmp_path: Path) -> None:
    unit = render_user_unit(
        project_root=tmp_path,
        state_dir=tmp_path / ".zf",
        python=Path(sys.executable),
        source_root=tmp_path,
        unit_name="zf-demo",
    )
    assert "ZF_HOST_AUTO_RESTART=1" in unit


# --- AC-02: All-action no-progress breaker, run-scoped stillness, watchdog ---


@pytest.mark.parametrize(
    "action_name,safe_action",
    [
        ("candidate-rework-apply", "candidate_rework_apply"),
        ("child-rebuild", "child_rebuild"),
        ("worker-lifecycle-recover", "worker_lifecycle_recover"),
        ("fanout-aggregate-rebuild", "fanout_aggregate_rebuild"),
    ],
)
def test_no_progress_breaker_covers_all_redrive_actions_and_collapses_chained_receipts(
    action_name: str,
    safe_action: str,
) -> None:
    action = {
        "action": action_name,
        "safe_resume_action": safe_action,
        "task_id": "T-10",
        "workflow_run_id": "run-1",
    }
    # Two chained receipts for attempt 1 + one receipt for attempt 2 = only 2 attempts.
    e1 = ZfEvent(
        id="evt-1",
        type="workflow.resume.applied",
        task_id="T-10",
        correlation_id="run-1",
        payload={"safe_resume_action": safe_action, "workflow_run_id": "run-1"},
    )
    e1_wrap = ZfEvent(
        id="evt-1w",
        type="run.manager.action.applied",
        task_id="T-10",
        causation_id="evt-1",
        correlation_id="run-1",
        payload={"action": action_name, "safe_resume_action": safe_action, "workflow_run_id": "run-1"},
    )
    e2 = ZfEvent(
        id="evt-2",
        type="runtime.action.attempt.completed",
        task_id="T-10",
        correlation_id="run-1",
        payload={"action": action_name, "workflow_run_id": "run-1"},
    )
    assert outcome_no_progress_break([e1, e1_wrap, e2], action) == ""

    # Third independent attempt with zero milestone trips breaker (and Run Manager wrapper matches).
    e3 = ZfEvent(
        id="evt-3",
        type="run.manager.action.applied",
        task_id="T-10",
        correlation_id="run-1",
        payload={"action": action_name, "safe_resume_action": safe_action, "workflow_run_id": "run-1"},
    )
    reason = _outcome_no_progress_break([e1, e1_wrap, e2, e3], action)
    assert "without progress" in reason
    assert "3 times" in reason

    # A forward milestone clears the breaker.
    milestone = ZfEvent(
        id="evt-4",
        type="verify.passed",
        task_id="T-10",
        correlation_id="run-1",
        payload={"workflow_run_id": "run-1"},
    )
    assert outcome_no_progress_break([e1, e1_wrap, e2, e3, milestone], action) == ""


def test_stillness_auditor_isolates_terminal_runs_and_activates_digest_stall() -> None:
    now = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)

    def _ev(etype: str, minutes_ago: int, eid: str = "", **payload) -> ZfEvent:
        return ZfEvent(
            id=eid or f"{etype}-{minutes_ago}",
            type=etype,
            origin="kernel",
            actor="orchestrator",
            ts=(now - timedelta(minutes=minutes_ago)).isoformat(),
            payload=payload,
        )

    # Terminal run-old left behind an unclosed operation and an old escalation;
    # active run-new has a stalled driving event and must NOT be masked as active/parked.
    events = [
        _ev("loop.started", 60),
        _ev("run.admission.admitted", 55, workflow_run_id="run-old"),
        _ev("workflow.operation.started", 54, operation_id="op-old", workflow_run_id="run-old"),
        _ev("human.escalate", 53, decision_token="tok-old", workflow_run_id="run-old"),
        _ev("run.goal.blocked", 50, workflow_run_id="run-old", run_id="run-old"),
        _ev("run.admission.admitted", 30, workflow_run_id="run-new"),
        _ev("human.escalate", 25, decision_token="tok-advisory", blocking_scope="advisory", workflow_run_id="run-new"),
        _ev("task_map.ready", 20, eid="tm-new", workflow_run_id="run-new"),
    ]
    report = audit_stillness(events, now_epoch=now.timestamp())
    assert report.state == "stalled"
    assert report.reason == "pending_without_driver"
    assert [bp["event_id"] for bp in report.breakpoints] == ["tm-new"]

    # Digest stall fallback catches silent active runs even without a driving breakpoint.
    silent_events = [
        _ev("loop.started", 40),
        _ev("run.admission.admitted", 30, workflow_run_id="run-silent"),
    ]
    state = StillnessState()
    reports = [
        audit_stillness(silent_events, now_epoch=now.timestamp(), state=state, digest_stall_threshold=3)
        for _ in range(4)
    ]
    assert reports[0].state == "active"
    assert reports[-1].state == "stalled"
    assert reports[-1].reason == "digest_unchanged_stall"


def test_watchdog_dedups_past_200_events_and_allows_bounded_resident_retry(tmp_path: Path) -> None:
    from tests.test_run_manager_watchdog import _config, _state

    state_dir, log, writer = _state(tmp_path)
    t0 = datetime.now(timezone.utc)
    log.append(ZfEvent(
        type="run.manager.tick.started",
        ts=(t0 - timedelta(minutes=10)).isoformat(),
        actor="run-manager",
    ))

    r1 = run_manager_watchdog_tick(
        state_dir=state_dir, writer=writer, config=_config(), event_log=log, now=t0,
    )
    assert r1.unhealthy_emitted == 1
    for _ in range(250):
        log.append(ZfEvent(type="worker.heartbeat", actor="dev", ts=t0.isoformat()))
    # Still deduplicated past 200 events in the same session.
    r2 = run_manager_watchdog_tick(
        state_dir=state_dir, writer=writer, config=_config(), event_log=log, now=t0 + timedelta(seconds=30),
    )
    assert r2.unhealthy_emitted == 0

    # Dead resident allows 2 bounded attempts separated by cooldown, then emits exhausted.
    dead_probe = lambda: {"ok": False, "target": "zf-rm:run-manager", "reason": "pane_dead"}
    (tmp_path / "rm2").mkdir()
    state_dir2, log2, writer2 = _state(tmp_path / "rm2")
    cfg2 = _config(resident=True)
    res1 = run_manager_watchdog_tick(
        state_dir=state_dir2, writer=writer2, config=cfg2, event_log=log2,
        now=t0, resident_probe=dead_probe, max_resident_restarts=2,
        resident_restart_cooldown_seconds=300.0,
    )
    assert res1.resident_restart_requested == 1
    # Within cooldown -> suppressed
    res_cool = run_manager_watchdog_tick(
        state_dir=state_dir2, writer=writer2, config=cfg2, event_log=log2,
        now=t0 + timedelta(seconds=120), resident_probe=dead_probe,
        max_resident_restarts=2, resident_restart_cooldown_seconds=300.0,
    )
    assert res_cool.resident_restart_requested == 0
    # After cooldown -> second bounded retry
    res2 = run_manager_watchdog_tick(
        state_dir=state_dir2, writer=writer2, config=cfg2, event_log=log2,
        now=t0 + timedelta(seconds=360), resident_probe=dead_probe,
        max_resident_restarts=2, resident_restart_cooldown_seconds=300.0,
    )
    assert res2.resident_restart_requested == 1
    # Exhausted -> no third restart, emits restart_exhausted
    res3 = run_manager_watchdog_tick(
        state_dir=state_dir2, writer=writer2, config=cfg2, event_log=log2,
        now=t0 + timedelta(seconds=720), resident_probe=dead_probe,
        max_resident_restarts=2, resident_restart_cooldown_seconds=300.0,
    )
    assert res3.resident_restart_requested == 0
    assert any(e.type == RUN_MANAGER_RESIDENT_RESTART_EXHAUSTED for e in log2.read_all())


# --- AC-03: Hierarchical non-USD budget ledger & budget guard ---------------


def test_hierarchical_non_usd_budget_blocks_subscription_run_across_children(tmp_path: Path) -> None:
    parent_state = tmp_path / "parent-state"
    child_state = tmp_path / "child-autoresearch-state"
    parent_state.mkdir()
    child_state.mkdir()

    # Subscription model: USD=0.0, unpriced_entries > 0
    CostTracker(parent_state / "cost.jsonl").record_usage(
        "dev-1", input_tokens=400, output_tokens=200, model="gpt-5-codex-sub",
    )
    CostTracker(child_state / "cost.jsonl").record_usage(
        "autoresearch", input_tokens=500, output_tokens=300, model="gpt-5-codex-sub",
    )
    # Keep the admission inside the same bounded event window the guard reads.
    t0 = datetime.now(timezone.utc) - timedelta(seconds=30)
    log = EventLog(parent_state / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")
    writer.append(ZfEvent(
        id="adm-1",
        type="run.admission.admitted",
        actor="orchestrator",
        origin="kernel",
        ts=t0.isoformat(),
        payload={
            "workflow_run_id": "run-sub",
            "task_id": "T-SUB",
            "run_limits": {
                "timeout_seconds": 0,
                "token_budget": 1200,
                "cost_budget_usd": 0.0,
                "max_provider_turns": 2,
                "max_diagnostic_runs": 1,
            },
            "budget_snapshot": {
                "schema_version": "workflow-budget-meter.v1",
                "meter_available": True,
                "entries": 0,
                "total_tokens": 0,
                "total_usd": 0.0,
                "unpriced_entries": 0,
                "cache_read_tokens": 0,
                "partial_entries": 0,
            },
        },
    ))
    writer.append(ZfEvent(
        id="ar-1",
        type="autoresearch.loop.completed",
        actor="autoresearch",
        correlation_id="run-sub",
        ts=(t0 + timedelta(seconds=10)).isoformat(),
        payload={"workflow_run_id": "run-sub", "loop_request_id": "lr-1", "child_state_dir": str(child_state)},
    ))
    writer.append(ZfEvent(
        id="rnd-1",
        type="orchestrator.round.complete",
        actor="dev-1",
        correlation_id="run-sub",
        ts=(t0 + timedelta(seconds=20)).isoformat(),
        payload={"workflow_run_id": "run-sub"},
    ))

    totals = collect_hierarchical_budget(
        parent_state, events=log.read_all(), workflow_run_id="run-sub",
        now_epoch=(t0 + timedelta(seconds=30)).timestamp(),
    )
    assert totals.cost_usd == 0.0
    assert totals.total_tokens == 1400
    assert totals.provider_turns >= 2
    assert totals.diagnostic_runs == 1

    evaluation = evaluate_hierarchical_budget(
        totals, {"token_budget": 1200, "max_provider_turns": 2, "max_diagnostic_runs": 1},
    )
    assert evaluation["within_budget"] is False
    assert set(evaluation["exceeded_dimensions"]) == {"tokens", "provider_turns", "diagnostic_runs"}

    # Caller integration: enforce_active_workflow_budgets trips run.goal.blocked even at USD=0!
    cfg = SimpleNamespace(
        budget_enforcement_enabled=True,
        budget_fail_closed=False,
        workflow=SimpleNamespace(run_limits=WorkflowRunLimitsConfig(
            token_budget=1200, max_provider_turns=2, max_diagnostic_runs=1,
        )),
    )
    runtime = SimpleNamespace(
        config=cfg,
        state_dir=parent_state,
        event_log=log,
        event_writer=writer,
        cost_tracker=CostTracker(parent_state / "cost.jsonl"),
        transport=SimpleNamespace(terminate=lambda _: None),
        _now=lambda: (t0 + timedelta(seconds=30)).timestamp(),
    )
    emitted = enforce_active_workflow_budgets(runtime)
    assert any(e.type == "workflow.budget.exceeded" for e in emitted)
    assert any(e.type == "run.goal.blocked" for e in emitted)


def test_config_loader_accepts_non_usd_run_limits(tmp_path: Path) -> None:
    cfg_path = tmp_path / "zf.yaml"
    cfg_path.write_text(
        "project:\n  name: budget-cfg\n  state_dir: .zf\n"
        "workflow:\n  run_limits:\n    max_provider_turns: 50\n    max_diagnostic_runs: 4\n"
        "runtime:\n  run_manager:\n    source_repair:\n      require_recovery_authorization: true\n",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    assert cfg.workflow.run_limits.max_provider_turns == 50
    assert cfg.workflow.run_limits.max_diagnostic_runs == 4
    assert cfg.runtime.run_manager.source_repair.require_recovery_authorization is True


# --- AC-04: Auth enforcement, post-boot auto-rollback, approve_source_repair_once ---


def test_require_recovery_authorization_blocks_ungranted_apply_until_once_approved(tmp_path: Path) -> None:
    cfg = SimpleNamespace(
        runtime=RuntimeConfig(
            run_manager=RuntimeRunManagerConfig(
                source_repair=RuntimeRunManagerSourceRepairConfig(
                    enabled=True,
                    apply_policy="verified_checkpoint_apply",
                    restart_policy="operator_approved",
                    require_recovery_authorization=True,
                ),
            ),
        ),
    )
    action = {
        "fingerprint": "fp-repair-1",
        "checkpoint_id": "cp-repair-1",
        "continuation": {"workflow_run_id": "run-auth"},
    }
    assert checkpoint_grant_error(cfg, [], action) == "missing_required_run_recovery_authorization"

    # Once operator approves via approve_source_repair_once, Run Manager emits acceptance.
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")
    approval_req = _emit_source_repair_not_allowed(
        writer,
        {"checkpoint_id": "cp-repair-1", "fingerprint": "fp-repair-1"},
        {"title": "Repair needed"},
        causation_id="cause-1",
        reason="source_repair_disabled",
    )
    token = approval_req.payload["approval_ref"]
    writer.emit(
        HUMAN_ESCALATION_ACKNOWLEDGED,
        actor="operator",
        payload={"decision_token": token, "decision": "approve_source_repair_once", "reason": "ok once"},
    )
    applied, rejected = _consume_human_decisions(
        state_dir=state_dir,
        writer=writer,
        config=cfg,  # type: ignore[arg-type]
        project_root=tmp_path,
        events=log.read_all(),
        causation_id="tick-1",
    )
    assert applied == 1 and rejected == 0
    events = log.read_all()
    assert any(e.type == "run.manager.repair.accepted" and e.payload.get("approval_scope") == "once" for e in events)
    assert any(e.type == RUN_MANAGER_HUMAN_DECISION_APPLIED and e.payload.get("next_route") == "source_repair_once" for e in events)
    assert not any(e.type == RUN_MANAGER_HUMAN_DECISION_REJECTED for e in events)
    assert checkpoint_grant_error(cfg, events, action) == ""


def test_probe_and_rollback_failed_boot_auto_reverts_clean_commit(tmp_path: Path) -> None:
    from tests.test_source_repair_apply import _git, _repair_repositories
    from zf.runtime.source_repair_apply import apply_verified_checkpoint_repair

    root, repair, base, commit = _repair_repositories(tmp_path)
    receipt = apply_verified_checkpoint_repair(
        root=root,
        worktree=repair,
        base_commit=base,
        repair_commit=commit,
        checkpoint_id="cp-rb",
        safe_resume_action="needs_stage_dispatch",
        validation_event_id="val-1",
        allow_paths=["src/zf/**"],
        deny_paths=[],
    )
    assert receipt["ok"] is True
    assert _git(root, "rev-parse", "HEAD") == receipt["applied_commit"]

    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")

    # Simulate a newly booted control-plane process that crashes immediately without loop.started.
    fake_proc = SimpleNamespace(poll=lambda: 1)
    outcome = probe_and_rollback_failed_boot(
        root,
        state_dir,
        receipt,
        writer=writer,
        boot_timeout_seconds=0.1,
        poll_interval=0.02,
        process=fake_proc,
    )
    assert outcome["status"] == "rolled_back"
    assert outcome["rollback"]["status"] == "reverted"
    assert _git(root, "rev-parse", "HEAD^{tree}") == _git(root, "rev-parse", f"{base}^{{tree}}")
    assert any(e.type == "run.manager.repair.rollback.completed" for e in log.read_all())


# --- CD-06: Env-tagged orphan sidecar cleanup -------------------------------


def test_env_tagged_orphan_cleanup_reaps_escaped_child_after_pidfile_overwrite(tmp_path: Path) -> None:
    state_dir = tmp_path / "state-a"
    other_state_dir = tmp_path / "state-b"
    (state_dir / "processes").mkdir(parents=True)
    (other_state_dir / "processes").mkdir(parents=True)

    env_a = os.environ.copy()
    env_a.update(owned_process_env(state_dir, tag="autoresearch-resident"))
    env_b = os.environ.copy()
    env_b.update(owned_process_env(other_state_dir, tag="autoresearch-resident"))

    proc_a = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        env=env_a,
        start_new_session=True,
    )
    proc_b = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        env=env_b,
        start_new_session=True,
    )
    try:
        # Overwrite pidfile with stale bogus PID so pidfile-only cleanup would miss proc_a.
        (state_dir / "processes" / "autoresearch-resident.pid.json").write_text(
            json.dumps({"pid": 999999, "command": ["bogus"]}),
            encoding="utf-8",
        )
        assert proc_a.pid in find_owned_pids(state_dir, tag="autoresearch-resident")
        assert proc_b.pid not in find_owned_pids(state_dir, tag="autoresearch-resident")

        stopped = stop_autoresearch_resident_sidecar_by_pidfile(state_dir, timeout=3.0)
        assert stopped is True
        proc_a.wait(timeout=3.0)
        assert proc_a.poll() is not None
        # Unrelated state_dir process MUST stay untouched!
        assert proc_b.poll() is None
    finally:
        cleanup_owned_processes(state_dir, tag="autoresearch-resident", timeout=2.0)
        cleanup_owned_processes(other_state_dir, tag="autoresearch-resident", timeout=2.0)
        for p in (proc_a, proc_b):
            try:
                p.kill()
                p.wait(timeout=2.0)
            except Exception:
                pass


# --- CD-08: Stage + OS errno structured failure attribution -----------------


def test_stage_and_errno_attribution_preserves_unknown_and_classifies_env() -> None:
    enospc = classify_rework_trigger(ZfEvent(
        type="dev.failed",
        task_id="T-1",
        payload={"os_errno": 28, "error": "write failed"},
    ))
    assert enospc.classification == "environment_issue"
    assert enospc.gate_rule == "errno:ENOSPC"

    browser_timeout = classify_rework_trigger(ZfEvent(
        type="verify.failed",
        task_id="T-2",
        payload={
            "failure_stage": "browser_probe",
            "exception_type": "TargetClosedError",
            "error": "Target page, context or browser has been closed",
        },
    ))
    assert browser_timeout.classification == "unknown"
    assert browser_timeout.recommended_action == "request_diagnosis"

    explicit_unknown = classify_rework_trigger(ZfEvent(
        type="verify.failed",
        task_id="T-3",
        payload={"unknown_cause": True, "error": "unexplained crash"},
    ))
    assert explicit_unknown.classification == "unknown"
