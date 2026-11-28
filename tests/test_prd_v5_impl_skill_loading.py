from pathlib import Path

from zf.core.config.loader import load_config


def test_v5_impl_handoff_loading_and_explicit_git_binding(tmp_path):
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
    assert len({entry.name for group in entries for entry in group}) == 36
    assert sum(map(len, entries)) == 222
    assert len({entry.name for group in entries for entry in group if entry.auto_inject}) == 6
    for role, group in zip(roles, entries):
        if role.instance_id.startswith("dev-lane-"):
            assert len(group) == 9
            assert {entry.name for entry in group if entry.auto_inject} == {"zf-yoke-dev-worker-role-context"}
            git_method = next(entry for entry in group if entry.name == "git-evidence")
            assert git_method.load_on_demand and not git_method.auto_inject
            handoff = next(entry for entry in group if entry.name == "zf-harness-done-contract")
            assert handoff.load_on_demand and not handoff.auto_inject

    lane = next(role for role in roles if role.instance_id == "dev-lane-0")
    explicit = replace(lane, skills=[*lane.skills, "git-evidence"])
    pack = materialize_role_skills(config=config, role=explicit, project_root=root, state_dir=tmp_path)
    legacy = pack.materialized_paths_under(root)["git-evidence"] / "SKILL.md"
    assert legacy.read_bytes() == (root / "yoke/git-evidence/SKILL.md").read_bytes()


def test_git_method_removal_only_applies_in_the_paired_trial(tmp_path):
    import runpy

    root = Path(__file__).parents[1]
    prepare = runpy.run_path(str(root / "scripts/eval-impl-git-handoff.py"))["prepare"]
    separate, merged = (prepare(tmp_path / arm, arm) for arm in ("separate", "merged"))
    assert set(separate) - set(merged) == {"git-evidence"}
    assert set(merged) <= set(separate)
    changed = {name for name, digest in merged.items() if separate[name] != digest}
    assert changed == {"zf-yoke-dev-worker-role-context"}
