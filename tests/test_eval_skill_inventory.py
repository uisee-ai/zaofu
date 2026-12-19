"""Tests for scripts/eval-skill-inventory.py Tiers 1-4."""

from __future__ import annotations

import json
from pathlib import Path
import runpy


ROOT = Path(__file__).resolve().parents[1]
MOD = runpy.run_path(str(ROOT / "scripts/eval-skill-inventory.py"))


def test_tiers_1_to_3_report_zero_hygiene_oversized_and_overlap() -> None:
    catalog = MOD["_catalog_dirs"]()
    t1 = MOD["tier1_hygiene"](catalog, max_lines=150)
    t2 = MOD["tier2_overlap"](catalog, threshold=0.35)
    t3 = MOD["tier3_workflow_footprint"](ROOT / "zf-prd-v5.yaml")

    assert t1["hygiene_issues"] == []
    assert t1["oversized_count"] == 0
    assert t2 == []
    assert t3["roles"] == 29
    assert t3["total_role_skill_slots"] == 29
    assert all(row["total"] == 1 for row in t3["roles_summary"])


def test_tier4_live_read_telemetry_tracks_skills_references_and_unused(tmp_path: Path) -> None:
    catalog_root = tmp_path / "catalog"
    planner_dir = catalog_root / "zf-yoke-planner-role-context"
    (planner_dir / "references").mkdir(parents=True)
    (planner_dir / "SKILL.md").write_text("---\nname: zf-yoke-planner-role-context\ndescription: test\n---\n")
    (planner_dir / "references" / "task-map-schema.md").write_text("# Schema\n")
    (planner_dir / "references" / "unused-ref.md").write_text("# Unused\n")

    unused_dir = catalog_root / "unused-skill"
    unused_dir.mkdir(parents=True)
    (unused_dir / "SKILL.md").write_text("---\nname: unused-skill\ndescription: test\n---\n")

    catalog = {
        "zf-yoke-planner-role-context": planner_dir,
        "unused-skill": unused_dir,
    }

    run1 = tmp_path / "run1"
    (run1 / "workdirs" / "planner" / "runtime").mkdir(parents=True)
    (run1 / "workdirs" / "planner" / "runtime" / "skills-manifest.json").write_text(
        json.dumps({"skills": [{"name": "zf-yoke-planner-role-context"}, {"name": "unused-skill"}]}),
        encoding="utf-8",
    )
    (run1 / "events.jsonl").write_text(
        "\n".join([
            json.dumps({
                "type": "codex.hook.post_tool_use",
                "actor": "planner",
                "payload": {
                    "tool_input": {
                        "command": "cat .agents/skills/zf-yoke-planner-role-context/SKILL.md"
                    }
                },
            }),
        ]) + "\n",
        encoding="utf-8",
    )
    rollout = run1 / "workdirs" / "planner" / "codex-home" / "sessions" / "2026" / "rollout.jsonl"
    rollout.parent.mkdir(parents=True)
    rollout.write_text(
        json.dumps({
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "arguments": json.dumps({
                    "cmd": "sed -n '1,80p' codex-home/skills/zf-yoke-planner-role-context/references/task-map-schema.md"
                }),
            },
        }) + "\n",
        encoding="utf-8",
    )

    run2 = tmp_path / "run2"
    run2.mkdir()
    (run2 / "events.jsonl").write_text(
        json.dumps({
            "type": "skills.materialized",
            "actor": "planner",
            "payload": {"role": "planner", "skills": ["zf-yoke-planner-role-context"]},
        }) + "\n",
        encoding="utf-8",
    )

    report = MOD["tier4_live_read_telemetry"]([run1, run2], catalog=catalog)
    assert report["sources_scanned"] == {"events": 2, "manifests": 1, "rollout_files": 1}
    planner_stats = report["per_skill"]["zf-yoke-planner-role-context"]
    assert planner_stats["materialized_count"] == 2
    assert planner_stats["skill_reads"] == 1
    assert planner_stats["read_rate"] == 0.5
    assert planner_stats["reference_reads"] == {"task-map-schema.md": 1}
    assert planner_stats["unused_references"] == ["unused-ref.md"]
    assert report["unused_materialized_skills"] == ["unused-skill"]
    assert report["unused_references"] == ["zf-yoke-planner-role-context/references/unused-ref.md"]


def test_cli_json_supports_tier4_state_dir(tmp_path: Path, capsys) -> None:
    state = tmp_path / "state"
    state.mkdir()
    (state / "events.jsonl").write_text(
        json.dumps({
            "type": "skills.materialized",
            "actor": "dev-lane-0",
            "payload": {"role": "dev-lane-0", "skills": ["zf-yoke-dev-worker-role-context"]},
        }) + "\n",
        encoding="utf-8",
    )
    rc = MOD["main"](["--state-dir", str(state), "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["tier1_hygiene"]["oversized_count"] == 0
    assert data["tier2_overlap"] == []
    assert "zf-yoke-dev-worker-role-context" in data["tier4_live_reads"]["unused_materialized_skills"]


def test_path_mentions_never_become_observed_reads(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "events.jsonl").write_text(json.dumps({
        "type": "tool.called", "payload": {"command": "echo skills/example/SKILL.md"},
    }))
    result = MOD["tier4_live_read_telemetry"]([state, state / "."], catalog={})
    assert result["per_skill"]["example"]["skill_reads"] == 1
    assert result["dispatch_observations"]["status"] == "unknown"
    assert result["dispatch_observations"]["groups"] == []
    assert not (state / "projections").exists()


def test_preserve_projection_scope_and_unknown_verdict_without_task_ids(tmp_path, monkeypatch):
    from zf.runtime import skill_evaluation_projection as projection

    card = {
        "workflow_run_id": "internal", "task_id": "sensitive", "role": "dev", "provider": "sample",
        "skills": [{"name": "sample", "read_status": "observed_header", "materialization": "resolved"}],
    }
    monkeypatch.setattr(projection, "_iter_cards", lambda _: iter([card]))
    result = MOD["tier4_live_read_telemetry"]([tmp_path], catalog={})["dispatch_observations"]
    assert result["status"] == "available"
    group, = result["groups"]
    assert group["observed_reads"] == group["dispatches"] == 1
    assert group["confirmed_false_releases"] is None
    assert "sensitive" not in json.dumps(result)


def test_resources_must_exist_in_the_delivered_packages(tmp_path):
    source = tmp_path / "worker"
    other = tmp_path / "support"
    source.mkdir()
    (other / "references").mkdir(parents=True)
    (other / "references/story.md").write_text("test")
    entry = source / "SKILL.md"
    entry.write_text("Follow [story](../support/references/story.md) and `grill`.")
    issue, = MOD["resource_issues"]("worker", {"worker": source})
    assert issue["missing_resources"] == ["support/references/story.md"]
    assert issue["retired_names"] == ["grill"]
    entry.write_text("Follow [story](../support/references/story.md).")
    assert not MOD["resource_issues"]("worker", {"worker": source, "support": other})
    entry.write_text("See `references/missing.md`.")
    assert MOD["resource_issues"]("worker", {"worker": source})[0]["missing_resources"]


def test_default_role_scope_and_negative_bindings():
    catalog = MOD["_catalog_dirs"]()
    for filename in ("zf.yaml", "zf-prd-v5.yaml"):
        footprint = MOD["tier3_workflow_footprint"](ROOT / filename)
        assert footprint["issues"] == []
        scope = MOD["delivery_scope"](footprint, catalog)
        assert len(scope["developer"]) == 16
        assert not scope["issues"]
        assert len(scope["channel_bindings"]) == 25
        roles = {r["role"]: r for r in footprint["roles_summary"]}
        assert roles["risk_critic"]["required_names"] == ["zf-project-suggest"]
        assert roles["plan-critic"]["required_names"] == ["zf-yoke-critic-role-context"]
    risk = roles["risk_critic"]
    risk["on_demand_names"], risk["required_names"] = risk["required_names"], []
    errors = MOD["delivery_scope"](footprint, catalog)["issues"]
    assert any(row.get("expected") == "zf-project-suggest" for row in errors)
    risk["on_demand_names"], risk["required_names"] = [], ["zf-yoke-critic-role-context"]
    roles["planner"]["on_demand_names"].append("zf-cr")
    errors = MOD["delivery_scope"](footprint, catalog)["issues"]
    assert {"surface": "planner", "internal": "zf-cr"} in errors
    assert any(row.get("expected") == "zf-project-suggest" for row in errors)


def test_maintenance_paths_are_scoped():
    for method in ("zaofu-bug-fix-cycle", "zf-harness-backlog-synthesis"):
        body = (ROOT / "skills" / method / "SKILL.md").read_text()
        assert "project.state_dir" in body and ".zf/tmp/" not in body
    repair = (ROOT / "skills/zf-self-repair/SKILL.md").read_text()
    assert "Do not archive the audit" in repair and "tasks/active/" in repair


def test_compatibility_checks_current_materialized_roles(tmp_path, monkeypatch):
    import sys

    checker = runpy.run_path(str(ROOT / "scripts/eval-skill-compatibility.py"))
    seen = {}
    output = tmp_path / "compatibility"

    def inspect(args, config, role, backend, project_root):
        # Use the real materializer for both hosts, without claiming an external prediction.
        from dataclasses import replace

        pack = checker["materialize_role_skills"](
            config=config, role=replace(role, backend=backend), project_root=project_root,
            state_dir=output / role.instance_id / backend,
        )
        assert pack and all(entry.status == "resolved" for entry in pack.skills)
        seen[role.instance_id, backend] = [entry.name for entry in pack.skills]
        return []

    monkeypatch.setitem(checker["main"].__globals__, "audit", inspect)
    monkeypatch.setattr(checker["subprocess"], "check_output", lambda *args, **kwargs: "fixture")
    monkeypatch.setattr(sys, "argv", ["compatibility", "--output", str(output),
                                      "--changed-skill", "zf-project-suggest", "--changed-skill", "zf-cr"])
    checker["main"]()
    for backend in ("codex", "claude-code"):
        assert seen["planner", backend] == ["zf-yoke-planner-role-context"]
        assert seen["verify-lane-0", backend] == ["zf-yoke-test-evaluator-role-context"]
        assert seen["risk_critic", backend] == ["zf-project-suggest"]
        assert seen["changed-0", backend] == ["zf-cr"]


def test_shared_source_catalog_is_not_billed_to_each_role(tmp_path, monkeypatch):
    from types import SimpleNamespace

    checker = runpy.run_path(str(ROOT / "scripts/eval-skill-compatibility.py"))
    config = checker["load_config"](ROOT / "zf-prd-v5.2.yaml")
    role = next(r for r in config.roles if r.instance_id == "verify-lane-0")
    assert config.runtime.skills.materialize == "project_shared"

    def check(command, **kwargs):
        root = Path(command[2])
        assert root.is_relative_to(tmp_path)
        entries = {f.parent.name: str(f.parent) for f in root.glob("*/SKILL.md")}
        assert set(entries) == {"zf-yoke-test-evaluator-role-context"}
        Path(command[-1]).write_text(json.dumps({
            "harness_compatibility": {path: [{"status": "loads"}] for path in entries.values()}
        }))

    monkeypatch.setitem(checker["audit"].__globals__, "subprocess", SimpleNamespace(
        run=check, check_output=lambda *a, **kw: "fixture 1.2.3", STDOUT=-2,
    ))
    for backend in ("codex", "claude-code"):
        rows = checker["audit"](SimpleNamespace(output=tmp_path, evaluator="fixture"),
                                config, role, backend, ROOT)
        row, = rows
        assert row["catalog_scope"] == "role_projection" and row["catalog_count"] == 1
        assert row["static_status"] == "loads" and row["runtime_read"] == "unmeasured"


def test_lifecycle_binds_entry_digest_without_turning_missing_reads_into_disuse(tmp_path):
    from zf.core.security.hash import sha256_file

    name = "zf-committee"
    (tmp_path / "SKILL.md").write_text("中文")
    digest = sha256_file(tmp_path / "SKILL.md")
    roles = [
        dict(role="verify", required_names=[name], on_demand_names=[]),
        dict(role="judge", required_names=[], on_demand_names=[name]),
    ]
    groups = [dict(name=name, digest="old", observed_reads=1),
              dict(name="other", digest=digest, observed_reads=1)]

    def evidence():
        report = MOD["lifecycle_evidence"]({name: tmp_path}, dict(roles_summary=roles), groups)
        return report["entries"][name]

    row = evidence()
    assert row["publication"] == "explicit_only"
    assert row["required_roles"] == ["verify"] and row["on_demand_roles"] == ["judge"]
    assert row["required_slot_bytes"] == len("中文".encode())
    assert row["read_evidence"] == "unknown" and row["unmatched_groups"] == [0]
    groups.append(dict(name=name, digest=digest, observed_reads=0, model="a"))
    assert evidence()["read_evidence"] == "no_header_observed"
    groups.append(dict(name=name, digest=digest, observed_reads=1, model="b"))
    assert evidence()["matching_groups"] == [2, 3]
    assert evidence()["read_evidence"] == "observed_header"
    (tmp_path / "SKILL.md").write_text("revised")
    assert evidence()["read_evidence"] == "unknown"
