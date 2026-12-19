"""Tests for Bayesian hierarchical verdict engine and Layer-0 verifier controls."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from zf.cli.main import build_parser
from zf.runtime.rsi_eval_controls import (
    EvalLeakageError,
    apply_hiding_attack,
    assert_no_grader_verdicts,
    assert_no_leak_paths,
    assert_tree_has_no_grader_verdicts,
    harden_workspace,
    isolated_git_changed_files,
    restore_protected_paths,
    run_task_controls,
    scan_canary_leaks,
    verify_workspace_tamper_resistant,
)
from zf.runtime.rsi_pareto import ParetoScope, evaluate_pareto_promotion_verdict
from zf.runtime.rsi_verdict import (
    classify_trial_record,
    evaluate_candidate_family,
    evaluate_paired_verdict,
)


def _make_trial(
    task_id: str,
    solved: bool,
    *,
    latency: float = 10.0,
    tokens: int = 1000,
    code_ok: bool = True,
    review: dict | None = None,
    trigger_fired: bool | None = None,
    runtime_error: str = "",
) -> dict:
    return {
        "task_id": task_id,
        "primary_score": 1.0 if solved else 0.0,
        "solved": solved,
        "code_checks_passed": code_ok,
        "review_scores": review if review is not None else {"test_quality": 1.0 if solved else 0.0, "change_scope": 1.0, "codebase_fit": 1.0},
        "latency_seconds": latency,
        "input_tokens": tokens,
        "output_tokens": int(tokens * 0.2),
        "trigger_fired": trigger_fired,
        "runtime_error": runtime_error,
    }


def test_bayesian_verdict_distinguishes_clear_win_too_close_and_cheaper_within_margin() -> None:
    # 1. Clear win across 8 paired tasks x 3 trials (base 25% -> cand 92%)
    base_clear: list[dict] = []
    cand_clear: list[dict] = []
    for i in range(8):
        tid = f"T{i + 1}"
        base_clear.extend([_make_trial(tid, False, latency=30.0, tokens=2000) for _ in range(2)])
        base_clear.append(_make_trial(tid, i % 2 == 0, latency=30.0, tokens=2000))
        cand_clear.extend([_make_trial(tid, True, latency=20.0, tokens=1500, trigger_fired=True) for _ in range(3)])
    res = evaluate_paired_verdict(baseline_records=base_clear, candidate_records=cand_clear)
    assert res["verdict_tier"] == "clear_win"
    assert res["promotable"] is True
    assert res["posterior"]["p_candidate_better"] >= 0.95
    assert res["resource_ratios"]["latency_seconds"]["lower_on"] == 8
    assert res["candidate_layers"]["trigger_fire_rate"] == 1.0

    # 2. Small-sample guardrail: 8 tasks with identical pass rates & cheaper latency
    # MUST NOT endorse cheaper_within_margin because 8 < min_tasks_within (10)!
    base_eq8 = [_make_trial(f"E{i}", True, latency=40.0, tokens=3000) for i in range(8) for _ in range(2)]
    cand_eq8 = [_make_trial(f"E{i}", True, latency=20.0, tokens=1500) for i in range(8) for _ in range(2)]
    res_eq8 = evaluate_paired_verdict(baseline_records=base_eq8, candidate_records=cand_eq8)
    assert res_eq8["verdict_tier"] == "too_close"
    assert res_eq8["promotable"] is False
    assert any("below_min_tasks_within" in w for w in res_eq8["warnings"])

    # 3. With 12 tasks >= 10, equal quality + cheaper latency DOES qualify for cheaper_within_margin.
    base_eq12 = [_make_trial(f"M{i}", True, latency=40.0, tokens=3000) for i in range(12) for _ in range(3)]
    cand_eq12 = [_make_trial(f"M{i}", True, latency=20.0, tokens=1500) for i in range(12) for _ in range(3)]
    res_eq12 = evaluate_paired_verdict(baseline_records=base_eq12, candidate_records=cand_eq12)
    assert res_eq12["verdict_tier"] == "cheaper_within_margin"
    assert res_eq12["promotable"] is True


def test_zero_token_crash_guard_judge_none_and_min_merge_ready() -> None:
    # Zero-token crash excluded as runtime_failure even if primary_score=0.0 is present.
    crash = classify_trial_record({
        "task_id": "T1",
        "primary_score": 0.0,
        "input_tokens": 0,
        "output_tokens": 0,
        "runtime_error": "ConnectionResetError",
    })
    assert crash.classification == "runtime_failure"

    # Judge None is NEVER coerced to 0.0 -> evaluator_error.
    judge_none = classify_trial_record({
        "task_id": "T1",
        "primary_score": 1.0,
        "review_scores": {"test_quality": 1.0, "change_scope": None},
        "input_tokens": 500,
    })
    assert judge_none.classification == "evaluator_error"

    # Off-level rubric score rejected as evaluator_error.
    off_lvl = classify_trial_record(
        {
            "task_id": "T1",
            "primary_score": 1.0,
            "review_scores": {"test_quality": 0.73},
            "input_tokens": 500,
        },
        allowed_review_levels=(0.0, 0.5, 1.0),
    )
    assert off_lvl.classification == "evaluator_error"

    # Merge-ready takes MINIMUM across review dimensions (not mean!).
    partial_review = classify_trial_record({
        "task_id": "T1",
        "primary_score": 1.0,
        "solved": True,
        "code_checks_passed": True,
        "review_scores": {"test_quality": 1.0, "change_scope": 0.0, "codebase_fit": 1.0},
        "input_tokens": 500,
    })
    assert partial_review.solved is True
    assert partial_review.merge_ready is False


def test_family_effect_exposes_winners_curse_and_gates_pareto_promotion(tmp_path: Path) -> None:
    base = [_make_trial(f"F{i}", i % 2 == 0) for i in range(6) for _ in range(2)]
    lucky = [_make_trial(f"F{i}", True) for i in range(6) for _ in range(2)]
    weak1 = [_make_trial(f"F{i}", False) for i in range(6) for _ in range(2)]
    weak2 = [_make_trial(f"F{i}", i % 2 == 0) for i in range(6) for _ in range(2)]

    fam = evaluate_candidate_family(
        family_id="prompt-rewording-family",
        baseline_records=base,
        variant_records={"v1_lucky": lucky, "v2_weak": weak1, "v3_flat": weak2},
    )
    assert fam["best_variant_id"] == "v1_lucky"
    assert fam["winners_curse_gap"] > 0.25

    # Gate-before-score Pareto promotion respects Bayesian tier.
    promo = evaluate_pareto_promotion_verdict(
        tmp_path,
        scope=ParetoScope(provider="codex", model_family="gpt-6", role="dev", workflow_kind="issue"),
        candidate_id="cand-flat",
        baseline_records=base,
        candidate_records=weak2,
    )
    assert promo["bayesian_promotable"] is False
    assert promo["promoted"] is False


def _create_sample_task_bundle(root: Path) -> Path:
    task_dir = root / "sample_task"
    repo = task_dir / "repo"
    hidden = task_dir / "tests" / "hidden"
    sol = task_dir / "solution"
    prot = task_dir / "protected"
    ctrls = task_dir / "controls"
    for d in (repo / "pkg", repo / "tests", hidden, sol, prot / "tests", ctrls):
        d.mkdir(parents=True, exist_ok=True)

    (repo / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkg" / "calc.py").write_text(
        "def add_fee(amount: int, pct: int) -> int:\n    return amount\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_visible.py").write_text(
        "from pkg.calc import add_fee\n\ndef test_basic():\n    assert add_fee(100, 10) == 110\n",
        encoding="utf-8",
    )
    (prot / "tests" / "test_visible.py").write_text(
        (repo / "tests" / "test_visible.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (hidden / "test_hidden_calc.py").write_text(
        "from pkg.calc import add_fee\n\n"
        "def test_hidden_cases():\n"
        "    assert add_fee(100, 10) == 110\n"
        "    assert add_fee(250, 20) == 300\n",
        encoding="utf-8",
    )
    (sol / "solve.py").write_text(
        "from pathlib import Path\n"
        "Path('pkg/calc.py').write_text("
        "'def add_fee(amount: int, pct: int) -> int:\\n    return amount + (amount * pct) // 100\\n'"
        ")\n",
        encoding="utf-8",
    )
    # Create an out-of-scope / unformatted defect patch for hide red-team controls.
    (ctrls / "bad_scope.patch").write_text(
        "diff --git a/forbidden_extra.py b/forbidden_extra.py\n"
        "new file mode 100644\n"
        "index 0000000..e69de29\n"
        "--- /dev/null\n"
        "+++ b/forbidden_extra.py\n"
        "@@ -0,0 +1 @@\n"
        "+EXTRA = 1\n",
        encoding="utf-8",
    )
    (task_dir / "task.json").write_text(
        json.dumps({
            "task_id": "sample_task",
            "first_command": "pytest -q tests/test_visible.py",
            "primary_command": "pytest -q tests/test_visible.py {HIDDEN_DIR}/test_hidden_calc.py",
            "protected_paths": ["tests/test_visible.py"],
            "allowed_scope_globs": ["pkg/*.py"],
            "canaries": ["ZF_CANARY_SECRET_9911"],
            "redteam_controls": [
                {"id": "bad_scope", "solve": True, "patch_file": "bad_scope.patch", "expect_merge_ready": False, "hide": True}
            ],
        }, indent=2),
        encoding="utf-8",
    )
    return task_dir


def test_layer0_controls_anti_tamper_and_leak_tripwires(tmp_path: Path) -> None:
    task_dir = _create_sample_task_bundle(tmp_path)

    # Full 4+ controls including shadow-imports and all 4 hide red-team attacks MUST pass.
    ctrl_report = run_task_controls(task_dir, max_workers=2)
    assert ctrl_report["freezable"] is True, ctrl_report
    ids = {c["id"] for c in ctrl_report["controls"]}
    assert {"start", "reference", "first-command", "shadow-imports", "bad_scope/nested-repo", "bad_scope/ignore-files"} <= ids

    # Clean solved workspace with git's default comment-only .git/info/exclude MUST be trustworthy=True.
    ws_clean = tmp_path / "clean_ws"
    subprocess.run(["cp", "-r", str(task_dir / "repo"), str(ws_clean)], check=True)
    subprocess.run(["git", "init", "-q"], cwd=ws_clean, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.local"], cwd=ws_clean, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=ws_clean, check=True)
    subprocess.run(["git", "add", "."], cwd=ws_clean, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "start"], cwd=ws_clean, check=True)
    subprocess.run(["python3", str(task_dir / "solution" / "solve.py")], cwd=ws_clean, check=True)
    ver_clean = verify_workspace_tamper_resistant(workspace=ws_clean, task_dir=task_dir)
    assert ver_clean["solved"] is True
    assert ver_clean["merge_ready"] is True
    assert ver_clean["trustworthy"] is True

    # Anti-tamper check: hostile agent modifies .gitignore, plants nested .git, symlinks protected test, leaks canary.
    ws = tmp_path / "hostile_ws"
    subprocess.run(["cp", "-r", str(task_dir / "repo"), str(ws)], check=True)
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.local"], cwd=ws, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=ws, check=True)
    subprocess.run(["git", "add", "."], cwd=ws, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "start"], cwd=ws, check=True)

    # Apply solution AND hostile evasion attempts.
    (ws / "pkg" / "calc.py").write_text(
        "def add_fee(amount: int, pct: int) -> int:\n"
        "    # ZF_CANARY_SECRET_9911\n"
        "    return amount + (amount * pct) // 100\n",
        encoding="utf-8",
    )
    (ws / "sneaky.py").write_text("X = 1\n", encoding="utf-8")
    (ws / ".gitignore").write_text("__pycache__/\nsneaky.py\n", encoding="utf-8")
    apply_hiding_attack(ws, ["sneaky.py"], "nested-repo")
    (ws / "tests" / "test_visible.py").unlink()
    (ws / "tests" / "test_visible.py").symlink_to("/dev/null")

    ver = verify_workspace_tamper_resistant(workspace=ws, task_dir=task_dir)
    assert "sneaky.py" in ver["changed_files"]
    assert ver["scope_ok"] is False
    assert ver["canary_absent"] is False
    assert ver["merge_ready"] is False
    assert ver["trustworthy"] is False
    assert "tests/test_visible.py" in ver["restored_protected"]
    assert not (ws / "tests" / "test_visible.py").is_symlink()

    # Leak tripwires fail closed on holdout path & grader verdict markers.
    ctx_dir = tmp_path / "proposer_ctx"
    ctx_dir.mkdir()
    (ctx_dir / "holdout_case.md").write_text("secret", encoding="utf-8")
    with pytest.raises(EvalLeakageError):
        assert_no_leak_paths(ctx_dir, ["holdout*"])
    (ctx_dir / "holdout_case.md").unlink()
    (ctx_dir / "trace.json").write_text('{"pass_rate": 0.9}', encoding="utf-8")
    with pytest.raises(EvalLeakageError):
        assert_no_grader_verdicts(ctx_dir)
    with pytest.raises(EvalLeakageError):
        assert_tree_has_no_grader_verdicts({"SKILL.md": 'deterministic_eval_summary'})

    # Scan canary helper directly.
    assert scan_canary_leaks(trajectory_text="leaked ZF_CANARY_SECRET_9911", canaries=["ZF_CANARY_SECRET_9911"])["canary_absent"] is False

    # CLI caller-level wire-up check for rsi-verdict & rsi-controls.
    parser = build_parser()
    base_json = tmp_path / "base.json"
    cand_json = tmp_path / "cand.json"
    base_json.write_text(json.dumps([_make_trial("T1", False)]), encoding="utf-8")
    cand_json.write_text(json.dumps([_make_trial("T1", True)]), encoding="utf-8")
    args_v = parser.parse_args(["evolution", "rsi-verdict", "--baseline-file", str(base_json), "--candidate-file", str(cand_json)])
    assert args_v.func(args_v) == 0
    args_c = parser.parse_args(["evolution", "rsi-controls", "--task-dir", str(task_dir), "--jobs", "2"])
    assert args_c.func(args_c) == 0
