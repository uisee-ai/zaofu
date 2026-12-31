from pathlib import Path

import pytest

from zf.core.config.loader import load_config


@pytest.mark.parametrize("template", ["zf-prd-v5.yaml", "zf-prd-v5.2.yaml"])
def test_v5_impl_handoff_loading_and_explicit_git_binding(tmp_path, template):
    from dataclasses import replace

    from zf.core.skills import build_skill_lock_entries, materialize_role_skills

    root = Path(__file__).parents[1]
    config = load_config(root / template)
    roles = config.roles
    entries = [
        build_skill_lock_entries(project_root=root, state_dir=tmp_path, role=role, config=config)
        for role in roles
    ]
    legacy = template == "zf-prd-v5.yaml"
    assert len(roles) == (29 if legacy else 25)
    names = {entry.name for group in entries for entry in group}
    assert "zf-project-suggest" in names and "zf-cr" not in names
    assert ("zf-yoke-planner-role-context" in names) == legacy
    assert len(names) == (11 if legacy else 8)
    assert sum(map(len, entries)) == len(roles)
    required = {role.instance_id: [e.name for e in group if e.auto_inject] for role, group in zip(roles, entries)}
    assert required["risk_critic"] == ["zf-project-suggest"]
    if legacy:
        assert required["plan-critic"] == ["zf-yoke-critic-role-context"]
    else:
        assert {"product-scan", "tech-scan", "planner", "plan-critic"}.isdisjoint(required)
        assert {"zf-document-reading", "zf-yoke-critic-role-context"}.isdisjoint(names)
    assert sum(map(len, required.values())) == (21 if legacy else 19)
    for role, group in zip(roles, entries):
        if role.instance_id.startswith("dev-lane-"):
            assert len(group) == 1
            assert {entry.name for entry in group if entry.auto_inject} == {"zf-yoke-dev-worker-role-context"}

    lane = next(role for role in roles if role.instance_id == "dev-lane-0")
    explicit = replace(lane, skills=[*lane.skills, "tdd-evidence"])
    pack = materialize_role_skills(config=config, role=explicit, project_root=root, state_dir=tmp_path)
    tdd = pack.materialized_paths_under(root)["tdd-evidence"] / "SKILL.md"
    assert tdd.read_bytes() == (root / "yoke/tdd-evidence/SKILL.md").read_bytes()


def test_git_handoff_trial_uses_only_the_consolidated_role(tmp_path):
    import runpy

    root = Path(__file__).parents[1]
    prepare = runpy.run_path(str(root / "scripts/eval-impl-git-handoff.py"))["prepare"]
    merged = prepare(tmp_path / "merged", "merged")
    assert set(merged) == {"zf-yoke-dev-worker-role-context"}
    assert "git-evidence" not in merged
    assert "zf-harness-done-contract" not in merged


def test_git_handoff_cli_scores_only_witnessed_current_role_reads(tmp_path, monkeypatch):
    import json
    import runpy
    import sys

    root = Path(__file__).parents[1]
    main = runpy.run_path(str(root / "scripts/eval-impl-git-handoff.py"))["main"]
    study = main.__globals__
    case = json.loads(study["SUITE"].read_text())[0]
    suite = tmp_path / "case.json"
    suite.write_text(json.dumps([case]))
    output = tmp_path / "results"
    monkeypatch.setitem(study, "SUITE", suite)
    monkeypatch.setattr(sys, "argv", ["trial", "--output", str(output), "--repeats", "1"])
    monkeypatch.setattr(study["subprocess"], "check_output", lambda *a, **kw: "stub")
    monkeypatch.setitem(study, "witnessed", lambda path, name: False)
    monkeypatch.setitem(study, "run_one", lambda *a: {
        "answers": [json.dumps(dict(zip(("action", "evidence"), case["expected"])))],
        "returncode": 0, "turn_completed": True, "errors": [], "timed_out": False,
        "changed_paths": [], "usage": {}, "seconds": 1, "trace_sha256": "stub",
    })
    assert main() == 1
    [row] = json.loads((output / "report.json").read_text())
    assert row["complete"] and row["arm"] == "merged"
    assert row["reads"] == {study["ROLE"]: False} and not row["passed"]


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
    for name in deferred:
        assert name not in full
        assert name not in ordinary
    assert set(repair) == set(ordinary) | {"debugging-triage"}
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
