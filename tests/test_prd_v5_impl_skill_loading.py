from pathlib import Path

from zf.core.config.loader import load_config


def test_v5_impl_handoff_loading_and_explicit_legacy_binding(tmp_path):
    from dataclasses import replace

    from zf.core.skills import build_skill_lock_entries, materialize_role_skills

    root = Path(__file__).parents[1]
    config = load_config(root / "zf-prd-v5.yaml")
    roles = config.roles
    entries = [
        build_skill_lock_entries(project_root=root, state_dir=tmp_path, role=role, config=config)
        for role in roles
    ]
    assert len(roles) == 29
    assert len({entry.name for group in entries for entry in group}) == 35
    assert sum(map(len, entries)) == 214
    assert len({entry.name for group in entries for entry in group if entry.auto_inject}) == 6
    for role, group in zip(roles, entries):
        if role.instance_id.startswith("dev-lane-"):
            assert len(group) == 8
            assert {entry.name for entry in group if entry.auto_inject} == {"zf-yoke-dev-worker-role-context"}
            assert "git-evidence" not in {entry.name for entry in group}
            handoff = next(entry for entry in group if entry.name == "zf-harness-done-contract")
            assert handoff.load_on_demand and not handoff.auto_inject

    lane = next(role for role in roles if role.instance_id == "dev-lane-0")
    explicit = replace(lane, skills=[*lane.skills, "git-evidence"])
    pack = materialize_role_skills(config=config, role=explicit, project_root=root, state_dir=tmp_path)
    legacy = pack.materialized_paths_under(root)["git-evidence"] / "SKILL.md"
    assert legacy.read_bytes() == (root / "yoke/git-evidence/SKILL.md").read_bytes()
