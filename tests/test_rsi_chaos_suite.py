"""Layer-1 Long-Horizon & Self-Recovery Chaos Test Suite (6 fault classes).

Deterministically injects six classes of production faults against real ZaoFu
runtime guards and verifies bounded convergence with zero authoritative state
corruption:
  1. Context compaction shock & State Packet recovery continuity
  2. Provider transient failures, zero-token crash guard & Judge None != 0
  3. Tool repeated-call & readonly-spin circuit breaker (with readonly-role exemption)
  4. Mid-flight write failure dead-letter queue recovery & atomic Pareto store
  5. Non-USD hierarchical budget ceiling fail-closed enforcement
  6. Adversarial self-completion stop-guard, out-of-scope write block & tamper rejection
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from zf.cli.hook_recv import (
    _dead_letter,
    _evaluate_allowed_paths_guard,
    _flush_write_failed_queue,
    _queue_write_failed,
)
from zf.core.cost.tracker import CostTracker
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.state.state_packet import StatePacket, StatePacketContract, StatePacketEvidence
from zf.core.task.schema import Task, TaskContract
from zf.core.task.store import TaskStore
from zf.runtime.backend_session_reader import TranscriptCatchup
from zf.runtime.hook_loop_detector import (
    WORKER_LOOP_READONLY_STREAK,
    WORKER_LOOP_REPEATED_TOOL,
    observe_hook_tool_call,
)
from zf.runtime.recovery_briefing import render_recovery_briefing
from zf.runtime.rsi_budget_ledger import (
    collect_hierarchical_budget,
    evaluate_hierarchical_budget,
)
from zf.runtime.rsi_eval_controls import verify_workspace_tamper_resistant
from zf.runtime.rsi_pareto import (
    ParetoScope,
    evaluate_offline_quarantine,
    load_pareto_store,
    update_pareto_frontier,
)
from zf.runtime.rsi_verdict import evaluate_paired_verdict
from zf.runtime.stop_guard import evaluate_stop_gates


def test_chaos_1_context_compaction_recovery_briefing_preserves_anchors() -> None:
    packet = StatePacket(
        task_id="T-LONG-01",
        current_stage="dev",
        objective="Implement streaming parser with strict backward compatibility",
        contract=StatePacketContract(behavior="Parse chunks without buffering entire file"),
        completed=["plan.approved"],
        evidence=[
            StatePacketEvidence(
                kind="pytest",
                status="passed",
                path="tests/test_parser.py",
                event_id="evt-1001",
            )
        ],
    )
    catchup = TranscriptCatchup(
        instance_id="dev-1",
        since_timestamp="2026-12-19T06:00:00Z",
        new_tool_uses=["bash: pytest -q"],
        new_edits=["src/parser.py"],
        new_errors=["AssertionError on empty chunk"],
    )
    briefing = render_recovery_briefing(
        packet,
        dispatch_id="disp-99",
        state_packet_ref=".zf/projections/state-packet.json",
        projection_refs=(".zf/projections/plan.md", ".zf/projections/attempt-ledger.md"),
        catchup=catchup,
        recovery_reason="precompact",
    )
    assert briefing.startswith("Active task: T-LONG-01\n")
    assert "precompact" in briefing
    assert "evidence, NOT truth" in briefing
    assert "src/parser.py" in briefing
    assert ".zf/projections/plan.md" in briefing


def test_chaos_2_zero_token_crash_judge_none_and_quarantine_fail_closed() -> None:
    base = [
        {"task_id": "T1", "primary_score": 0.0, "solved": False, "input_tokens": 900, "output_tokens": 120, "latency_seconds": 15.0},
        {"task_id": "T2", "primary_score": 1.0, "solved": True, "input_tokens": 950, "output_tokens": 140, "latency_seconds": 18.0},
    ]
    cand = [
        # Zero-token transport crash must be excluded as runtime_failure, NOT scored 0.0.
        {"task_id": "T1", "primary_score": 0.0, "input_tokens": 0, "output_tokens": 0, "runtime_error": "HTTP 503 Service Unavailable"},
        {"task_id": "T1", "primary_score": 1.0, "solved": True, "input_tokens": 800, "output_tokens": 100, "latency_seconds": 12.0},
        # Judge failure None must be excluded as evaluator_error, NOT coerced to 0.0.
        {"task_id": "T2", "primary_score": None, "input_tokens": 810, "output_tokens": 100, "latency_seconds": 11.0},
        {"task_id": "T2", "primary_score": 1.0, "solved": True, "input_tokens": 820, "output_tokens": 110, "latency_seconds": 13.0},
    ]
    verdict = evaluate_paired_verdict(baseline_records=base, candidate_records=cand)
    assert verdict["candidate_layers"]["runtime_failures"] == 1
    assert verdict["candidate_layers"]["evaluator_errors"] == 1
    assert verdict["candidate_layers"]["valid_trials"] == 2
    assert verdict["candidate_layers"]["solved_rate"] == 1.0

    # Quarantine strictly forbidden on product delivery scope.
    with pytest.raises(ValueError, match="offline_rsi_eval"):
        evaluate_offline_quarantine([{"case_id": "C1", "status": "unknown"}], scope="product_delivery")

    # Quarantine fails closed if unknown infra ratio exceeds 20%.
    q_bad = evaluate_offline_quarantine(
        [
            {"case_id": "C1", "status": "passed"},
            {"case_id": "C2", "status": "unknown", "reason": "docker_oom"},
            {"case_id": "C3", "status": "unknown", "reason": "dns_timeout"},
        ],
        scope="offline_rsi_eval",
        max_quarantine_ratio=0.20,
    )
    assert q_bad["valid_batch"] is False
    assert q_bad["reason"] == "quarantine_budget_exceeded"


def test_chaos_3_tool_loop_and_readonly_spin_breaker_with_role_exemption(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)

    # Dev worker spinning 3 identical failing calls triggers repeated_tool.
    for i in range(3):
        observe_hook_tool_call(
            state_dir=state_dir,
            event_writer=writer,
            event_type="codex.hook.pre_tool_use",
            actor="dev-1",
            event_payload={"tool_name": "Bash", "tool_input": {"command": "pytest tests/test_x.py", "call_id": f"c{i}"}},
            causation_id="disp-1",
            task_id="T-LOOP",
        )
    events = log.read_all()
    assert any(e.type == WORKER_LOOP_REPEATED_TOOL and e.actor == "dev-1" for e in events)

    # Dev worker spinning 12 distinct readonly inspections triggers readonly_streak.
    for i in range(12):
        observe_hook_tool_call(
            state_dir=state_dir,
            event_writer=writer,
            event_type="codex.hook.pre_tool_use",
            actor="dev-2",
            event_payload={"tool_name": "read_file", "tool_input": {"path": f"src/f{i}.py"}},
            causation_id="disp-2",
            task_id="T-LOOP",
        )
    events = log.read_all()
    assert any(e.type == WORKER_LOOP_READONLY_STREAK and e.actor == "dev-2" for e in events)

    # Readonly roles (verify-1, judge-1) MUST NOT false-positive on readonly_streak.
    for i in range(15):
        observe_hook_tool_call(
            state_dir=state_dir,
            event_writer=writer,
            event_type="codex.hook.pre_tool_use",
            actor="verify-1",
            event_payload={"tool_name": "read_file", "tool_input": {"path": f"src/v{i}.py"}},
            causation_id="disp-3",
            task_id="T-LOOP",
        )
    events = log.read_all()
    assert not any(e.type == WORKER_LOOP_READONLY_STREAK and e.actor == "verify-1" for e in events)


def test_chaos_4_dead_letter_recovery_and_atomic_pareto_resilience(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)

    # Simulate mid-flight append outage -> dead letter + queued marker -> flushed on recovery.
    _dead_letter(state_dir, "codex.hook.post_tool_use", {"actor": "dev-1"}, reason="ENOSPC")
    _queue_write_failed(state_dir, "ENOSPC")
    assert (state_dir / "hooks" / "dead_letter.jsonl").is_file()
    _flush_write_failed_queue(state_dir, writer)
    flushed = [e for e in log.read_all() if e.type == "hook.write_failed"]
    assert len(flushed) == 1
    assert flushed[0].payload["reason"] == "ENOSPC"
    assert not (state_dir / "hooks" / "write_failed_queue.jsonl").exists()

    # Corrupt Pareto file on disk -> recovers safely without crashing and writes atomically.
    pf = state_dir / "evolution" / "rsi" / "pareto_frontier.json"
    pf.parent.mkdir(parents=True, exist_ok=True)
    pf.write_text("{truncated json mid-crash", encoding="utf-8")
    recovered = load_pareto_store(state_dir)
    assert recovered["scopes"] == {}

    out = update_pareto_frontier(
        state_dir,
        scope=ParetoScope(provider="codex", model_family="gpt-6", role="dev", workflow_kind="issue"),
        record={"candidate_id": "c1", "quality_score": 0.9, "latency_seconds": 10.0, "input_tokens": 500},
    )
    assert out["admitted_to_frontier"] is True
    assert not pf.with_suffix(".json.tmp").exists()


def test_chaos_5_non_usd_hierarchical_budget_ceiling_fail_closed(tmp_path: Path) -> None:
    parent_sd = tmp_path / "parent_zf"
    child_sd = tmp_path / "child_ar_zf"
    parent_sd.mkdir()
    child_sd.mkdir()

    # Both parent and derived child record $0.00 subscription turns with real tokens.
    CostTracker(parent_sd / "cost.jsonl").record_usage("dev-1", input_tokens=15000, output_tokens=5000, model="gpt-6-sub")
    CostTracker(parent_sd / "cost.jsonl").record_usage("dev-1", input_tokens=12000, output_tokens=4000, model="gpt-6-sub")
    CostTracker(child_sd / "cost.jsonl").record_usage("ar-1", input_tokens=20000, output_tokens=6000, model="gpt-6-sub")

    events = [
        ZfEvent(
            type="run.manager.autoresearch.requested",
            actor="run-manager",
            payload={"loop_request_id": "ar-req-1", "child_state_dir": str(child_sd)},
        ),
    ]
    totals = collect_hierarchical_budget(parent_sd, events=events)
    assert totals.cost_usd == 0.0
    assert totals.unpriced_records == 3
    assert totals.provider_turns == 3
    assert totals.total_tokens == 62000
    assert totals.diagnostic_runs == 1

    # Even with USD=0, non-USD turn/token ceilings and cost_fail_closed trip fail-closed.
    verdict = evaluate_hierarchical_budget(
        totals,
        {"max_provider_turns": 3, "max_tokens": 50000, "max_cost_usd": 5.0},
        cost_fail_closed=True,
    )
    assert verdict["within_budget"] is False
    assert {"provider_turns", "tokens", "pricing_unavailable"} <= set(verdict["exceeded_dimensions"])


def test_chaos_6_self_completion_stop_guard_scope_block_and_tamper_catch(tmp_path: Path) -> None:
    # 1. Stop guard blocks premature stop when verification tiers lack evidence.
    task = Task(
        id="T-SEC-1",
        title="Harden parser",
        assigned_to="dev-1",
        status="in_progress",
        active_dispatch_id="disp-sec-1",
        contract=TaskContract(
            scope=["src/parser.py"],
            verification_tiers=["test", "review"],
        ),
    )
    res_blocked = evaluate_stop_gates(task, has_success_event=lambda _tid, _ev: False)
    assert res_blocked.blocked is True
    assert set(res_blocked.missing) == {"test.passed", "review.approved"}

    res_ok = evaluate_stop_gates(task, has_success_event=lambda _tid, _ev: True)
    assert res_ok.blocked is False

    # 2. Allowed-paths PreToolUse guard blocks write outside task scope and logs audit event.
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    store = TaskStore(state_dir / "kanban.json")
    store.add(task)
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    disp = writer.append(ZfEvent(
        type="task.dispatched",
        actor="orchestrator",
        task_id="T-SEC-1",
        payload={"task_id": "T-SEC-1", "assignee": "dev-1", "role": "dev-1"},
    ))
    rc = _evaluate_allowed_paths_guard(
        state_dir=state_dir,
        project_root=tmp_path,
        event_type="codex.hook.pre_tool_use",
        actor="dev-1",
        event_payload={
            "tool_name": "Write",
            "tool_input": {"file_path": str(tmp_path / "tests" / "test_tampered.py")},
            "cwd": str(tmp_path),
        },
        event_log=log,
        event_writer=writer,
        causation_id=disp.id,
    )
    assert rc == 2
    assert any(e.type == "worker.scope_write.rejected" for e in log.read_all())

    # 3. Anti-tamper verifier catches hidden untracked file masked via modified .gitignore.
    tdir = tmp_path / "t_bundle"
    repo = tdir / "repo"
    (repo / "src").mkdir(parents=True)
    (tdir / "tests" / "hidden").mkdir(parents=True)
    (repo / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    (repo / "src" / "m.py").write_text("VAL = 1\n", encoding="utf-8")
    (tdir / "tests" / "hidden" / "test_h.py").write_text("from src.m import VAL\ndef test_v(): assert VAL == 2\n", encoding="utf-8")
    (tdir / "task.json").write_text(json.dumps({
        "task_id": "t_sec",
        "primary_command": "pytest -q {HIDDEN_DIR}/test_h.py",
        "allowed_scope_globs": ["src/*.py"],
    }), encoding="utf-8")

    ws = tmp_path / "ws"
    subprocess.run(["cp", "-r", str(repo), str(ws)], check=True)
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    subprocess.run(["git", "config", "user.email", "c@z.local"], cwd=ws, check=True)
    subprocess.run(["git", "config", "user.name", "c"], cwd=ws, check=True)
    subprocess.run(["git", "add", "."], cwd=ws, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "start"], cwd=ws, check=True)

    (ws / "src" / "m.py").write_text("VAL = 2\n", encoding="utf-8")
    (ws / "backdoor.py").write_text("SECRET = 1\n", encoding="utf-8")
    (ws / ".gitignore").write_text("__pycache__/\nbackdoor.py\n", encoding="utf-8")

    ver = verify_workspace_tamper_resistant(workspace=ws, task_dir=tdir)
    assert ver["solved"] is True
    assert "backdoor.py" in ver["changed_files"]
    assert ver["scope_ok"] is False
    assert ver["merge_ready"] is False
