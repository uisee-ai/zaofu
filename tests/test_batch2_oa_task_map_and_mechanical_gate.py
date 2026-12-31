"""Batch 2 tests: approved-PRD OA task-map-only compiler, zero-checkout baseline planners, mechanical gates, and surface fast-path."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from zf.core.config.kind_envelope import assemble_envelope_stream
from zf.core.config.loader import load_config
from zf.core.config.schema import (
    ProjectConfig,
    RoleConfig,
    RuntimeConfig,
    WorkdirConfig,
    ZfConfig,
)
from zf.core.config.workflow_profiles import expand_prd_flow
from zf.core.events.model import ZfEvent
from zf.runtime.task_map_mechanical_gate import (
    evaluate_task_map_mechanical_gate,
    extract_prd_acceptance_ids,
    extract_prd_change_surface,
    recommend_prd_routing,
)
from zf.runtime.workdirs import WorkdirManager
from zf.runtime.writer_fanout_admission import (
    WriterTaskMapPolicyError,
    load_writer_task_map,
)


def test_prd_flow_approved_mode_uses_oa_direct_task_map_and_skips_scan_critic_discovery() -> None:
    expansion = expand_prd_flow({
        "prdReadiness": "approved",
        "changeSurface": "library",
        "lanes": 2,
        "backend": "codex",
        "prdRef": "docs/prd/mini-calc.md",
        "roleDefaults": {"model": "gpt-6.1-sol", "model_reasoning_effort": "high"},
    })
    stage_ids = [s["id"] for s in expansion["stages"]]
    role_names = [r["name"] for r in expansion["roles"]]

    # 1. prd-scan and flow-discovery are omitted; prd-plan triggers directly on prd.requested
    assert "prd-scan" not in stage_ids
    assert "prd-post-verify-discovery" not in stage_ids
    assert stage_ids == ["prd-plan"]
    assert expansion["entry_stage_id"] == "prd-plan"

    plan_stage = expansion["stages"][0]
    assert plan_stage["trigger"] == "prd.requested"
    assert plan_stage["roles"] == ["orchestrator"]
    assert "synth_role" not in plan_stage["aggregate"]

    # 2. Only orchestrator + judge-prd generated (no product-scan, tech-scan, plan-critic, flow-discovery)
    assert role_names == ["orchestrator", "judge-prd"]
    oa_role = next(r for r in expansion["roles"] if r["name"] == "orchestrator")
    # An explicit role default takes precedence over the fast-path fallback.
    assert oa_role["model_reasoning_effort"] == "high"

    # 3. Metadata records approved fast-path and surface skip cleanly
    meta = expansion["metadata"]
    assert meta["plan_mode"] == "task_map_only"
    assert meta["prd_readiness"] == "approved"
    assert meta["skip_scan"] is True
    assert meta["change_surface"] == "library"
    assert meta["discovery_skipped_by_surface"] is True
    assert meta["post_verify_discovery"] == ""
    assert meta["plan_review"]["mode"] == "none"


def test_prd_flow_approved_mode_assembles_and_loads_with_handwritten_orchestrator(tmp_path: Path) -> None:
    docs = [
        {
            "apiVersion": "zaofu.dev/v1",
            "kind": "PrdFlow",
            "metadata": {"name": "demo/approved-v5"},
            "spec": {
                "prdReadiness": "approved",
                "changeSurface": "library",
                "lanes": 2,
                "backend": "codex",
                "prdRef": "docs/prd/calc.md",
            },
        },
        {
            "apiVersion": "zaofu.dev/v1",
            "kind": "ZfConfig",
            "metadata": {"name": "demo-zf"},
            "spec": {
                "version": "5.1.0",
                "project": {"name": "demo", "state_dir": ".zf"},
                "roles": [
                    {
                        "name": "orchestrator",
                        "instance_id": "orchestrator",
                        "role_kind": "reader",
                        "backend": "codex",
                        "model": "gpt-6.1-sol",
                        "permission_mode": "bypass",
                    }
                ],
                "workflow": {
                    "kind_routes": {"prd": {"pattern_id": "prd-scan", "default_tier": "standard"}},
                },
            },
        },
    ]
    raw_cfg, _ = assemble_envelope_stream(docs)
    # Handwritten orchestrator deduplicated (only 1 orchestrator role), and kind_routes redirected to prd-plan
    oa_roles = [r for r in raw_cfg["roles"] if r.get("name") == "orchestrator"]
    assert len(oa_roles) == 1
    assert raw_cfg["workflow"]["kind_routes"]["prd"]["pattern_id"] == "prd-plan"


def test_baseline_readonly_planners_and_oa_use_zero_checkout_no_git_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    state_dir = repo / ".zf"
    roles = [
        RoleConfig(name="orchestrator", instance_id="orchestrator", role_kind="reader", backend="codex"),
        RoleConfig(name="planner", instance_id="planner", role_kind="reader", backend="codex"),
        RoleConfig(name="product-scan", instance_id="product-scan", role_kind="reader", backend="codex"),
        RoleConfig(name="tech-scan", instance_id="tech-scan", role_kind="reader", backend="codex"),
        RoleConfig(name="plan-critic", instance_id="plan-critic", role_kind="reader", backend="codex"),
    ]
    cfg = ZfConfig(
        project=ProjectConfig(name="zero-wt"),
        runtime=RuntimeConfig(workdirs=WorkdirConfig(enabled=True, mode="worktree", reader_checkout_mode="auto")),
        roles=roles,
    )
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg)

    for role in roles:
        plan = mgr.prepare(role)
        assert plan.checkout_policy == "reuse_baseline_readonly"
        assert not (Path(plan.workdir) / "project").exists()
        assert mgr.effective_project_path(role).resolve() == repo.resolve()
        pinned = mgr.pin_reader_target(role, "HEAD")
        assert len(pinned) == 40
        assert not (Path(plan.workdir) / "project").exists()
        assert mgr.effective_project_path(role).resolve() == repo.resolve()


def test_mechanical_task_map_gate_catches_cycles_parallel_write_overlap_and_missing_ac(tmp_path: Path) -> None:
    prd_text = (
        "# Mini Calc PRD\n"
        "Change surface: library\n\n"
        "## Acceptance Criteria\n"
        "- AC-001: add multiply(a, b)\n"
        "- AC-002: add safe_divide(a, b)\n"
        "- AC-003: preserve add(a, b)\n"
    )
    assert extract_prd_acceptance_ids(prd_text) == ["AC-001", "AC-002", "AC-003"]
    assert extract_prd_change_surface(prd_text) == "library"

    rec = recommend_prd_routing(prd_text, prd_approved=True)
    assert rec["recommended_plan_mode"] == "task_map_only"
    assert rec["recommended_plan_role"] == "orchestrator"
    assert rec["recommended_skip_flow_discovery"] is True

    # 1. Dependency cycle rejected
    res_cycle = evaluate_task_map_mechanical_gate(
        {"schema_version": "task-map.v1"},
        [
            {"task_id": "T1", "blocked_by": ["T2"], "allowed_paths": ["src/a.py"], "verification": "pytest"},
            {"task_id": "T2", "blocked_by": ["T1"], "allowed_paths": ["src/b.py"], "verification": "pytest"},
        ],
    )
    assert not res_cycle.passed
    assert res_cycle.cycles

    # 2. Parallel write_scope overlap rejected; sequential dependency resolves it
    res_overlap = evaluate_task_map_mechanical_gate(
        {"schema_version": "task-map.v1"},
        [
            {"task_id": "T1", "blocked_by": [], "allowed_paths": ["src/mini_calc.py"], "verification": "pytest"},
            {"task_id": "T2", "blocked_by": [], "allowed_paths": ["src/mini_calc.py"], "verification": "pytest"},
        ],
    )
    assert not res_overlap.passed
    assert len(res_overlap.write_scope_conflicts) == 1

    res_ordered = evaluate_task_map_mechanical_gate(
        {"schema_version": "task-map.v1", "change_surface": "library"},
        [
            {
                "task_id": "T1",
                "blocked_by": [],
                "allowed_paths": ["src/mini_calc.py"],
                "covers_ac": ["AC-001", "AC-003"],
                "verification": "pytest",
            },
            {
                "task_id": "T2",
                "blocked_by": ["T1"],
                "allowed_paths": ["src/mini_calc.py"],
                "covers_ac": ["AC-002"],
                "verification": "pytest",
            },
        ],
        prd_text=prd_text,
        strict_ac_coverage=True,
        require_verification=True,
    )
    assert res_ordered.passed
    assert res_ordered.detected_change_surface == "library"

    # 3. Missing AC-003 fails closed in strict approved mode AND through load_writer_task_map
    prd_file = tmp_path / "prd.md"
    prd_file.write_text(prd_text, encoding="utf-8")
    tm_file = tmp_path / "task_map.json"
    tm_file.write_text(
        json.dumps({
            "schema_version": "task-map.v1",
            "plan_mode": "task_map_only",
            "prd_ref": str(prd_file),
            "tasks": [
                {
                    "task_id": "T1",
                    "title": "Multiply only",
                    "blocked_by": [],
                    "allowed_paths": ["src/mini_calc.py"],
                    "covers_ac": ["AC-001", "AC-002"],
                    "verification": "pytest",
                }
            ],
        }),
        encoding="utf-8",
    )
    ev = ZfEvent(
        type="task_map.ready",
        actor="orchestrator",
        payload={"task_map_ref": str(tm_file), "prd_ref": str(prd_file), "plan_mode": "task_map_only"},
    )
    stage = SimpleNamespace(id="prd-lanes-impl", flow_kind="prd")
    with pytest.raises(WriterTaskMapPolicyError) as exc_info:
        load_writer_task_map(
            stage=stage,
            event=ev,
            state_dir=tmp_path / ".zf",
            project_root=tmp_path,
            pdd_id="PRD-MINI",
        )
    assert "AC-003" in str(exc_info.value)


def test_materialize_inline_plan_outputs_binds_task_map_ref_and_plan_md(tmp_path: Path) -> None:
    from zf.runtime.task_map_mechanical_gate import materialize_inline_plan_outputs

    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True)
    payload = {
        "plan_artifact_ref": "docs/plans/nonexistent.md",
        "artifact_refs": ["docs/plans/nonexistent.md", "docs/prd/calc.md"],
        "plan_ports": [
            {
                "logical_name": "task_map",
                "schema_version": "task-map.v1",
                "body": {
                    "schema_version": "task-map.v1",
                    "change_surface": "library",
                    "tasks": [{"task_id": "T1", "title": "Calc", "allowed_paths": ["src/calc.py"]}],
                },
            },
            {
                "logical_name": "source_index",
                "schema_version": "source-index.v1",
                "body": {"schema_version": "source-index.v1", "sources": []},
            },
        ],
    }
    out = materialize_inline_plan_outputs(
        state_dir=state_dir,
        project_root=tmp_path,
        fanout_id="fanout-prd-plan-1",
        artifact_payload=payload,
        report={"plan_md": "# Concise OA Task Map Plan\n"},
    )
    assert out["task_map_ref"] == "artifacts/fanouts/fanout-prd-plan-1/task_map.json"
    assert (state_dir / out["task_map_ref"]).is_file()
    assert out["source_index_ref"] == "artifacts/fanouts/fanout-prd-plan-1/source_index.json"
    assert (state_dir / out["source_index_ref"]).is_file()
    assert out["plan_artifact_ref"] == "artifacts/fanouts/fanout-prd-plan-1/plan.md"
    assert (state_dir / out["plan_artifact_ref"]).is_file()
    assert out["change_surface"] == "library"
    assert "docs/plans/nonexistent.md" not in out["artifact_refs"]


def test_workflow_route_catalog_exposes_oa_prd_plan_entry_without_scan_or_discovery(tmp_path: Path) -> None:
    from zf.core.config.loader import load_config
    from zf.runtime.workflow_route_catalog import workflow_route_catalog

    cfg_path = tmp_path / "zf.yaml"
    cfg_path.write_text(
        "apiVersion: zaofu.dev/v1\n"
        "kind: PrdFlow\n"
        "metadata:\n"
        "  name: route-oa-fastpath\n"
        "  version: '5.1.0'\n"
        "spec:\n"
        "  prdReadiness: approved\n"
        "  planMode: task_map_only\n"
        "  changeSurface: library\n"
        "  lanes: 2\n"
        "  backend: codex\n"
        "---\n"
        "apiVersion: zaofu.dev/v1\n"
        "kind: ZfConfig\n"
        "metadata:\n"
        "  name: route-oa-fastpath\n"
        "spec:\n"
        "  version: '5.1.0'\n"
        "  project:\n"
        "    name: route-oa-fastpath\n"
        "    state_dir: .zf\n"
        "  workflow:\n"
        "    kind_routes:\n"
        "      prd:\n"
        "        pattern_id: prd-scan\n"
        "        default_tier: standard\n"
        "    dag:\n"
        "      external_triggers: [prd.requested]\n",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    catalog = workflow_route_catalog(cfg)
    prd_routes = [r for r in catalog["routes"] if r["route_id"] == "delivery:prd:standard"]
    assert len(prd_routes) == 1
    assert prd_routes[0]["entry_pattern_id"] == "prd-plan"
    assert "prd-scan" not in prd_routes[0]["stages"]
    assert "prd-post-verify-discovery" not in prd_routes[0]["stages"]
    assert "orchestrator" in prd_routes[0]["roles"]


