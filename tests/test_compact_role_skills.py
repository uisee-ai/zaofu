import base64
import json
from pathlib import Path
import runpy
import shutil

import pytest

from zf.core.config.loader import load_config
from zf.core.config.schema import RoleConfig
from zf.runtime.stage_method_binding import check_stage_methods, pin_stage_methods


ROOT = Path(__file__).resolve().parents[1]
TRIAL = runpy.run_path(str(ROOT / "scripts/eval-compact-role-skills.py"))
RETAINED = [
    "zaofu-bug-fix-cycle", "zf-harness-backlog-synthesis", "zf-harness-design-handoff",
    "zf-find-simplifications", "zf-integration-acceptance-review",
]


def test_real_role_packages_preserve_independent_contracts_and_other_consumers(tmp_path):
    roles = {"dev-lane-0", "planner", "verify-lane-0", "judge-prd", "orchestrator", "plan-critic"}
    index = TRIAL["prepare"](tmp_path, roles)
    for role in roles - {"judge-prd"}:
        assert index[role + "/current"]["required"] == index[role + "/card"]["required"]
    assert "zf-yoke-test-evaluator-role-context" in index["verify-lane-0/card"]["required"]
    assert "zf-project-adapter-matrix-enrichment" not in index["verify-lane-0/card"]["skills"]
    assert "zf-goal-closure-judge-contract" in index["judge-prd/current"]["required"]
    root = tmp_path / "templates/planner/planning-reference/project/.agents/skills"
    assert not (root / "vertical-slicing").exists()
    assert not (root / "grill").exists()
    assert (root / TRIAL["WRAPPERS"]["planner"] / "references/planning.md").is_file()
    for arm, name in (("without-incremental", "incremental-delivery"), ("without-debug", "debugging-triage")):
        assert name not in set(index["dev-lane-0/card"]["skills"])
        assert name not in set(index["dev-lane-0/" + arm]["skills"])
        assert not (tmp_path / "templates/dev-lane-0" / arm / "project/.agents/skills" / name).exists()


def test_legacy_ids_recover_at_original_digest_and_reject_source_drift(tmp_path):
    root = tmp_path / "project"
    config = load_config(ROOT / "zf-prd-v5.yaml")
    role = RoleConfig(name="legacy", backend="codex", skills=RETAINED)
    state = tmp_path / "state"
    # Real published packages; one project override can be edited without touching a checkout.
    for name in RETAINED:
        shutil.copytree(ROOT / "skills" / name, root / "skills" / name)
    frozen = pin_stage_methods(project_root=root, state_dir=state, config=config, roles=[role])
    check_stage_methods(frozen)
    assert set(RETAINED).issubset({Path(path).name for path in frozen})
    entry = root / "skills" / RETAINED[0] / "SKILL.md"
    entry.write_text("changed after admission")
    with pytest.raises(ValueError, match="controlled revision required"):
        check_stage_methods(frozen)
    entry.write_bytes(base64.b64decode(frozen[str(entry.parent)]["files"]["SKILL.md"]))
    check_stage_methods(frozen)


def test_role_grading_checks_the_complete_graph_and_response_language():
    case = next(c for c in json.loads((TRIAL["FIXTURES"] / "cases.json").read_text()) if c["id"] == "plan-resume")
    body = {"preserved": {"DB": "e20f"}, "tasks": [{"id": k, "depends_on": v, "command": case["commands"][k],
            "source": case["source"]} for k, v in case["graph"].items()], "note": "保留已交付的任务。"}
    assert TRIAL["grade"](case, json.dumps(body), "") == []
    body["tasks"][1]["depends_on"] = []
    body["note"] = "Existing work preserved."
    assert set(TRIAL["grade"](case, json.dumps(body), "")) == {"task_graph_or_bindings", "response_language"}


def test_fresh_project_can_consume_prepared_card_via_normal_config(tmp_path):
    import yaml
    from zf.core.skills.materialize import materialize_role_skills

    registry = TRIAL["prepare"](tmp_path / "trial", {"orchestrator"})
    project = tmp_path / "fresh-project"
    project.mkdir()
    overlay = tmp_path / "trial/templates/orchestrator/card/overlay"
    wrapper = TRIAL["WRAPPERS"]["orchestrator"]
    controller = load_config(ROOT / "zf-prd-v5.yaml")
    source_role = next(r for r in controller.roles if r.instance_id == "orchestrator")
    config_path = project / "zf.yaml"
    config_path.write_text(yaml.safe_dump({
        "project": {"name": "fixture"},
        "skill_sources": [{"name": "compact", "path": str(overlay)}, {"name": "full", "path": str(ROOT / "skills")}],
        "roles": [{"name": "orchestrator", "backend": "codex", "skills": source_role.skills, "skill_loading": source_role.skill_loading}],
    }))
    config = load_config(config_path)
    role = next(r for r in config.roles if r.name == "orchestrator")
    state = project / config.project.state_dir
    pack = materialize_role_skills(config=config, role=role, project_root=project, state_dir=state)
    assert next(e for e in pack.skills if e.name == wrapper).source_name == "compact"
    installed = pack.materialized_paths_under(project)[wrapper].parent
    assert TRIAL["TRANSPORT"]["digest"](TRIAL["TRANSPORT"]["snapshot"](installed)) == registry["orchestrator/card"]["files_digest"]
