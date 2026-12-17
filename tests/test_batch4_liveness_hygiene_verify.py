"""Batch 4 tests: startup no-ACK guard, long-tool stuck exemption, StopFailure hook, .zf hygiene & verify dedup."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.heartbeat_sweep import sweep_heartbeats
from zf.runtime.liveness_guards import (
    handle_startup_no_ack,
    has_unpaired_tool_call,
    pane_shows_active_execution,
    should_exempt_stuck_for_active_work,
)


def _seed_hb(registry: RoleSessionRegistry, instance_id: str, *, age_s: float, source: str, state: str = "busy") -> datetime:
    now = datetime.now(timezone.utc)
    past = (now - timedelta(seconds=age_s)).isoformat()
    registry.record_heartbeat(instance_id, {
        "instance_id": instance_id,
        "state": state,
        "source": source,
        "current_task_id": "T-1",
    })
    with registry._locked():
        registry._meta[instance_id]["last_heartbeat_at"] = past
        registry._save()
    return now


def test_sweep_heartbeats_separates_startup_no_ack_from_acknowledged_running_workers(tmp_path: Path) -> None:
    reg = RoleSessionRegistry(tmp_path / "role_sessions.yaml", tmp_path)
    now = _seed_hb(reg, "orchestrator", age_s=75.0, source="fanout.child.dispatched")
    _seed_hb(reg, "dev-lane-0", age_s=75.0, source="codex.hook.pre_tool_use")
    _seed_hb(reg, "verify-lane-0", age_s=20.0, source="task.dispatched")

    res = sweep_heartbeats(
        registry=reg,
        now=now,
        silent_threshold_s=90.0,
        stuck_threshold_s=300.0,
        startup_ack_timeout_s=60.0,
    )
    assert res.startup_no_ack_instances == ["orchestrator"]
    assert "dev-lane-0" not in res.startup_no_ack_instances
    assert "verify-lane-0" not in res.startup_no_ack_instances
    assert res.stuck_instances == []


def test_handle_startup_no_ack_respects_active_pane_nudges_once_then_respawns(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(
        type="fanout.child.dispatched",
        actor="zf-cli",
        task_id="PRD-1",
        payload={"role_instance": "orchestrator", "dispatch_id": "d-1"},
    ))
    reg = RoleSessionRegistry(tmp_path / "role_sessions.yaml", tmp_path)
    _seed_hb(reg, "orchestrator", age_s=70.0, source="fanout.child.dispatched")

    role = SimpleNamespace(instance_id="orchestrator", name="orchestrator", backend="codex")
    transport = MagicMock(spec=["capture_log", "send_keys"])
    orch = SimpleNamespace(
        event_log=log,
        state_dir=tmp_path,
        project_root=tmp_path,
        config=None,
        transport=transport,
        _find_role_by_instance=lambda inst: role if inst == "orchestrator" else None,
        _report_stuck_worker=MagicMock(),
    )

    # Case 1: pane visibly active -> NEVER nudge or respawn
    transport.capture_log.return_value = "Working (12s • esc to interrupt)\n"
    assert pane_shows_active_execution(transport.capture_log.return_value) is True
    assert handle_startup_no_ack(orch, reg, "orchestrator", age_s=70.0, now_mono=100.0) == "skip_pane_active"
    orch._report_stuck_worker.assert_not_called()

    # Case 2: empty prompt + 0 worker signals -> 1st pass gentle Enter nudge, 2nd pass early respawn
    transport.capture_log.return_value = "› \n"
    assert handle_startup_no_ack(orch, reg, "orchestrator", age_s=70.0, now_mono=100.0) == "nudged"
    transport.send_keys.assert_called_once_with("orchestrator", "Enter")
    orch._report_stuck_worker.assert_not_called()

    # Within recheck grace -> cooldown
    assert handle_startup_no_ack(orch, reg, "orchestrator", age_s=80.0, now_mono=110.0) == "cooldown"
    orch._report_stuck_worker.assert_not_called()

    # Past recheck grace with still 0 signals -> early respawn
    assert handle_startup_no_ack(orch, reg, "orchestrator", age_s=105.0, now_mono=135.0) == "respawned"
    orch._report_stuck_worker.assert_called_once()
    assert orch._report_stuck_worker.call_args.kwargs["source"] == "heartbeat_sweep_startup_no_ack"


def test_long_running_tool_and_active_workspace_process_exempt_worker_stuck(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    writer = EventWriter(log)
    now = datetime.now(timezone.utc)
    writer.append(ZfEvent(
        type="task.dispatched",
        actor="orchestrator",
        task_id="T-LONG",
        payload={"assignee": "dev-lane-0", "dispatch_id": "d-long"},
    ))
    pre_ts = (now - timedelta(seconds=480)).isoformat()
    writer.append(ZfEvent(
        type="codex.hook.pre_tool_use",
        actor="dev-lane-0",
        task_id="T-LONG",
        ts=pre_ts,
        payload={"tool_name": "Bash", "tool_input": {"command": "cargo test --workspace"}},
    ))
    reg = RoleSessionRegistry(tmp_path / "role_sessions.yaml", tmp_path)
    _seed_hb(reg, "dev-lane-0", age_s=480.0, source="codex.hook.pre_tool_use")
    role = SimpleNamespace(instance_id="dev-lane-0", name="dev-lane-0", backend="codex")
    orch = SimpleNamespace(event_log=log, state_dir=tmp_path, project_root=tmp_path, config=None)

    in_tool, meta = has_unpaired_tool_call(log.read_all(), "dev-lane-0", now=now)
    assert in_tool is True
    assert meta["tool_name"] == "Bash"

    exempt, basis = should_exempt_stuck_for_active_work(orch, reg, "dev-lane-0", role, now=now)
    assert exempt is True
    assert "unpaired_pre_tool_use:Bash" in basis

    # After PostToolUse arrives, tool exemption ends (unless a live workspace child process still runs)
    writer.append(ZfEvent(
        type="codex.hook.post_tool_use",
        actor="dev-lane-0",
        task_id="T-LONG",
        ts=now.isoformat(),
        payload={"tool_name": "Bash"},
    ))
    exempt_after, _ = should_exempt_stuck_for_active_work(orch, reg, "dev-lane-0", role, now=now)
    assert exempt_after is False

    # With active workspace child process -> still exempted!
    with patch("zf.runtime.liveness_guards.has_active_workspace_process", return_value=(True, "workspace_process_active: pytest")):
        exempt_proc, basis_proc = should_exempt_stuck_for_active_work(orch, reg, "dev-lane-0", role, now=now)
        assert exempt_proc is True
        assert "workspace_process_active" in basis_proc


def test_claude_stop_failure_hook_installed_and_emits_failed_provider_turn_closed(tmp_path: Path) -> None:
    from zf.cli.start import _write_claude_hook_settings

    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True)
    _write_claude_hook_settings(state_dir)
    settings = json.loads((state_dir / "hooks" / "settings.json").read_text(encoding="utf-8"))
    assert "StopFailure" in settings["hooks"]
    cmd = settings["hooks"]["StopFailure"][0]["hooks"][0]["command"]
    assert "claude.hook.stop_failure" in cmd

    # Run real hook-recv CLI for claude.hook.stop_failure
    env = {
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        "ZF_ROLE_INSTANCE": "dev-lane-0",
        "ZF_STATE_DIR": str(state_dir),
    }
    proc = subprocess.run(
        [
            sys.executable, "-c",
            "import sys; from zf.cli.main import main; sys.exit(main())",
            "hook-recv", "--event", "claude.hook.stop_failure",
            "--backend", "claude-code", "--state-dir", str(state_dir),
        ],
        cwd=tmp_path,
        env=env,
        input=json.dumps({
            "session_id": "claude-sess-42",
            "hook_event_name": "StopFailure",
            "error": "HTTP 429 rate limit exceeded",
        }),
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    events = EventLog(state_dir / "events.jsonl").read_all()
    stop_fail = [e for e in events if e.type == "claude.hook.stop_failure"]
    turn_closed = [e for e in events if e.type == "provider.turn.closed"]
    assert len(stop_fail) == 1
    assert stop_fail[0].payload["provider_stop_reason"] == "rate_limited"
    assert len(turn_closed) == 1
    assert turn_closed[0].payload["provider_status"] == "failed"
    assert turn_closed[0].payload["provider_stop_reason"] == "rate_limited"


def test_archive_terminal_run_sessions_and_catalog_dedup_leaves_zero_active(tmp_path: Path) -> None:
    from zf.runtime.session_archival import archive_terminal_run_sessions
    from zf.runtime.session_catalog import build_session_catalog

    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True)
    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", tmp_path)
    from zf.core.state.task_stage_dispatch_bindings import record_dispatch_task_stage_binding

    oa_uuid = "01a25338-f416-7850-94eb-25d9a4913c01"
    judge_uuid = "01a25341-354e-75e2-a17a-b6454bc9404d"
    reg.bind_codex_session("orchestrator", oa_uuid, observed_from="hook")
    reg.bind_codex_session("judge-prd", judge_uuid, observed_from="hook")
    record_dispatch_task_stage_binding(
        reg,
        workflow_run_id="run-1",
        task_id="PRD-1",
        stage="orchestrator",
        role_instance="orchestrator",
        backend="codex",
        cwd=str(tmp_path),
    )
    record_dispatch_task_stage_binding(
        reg,
        workflow_run_id="run-1",
        task_id="PRD-1",
        stage="judge-prd",
        role_instance="judge-prd",
        backend="codex",
        cwd=str(tmp_path),
    )

    changed = archive_terminal_run_sessions(
        state_dir, tmp_path, workflow_run_id="run-1", mark_residents_stopped=True, reason="run_goal_completed",
    )
    assert changed >= 2

    catalog = build_session_catalog(state_dir, tmp_path)
    assert catalog["counts"]["active"] == 0
    wf_rows = [
        s for s in catalog["sessions"]
        if s["entry_kind"] == "workflow_task" and s["provider_session_id"] in {oa_uuid, judge_uuid}
    ]
    assert len(wf_rows) == 2
    assert all(r["status"] == "archived" and r["resumable"] is True for r in wf_rows)


def test_validate_approved_oa_fastpath_has_zero_topology_or_graph_warnings(tmp_path: Path) -> None:
    from zf.cli.validate import _filter_expected_graph_diagnostics
    from zf.core.config.loader import load_config
    from zf.core.workflow.graph import compile_workflow_graph
    from zf.core.workflow.topology import WorkflowEventSets, WorkflowTopology
    from zf.runtime.wake_patterns import WAKE_PATTERNS, reactor_handler_events

    cfg_path = tmp_path / "zf.yaml"
    cfg_path.write_text(
        "apiVersion: zaofu.dev/v1\n"
        "kind: PrdFlow\n"
        "metadata:\n"
        "  name: zero-warn-oa\n"
        "  version: '5.1.0'\n"
        "spec:\n"
        "  prdReadiness: approved\n"
        "  planMode: task_map_only\n"
        "  changeSurface: library\n"
        "  lanes: 2\n"
        "  backend: codex\n"
        "---\n"
        "apiVersion: zaofu.dev/v1\n"
        "kind: ZfConfig\n"
        "metadata:\n"
        "  name: zero-warn-oa\n"
        "spec:\n"
        "  version: '5.1.0'\n"
        "  project:\n"
        "    name: zero-warn-oa\n"
        "    state_dir: .zf\n"
        "  workflow:\n"
        "    kind_routes:\n"
        "      prd:\n"
        "        pattern_id: prd-scan\n"
        "        default_tier: standard\n"
        "    dag:\n"
        "      external_triggers: [prd.requested]\n",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    topo = WorkflowTopology.from_config(cfg)
    report = topo.check(reactor_handlers=reactor_handler_events(), wake_patterns=set(WAKE_PATTERNS))
    assert report.unhandled_events == []
    assert WorkflowEventSets.baseline().cross_check_topology(topo) == []
    graph = compile_workflow_graph(cfg)
    remaining = _filter_expected_graph_diagnostics(cfg, graph.diagnostics)
    assert remaining == []


def test_workflow_intake_with_state_dir_keeps_project_root_clean(tmp_path: Path) -> None:
    from zf.runtime.workflow_intake import build_flow_intake

    state_dir = tmp_path / ".zf-custom"
    state_dir.mkdir(parents=True)
    res = build_flow_intake(
        kind="prd",
        objective="Implement calc",
        target_root=".",
        request_id="req-clean-1",
        project_root=tmp_path,
        state_dir=state_dir,
    )
    assert str(state_dir) in res["intake_ref"]
    assert str(state_dir) in res["workflow_input_manifest_ref"]
    assert not (tmp_path / "docs" / "intake").exists()
    assert not (tmp_path / "artifacts" / "workflow").exists()


# ---------------------------------------------------------------------------
# Batch 4.3: candidate verify_width default, fresh-rotation noise, startup debounce
# ---------------------------------------------------------------------------

def test_prd_flow_library_defaults_candidate_verify_width_to_one(tmp_path: Path) -> None:
    from zf.core.config.loader import load_config

    def _load(extra_spec: str):
        p = tmp_path / f"zf-{abs(hash(extra_spec))}.yaml"
        p.write_text(
            "apiVersion: zaofu.dev/v1\n"
            "kind: PrdFlow\n"
            "metadata:\n"
            "  name: vw-test\n"
            "  version: '5.1.0'\n"
            "spec:\n"
            "  flowProfile: prd-flow-v4-task-pipeline\n"
            "  prdReadiness: approved\n"
            "  planMode: task_map_only\n"
            "  lanes: 2\n"
            "  backend: codex\n"
            "  taskPipeline:\n"
            "    mode: blocking\n"
            "    maxActiveTaskPipelines: 2\n"
            "    maxReworkAttempts: 2\n"
            "    pools:\n"
            "      impl:\n"
            "        capacity: 2\n"
            "        roleInstances: [dev-lane-0, dev-lane-1]\n"
            "      verify:\n"
            "        capacity: 2\n"
            "        roleInstances: [verify-lane-0, verify-lane-1]\n"
            "    backpressure:\n"
            "      maxUnverifiedTasks: 4\n"
            "      maxIntegrationQueue: 2\n"
            "    workerLifecycle:\n"
            "      mode: on_demand\n"
            "      idleSeconds: 120\n"
            "    affinity:\n"
            "      implRework: prefer_previous_session\n"
            "      verifyIndependence: different_role\n"
            "      sessionBinding: task_stage\n"
            "      crossTaskContext: fresh\n"
            "    integrationAdmission:\n"
            "      default: verify_admitted\n"
            "      riskReview:\n"
            "        enabled: false\n"
            "    candidate:\n"
            "      integration: incremental_serial_cas\n"
            "      integrationCapacity: 1\n"
            "      rollingSmoke: required\n"
            "      incrementalEvent: integration.queue.integrated\n"
            "      freezeEvent: candidate.ready\n"
            "      deliveryEvent: run.delivery.completed\n"
            "      partialCandidateAutoShip: forbidden\n"
            "      finalVerifyTarget: frozen_exact_commit\n"
            f"{extra_spec}"
            "---\n"
            "apiVersion: zaofu.dev/v1\n"
            "kind: ZfConfig\n"
            "metadata:\n"
            "  name: vw-test\n"
            "  version: '5.1.0'\n"
            "spec:\n"
            "  version: '5.1.0'\n"
            "  project:\n"
            "    name: vw-test\n"
            "    state_dir: .zf\n",
            encoding="utf-8",
        )
        return load_config(p)

    cfg_lib = _load("  changeSurface: library\n")
    assert cfg_lib.workflow.flow_metadata["task_pipeline"]["candidate"]["verify_width"] == 1
    assert cfg_lib.workflow.flow_metadata["candidate_reader_stage_roles"] == ["verify-lane-0"]

    cfg_override = _load("  changeSurface: library\n  candidateVerifyWidth: 2\n")
    assert cfg_override.workflow.flow_metadata["task_pipeline"]["candidate"]["verify_width"] == 2
    assert cfg_override.workflow.flow_metadata["candidate_reader_stage_roles"] == [
        "verify-lane-0",
        "verify-lane-1",
    ]

    cfg_full = _load("  changeSurface: fullstack\n")
    assert cfg_full.workflow.flow_metadata["candidate_reader_stage_roles"] == [
        "verify-lane-0",
        "verify-lane-1",
    ]


def test_intentional_fresh_rotation_suppresses_false_downgrade_and_warning(tmp_path: Path) -> None:
    from zf.runtime.session_archival import was_intentionally_rotated_fresh

    assert was_intentionally_rotated_fresh({
        "spawned_at": "2026-12-08T01:22:00+00:00",
        "task_stage_binding_archived_at": "2026-12-08T01:23:31+00:00",
        "lifecycle_suspended_at": "2026-12-08T01:23:31+00:00",
    }) is True

    # After a subsequent re-spawn, a crash or non-archived suspend is NOT a fresh rotation
    assert was_intentionally_rotated_fresh({
        "spawned_at": "2026-12-08T01:25:00+00:00",
        "task_stage_binding_archived_at": "2026-12-08T01:23:31+00:00",
        "lifecycle_suspended_at": "2026-12-08T01:26:00+00:00",
    }) is False

    assert was_intentionally_rotated_fresh({"spawned_at": "2026-12-08T01:22:00+00:00"}) is False


def test_plan_integrity_debounces_workflow_start_anchor_tasks(tmp_path: Path) -> None:
    from zf.core.task.schema import Task, TaskContract
    from zf.runtime.supervisor_plan_integrity import build_plan_integrity_projection
    from zf.runtime.workflow_anchor import mark_workflow_managed_task

    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True)

    anchor = Task(
        id="PRD-ANCHOR-01",
        title="Build feature",
        status="ready",
        contract=TaskContract(acceptance_criteria=["Build mini calc"]),
    )
    ordinary = Task(
        id="ORD-01",
        title="Ordinary missing ref",
        status="in_progress",
        contract=TaskContract(acceptance_criteria=["Fix bug"]),
    )

    # 1. During workflow-start proposal ignition (before --apply): anchor is debounced
    proposed = ZfEvent(
        type="operator.action.proposed",
        actor="operator:cli",
        task_id="PRD-ANCHOR-01",
        payload={
            "schema_version": "operator.action.proposal.v1",
            "proposal": {"action": "workflow-start", "payload": {"task_id": "PRD-ANCHOR-01"}},
        },
    )
    proj = build_plan_integrity_projection(
        state_dir,
        project_root=tmp_path,
        tasks=[anchor, ordinary],
        events=[proposed],
    )
    flagged_ids = {f["task_id"] for f in proj["findings"]}
    assert "PRD-ANCHOR-01" not in flagged_ids
    assert "ORD-01" in flagged_ids

    # 2. After --apply (mark_workflow_managed_task): still debounced even without proposal event
    managed = mark_workflow_managed_task(anchor)
    proj2 = build_plan_integrity_projection(
        state_dir,
        project_root=tmp_path,
        tasks=[managed],
        events=[],
    )
    assert proj2["findings"] == []

    # 3. If proposal was explicitly rejected and task is not workflow-managed: flagged normally
    rejected = ZfEvent(
        type="operator.action.rejected",
        actor="operator:cli",
        task_id="PRD-ANCHOR-02",
        payload={"action": "workflow-start"},
    )
    unmanaged = Task(
        id="PRD-ANCHOR-02",
        title="Rejected anchor",
        status="ready",
        contract=TaskContract(acceptance_criteria=["Build mini calc"]),
    )
    proj3 = build_plan_integrity_projection(
        state_dir,
        project_root=tmp_path,
        tasks=[unmanaged],
        events=[
            ZfEvent(
                type="operator.action.proposed",
                actor="operator:cli",
                task_id="PRD-ANCHOR-02",
                payload={"proposal": {"action": "workflow-start"}},
            ),
            rejected,
        ],
    )
    assert any(f["task_id"] == "PRD-ANCHOR-02" for f in proj3["findings"])


def test_state_prune_rotates_daemon_watcher_log(tmp_path: Path) -> None:
    from zf.runtime.retention_prune import execute_retention_prune
    from zf.runtime.session_archival import append_daemon_log

    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True)
    append_daemon_log(state_dir, "zf start boot complete")
    res = execute_retention_prune(
        state_dir,
        project_root=tmp_path,
        apply=True,
        rotate_logs=True,
        log_max_bytes=1,
    )
    assert any(r["path"] == "logs/watcher.log" and r["applied"] is True for r in res["rotated_logs"])
    assert (state_dir / "logs" / "watcher.log.1").is_file()
    assert (state_dir / "logs" / "watcher.log").stat().st_size == 0


def test_pipeline_busy_projection_preserves_unacknowledged_dispatch(tmp_path: Path) -> None:
    from zf.runtime.housekeeping import (
        apply_task_dispatched_heartbeat_seed, apply_worker_state_changed_event,
        apply_worker_heartbeat_event,
    )

    role = "dev-lane-0"
    reg = RoleSessionRegistry(tmp_path / "role_sessions.yaml", tmp_path)
    dispatched = ZfEvent(
        type="task.dispatched", actor="orchestrator", origin="kernel", task_id="TASK-STORE-CSV",
        payload={"assignee": role, "dispatch_id": "d-1", "operation_id": "op-1", "stage_id": "impl"},
    )
    busy = ZfEvent(
        type="worker.state.changed", actor=role, origin="kernel", task_id="TASK-STORE-CSV",
        payload={"instance_id": role, "from": "idle", "to": "busy", "operation_id": "op-1"},
    )
    apply_task_dispatched_heartbeat_seed(reg, dispatched)
    timestamp, _ = reg.get_last_heartbeat(role)
    apply_worker_state_changed_event(reg, busy)
    after, payload = reg.get_last_heartbeat(role)
    now = datetime.now(timezone.utc) + timedelta(seconds=75)
    assert sweep_heartbeats(registry=reg, now=now).startup_no_ack_instances == [role]
    assert after == timestamp
    assert payload["dispatch_id"] == "d-1"

    apply_worker_heartbeat_event(reg, ZfEvent(
        type="worker.heartbeat", actor=role, task_id="TASK-STORE-CSV",
        payload={"state": "busy", "current_task_id": "TASK-STORE-CSV"},
    ))
    assert not sweep_heartbeats(registry=reg, now=now).startup_no_ack_instances


def test_busy_transition_does_not_inherit_another_dispatch(tmp_path: Path) -> None:
    from zf.runtime.housekeeping import apply_task_dispatched_heartbeat_seed, apply_worker_state_changed_event

    role = "dev-lane-0"
    reg = RoleSessionRegistry(tmp_path / "role_sessions.yaml", tmp_path)
    for task, op, state in [("A", "op-2", "busy"), ("B", "op-1", "busy"), ("A", "op-1", "idle")]:
        apply_task_dispatched_heartbeat_seed(reg, ZfEvent(
            type="task.dispatched", actor="orchestrator", origin="kernel", task_id="A",
            payload={"assignee": role, "operation_id": "op-1", "dispatch_id": "d-1"},
        ))
        apply_worker_state_changed_event(reg, ZfEvent(
            type="worker.state.changed", actor=role, origin="kernel", task_id=task,
            payload={"instance_id": role, "to": state, "operation_id": op},
        ))
        _, payload = reg.get_last_heartbeat(role)
        assert payload["source"] == "worker.state.changed"
        assert payload["current_task_id"] == task
        assert payload["state"] == state
