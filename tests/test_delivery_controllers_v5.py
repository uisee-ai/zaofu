"""Production controller generation, project bootstrapping and delivery selection."""
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from zf.cli.main import main
from zf.cli.project_controller import DEFAULT_PROJECT_CONTROLLER, ISSUE_CONTROLLER, LIGHT_CONTROLLER
from zf.cli.workflow_run import select_route_for_demand
from zf.core.config.loader import load_config
from zf.core.profile.flows import flow_path, list_flows_detailed
from zf.runtime.workflow_controller_candidate import materialize_controller_candidate
from zf.runtime.workflow_registered_controller import controller_catalog, selected_controller
from zf.runtime.workflow_synthesis_support import admission_catalog, synthesis_prompt

ROOT = Path(__file__).resolve().parents[1]


def test_generated_controllers_stay_in_sync():
    subprocess.run([sys.executable, ROOT / "scripts/generate-delivery-controllers.py", "--check"], check=True)
    assert not (ROOT / "examples").exists()
    ids = {r["id"] for r in list_flows_detailed()}
    assert {DEFAULT_PROJECT_CONTROLLER, ISSUE_CONTROLLER, LIGHT_CONTROLLER} <= ids
    assert not any(name.startswith(("issue-fanout-", "prd-fanout-", "prd-light-v3")) for name in ids)


@pytest.mark.parametrize("controller,kind,tier,entry,writer,count", [
    (LIGHT_CONTROLLER, "prd", "light", "prd-plan", "dev-lane-0", 11),
    (ISSUE_CONTROLLER, "issue", "standard", "issue-triage", "fix-lane-0", 13),
])
def test_bound_controller_replaces_only_reviewed_config(
    tmp_path, controller, kind, tier, entry, writer, count,
):
    base = tmp_path / "zf.yaml"
    flow, config = yaml.safe_load_all(flow_path(DEFAULT_PROJECT_CONTROLLER).read_text())
    spec = config["spec"]
    spec["profile_sources"] = [str(ROOT / ref) for ref in spec["profile_sources"]]
    source = spec["skill_sources"][0]
    source["path"] = str(ROOT / source["path"])
    spec["project"]["state_dir"] = ".custom"
    flow["spec"]["roleDefaults"]["provider_session"] = {"sandbox": "workspace-write"}
    oa = next(r for r in spec["roles"] if r["name"] == "orchestrator")
    for actor in (spec["orchestrator"], oa):
        actor.update(backend="antigravity", model="gemini-4-neon-high")
    base.write_text(yaml.safe_dump_all([flow, config], sort_keys=False))
    original = base.read_bytes()
    before = load_config(base)
    route_id = f"delivery:{kind}:{tier}"
    assert not select_route_for_demand(before, explicit_route=route_id)[1]
    for args in (("init", "-b", "tickets"), ("-c", "user.name=Test", "-c", "user.email=test@example.test",
                                              "commit", "--allow-empty", "-m", "chore: initialize")):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)
    (tmp_path / "request.md").write_text("# Ticket regression\n")
    catalog = controller_catalog()
    package = catalog[controller]
    assert (package["version"], package["tier"], len(package["roles"])) == ("5.1.0", tier, count)
    params = dict(controller_id=controller, controller_digest=package["digest"],
                  verification_commands=["python -m unittest"],
                  approval_requirements={"plan": "not_requested", "source_quotes": []})
    family = package["flow_family"]
    with pytest.raises(ValueError, match="stale"):
        selected_controller({**params, "controller_digest": "stale"}, family=family, catalog=catalog)
    if tier == "light":
        with pytest.raises(ValueError, match="task_map_only"):
            selected_controller({**params, "skip_scan": False}, family=family, catalog=catalog)
    candidate = materialize_controller_candidate(
        base_path=base, request_id="review-1", short_spec={"flow_family": family, "parameters": params},
        requirement={"source_ref": "request.md", "target_root": "."},
    )
    assert base.read_bytes() == original and candidate != base
    cfg = load_config(candidate)
    selected, route, effective, _ = select_route_for_demand(cfg, requested_kind="feat" if kind == "prd" else kind)
    assert (selected, effective, route["entry_pattern_id"]) == (route_id, kind, entry)
    assert route["available"] and route["writer_roles"] == [writer]
    assert route["verify_roles"] == ["verify-lane-0"] and route["flow_topology"] == "fanout"
    assert cfg.project.state_dir == ".custom" and cfg.runtime.git.ship_target_branch == "tickets"
    assert cfg.quality_gates["static"].required_checks == ["python -m unittest"]
    assert not cfg.runtime.git.auto_ship_on_judge_passed
    meta = cfg.workflow.flow_metadata
    assert meta["task_pipeline"]["mode"] == "blocking"
    assert meta["task_pipeline"]["candidate"]["final_verify_target"] == "frozen_exact_commit"
    assert meta["product_acceptance"]["mode"] == "blocking"
    assert meta[kind + "_ref"] == "request.md"
    by_id = {r.instance_id: r for r in cfg.roles}
    assert by_id[writer].provider_session.sandbox == "workspace-write"
    assert by_id["orchestrator"].model == "gemini-4-neon-high"
    assert by_id[writer].model == "gpt-6.2-sol"
    assert "planner" not in by_id
    if kind == "prd":
        assert meta["skip_scan"] and meta["plan_mode"] == "task_map_only"
        assert next(s.roles for s in cfg.workflow.stages if s.id == entry) == ["orchestrator"]
    else:
        prompt = synthesis_prompt(request={}, requirement={"kind": "issue", "task_input_binding": {"task_id": "T"}},
                                  catalog=admission_catalog(cfg, tmp_path))
        assert "Use the existing light IssueFlow" not in prompt
        assert "issue-triage" in prompt


@pytest.mark.parametrize("kind,tier,version", [
    ("issue", "", "5.2.0"),
    ("issue", "standard", "5.1.0"),
    ("prd", "light", "5.1.0"),
])
def test_project_cli_generates_relocatable_delivery_flow(tmp_path, monkeypatch, kind, tier, version):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "workspace"))
    target = tmp_path / "demo"
    args = ["project", "init", "--kind", kind, "--name", "demo", "--root", str(target), "--create",
            "--no-workspace-register", "--skip-instruction-docs"]
    if tier:
        args.extend(["--tier", tier])
    assert main(args) == 0
    moved = tmp_path / "moved"
    target.rename(moved)
    cfg = load_config(moved / "zf.yaml")
    assert cfg.version == version
    assert cfg.workflow.kind_routes[kind].default_tier == (tier or "light")
    assert (moved / "controllers/common/profiles.yaml").is_file()
    assert all((moved / "yoke" / skill / "SKILL.md").is_file() for r in cfg.roles for skill in r.skills)


def test_main_agent_recommends_direct_edits_without_authorizing_them():
    from zf.web.headless_agent import KanbanHeadlessAgent
    prompt = KanbanHeadlessAgent._system_prompt(None, "operator")
    assert "low-risk feat or reproduced issue" in prompt
    assert "Reproduce defects before fixing" in prompt
    assert "do not edit project source files" in prompt
    assert "stop direct writes" in prompt
