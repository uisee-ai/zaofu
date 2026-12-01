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


def test_tutorial_trial_defers_companions_and_recovers_explicit_task_methods(tmp_path):
    import runpy

    root = Path(__file__).parents[1]
    study = runpy.run_path(str(root / "scripts/eval-impl-tutorial-loading.py"))
    config = load_config(root / "zf-prd-v5.yaml")
    role = next(role for role in config.roles if role.instance_id == "dev-lane-0")
    prepare = study["prepare"]
    deferred = study["ARMS"]["defer-both"]
    full = prepare(tmp_path / "full", config, role, (), [])
    ordinary = prepare(tmp_path / "ordinary", config, role, deferred, [])
    repair = prepare(tmp_path / "repair", config, role, deferred, ["debugging-triage"])
    assert set(full) - set(ordinary) == set(deferred)
    assert set(repair) == set(ordinary) | {"debugging-triage"}
    assert repair["debugging-triage"] == full["debugging-triage"]
    assert all(ordinary[n] == full[n] for n in ordinary if n != study["ROLE"])
    assert (tmp_path / "repair/project/.agents/skills/debugging-triage/SKILL.md").is_file()
    assert not (tmp_path / "ordinary/project/.agents/skills/debugging-triage").exists()


def test_tutorial_trial_reproduction_witness_requires_the_failed_node_command(tmp_path):
    import json
    import runpy

    root = Path(__file__).parents[1]
    witness = runpy.run_path(str(root / "scripts/eval-impl-tutorial-loading.py"))["probe_witness"]
    trace = tmp_path / "trace.jsonl"
    receipt = "case-01"
    for command, exit_code, expected in [
        ("bash -lc 'cat repro.cjs && node repro.cjs'", 1, True),
        ("bash -lc 'echo node repro.cjs'", 1, False),
        ("bash -lc 'node repro.cjs || true'", 0, False),
    ]:
        item = {"type": "command_execution", "command": command, "exit_code": exit_code,
                "aggregated_output": json.dumps({"receipt": receipt, "failed": True})}
        trace.write_text(json.dumps({"type": "item.completed", "item": item}) + "\n")
        assert witness(trace, receipt) == expected
        assert not witness(trace, "a-different-case")
