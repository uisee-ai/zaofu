"""Regression and contract tests for Cangjie Phase C core (RSI-04, RSI-05, RSI-08)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from zf.cli.main import main as cli_main
from zf.core.config.loader import load_config
from zf.core.config.schema import ProjectConfig, RoleConfig, WorkflowConfig, ZfConfig
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.skills.provenance import (
    read_skill_metadata,
    validate_skill_sources,
    validate_task_stage_skills,
)
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.gap_replacement_validation import require_replacement_input_selection
from zf.runtime.long_horizon import WorkUnitContract, check_split_quality
from zf.runtime.task_map_mechanical_gate import evaluate_task_map_mechanical_gate
from zf.runtime.task_scoped_plan_inputs import _task_map_predecessor
from zf.runtime.writer_task_skills import validated_stage_skills

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# RSI-04: Skill × Kernel contract consistency & stage_skills_required preflight
# ---------------------------------------------------------------------------


def test_replan_contract_skill_matches_kernel_admission_invariants() -> None:
    """Bidirectional binding between yoke/zf-goal-closure-replan-contract and kernel validators."""
    skill_path = REPO_ROOT / "yoke" / "zf-goal-closure-replan-contract" / "SKILL.md"
    body = skill_path.read_text(encoding="utf-8")
    meta = read_skill_metadata(skill_path, expected_name="zf-goal-closure-replan-contract")
    assert not meta.warnings
    assert len(body.splitlines()) <= 150

    # 1. Single explicit replacement predecessor contract (task_scoped_plan_inputs.py)
    assert "supersedes_task_ids" in body
    assert "amend.superseded_task_ids" in body
    assert "replacement input requires one explicit predecessor" in body
    bad_multi = {
        "amend": {"kind": "goal_gap", "gap_task_ids": ["T-GAP"], "superseded_task_ids": ["T-1", "T-2"]},
        "tasks": [{"task_id": "T-GAP", "payload": {"supersedes_task_ids": ["T-1", "T-2"]}}],
    }
    with pytest.raises(ValueError, match="replacement input requires one explicit predecessor"):
        _task_map_predecessor(bad_multi, "T-GAP")
    good_single = {
        "amend": {"kind": "goal_gap", "gap_task_ids": ["T-GAP"], "superseded_task_ids": ["T-1"]},
        "tasks": [{"task_id": "T-GAP", "payload": {"supersedes_task_ids": ["T-1"]}}],
    }
    assert _task_map_predecessor(good_single, "T-GAP") == "T-1"

    # 2. Predecessor plan_input_selection contract (gap_replacement_validation.py)
    assert "evidence_contract.plan_input_selection" in body
    pred = [{"task_id": "T-1", "evidence_contract": {"plan_input_selection": {"impl": ["execution_spec"]}}}]
    with pytest.raises(ValueError, match="plan_input_selection"):
        require_replacement_input_selection({"task_id": "T-GAP"}, pred)
    require_replacement_input_selection(
        {"task_id": "T-GAP", "evidence_contract": {"plan_input_selection": {"impl": ["execution_spec"]}}},
        pred,
    )

    # 3. Default 12-file scope cap contract (long_horizon.py)
    assert "max_scope_files" in body and "12" in body
    oversized = WorkUnitContract(
        id="T-BIG",
        task_id="T-BIG",
        feature_id="F-1",
        title="Oversized task",
        goal="Test 12-file scope cap",
        outcome="oversized",
        acceptance_criteria=["AC-1"],
        validation_surface={"unit": ["pytest"]},
        scope_include=[f"src/f{i}.py" for i in range(13)],
    )
    findings = check_split_quality(oversized, mode="blocking")
    assert any(f.kind == "scope_too_large" and f.severity == "blocking" for f in findings)

    # 4. AC coverage & stage_skills_required stage keys (writer_task_skills.py)
    assert "stage_skills_required" in body
    for stage in ("impl", "verify", "acceptance_review"):
        assert stage in body
    assert validated_stage_skills({"stage_skills_required": {"verify": ["zf-browser-e2e-contract"]}}, task_id="T1") == {
        "verify": ["zf-browser-e2e-contract"],
    }
    with pytest.raises(RuntimeError, match="valid task pipeline stages"):
        validated_stage_skills({"stage_skills_required": {"unknown_stage": ["x"]}}, task_id="T1")


def test_validate_skill_sources_and_cli_preflight_stage_skills_required(tmp_path: Path, capsys) -> None:
    """zf validate catches missing active task stage_skills_required before dispatch stalls."""
    for name in ("README.md", "AGENTS.md", "CLAUDE.md"):
        (tmp_path / name).write_text(f"# {name}\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    present_skill = tmp_path / "yoke" / "present-check" / "SKILL.md"
    present_skill.parent.mkdir(parents=True)
    present_skill.write_text(
        "---\nname: present-check\ndescription: Present skill for test.\n---\n# Present\n",
        encoding="utf-8",
    )

    state_dir = tmp_path / ".zf-test"
    state_dir.mkdir()
    (state_dir / "events.jsonl").write_text("", encoding="utf-8")
    store = TaskStore(state_dir / "kanban.json")
    store.add(Task(
        id="TASK-10",
        title="Browser E2E task missing verify skill",
        status="pending",
        skills_required=["present-check"],
        stage_skills_required={"verify": ["missing-browser-e2e-skill"]},
    ))
    store.add(Task(
        id="TASK-DONE",
        title="Completed historical task ignored",
        status="done",
        stage_skills_required={"verify": ["historical-deleted-skill"]},
    ))

    zf_yaml = tmp_path / "zf.yaml"
    zf_yaml.write_text(
        """\
version: "1.0"
project:
  name: stage-skill-preflight
  state_dir: .zf-test
roles:
  - name: dev
    instance_id: dev
    backend: mock
    skills: [present-check]
workflow:
  harness_profile: baseline
""",
        encoding="utf-8",
    )
    cfg = load_config(zf_yaml)
    warnings = validate_skill_sources(config=cfg, project_root=tmp_path)
    assert any("TASK-10" in w and "missing-browser-e2e-skill" in w for w in warnings)
    # Completed historical tasks must not trigger false preflight errors.
    assert not any("TASK-DONE" in w or "historical-deleted-skill" in w for w in warnings)

    # CLI --strict-skills fails fast on missing stage_skills_required.
    rc = cli_main(["validate", "--path", str(zf_yaml), "--strict-skills"])
    assert rc == 1
    captured = capsys.readouterr()
    assert "missing-browser-e2e-skill" in captured.err

    # Mechanical gate surfaces missing stage skills as error under strict_stage_skills=True
    # and warning under default non-strict mode.
    task_items = [{
        "task_id": "TASK-10",
        "allowed_paths": ["src/app.py"],
        "stage_skills_required": {"verify": ["missing-browser-e2e-skill"]},
        "validation": {"commands": [{"command": "pytest", "acceptance_ids": ["AC-1"]}]},
    }]
    warn_gate = evaluate_task_map_mechanical_gate(
        None,
        task_items,
        project_root=tmp_path,
        state_dir=state_dir,
        skill_config=cfg,
        strict_stage_skills=False,
    )
    assert warn_gate.passed is True
    assert any("missing-browser-e2e-skill" in w for w in warn_gate.warnings)
    strict_gate = evaluate_task_map_mechanical_gate(
        None,
        task_items,
        project_root=tmp_path,
        state_dir=state_dir,
        skill_config=cfg,
        strict_stage_skills=True,
    )
    assert strict_gate.passed is False
    assert any("missing-browser-e2e-skill" in e for e in strict_gate.errors)

    # Positive case: once the missing skill exists, validation passes cleanly.
    fixed_skill = tmp_path / "yoke" / "missing-browser-e2e-skill" / "SKILL.md"
    fixed_skill.parent.mkdir(parents=True)
    fixed_skill.write_text(
        "---\nname: missing-browser-e2e-skill\ndescription: Installed.\n---\n# Installed\n",
        encoding="utf-8",
    )
    assert validate_task_stage_skills(
        task_items, config=cfg, project_root=tmp_path, state_dir=state_dir
    ) == []
    assert validate_skill_sources(config=cfg, project_root=tmp_path) == []


# ---------------------------------------------------------------------------
# RSI-05: Verification Gate 4 Anti-Cheat Red Lines (No New Role)
# ---------------------------------------------------------------------------


def test_evaluator_skill_encodes_four_anti_cheat_red_lines_without_new_role() -> None:
    skill_path = REPO_ROOT / "yoke" / "zf-yoke-test-evaluator-role-context" / "SKILL.md"
    ref_path = REPO_ROOT / "yoke" / "zf-yoke-test-evaluator-role-context" / "references" / "evaluation-details.md"
    body = skill_path.read_text(encoding="utf-8")
    ref_body = ref_path.read_text(encoding="utf-8")
    meta = read_skill_metadata(skill_path, expected_name="zf-yoke-test-evaluator-role-context")

    assert not meta.warnings
    assert len(body.splitlines()) <= 150

    # Publication scope check: stays in role_or_on_demand (not developer_mirrors).
    pub = json.loads((REPO_ROOT / "yoke" / "publication.json").read_text(encoding="utf-8"))
    assert "zf-yoke-test-evaluator-role-context" in pub["role_or_on_demand"]
    assert "zf-yoke-test-evaluator-role-context" not in pub["developer_mirrors"]

    # 1. Main-loop wiring proof (no unit-call bypass for reapers/workers)
    assert "main runtime loop wiring" in body.lower()
    assert "reaper" in body.lower()
    # 2. Cold-start default entry (no pre-warmed shortcuts)
    assert "cold-start default entry" in body.lower()
    assert "pre-warmed" in body.lower()
    # 3. Live DOM before refresh, fast/slow streams, non-localhost origin
    assert "before any page refresh" in body.lower()
    assert "non-`localhost`" in body.lower()
    assert "sse" in body.lower()
    # 4. Black-box browser journey in existing candidate-verify lane (no new roles, library exempt)
    assert "do not request new roles" in body.lower()
    assert "agent-browser" in body
    assert "zf-browser-e2e-contract" in body
    assert "exempt" in body.lower()
    # Reference guide aligns with all four red lines
    assert "four real-runtime anti-cheat red lines" in ref_body.lower()


# ---------------------------------------------------------------------------
# RSI-08 Follow-Up: Read-only Web projection routes use read_all_readonly()
# ---------------------------------------------------------------------------


def test_audited_web_readonly_routes_preserve_cache_integrity(tmp_path: Path) -> None:
    from zf.web.long_run_truth_routes import read_long_run_truth

    state_dir = tmp_path / ".zf-web"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    log.append(ZfEvent(
        type="run.goal.started",
        origin="kernel",
        payload={"run_id": "run-ro-1", "meta": {"tags": ["a"]}},
    ))
    cfg = ZfConfig(
        project=ProjectConfig(name="web-ro", state_dir=".zf-web"),
        roles=[RoleConfig(name="dev", instance_id="dev", backend="mock")],
        workflow=WorkflowConfig(),
    )

    before = log.read_all()
    truth = read_long_run_truth(state_dir, config=cfg)
    assert isinstance(truth, dict)
    after = log.read_all()
    assert after[0].payload == before[0].payload == {"run_id": "run-ro-1", "meta": {"tags": ["a"]}}
