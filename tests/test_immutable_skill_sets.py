"""T08 tests: immutable content-addressed skill sets and .agents/.claude entrypoint parity."""

from __future__ import annotations

import json
from pathlib import Path

from zf.core.config.schema import (
    ProjectConfig,
    RoleConfig,
    RuntimeConfig,
    RuntimeSkillsConfig,
    ZfConfig,
)
from zf.core.skills.materialize import (
    materialize_role_skills,
    publish_immutable_skill_set,
    sync_project_skill_entrypoints,
)


def _write_skill(root: Path, name: str, body: str, *, script: str = "print('v1')\n") -> None:
    skill_dir = root / "skills" / name
    (skill_dir / "scripts").mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: test skill\n---\n{body}\n",
        encoding="utf-8",
    )
    (skill_dir / "scripts" / "check.py").write_text(script, encoding="utf-8")


def test_immutable_skill_sets_isolate_concurrent_versions_and_deduplicate_across_lanes(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "repo"
    state_dir = project_root / ".zf"
    state_dir.mkdir(parents=True)
    _write_skill(project_root, "verify-guide", "# Version 1", script="print('v1')\n")

    cfg = ZfConfig(
        project=ProjectConfig(name="t08"),
        runtime=RuntimeConfig(skills=RuntimeSkillsConfig(materialize="immutable")),
    )
    role_a = RoleConfig(name="verify", instance_id="verify-lane-1", backend="codex", skills=["verify-guide"])
    role_b = RoleConfig(name="verify", instance_id="verify-lane-2", backend="codex", skills=["verify-guide"])

    res_a = materialize_role_skills(
        config=cfg,
        project_root=project_root,
        state_dir=state_dir,
        role=role_a,
    )
    res_b = materialize_role_skills(
        config=cfg,
        project_root=project_root,
        state_dir=state_dir,
        role=role_b,
    )
    assert res_a is not None and res_b is not None
    # Both lanes point to the EXACT same immutable content-addressed directory (zero per-workdir copies)
    path_a = Path(res_a.skills[0].materialized_to or "")
    path_b = Path(res_b.skills[0].materialized_to or "")
    assert path_a == path_b
    assert not (state_dir / "workdirs" / "verify-lane-1" / "codex-home").exists()

    # Publish v2 in-flight while role_a is still using v1
    _write_skill(project_root, "verify-guide", "# Version 2", script="print('v2')\n")
    res_v2 = publish_immutable_skill_set(
        config=cfg,
        project_root=project_root,
        state_dir=state_dir,
        role=role_b,
    )
    assert res_v2 is not None
    path_v2 = Path(res_v2.skills[0].materialized_to or "")
    assert path_v2 != path_a
    # In-flight v1 stays untouched!
    assert "Version 1" in (project_root / path_a / "SKILL.md").read_text(encoding="utf-8")
    assert "Version 2" in (project_root / path_v2 / "SKILL.md").read_text(encoding="utf-8")

    manifest_v2 = json.loads((state_dir / "workdirs" / "verify-lane-2" / "runtime" / "skills-manifest.json").read_text())
    assert manifest_v2["mode"] == "immutable"
    assert manifest_v2["set_digest"]


def test_sync_project_skill_entrypoints_aligns_agents_and_claude_digests(tmp_path: Path) -> None:
    project_root = tmp_path / "repo"
    _write_skill(project_root, "alpha-skill", "# Alpha", script="print('alpha')\n")
    _write_skill(project_root, "beta-skill", "# Beta", script="print('beta')\n")

    report = sync_project_skill_entrypoints(project_root)
    assert set(report["source"]) == {"alpha-skill", "beta-skill"}
    assert report["agents"] == report["source"]
    assert report["claude"] == report["source"]

    # Zero-copy relative symlink mode
    sym_report = sync_project_skill_entrypoints(project_root, link_mode="symlink")
    assert sym_report["agents"] == sym_report["source"]
    assert (project_root / ".agents" / "skills" / "alpha-skill").is_symlink()
    assert (project_root / ".claude" / "skills" / "beta-skill").is_symlink()


def test_project_shared_mode_avoids_copying_project_skills_and_isolates_external_only(
    tmp_path: Path,
) -> None:
    from zf.core.config.schema import SkillSourceConfig

    project_root = tmp_path / "repo"
    state_dir = project_root / ".zf"
    state_dir.mkdir(parents=True)
    _write_skill(project_root, "proj-guide", "# Project Shared", script="print('proj')\n")

    # External governance skill outside project_root/skills
    ext_root = tmp_path / "external-skills"
    (ext_root / "zf-verify-rules").mkdir(parents=True)
    (ext_root / "zf-verify-rules" / "SKILL.md").write_text(
        "---\nname: zf-verify-rules\ndescription: governance\n---\n# Verify Rules\n",
        encoding="utf-8",
    )

    cfg = ZfConfig(
        project=ProjectConfig(name="proj-shared"),
        skill_sources=[
            SkillSourceConfig(name="project", path="skills"),
            SkillSourceConfig(name="gov", path=str(ext_root)),
        ],
        runtime=RuntimeConfig(skills=RuntimeSkillsConfig(materialize="project_shared")),
    )

    # Role using ONLY project-local skill: zero .zf/runtime-skills directory created!
    dev_role = RoleConfig(name="dev", instance_id="dev-lane-1", backend="codex", skills=["proj-guide"])
    dev_res = materialize_role_skills(config=cfg, project_root=project_root, state_dir=state_dir, role=dev_role)
    assert dev_res is not None
    assert dev_res.mode == "project_shared"
    assert dev_res.skills[0].materialized_to == "skills/proj-guide"
    assert not (state_dir / "runtime-skills").exists()

    # Role using BOTH project-local + external governance skill: ONLY external copied to runtime-skills!
    verify_role = RoleConfig(
        name="verify",
        instance_id="verify-lane-1",
        backend="codex",
        skills=["proj-guide", "zf-verify-rules"],
    )
    ver_res = materialize_role_skills(config=cfg, project_root=project_root, state_dir=state_dir, role=verify_role)
    assert ver_res is not None
    by_name = {s.name: s.materialized_to for s in ver_res.skills}
    assert by_name["proj-guide"] == "skills/proj-guide"
    assert by_name["zf-verify-rules"] and "runtime-skills/verify/" in by_name["zf-verify-rules"]
    manifest = json.loads((state_dir / "workdirs" / "verify-lane-1" / "runtime" / "skills-manifest.json").read_text())
    assert manifest["project_shared_skills"] == ["proj-guide"]
    assert manifest["external_immutable_skills"] == ["zf-verify-rules"]

def test_sync_excludes_unpublished_and_role_only_entries(tmp_path: Path) -> None:
    for name in ("auto", "explicit", "role", "other"):
        _write_skill(tmp_path, name, "method")
    (tmp_path / "skills/publication.json").write_text(json.dumps({
        "schema_version": "zf-skill-publication.v1",
        "developer_mirrors": ["auto"], "explicit_only": ["explicit"], "role_or_on_demand": ["role"],
    }))
    result = sync_project_skill_entrypoints(tmp_path)
    for directory in (".agents/skills", ".claude/skills"):
        assert {p.name for p in (tmp_path / directory).iterdir()} == {"auto", "explicit"}
    assert result["agents"] == result["claude"] == result["source"]
