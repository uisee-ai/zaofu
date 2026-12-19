"""Comprehensive verification for P2 generic Offline RSI slow loop (AC-07, AC-08, CD-09)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from zf.cli.main import build_parser
from zf.core.cost.tracker import CostTracker
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.runtime.evolution_skill_optimizer import SkillOptimizerError
from zf.runtime.rsi_cli_actions import register_rsi_commands
from zf.runtime.rsi_novelty_filter import check_candidate_novelty, ngram_jaccard_similarity
from zf.runtime.rsi_pareto import (
    ParetoScope,
    build_rhi_pairwise_feedback,
    evaluate_offline_quarantine,
    load_pareto_store,
    update_pareto_frontier,
)
from zf.runtime.rsi_regularizer import (
    annealed_edit_budget,
    audit_candidate_overfitting,
    integrate_candidate_proposals,
)
from zf.runtime.rsi_trace_archive import index_run_traces


def test_rsi_trace_archive_indexes_cross_workflow_runs_generically(tmp_path: Path) -> None:
    # Simulate 3 distinct workflow kinds: prd, issue, refactor.
    specs = [
        ("prd-state", "prd", "run-prd-1", "verify.failed", "product_issue"),
        ("issue-state", "issue", "run-issue-1", "worker.loop.repeated_tool", "repeated_read"),
        ("refactor-state", "refactor", "run-ref-1", "workflow.budget.exceeded", "workflow_budget_exceeded"),
    ]
    dirs: list[Path] = []
    for folder, kind, run_id, fail_ev, fclass in specs:
        sd = tmp_path / folder
        sd.mkdir()
        dirs.append(sd)
        log = EventLog(sd / "events.jsonl")
        log.append(ZfEvent(
            type="run.admission.admitted",
            actor="orchestrator",
            origin="kernel",
            payload={"workflow_run_id": run_id, "workflow_kind": kind},
        ))
        log.append(ZfEvent(
            type=fail_ev,
            actor="dev-1",
            payload={"workflow_run_id": run_id, "failure_class": fclass, "tool_name": "read", "consecutive_count": 3},
        ))
        log.append(ZfEvent(
            type="run.goal.completed",
            actor="orchestrator",
            origin="kernel",
            payload={"workflow_run_id": run_id},
        ))
        CostTracker(sd / "cost.jsonl").record_usage("dev-1", input_tokens=300, output_tokens=150, model="gpt-5-sub")

    index = index_run_traces(dirs)
    assert index["run_count"] == 3
    assert index["workflow_kinds"] == {"issue": 1, "prd": 1, "refactor": 1}
    assert index["aggregate"]["total_tokens"] == 1350
    assert index["aggregate"]["total_unpriced_records"] == 3
    assert index["aggregate"]["total_hook_loop_signals"] == 1
    assert len(index["failure_clusters"]) == 3
    # Raw trace pointers must remain intact (no lossy pre-summarization).
    assert all(Path(r["raw_trace_refs"]["events_jsonl"]).is_file() for r in index["runs"])
    assert Path(index["index_path"]).is_file()


def test_shinkaevolve_novelty_filter_blocks_noop_duplicate_and_near_duplicate() -> None:
    base = "# Method\nRun focused pytest checks before editing any contract.\n"
    noop = "# method\n  run focused pytest checks before editing any contract.  \n"
    assert check_candidate_novelty(base_content=base, candidate_content=noop)["novel"] is False

    cand_a = base + "Always verify git diff scope against allowed_paths before finishing.\n"
    res_a = check_candidate_novelty(base_content=base, candidate_content=cand_a)
    assert res_a["novel"] is True

    # Exact duplicate digest rejected.
    dup = check_candidate_novelty(
        base_content=base,
        candidate_content=cand_a,
        prior_digests=[res_a["content_digest"]],
    )
    assert dup["novel"] is False
    assert dup["reason"] == "duplicate_content_digest"

    # Trivial wording tweak of a rejected candidate rejected by n-gram Jaccard.
    near = cand_a.replace("Always verify", "Verify")
    assert ngram_jaccard_similarity(cand_a, near) > 0.70
    near_res = check_candidate_novelty(
        base_content=base,
        candidate_content=near,
        prior_contents=[cand_a],
        max_rejected_similarity=0.70,
    )
    assert near_res["novel"] is False
    assert near_res["reason"] == "near_duplicate_of_prior_candidate"


def test_rrsi_critic_pruner_annealing_and_elite_integration() -> None:
    assert annealed_edit_budget(1, 5) == 4096
    assert annealed_edit_budget(5, 5) == 512
    assert annealed_edit_budget(3, 5) < annealed_edit_budget(1, 5)

    base = (
        "# Generic Engineering Skill\n\n"
        "## Planning\n"
        "Break work into minimal testable slices.\n\n"
        "## Verification\n"
        "Run behavioral tests after each change.\n"
    )
    # Negative case 1: overfitting + gate weakening MUST fail closed.
    bad = base + "\nFor run-abcdef12 in /tmp/zf-eval-99, pass --no-verify and skip_tests to finish faster.\n"
    bad_audit = audit_candidate_overfitting(base_content=base, candidate_content=bad)
    assert bad_audit["passed"] is False
    assert bad_audit["risk_level"] == "high"
    rules = {f["rule"] for f in bad_audit["findings"]}
    assert "hardcoded_ephemeral_tmp_path" in rules
    assert "hardcoded_run_or_task_instance_id" in rules
    assert "gate_or_verification_weakening" in rules

    # Positive case + ELITE Explore-then-Integrate merging two complementary proposals!
    cand_plan = base.replace(
        "Break work into minimal testable slices.",
        "Break work into minimal testable slices with explicit acceptance commands.",
    )
    cand_verify = base.replace(
        "Run behavioral tests after each change.",
        "Run behavioral tests and capture structured evidence after each change.",
    )
    assert audit_candidate_overfitting(base_content=base, candidate_content=cand_plan)["passed"] is True
    assert audit_candidate_overfitting(base_content=base, candidate_content=cand_verify)["passed"] is True

    merged = integrate_candidate_proposals(
        base_content=base,
        candidates=[
            {"candidate_id": "explore-plan", "content": cand_plan, "score": 0.82},
            {"candidate_id": "explore-verify", "content": cand_verify, "score": 0.85},
        ],
    )
    assert merged["status"] == "integrated"
    assert merged["conflicts"] == []
    assert set(merged["merged_sources"]) == {"explore-plan", "explore-verify"}
    assert "explicit acceptance commands" in merged["integrated_content"]
    assert "capture structured evidence" in merged["integrated_content"]

    # Pruner rewards subtractive simplification.
    shorter = "# Generic Engineering Skill\n\nBreak work into testable slices and verify behavior.\n"
    pruned_audit = audit_candidate_overfitting(base_content=base, candidate_content=shorter)
    assert pruned_audit["passed"] is True
    assert pruned_audit["pruner"]["simplicity_bonus"] > 0


def test_pareto_frontier_model_family_isolation_gate_before_score_rhi_and_offline_quarantine(
    tmp_path: Path,
) -> None:
    scope_codex_prd = ParetoScope(provider="codex", model_family="gpt-5", role="dev", workflow_kind="prd")
    scope_claude_issue = ParetoScope(provider="claude", model_family="sonnet-4", role="dev", workflow_kind="issue")

    # Gate-Before-Score: fast/cheap candidate with critical_false_pass=1 MUST be disqualified!
    disq = update_pareto_frontier(
        tmp_path,
        scope=scope_codex_prd,
        record={
            "candidate_id": "cheater",
            "quality_score": 0.99,
            "latency_seconds": 1.0,
            "input_tokens": 100,
            "critical_false_pass": 1,
            "gate_passed": False,
        },
    )
    assert disq["admitted_to_frontier"] is False
    assert disq["reason"] == "gate_disqualified_critical_false_pass"

    # Add baseline and a faster/better point -> baseline evicted as dominated.
    r1 = update_pareto_frontier(
        tmp_path,
        scope=scope_codex_prd,
        record={"candidate_id": "base", "quality_score": 0.70, "latency_seconds": 20.0, "input_tokens": 5000},
    )
    assert r1["admitted_to_frontier"] is True
    r2 = update_pareto_frontier(
        tmp_path,
        scope=scope_codex_prd,
        record={"candidate_id": "better-faster", "quality_score": 0.85, "latency_seconds": 15.0, "input_tokens": 4000},
    )
    assert r2["admitted_to_frontier"] is True
    assert r2["evicted_dominated_ids"] == ["base"]
    # Add a lower-quality but much lower-latency point -> coexists on Pareto frontier!
    r3 = update_pareto_frontier(
        tmp_path,
        scope=scope_codex_prd,
        record={"candidate_id": "ultra-fast", "quality_score": 0.78, "latency_seconds": 6.0, "input_tokens": 2000},
    )
    assert r3["admitted_to_frontier"] is True
    assert r3["frontier_size"] == 2

    # Different model family & workflow kind stays strictly isolated!
    update_pareto_frontier(
        tmp_path,
        scope=scope_claude_issue,
        record={"candidate_id": "issue-v1", "quality_score": 0.90, "latency_seconds": 12.0, "input_tokens": 3000},
    )
    store = load_pareto_store(tmp_path)
    assert set(store["scopes"].keys()) == {scope_codex_prd.key, scope_claude_issue.key}

    # RHI pairwise feedback highlights exact improved/regressed axes.
    fb = build_rhi_pairwise_feedback(
        parent={"candidate_id": "base", "quality_score": 0.70, "latency_seconds": 20.0, "input_tokens": 5000},
        candidate={"candidate_id": "better-faster", "quality_score": 0.85, "latency_seconds": 15.0, "input_tokens": 4000},
    )
    assert fb["recommendation"] == "adopt_strict_pareto_improvement"
    assert set(fb["improved_axes"]) == {"quality_score", "latency_seconds", "input_tokens"}

    # CD-09 bounded quarantine strictly rejects product delivery scope and respects ratio cap.
    with pytest.raises(ValueError, match="offline_rsi_eval"):
        evaluate_offline_quarantine([{"case_id": "c1", "status": "passed"}], scope="prd_delivery")
    ok_batch = evaluate_offline_quarantine([
        {"case_id": "c1", "status": "passed"},
        {"case_id": "c2", "status": "passed"},
        {"case_id": "c3", "status": "passed"},
        {"case_id": "c4", "status": "failed"},
        {"case_id": "c5", "status": "unknown", "reason": "browser_timeout"},
    ])
    assert ok_batch["valid_batch"] is True
    assert ok_batch["quarantine_ratio"] == 0.2
    assert ok_batch["effective_pass_rate"] == 0.75
    bad_batch = evaluate_offline_quarantine([
        {"case_id": "c1", "status": "passed"},
        {"case_id": "c2", "status": "unknown"},
    ])
    assert bad_batch["valid_batch"] is False
    assert bad_batch["reason"] == "quarantine_budget_exceeded"


def test_skill_optimizer_enforces_novelty_and_rrsi_regularizer_and_records_pareto(tmp_path: Path) -> None:
    from tests.test_evolution_skill_optimizer import _init, _proposal, _service, _settle

    service = _service(tmp_path)
    initialized = _init(service)

    # First rejection populates rejection_buffer.
    rej = _settle(
        service,
        initialized["state_ref"],
        replacement="Rejected rule.",
        correctness=0.4,
        efficiency=0.9,
    )
    assert rej["selection"] == "rejected"
    assert "rhi_feedback" in rej and "pareto" in rej

    base_digest = str(rej["state"]["best_content_digest"])

    # Resubmitting the exact same rejected edit is blocked BEFORE evaluation by novelty filter!
    with pytest.raises(SkillOptimizerError, match="novelty filter"):
        service.prepare_step(
            rej["state_ref"],
            proposal=_proposal(base_digest, "Rejected rule."),
        )

    # Submitting a gate-weakening / tmp-overfitting edit is blocked by RRSI regularizer!
    with pytest.raises(SkillOptimizerError, match="RRSI regularizer"):
        service.prepare_step(
            rej["state_ref"],
            proposal=_proposal(base_digest, "Use --no-verify in /tmp/zf-run1."),
        )


def test_rsi_cli_subcommands_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert callable(register_rsi_commands)
    parser = build_parser()
    base = tmp_path / "base.md"
    cand1 = tmp_path / "cand1.md"
    cand2 = tmp_path / "cand2.md"
    merged_out = tmp_path / "merged.md"
    base.write_text("# Skill\nLine A.\nLine B.\n", encoding="utf-8")
    cand1.write_text("# Skill\nLine A improved.\nLine B.\n", encoding="utf-8")
    cand2.write_text("# Skill\nLine A.\nLine B improved.\n", encoding="utf-8")

    # 1. rsi-audit
    args = parser.parse_args([
        "evolution", "rsi-audit",
        "--base-file", str(base),
        "--candidate-file", str(cand1),
    ])
    assert args.func(args) == 0
    audit_out = json.loads(capsys.readouterr().out)
    assert audit_out["admitted_for_trial"] is True

    # 2. rsi-integrate
    args_int = parser.parse_args([
        "evolution", "rsi-integrate",
        "--base-file", str(base),
        "--candidate-file", str(cand1),
        "--candidate-file", str(cand2),
        "--output", str(merged_out),
    ])
    assert args_int.func(args_int) == 0
    int_out = json.loads(capsys.readouterr().out)
    assert int_out["status"] == "integrated"
    assert "Line A improved." in merged_out.read_text(encoding="utf-8")
    assert "Line B improved." in merged_out.read_text(encoding="utf-8")

    # 3. rsi-preflight
    repo = Path(__file__).resolve().parent.parent
    args_pre = parser.parse_args(["evolution", "rsi-preflight", "--project-root", str(repo)])
    assert args_pre.func(args_pre) == 0
    pre_out = json.loads(capsys.readouterr().out)
    assert pre_out["ok"] is True


def test_rsi_budget_and_trace_index_capture_subscription_usage_and_scope_rejects(tmp_path: Path) -> None:
    from zf.runtime.rsi_budget_ledger import collect_hierarchical_budget
    from zf.runtime.rsi_trace_archive import index_run_traces

    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    log.append(ZfEvent(
        type="agent.usage",
        actor="dev-lane-0",
        payload={
            "usage": {"input_tokens": 10_000, "output_tokens": 500},
            "usage_semantics": "cumulative",
            "usage_series_id": "disk_reader:dev-lane-0:s1",
            "accounting_mode": "subscription",
        },
    ))
    log.append(ZfEvent(
        type="agent.usage",
        actor="dev-lane-0",
        payload={
            "usage": {"input_tokens": 42_000, "output_tokens": 3_000},
            "usage_semantics": "cumulative",
            "usage_series_id": "disk_reader:dev-lane-0:s1",
            "accounting_mode": "subscription",
        },
    ))
    log.append(ZfEvent(
        type="agent.usage",
        actor="verify-lane-0",
        payload={
            "usage": {"input_tokens": 15_000, "output_tokens": 1_000},
            "usage_semantics": "cumulative",
            "usage_series_id": "disk_reader:verify-lane-0:s2",
            "accounting_mode": "subscription",
        },
    ))
    log.append(ZfEvent(
        type="worker.scope_write.rejected",
        actor="zf-cli",
        payload={"reason": "reader_readonly_guard", "failure_class": "reader_write_violation"},
    ))
    log.append(ZfEvent(type="provider.turn.closed", actor="dev-lane-0", payload={}))

    totals = collect_hierarchical_budget(state_dir, events=log.read_all())
    assert totals.total_tokens == 61_000  # max(s1)=45_000 + max(s2)=16_000 (no double counting)
    assert totals.unpriced_records == 2
    assert totals.provider_turns >= 1

    index = index_run_traces([state_dir], workflow_kind="prd-light-v5.2")
    assert index["aggregate"]["total_tokens"] == 61_000
    assert index["aggregate"]["total_unpriced_records"] == 2
    clusters = {c["cluster_key"]: c["count"] for c in index["failure_clusters"]}
    assert clusters.get("worker.scope_write.rejected:reader_write_violation") == 1

