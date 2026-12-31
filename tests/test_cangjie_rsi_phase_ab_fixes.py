"""Regression tests for Cangjie Phase A + Phase B RSI fixes (RSI-01..RSI-10)."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from zf.autoresearch.resident import _load_fast_triage_diagnosis
from zf.autoresearch import resident_cli
from zf.autoresearch.resident_commands import _command_for_request
from zf.autoresearch.self_repair import (
    HarnessImprovementCandidate,
    candidate_artifact_path,
    write_candidate_artifact,
)
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.antigravity_session_reader import (
    AntigravitySessionReader,
    antigravity_transcript_mtime_age_s,
)
from zf.runtime.backend_session_reader import (
    get_reader_for_backend,
)
from zf.runtime.provider_usage_reconciliation import build_disk_usage_event
from zf.runtime.drift import DriftDetector
from zf.runtime.escalation_terminal import _request_stage_cap_autoresearch
from zf.runtime.hic_triage_bridge import (
    classify_candidate_diagnosis,
    enrich_candidates_from_recommendation,
    merge_matching_recommendation_evidence,
)
from zf.runtime.liveness_guards import (
    has_active_antigravity_progress,
    should_exempt_stuck_for_active_work,
)
from zf.runtime.run_manager import (
    _consume_autoresearch_candidate_result,
    _effect_event_matches_scope,
)
from zf.runtime.self_repair_runner import _spawn_command
from zf.runtime.spawn_coordinator import SpawnCoordinator


# ---------------------------------------------------------------------------
# RSI-02: AntigravitySessionReader + self_repair_runner antigravity backend
# ---------------------------------------------------------------------------


def test_antigravity_session_reader_parses_planner_response(tmp_path: Path) -> None:
    cli_home = tmp_path / "agy-home"
    sid = "12f8c68b-11af-4ac0-aed3-4e52a9a77b04"
    transcript = cli_home / "brain" / sid / ".system_generated" / "logs" / "transcript.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        "\n".join([
            json.dumps({"type": "USER_INPUT", "step_index": 1}),
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "step_index": 2023,
                "created_at": "2026-12-27T04:14:48Z",
                "model": "gemini-4-neon-xhigh",
                "status": "DONE",
                "input_tokens": 7292,
                "output_tokens": 2219,
                "cache_read_tokens": 428733,
                "source": "MODEL",
            }),
        ]) + "\n",
        encoding="utf-8",
    )

    reader = AntigravitySessionReader(cli_home=cli_home)
    found = reader.session_path(str(tmp_path), sid)
    assert found == transcript

    report = reader.read_latest_usage(found)
    assert report is not None
    assert report.effective_input_tokens == 7292 + 428733
    assert report.output_tokens == 2219
    assert report.model_context_window == 1_000_000
    assert report.provider == "antigravity"
    assert report.input_semantics == "fresh_only"
    assert report.usage_semantics == "incremental"
    assert report.source_request_id == f"agy:{sid}:step:2023"

    from zf.core.config.schema import RoleConfig

    ev = build_disk_usage_event(
        role=RoleConfig(name="orchestrator", instance_id="orchestrator", backend="antigravity"),
        usage=report,
        config=None,
    )
    assert ev.type == "agent.usage"
    assert ev.payload["usage"]["input_tokens"] == 7292
    assert ev.payload["usage"]["cache_read_input_tokens"] == 428733
    assert ev.payload["usage"]["combined_input_tokens"] == 436025
    assert ev.payload["usage"]["output_tokens"] == 2219
    assert ev.payload["model"] == "gemini-4-neon-xhigh"
    assert ev.payload["provider"] == "antigravity"
    assert round(ev.payload["context_usage_ratio"], 4) == round(436025 / 1_000_000, 4)

    # Negative case: missing transcript returns None, never raises.
    assert reader.session_path(str(tmp_path), "nonexistent-session") is None
    assert reader.session_path(str(tmp_path), "../escape") is None


def test_get_reader_for_antigravity_and_self_repair_spawn_command(tmp_path: Path) -> None:
    from zf.runtime.backend import get_adapter
    from zf.runtime.repair_process_environment import isolated_repair_environment

    assert isinstance(get_reader_for_backend("antigravity"), AntigravitySessionReader)
    assert isinstance(get_reader_for_backend("agy"), AntigravitySessionReader)
    assert get_adapter("antigravity").capabilities.context_usage_reader is True

    cmd = _spawn_command(
        "antigravity",
        worktree=tmp_path,
        briefing="diagnose defect",
        model="gemini-4-neon-xhigh",
    )
    assert cmd[0] == "agy"
    assert "--sandbox" in cmd
    assert "--mode" in cmd and cmd[cmd.index("--mode") + 1] == "accept-edits"
    assert not any("dangerously" in arg for arg in cmd)
    assert "--settings" in cmd
    settings = json.loads(cmd[cmd.index("--settings") + 1])
    wt_root = str(tmp_path.resolve())
    assert settings["trustedWorkspaces"] == [wt_root]
    assert "command(*)" in settings["permissions"]["allow"]
    assert "read_file(*)" in settings["permissions"]["allow"]
    assert f"write_file({wt_root}/**)" in settings["permissions"]["allow"]
    assert "command(git push*)" in settings["permissions"]["deny"]
    assert "--model" in cmd and "gemini-4-neon-xhigh" in cmd
    assert cmd[-2:] == ["--print", "diagnose defect"]

    env = isolated_repair_environment(str(tmp_path))
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"


# ---------------------------------------------------------------------------
# RSI-03: DriftDetector false positives + Antigravity liveness protection
# ---------------------------------------------------------------------------


def test_drift_detector_ignores_observation_and_kernel_events_but_catches_real_loops() -> None:
    detector = DriftDetector(repeat_threshold=3)
    noise_events = [
        {"type": "worker.heartbeat", "actor": "dev-lane-0", "origin": "worker"}
        for _ in range(8)
    ] + [
        {"type": "artifact.input.observed", "actor": "verify-lane-7", "origin": "kernel"}
        for _ in range(6)
    ] + [
        {"type": "role.lifecycle.suspended", "actor": "orchestrator", "origin": "kernel"}
        for _ in range(4)
    ] + [
        {"type": "task.attempt.started", "actor": "orchestrator", "origin": "kernel"}
        for _ in range(4)
    ] + [
        {"type": "web.action.requested", "actor": "web", "origin": "external"}
        for _ in range(4)
    ]
    assert detector.check(noise_events) == []

    # Negative/positive guard: genuine non-kernel worker repeat decisions MUST still trigger.
    genuine_loop = [
        {"type": "task.blocked", "actor": "dev-lane-0", "origin": "worker"}
        for _ in range(6)
    ]
    signals = detector.check(genuine_loop)
    assert len(signals) == 1
    assert signals[0].signal == "repeat_decisions"
    assert signals[0].affected_role == "dev-lane-0"


def test_antigravity_liveness_guard_exempts_active_transcript_and_rejects_stale(
    tmp_path: Path,
    monkeypatch,
) -> None:
    cli_home = tmp_path / "agy-home"
    sid = "live-session-01"
    transcript = cli_home / "brain" / sid / ".system_generated" / "logs" / "transcript.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text('{"type":"PLANNER_RESPONSE"}\n', encoding="utf-8")

    now = datetime(2026, 12, 27, 5, 0, 0, tzinfo=timezone.utc)
    fresh_mtime = (now - timedelta(seconds=45)).timestamp()
    os.utime(transcript, (fresh_mtime, fresh_mtime))

    assert antigravity_transcript_mtime_age_s(sid, cli_home=cli_home, now_epoch=now.timestamp()) == 45.0

    monkeypatch.setattr(
        "zf.runtime.antigravity_session_observer.ANTIGRAVITY_CLI_HOME",
        cli_home,
    )
    monkeypatch.setattr(
        "zf.runtime.antigravity_session_reader.ANTIGRAVITY_CLI_HOME",
        cli_home,
    )
    from zf.core.state.role_sessions import RoleSessionRegistry

    state_dir = tmp_path / ".zf-test"
    state_dir.mkdir(parents=True)
    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=str(tmp_path))
    reg.bind_provider_session("orchestrator", sid, backend="antigravity", session_path=transcript)
    orch = SimpleNamespace(
        state_dir=state_dir,
        project_root=tmp_path,
        config=SimpleNamespace(
            runtime=SimpleNamespace(
                liveness=SimpleNamespace(stuck_threshold_seconds=300),
                workdirs=SimpleNamespace(enabled=False),
            )
        ),
        event_log=SimpleNamespace(read_all=lambda: []),
    )
    role = SimpleNamespace(backend="antigravity")
    registry = SimpleNamespace(workers={})

    dispatch_event = ZfEvent(
        type="fanout.child.dispatched",
        ts=(now - timedelta(seconds=620)).isoformat(),
        actor="zf-runtime",
        payload={"role_instance": "orchestrator"},
    )
    exempt, detail = should_exempt_stuck_for_active_work(
        orch,
        registry,
        "orchestrator",
        role,
        events=[dispatch_event],
        now=now,
    )
    assert exempt is True
    assert "antigravity_transcript_active" in detail

    # Negative case: stale transcript (> stuck_threshold_seconds) must NOT be exempted.
    stale_mtime = (now - timedelta(seconds=500)).timestamp()
    os.utime(transcript, (stale_mtime, stale_mtime))
    exempt_stale, _ = has_active_antigravity_progress(
        orch,
        "orchestrator",
        role,
        events=[dispatch_event],
        now=now,
    )
    assert exempt_stale is False


# ---------------------------------------------------------------------------
# RSI-01 & RSI-07: L0 triage propagation, non-dismissal, Brain A -> HIC bridge
# ---------------------------------------------------------------------------


def test_fast_triage_propagates_and_keeps_hic_triaged_not_dismissed(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf-test"
    req_id = "rmar-fe2bc21b45d9"
    triage_dir = state_dir / "autoresearch" / "resident" / req_id / "runs" / "loop-001-incident-reproduction-20261225"
    triage_dir.mkdir(parents=True)
    (triage_dir / "triage.json").write_text(
        json.dumps({
            "schema_version": "autoresearch-incident-triage.v1",
            "status": "unknown",
            "classification": "unknown",
            "failure_class": "lease_expired",
            "diagnosis_owner": "run_manager_agent",
            "recommended_action": "escalate_to_bounded_agent_diagnosis",
            "recommended_scope": [],
            "missing_evidence": [],
            "verified_sidecars": [
                f"context_ref:diagnostics/run-manager/{req_id}/context.json@4ef9f870101e",
            ],
        }),
        encoding="utf-8",
    )
    (triage_dir / "triage.md").write_text("# Fast Triage\n", encoding="utf-8")

    diagnosis = _load_fast_triage_diagnosis(state_dir / "autoresearch" / "resident" / req_id, state_dir)
    assert diagnosis["triage_mode"] == "fast"
    assert diagnosis["reproduction_status"] == "triaged"
    assert f"diagnostics/run-manager/{req_id}/context.json" in diagnosis["evidence_refs"]

    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    cand = HarnessImprovementCandidate(
        candidate_id="HIC-C149A65433",
        trigger_id="arinv-fe2bc21b45d9",
        source_event_id="evt-src-1",
        source_event_type="autoresearch.trigger.accepted",
        fingerprint="ce593bb7fde6",
        severity="high",
        hypothesis="lease expired while antigravity worker was active",
        recovery_case_id="rcase-cc0c6897ae5deccc",
        loop_request_id=req_id,
    )
    write_candidate_artifact(state_dir, cand)
    req_event = writer.append(ZfEvent(
        type="run.manager.autoresearch.requested",
        payload={"request_id": req_id, "recovery_case_id": cand.recovery_case_id},
    ))
    writer.append(ZfEvent(
        type="autoresearch.bug_candidate.created",
        payload={"candidate": cand.to_dict(), "candidate_id": cand.candidate_id},
    ))
    res_event = writer.append(ZfEvent(
        type="autoresearch.loop.completed",
        payload={"loop_request_id": req_id, "diagnosis": diagnosis},
    ))

    changed = _consume_autoresearch_candidate_result(
        state_dir=state_dir,
        events=log.read_all(),
        writer=writer,
        request_event=req_event,
        result_event=res_event,
        request_id=req_id,
        status="completed",
    )
    assert changed == 1
    triaged_events = [e for e in log.read_all() if e.type == "autoresearch.bug_candidate.triaged"]
    dismissed_events = [e for e in log.read_all() if e.type == "autoresearch.bug_candidate.dismissed"]
    assert len(triaged_events) == 1
    assert dismissed_events == []
    assert triaged_events[0].payload["repair_task_payload"] is None

    # Brain A emits a recommendation referencing the triage.json -> enriches HIC artifact on disk.
    rec_event = writer.append(ZfEvent(
        type="run.manager.agent.recommendation",
        payload={
            "recommended_route": "human",
            "recovery_case_id": "rcase-other",
            "evidence_refs": [
                f"autoresearch/resident/{req_id}/runs/loop-001-incident-reproduction-20261225/triage.json",
            ],
            "repair_scope": ["src/zf/runtime/liveness_guards.py"],
            "summary": "Antigravity backend lacks idle grace and transcript liveness protection.",
        },
    ))
    enriched_ids = enrich_candidates_from_recommendation(
        state_dir=state_dir,
        events=log.read_all(),
        rec_event=rec_event,
    )
    assert enriched_ids == [cand.candidate_id]
    stored = json.loads(candidate_artifact_path(state_dir, cand.candidate_id).read_text(encoding="utf-8"))
    assert stored["status"] == "triaged"  # Never auto-confirmed without explicit reproduction
    assert "src/zf/runtime/liveness_guards.py" in stored["repair_scope"]
    assert f"events.jsonl#{rec_event.id}" in stored["diagnosis_evidence_paths"]

    # Negative cases: expected plan_admission fault & non-fast empty diagnosis still dismiss.
    plan_cand = HarnessImprovementCandidate(
        candidate_id="HIC-PLAN",
        trigger_id="t1",
        source_event_id="e1",
        source_event_type="autoresearch.trigger.accepted",
        fingerprint="fp1",
        severity="medium",
        hypothesis="plan admission",
        failure_scope="plan_admission",
    )
    assert classify_candidate_diagnosis(
        plan_cand, status="completed", diagnosis=diagnosis, evidence_paths=["a"], repair_scope=[]
    )[0] == "dismissed"
    assert classify_candidate_diagnosis(
        cand, status="completed", diagnosis={"status": "done"}, evidence_paths=[], repair_scope=[]
    )[0] == "dismissed"
    ev_m, scope_m = merge_matching_recommendation_evidence(
        log.read_all(), candidate=cand, request_id=req_id, evidence_paths=[], repair_scope=[]
    )
    assert "src/zf/runtime/liveness_guards.py" in scope_m
    assert f"events.jsonl#{rec_event.id}" in ev_m


# ---------------------------------------------------------------------------
# RSI-07: ar-stage-replan fast triage seal + candidate aggregate effect/alert fix
# ---------------------------------------------------------------------------


def test_stage_cap_autoresearch_attaches_verified_context_ref_and_uses_fast_triage(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf-test"
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    esc = writer.append(ZfEvent(type="human.escalate", payload={"reason": "stage replan cap exhausted"}))
    term = writer.append(ZfEvent(
        type="run.goal.blocked",
        correlation_id="run-123",
        payload={"run_id": "run-123", "blocker_fingerprint": "fp-cap-1"},
    ))
    _request_stage_cap_autoresearch(writer, terminal=term, escalation=esc)

    req = next(e for e in log.read_all() if e.type == "run.manager.autoresearch.requested")
    assert req.payload["triage_mode"] == "fast"
    assert req.payload["context_ref"]["ref"].startswith("diagnostics/run-manager/ar-stage-replan-")
    assert (state_dir / req.payload["context_ref"]["ref"]).is_file()

    cmd = _command_for_request(
        req.payload,
        worktree=tmp_path / "wt",
        state_dir=state_dir,
        output_root=state_dir / "autoresearch",
    )
    assert "--fast-incident-triage" in cmd


def test_candidate_semantic_review_effect_matches_kernel_decision_without_task_id() -> None:
    pending_payload = {
        "action": "orchestrator-rework-triage",
        "recovery_scope": "candidate",
        "task_id": "TASK-PRD-EB26F5C2",
        "workflow_run_id": "prepare-TASK-PRD-EB26F5C2-a2e8eaa93c5cb0b0",
        "effect_request_event_id": "evt-83c10ef9dbbc",
    }
    matching_decision = ZfEvent(
        type="orchestrator.semantic.decision.applied",
        origin="kernel",
        task_id=None,
        correlation_id="prepare-TASK-PRD-EB26F5C2-a2e8eaa93c5cb0b0",
        payload={
            "workflow_run_id": "prepare-TASK-PRD-EB26F5C2-a2e8eaa93c5cb0b0",
            "checkpoint": "semantic_failure",
            "source_event_id": "evt-83c10ef9dbbc",
            "decision": "return_to_plan",
        },
    )
    unrelated_decision = ZfEvent(
        type="orchestrator.semantic.decision.applied",
        origin="kernel",
        task_id=None,
        correlation_id="prepare-TASK-PRD-EB26F5C2-a2e8eaa93c5cb0b0",
        payload={
            "workflow_run_id": "prepare-TASK-PRD-EB26F5C2-a2e8eaa93c5cb0b0",
            "checkpoint": "semantic_failure",
            "source_event_id": "evt-other-request",
            "decision": "rework",
        },
    )
    assert _effect_event_matches_scope(matching_decision, pending_payload) is True
    assert _effect_event_matches_scope(unrelated_decision, pending_payload) is False


def test_candidate_aggregate_review_suppresses_superseded_alert(tmp_path: Path, monkeypatch) -> None:
    from zf.runtime import candidate_aggregate_review as car

    failure = ZfEvent(
        type="test.failed",
        origin="kernel",
        payload={"workflow_run_id": "run-1", "fanout_id": "fanout-1"},
    )
    monkeypatch.setattr(
        car,
        "candidate_review_binding",
        lambda *_a, **_kw: {
            "workflow_run_id": "run-1",
            "task_map_generation": "gen-old",
            "candidate_event_id": "evt-cand",
            "anchor_task_id": "TASK-PRD-1",
            "pdd_id": "TASK-PRD-1",
            "flow_kind": "prd",
            "binding_error": "candidate recovery target superseded",
        },
    )
    actions = car.pending_candidate_reviews(
        state_dir=tmp_path,
        config=SimpleNamespace(),
        events=[failure],
    )
    assert actions == []


# ---------------------------------------------------------------------------
# RSI-08: EventLog fast copy isolation + read_all_readonly()
# ---------------------------------------------------------------------------


def test_event_log_fast_copy_isolation_and_readonly_parity(tmp_path: Path) -> None:
    log = EventLog(tmp_path / "events.jsonl")
    log.append(ZfEvent(type="dev.progress", task_id="T1", payload={"nested": {"items": [1, 2]}}))
    log.append(ZfEvent(type="dev.progress", task_id="T2", payload={"nested": {"items": [3]}}))

    first = log.read_all()
    first[0].payload["nested"]["items"].append(999)
    first[0].payload["mutated"] = True

    second = log.read_all()
    assert second[0].payload == {"nested": {"items": [1, 2]}}
    assert "mutated" not in second[0].payload

    ro = log.read_all_readonly()
    assert isinstance(ro, tuple)
    assert len(ro) == 2
    assert [e.id for e in ro] == [e.id for e in second]
    assert log.count() == 2
    t1_events = log.events_for_task("T1")
    assert len(t1_events) == 1 and t1_events[0].task_id == "T1"


# ---------------------------------------------------------------------------
# RSI-09 & RSI-10: PYTHONDONTWRITEBYTECODE=1 & resident --watch empty [] silence
# ---------------------------------------------------------------------------


def test_spawn_coordinator_sets_pythondontwritebytecode(tmp_path: Path) -> None:
    from tests.test_spawn_coordinator import _RecordingTransport
    from zf.core.config.schema import ProjectConfig, RoleConfig, WorkflowConfig, ZfConfig
    from zf.core.state.role_sessions import RoleSessionRegistry

    state_dir = tmp_path / ".zf-test"
    state_dir.mkdir(parents=True)
    role = RoleConfig(name="dev", instance_id="dev-lane-0", backend="mock")
    cfg = ZfConfig(
        project=ProjectConfig(name="p", state_dir=".zf-test"),
        roles=[role],
        workflow=WorkflowConfig(),
    )
    transport = _RecordingTransport()
    coord = SpawnCoordinator(
        config=cfg,
        project_root=str(tmp_path),
        state_dir=state_dir,
        transport=transport,
        registry=RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=tmp_path),
        event_log=EventLog(state_dir / "events.jsonl"),
    )
    coord.spawn(role)
    assert len(transport.spawn_calls) == 1
    assert "PYTHONDONTWRITEBYTECODE=1" in transport.spawn_calls[0][1]


def test_resident_cli_watch_suppresses_empty_json_spam(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    state_dir = tmp_path / ".zf-test"
    state_dir.mkdir(parents=True)
    (state_dir / "events.jsonl").write_text("", encoding="utf-8")

    # --watch with 0 actions and parent completed stops cleanly with 0 stdout spam.
    monkeypatch.setattr(resident_cli, "run_resident_once", lambda **_kw: [])
    monkeypatch.setattr("zf.runtime.autoresearch_parent_exit.parent_completed", lambda _evs: True)
    watch_args = SimpleNamespace(
        output_root=None,
        worktree_root=state_dir / "worktrees",
        interval_seconds=0.1,
        max_actions_per_tick=1,
        execute=False,
        self_repair_consumer=False,
        self_repair_spawn=False,
        self_repair_backend="",
        watch=True,
    )
    rc = resident_cli.run_resident_cli(watch_args, state_dir=state_dir)
    assert rc == 0
    assert capsys.readouterr().out == ""

    # Single-shot (watch=False) still prints [] for CLI consumers.
    once_args = SimpleNamespace(**{**watch_args.__dict__, "watch": False})
    rc_once = resident_cli.run_resident_cli(once_args, state_dir=state_dir)
    assert rc_once == 0
    assert capsys.readouterr().out.strip() == "[]"
