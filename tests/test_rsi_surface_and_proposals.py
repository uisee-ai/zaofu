"""Tests for SurfaceSpec static compiler, pre-trial 4-question gate, INVxDOM & conservative reflection."""

from __future__ import annotations

import json
from pathlib import Path

from zf.cli.main import build_parser
from zf.runtime.rsi_proposals import (
    DomainHarnessLibrary,
    reflect_trial_attribution,
    validate_candidate_plan,
    validate_orthogonal_dimension,
)
from zf.runtime.rsi_regularizer import audit_harness_surface
from zf.runtime.rsi_surface import (
    CODEX_SURFACE,
    autotrigger_skills,
    candidate_tree_diversity,
    validate_surface_tree,
)


def _valid_codex_tree() -> dict[str, str]:
    return {
        "AGENTS.md": (
            "# Harness\n"
            "- When finishing edits, read `.agents/skills/scope_check/SKILL.md` and follow it.\n"
        ),
        ".agents/skills/scope_check/SKILL.md": (
            "---\nname: scope_check\ndescription: Verify scope and style before finishing.\n---\n"
            "Run `python3 scripts/preflight.py` before completion.\n"
        ),
        "scripts/preflight.py": "print('ok')\n",
        ".codex/hooks.json": json.dumps({
            "hooks": {
                "PostToolUse": [
                    {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo ok"}]}
                ]
            }
        }),
    }


def test_surface_spec_validates_good_tree_and_catches_all_failure_modes(tmp_path: Path) -> None:
    good = _valid_codex_tree()
    rep = validate_surface_tree(CODEX_SURFACE, good)
    assert rep["passed"] is True
    assert rep["census"]["skills"] == ["scope_check"]
    assert rep["census"]["scripts"] == ["scripts/preflight.py"]
    assert rep["census"]["has_hooks"] is True

    # 1. Dead untriggered skill caught (and autotrigger repairs it!).
    untriggered = dict(good)
    untriggered["AGENTS.md"] = "# Harness\nNo trigger line here.\n"
    rep_dead = validate_surface_tree(CODEX_SURFACE, untriggered)
    assert rep_dead["passed"] is False
    assert any("dead skill" in e for e in rep_dead["errors"])
    repaired = autotrigger_skills(CODEX_SURFACE, untriggered)
    assert repaired == ["scope_check"]
    assert validate_surface_tree(CODEX_SURFACE, untriggered)["passed"] is True

    # 2. Missing referenced script + broken python syntax + bad hooks event + always-on overflow + grader leak.
    broken = {
        "AGENTS.md": "x" * 8050 + "\nscope_check\n",
        ".agents/skills/scope_check/SKILL.md": "---\ndescription: d\n---\nRun `python3 scripts/missing.py`.\n",
        "scripts/bad_syntax.py": "def oops(:\n",
        ".codex/hooks.json": json.dumps({"hooks": {"NotAnEvent": []}}),
    }
    rep_bad = validate_surface_tree(CODEX_SURFACE, broken)
    assert rep_bad["passed"] is False
    joined = " | ".join(rep_bad["errors"])
    assert "8000 cap" in joined
    assert "not packaged" in joined
    assert "python compile failed" in joined
    assert "unknown hook event" in joined

    # 3. Grader leak marker inside skill rejected.
    leaked = dict(good)
    leaked["AGENTS.md"] += "\n# deterministic_eval_summary leak\n"
    assert validate_surface_tree(CODEX_SURFACE, leaked)["passed"] is False

    # 4. Diversity collapse detector.
    div = candidate_tree_diversity({"c1": good, "c2": dict(good)})
    assert div["collapsed"] is True
    assert div["mean_line_jaccard"] == 1.0

    # 5. Directory-level audit_harness_surface catches off-surface files.
    hdir = tmp_path / "harness"
    for rel, body in good.items():
        p = hdir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    assert audit_harness_surface(hdir, surface_name="codex")["passed"] is True
    (hdir / "random_junk.txt").write_text("bad", encoding="utf-8")
    assert audit_harness_surface(hdir, surface_name="codex")["passed"] is False


def test_plan_gate_orthogonal_dimensions_conservative_reflection_and_library(tmp_path: Path) -> None:
    good_plan = (
        "Plan: Add on-demand scope/lint preflight skill and deterministic check script.\n"
        "Challenge: Could add overhead on trivial tasks; mitigated by keeping AGENTS.md tiny.\n"
        "Fires: Triggered via verbatim AGENTS.md rule before final verification on every task.\n"
        "Detectable: 8 paired tasks x 2 trials measuring Merge-ready rate and median latency ratio.\n"
    )
    assert validate_candidate_plan(good_plan)["passed"] is True
    assert validate_candidate_plan("Plan: tweak prompt\n")["passed"] is False

    # Orthogonal INV vs DOM boundaries.
    assert validate_orthogonal_dimension(
        dimension="DOM", changed_paths=["scripts/check.py"], surface=CODEX_SURFACE
    )["passed"] is False
    assert validate_orthogonal_dimension(
        dimension="INV", changed_paths=["scripts/check.py", ".codex/hooks.json"], surface=CODEX_SURFACE
    )["passed"] is True

    # Conservative attribution: multi-component change -> confounded + NO_ENTRY!
    base = {"AGENTS.md": "# Base\n"}
    multi_cand = _valid_codex_tree()
    verdict_win = {
        "verdict_tier": "clear_win",
        "paired_task_count": 8,
        "posterior": {"p_candidate_better": 0.98},
        "candidate_layers": {"trigger_fire_rate": 0.85},
    }
    refl_conf = reflect_trial_attribution(
        base_tree=base,
        candidate_tree=multi_cand,
        verdict=verdict_win,
        cue="Multi-file Python tasks with lint/scope gates",
        lesson="Add scope preflight skill + script",
    )
    assert all(r["verdict"] == "confounded" for r in refl_conf["edits"])
    assert refl_conf["experience"]["status"] == "NO_ENTRY"

    # Even with ablation_isolated=True, 2+ non-always-on components MUST stay confounded!
    refl_multi_ablation = reflect_trial_attribution(
        base_tree=base,
        candidate_tree=multi_cand,
        verdict=verdict_win,
        cue="Multi-file Python tasks",
        lesson="Add multiple levers at once",
        ablation_isolated=True,
    )
    assert all(r["verdict"] == "confounded" for r in refl_multi_ablation["edits"])
    assert refl_multi_ablation["experience"]["status"] == "NO_ENTRY"

    # Controlled single-lever ablation (1 script + its AGENTS.md pointer) with ablation_isolated=True -> RECORDED!
    inv_only = {
        "AGENTS.md": "# Base\nRun `python3 scripts/preflight.py` before finishing.\n",
        "scripts/preflight.py": "print('ok')\n",
    }
    refl_inv = reflect_trial_attribution(
        base_tree=base,
        candidate_tree=inv_only,
        verdict=verdict_win,
        cue="Python repos with strict lint and scope gates",
        lesson="Add deterministic scripts/preflight.py helper invoked from AGENTS.md",
        ablation_isolated=True,
    )
    assert all(r["verdict"] == "helped" for r in refl_inv["edits"])
    assert refl_inv["experience"]["status"] == "RECORDED"

    # Isolated single-component edit with strong evidence -> helped + RECORDED -> library add + retain()!
    single_cand = {"AGENTS.md": "# Base\nRun `ruff check` and verify `git status` before finishing.\n"}
    refl_ok = reflect_trial_attribution(
        base_tree=base,
        candidate_tree=single_cand,
        verdict=verdict_win,
        cue="Python repositories with strict lint and scope gates",
        lesson="Add single-line pre-finish lint+scope rule in AGENTS.md",
    )
    assert refl_ok["edits"][0]["verdict"] == "helped"
    assert refl_ok["experience"]["status"] == "RECORDED"

    lib = DomainHarnessLibrary(tmp_path / "lib", "python-eng", CODEX_SURFACE)
    assert lib.add("T1", single_cand, experience=refl_ok["experience"]) is not None
    assert lib.add("T2", single_cand, experience=refl_ok["experience"]) is not None
    assert lib.entries() == ["T1", "T2"]
    lib.retain(["T1"])
    assert lib.entries() == ["T1"]

    # CLI wire-up: rsi-audit (--harness-dir + --plan-file) and rsi-reflect
    hdir = tmp_path / "cli_harness"
    hdir.mkdir()
    for rel, body in single_cand.items():
        (hdir / rel).write_text(body, encoding="utf-8")
    bdir = tmp_path / "cli_base"
    bdir.mkdir()
    (bdir / "AGENTS.md").write_text(base["AGENTS.md"], encoding="utf-8")
    plan_f = tmp_path / "plan.md"
    plan_f.write_text(good_plan, encoding="utf-8")
    verdict_f = tmp_path / "verdict.json"
    verdict_f.write_text(json.dumps(verdict_win), encoding="utf-8")

    parser = build_parser()
    a_args = parser.parse_args([
        "evolution", "rsi-audit",
        "--base-file", str(bdir / "AGENTS.md"),
        "--candidate-file", str(hdir / "AGENTS.md"),
        "--harness-dir", str(hdir),
        "--plan-file", str(plan_f),
        "--dimension", "COMPOSE",
    ])
    assert a_args.func(a_args) == 0

    r_args = parser.parse_args([
        "evolution", "rsi-reflect",
        "--base-dir", str(bdir),
        "--candidate-dir", str(hdir),
        "--verdict-file", str(verdict_f),
        "--cue", "Python repos",
        "--lesson", "Verify lint and scope",
        "--library-root", str(tmp_path / "cli_lib"),
        "--domain", "python",
        "--entry-id", "T1",
    ])
    assert r_args.func(r_args) == 0
