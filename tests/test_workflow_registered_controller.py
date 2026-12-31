"""A registered controller must traverse the real synthesis/approval boundary."""
import copy
import json
import subprocess
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tests.test_workflow_proposal import _config, _request, _synthesis_result
from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.core.events.writer import EventWriter
from zf.runtime.workflow_config_apply import WorkflowConfigApplyService, WorkflowConfigApplyError
from zf.runtime.workflow_proposal import (
    build_workflow_proposal, materialize_synthesized_workflow_candidate, WorkflowProposalError,
)
from zf.runtime.workflow_registered_controller import controller_catalog, selected_controller
from zf.runtime.workflow_requests import load_workflow_request
from zf.runtime.workflow_synthesis import run_workflow_synthesis, WorkflowSynthesisError


CONTROLLER = "zaofu-prd-v5-production-codex"


@pytest.fixture
def assembly(tmp_path, request):
    kind, controller = getattr(request, "param", ("prd", CONTROLLER))
    base = tmp_path / "zf.yaml"
    _config(base)
    base.write_text(base.read_text().replace("state_dir: .zf", "state_dir: .state-demo"))
    for args in (("init", "-b", "main"), ("-c", "user.name=Test", "-c", "user.email=test@example.test",
                                          "commit", "--allow-empty", "-m", "chore: initialize")):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)
    (tmp_path / "prd.md").write_text("# Hello\nUse Python standard library and unittest.\n")
    state = tmp_path / ".state-demo"
    fields = {"kind": kind, "source_ref": "prd.md"}
    if kind == "prd":
        fields["target_root"] = "."
    request = _request(state, requirement_fields=fields)
    entry = controller_catalog()[controller]
    result = _synthesis_result(request)
    result["selected_flow_family"] = result["short_flow_spec"]["flow_family"] = entry["flow_family"]
    result["short_flow_spec"]["parameters"] = {
        "controller_id": controller, "controller_digest": entry["digest"],
        "verification_commands": ["python -m unittest discover -s tests -v"],
        "approval_requirements": {"plan": "not_requested", "source_quotes": []},
    }
    result["requested_profiles"] = ["bounded-direct-v1"]
    result["completion_profile"] = entry["completion_profile"]
    return base, state, request, result, EventWriter(EventLog(state / "events.jsonl"))


def _admit(assembly, result=None):
    base, state, request, original_result, writer = assembly
    outcome = run_workflow_synthesis(
        state_dir=state, project_root=base.parent, config=load_config(base), writer=writer,
        request_id=request["request_id"], actor="test", candidate_result=result or original_result,
    )
    request = load_workflow_request(state, request["request_id"])
    return outcome, request


def _candidate(assembly):
    base, state, _, _, _ = assembly
    outcome, request = _admit(assembly)
    candidate = materialize_synthesized_workflow_candidate(
        state, request=request, base_config_path=base,
        synthesis_result_ref=outcome.result_ref, flow_kind=request["kind"],
    )
    return outcome, request, candidate


def test_v5_selection_preserves_policy_and_applies_only_exact_approved_candidate(assembly):
    base, state, _, result, writer = assembly
    original = base.read_bytes()
    outcome, request, candidate = _candidate(assembly)
    config = load_config(candidate)
    assert config.project.name == "demo"
    assert "run_board_policy" not in config.workflow.flow_metadata
    assert config.project.state_dir == ".state-demo"
    assert config.session == load_config(base).session
    assert config.runtime.run_manager == load_config(base).runtime.run_manager
    assert config.runtime.autoresearch_resident == load_config(base).runtime.autoresearch_resident
    assert config.runtime.git.candidate_base_ref == "main"
    assert config.runtime.git.ship_target_branch == "main"
    assert config.runtime.git.auto_ship_on_judge_passed is False
    assert config.runtime.workdirs.provision_paths == []
    assert config.workflow.orchestration.normal_frontier_owner == "wrc"
    assert config.workflow.execution_profiles["bounded-direct-v1"].limits.timeout_seconds == 0
    assert config.workflow.run_limits.timeout_seconds == 0
    assert config.workflow.flow_metadata["task_pipeline"]["worker_lifecycle"]["idle_seconds"] == 600
    assert config.workflow.flow_metadata["task_pipeline"]["mode"] == "blocking"
    assert config.workflow.flow_metadata["task_pipeline"]["pools"]["impl"]["capacity"] == 8
    assert config.quality_gates["static"].required_checks == result["short_flow_spec"]["parameters"]["verification_commands"]
    docs = list(yaml.safe_load_all(candidate.read_text()))
    assert next(d for d in docs if d["kind"] == "PrdFlow")["spec"]["prdRef"] == "prd.md"
    assert all("profile_sources" not in d["spec"] for d in docs)
    proposal, ref = build_workflow_proposal(
        state, request=request, base_config_path=base, candidate_config_path=candidate,
        synthesis_result_ref=outcome.result_ref, flow_kind="prd", writer=writer,
        preflight={"status": "GO", "blockers": []},
    )
    assert proposal["approval_status"] == "approvable", proposal["blockers"]
    assert proposal["change_mode"] == "config_change"
    assert base.read_bytes() == original
    assert not any(e.type in {"workflow.config.change.applied", "workflow.invoke.requested"}
                   for e in writer.event_log.read_all())
    payload = {"proposal_ref": ref, "proposal_digest": proposal["proposal_digest"],
               "validation_result_ref": proposal["validation_result_ref"]}
    service = WorkflowConfigApplyService(state_dir=state, project_root=base.parent)
    with pytest.raises(WorkflowConfigApplyError, match="owner approval"):
        service.apply(payload, actor="test", source_event_id="test")
    assert base.read_bytes() == original
    applied = service.apply({**payload, "approval_ref": "test-exact-proposal-approval"},
                            actor="test", source_event_id="test")
    assert applied.status == "applied"
    assert load_config(base).workflow.orchestration.normal_frontier_owner == "wrc"
    assert not any(e.type == "workflow.invoke.requested" for e in writer.event_log.read_all())


@pytest.mark.parametrize("change,error", [
    ({"controller_id": "../../arbitrary.yaml"}, "identity/digest"),
    ({"controller_digest": "0" * 64}, "identity/digest"),
    ({"lanes": 1}, "preserves"),
    ({"verification_commands": []}, "verification_commands"),
])
def test_selection_rejects_unknown_stale_or_unbounded_inputs(assembly, change, error):
    result = copy.deepcopy(assembly[3])
    result["short_flow_spec"]["parameters"].update(change)
    with pytest.raises(WorkflowSynthesisError, match=error):
        _admit(assembly, result)


def test_profile_is_not_globally_enabled_by_catalog_presence(assembly):
    result = copy.deepcopy(assembly[3])
    result["short_flow_spec"]["parameters"] = {"lanes": 1}
    with pytest.raises(WorkflowSynthesisError, match="unknown profile"):
        _admit(assembly, result)


def test_candidate_cannot_weaken_registered_controller(assembly):
    base, state, _, _, writer = assembly
    outcome, request, candidate = _candidate(assembly)
    candidate.write_text(candidate.read_text().replace("normal_frontier_owner: wrc", "normal_frontier_owner: kernel"))
    with pytest.raises(WorkflowProposalError, match="controller candidate digest collision"):
        build_workflow_proposal(state, request=request, base_config_path=base,
                                candidate_config_path=candidate, synthesis_result_ref=outcome.result_ref,
                                flow_kind="prd", writer=writer)


def test_template_profile_change_invalidates_digest(monkeypatch):
    import zf.runtime.workflow_registered_controller as module
    old = controller_catalog()
    documents = module._documents

    def changed(path):
        docs = documents(path)
        profile = next(d for d in docs if d["kind"] == "ConfigProfile")
        profile["spec"]["workflow"]["execution_profiles"]["bounded-direct-v1"]["limits"]["timeout_seconds"] += 1
        return docs

    monkeypatch.setattr(module, "_documents", changed)
    new = controller_catalog()
    assert old[CONTROLLER]["digest"] != new[CONTROLLER]["digest"]
    with pytest.raises(ValueError, match="stale"):
        selected_controller({"controller_id": CONTROLLER, "controller_digest": old[CONTROLLER]["digest"],
                             "verification_commands": ["python -m unittest"]}, family="PrdFlow", catalog=new)


def test_assembly_rejects_source_outside_project(assembly):
    from zf.runtime.workflow_registered_controller import assemble_controller
    with pytest.raises(ValueError, match="inside the project"):
        assemble_controller(base_path=assembly[0], short_spec=assembly[3]["short_flow_spec"],
                            requirement={"source_ref": "../external-prd.md", "target_root": "."})


def test_existing_project_skills_do_not_collide_with_missing_skill_package(assembly):
    from zf.core.skills import validate_skill_sources
    base = assembly[0]
    name = "zf-yoke-dev-worker-role-context"
    source = Path(__file__).parents[1] / "yoke" / name
    local = base.parent / "skills" / name
    shutil.copytree(source, local)
    before = (local / "SKILL.md").read_bytes()
    _, _, candidate = _candidate(assembly)
    config = load_config(candidate)
    assert validate_skill_sources(config=config, project_root=base.parent) == []
    package = next(s for s in config.skill_sources if s.name == "registered-controller-skills")
    assert not (Path(package.path) / name).exists()
    assert (local / "SKILL.md").read_bytes() == before


def test_approved_config_rejects_tampered_skill_package(assembly):
    base, state, _, _, writer = assembly
    outcome, request, candidate = _candidate(assembly)
    config = load_config(candidate)
    package = next(s for s in config.skill_sources if s.name == "registered-controller-skills")
    proposal, ref = build_workflow_proposal(state, request=request, base_config_path=base,
        candidate_config_path=candidate, synthesis_result_ref=outcome.result_ref, flow_kind="prd", writer=writer,
        preflight={"status": "GO", "blockers": []})
    skill = next(Path(package.path).glob("*/SKILL.md"))
    skill.write_text(skill.read_text() + "\nChanged after approval.\n")
    with pytest.raises(WorkflowConfigApplyError, match="skill package content changed"):
        WorkflowConfigApplyService(state_dir=state, project_root=base.parent).apply({
            "proposal_ref": ref, "proposal_digest": proposal["proposal_digest"],
            "validation_result_ref": proposal["validation_result_ref"], "approval_ref": "test-approved",
        })


@pytest.mark.mock_e2e
def test_controlled_request_consumes_v5_selection_into_config_preview(assembly):
    from tests.test_control_actions_workflow_request import _execute
    from zf.runtime.control_actions import ControlledActionService
    from zf.runtime.workflow_synthesis_consumer import consume_workflow_synthesis_operations
    from zf.runtime.workflow_proposal import load_workflow_proposal

    base, state, _, result, writer = assembly
    service = ControlledActionService(state, writer, config=load_config(base), project_root=base.parent,
                                      actor="operator", source="kanban-agent", surface="web")
    before = base.read_bytes()
    queued = _execute(service, "workflow-request", {
        "request_id": "v5-entry", "kind": "auto", "objective": "Deliver Hello World with full V5",
        "source_ref": "prd.md", "target_root": ".", "backend": "mock", "synthesis_backend": "mock",
        "allow_missing_env": True, "acceptance": ["Hello World and unittest pass"],
    })
    assert queued["ok"], queued
    request = load_workflow_request(state, queued["request_id"])
    reply = {**result, "request_id": request["request_id"], "request_revision": request["revision"],
             "requirement_ref": request["requirement_spec_ref"], "requirement_digest": request["requirement_spec_digest"]}

    class Agent:
        def run_turn(self, **kwargs):
            return SimpleNamespace(ok=True, reply=json.dumps(reply))

    assert consume_workflow_synthesis_operations(state_dir=state, project_root=base.parent,
                                                 config=service.config, writer=writer, agent=Agent(), limit=1) == 1
    request = load_workflow_request(state, queued["request_id"])
    assert request["status"] == "proposed", request
    proposal = load_workflow_proposal(state, request["proposal_ref"])
    assert proposal["approval_status"] == "approvable", proposal["blockers"]
    assert proposal["change_mode"] == "config_change"
    assert base.read_bytes() == before
    assert not any(e.type == "workflow.invoke.requested" for e in writer.event_log.read_all())


def test_registered_controller_preserves_required_environment_paths(assembly):
    base, _, _, _, _ = assembly
    documents = list(yaml.safe_load_all(base.read_text()))
    raw = next(doc['spec'] for doc in documents if doc.get('kind') == 'ZfConfig')
    raw.setdefault('runtime', {}).setdefault('workdirs', {})['required_paths'] = ['.venv', 'web/node_modules']
    base.write_text(yaml.safe_dump_all(documents))
    _, _, candidate = _candidate(assembly)
    assert load_config(candidate).runtime.workdirs.required_paths == ['.venv', 'web/node_modules']


@pytest.mark.parametrize("mode", ["none", "targeted", "full"])
def test_registered_v5_preserves_explicit_review_choice_through_proposal(assembly, mode):
    base, state, _, result, writer = assembly
    selected = {"mode": mode, "reason": "Owner authorized risk-based selection",
                "focus": ["Cross-task failure-state preservation"] if mode == "targeted" else []}
    result["short_flow_spec"]["parameters"]["plan_review"] = selected
    original = base.read_bytes()
    outcome, request, candidate = _candidate(assembly)
    from zf.core.workflow.flow_metadata import flow_metadata_for
    config = load_config(candidate)
    assert flow_metadata_for(config, "prd")["plan_review"] == selected
    assert bool(next(s for s in config.workflow.stages if s.id == "prd-plan").aggregate.synth_role) == (mode != "none")
    proposal, _ = build_workflow_proposal(state, request=request, base_config_path=base,
        candidate_config_path=candidate, synthesis_result_ref=outcome.result_ref, flow_kind="prd", writer=writer,
        preflight={"status": "GO", "blockers": []})
    assert proposal["approval_status"] == "approvable", proposal["blockers"]
    assert base.read_bytes() == original


def test_registered_flow_preserves_mailbox_and_exact_project_effect_authorizations(assembly):
    base, *_ = assembly
    docs = list(yaml.safe_load_all(base.read_text()))
    spec = next(d["spec"] for d in docs if d.get("kind") == "ZfConfig") if any("kind" in d for d in docs) else docs[0]
    runtime = spec.setdefault("runtime", {})
    runtime.update(durable_mailbox={"enabled": True}, host_watchdog_seconds=300,
                   reader_browser={"enabled": True, "approval_ref": "operator:first", "runner_sha256": "a" * 64},
                   browser_recovery={"enabled": True, "approval_ref": "operator:retry", "runner_sha256": "b" * 64,
                                     "commands": ["npm test"]},
                   host_verification={"enabled": True, "approval_ref": "owner:demo:host", "commands": ["npm test"],
                                      "image": "sha256:" + "a" * 64, "max_executions_per_run": 120},
                   task_publication={"enabled": True, "approval_ref": "owner:demo:publish", "paths": ["app/file.ts"], "max_publications_per_run": 2})
    base.write_text(yaml.safe_dump_all(docs, sort_keys=False))
    actual = load_config(_candidate(assembly)[2]).runtime
    expected = load_config(base).runtime
    for key in ("durable_mailbox", "host_watchdog_seconds", "host_verification", "task_publication",
                "reader_browser", "browser_recovery"):
        assert getattr(actual, key) == getattr(expected, key)


@pytest.mark.parametrize("enabled", [True, False], ids=["opt-in", "opt-out"])
def test_registered_prd_prepare_freezes_project_run_board_in_proposal(assembly, monkeypatch, enabled):
    from tests.test_control_actions_workflow_request import _execute
    from zf.runtime.control_actions import ControlledActionService
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    from zf.runtime.workflow_proposal import load_workflow_proposal
    from zf.runtime.workflow_synthesis_consumer import consume_workflow_synthesis_operations

    base, state, _, selection, writer = assembly
    monkeypatch.chdir(base.parent)
    docs = list(yaml.safe_load_all(base.read_text()))
    docs[0].update(kind="PrdFlow", spec={
        "lanes": 1, "backend": "mock", "prdRef": "prd.md", "topology": "fanout",
        "runBoard": {"enabled": enabled, "silenceSeconds": 83},
    })
    base.write_text(yaml.safe_dump_all(docs, sort_keys=False))
    config = load_config(base)
    service = ControlledActionService(state, writer, config=config, project_root=base.parent,
                                      actor="operator", source="kanban-agent", surface="web")
    queued = _execute(service, "workflow-request", {
        "request_id": "project-board", "kind": "auto", "objective": "Deliver the registered PRD workflow",
        "source_ref": "prd.md", "target_root": ".", "backend": "mock", "synthesis_backend": "mock",
        "allow_missing_env": True, "acceptance": ["Hello World and unittest pass"],
    })
    assert queued["status"] == "synthesis_queued", queued
    request = load_workflow_request(state, queued["request_id"])
    reply = {**selection, "request_id": request["request_id"], "request_revision": request["revision"],
             "requirement_ref": request["requirement_spec_ref"], "requirement_digest": request["requirement_spec_digest"]}
    agent = SimpleNamespace(run_turn=lambda **_: SimpleNamespace(ok=True, reply=json.dumps(reply)))
    assert consume_workflow_synthesis_operations(state_dir=state, project_root=base.parent, config=config,
                                                  writer=writer, agent=agent, limit=1) == 1
    prepared = load_workflow_request(state, request["request_id"])
    assert prepared["status"] == "proposed", [e.payload for e in writer.event_log.read_all()
                                              if e.type.endswith("failed")]
    proposal = load_workflow_proposal(state, prepared["proposal_ref"])
    assert proposal["approval_status"] == "approvable", proposal["blockers"]
    snapshot = hydrate_sidecar_ref(state, proposal["effective_config_ref"]).payload
    expected = {"enabled": enabled, "silence_seconds": 83}
    assert snapshot["config"]["workflow"]["_flow_metadata"]["run_board_policy"] == expected
    assert snapshot["compiled_graph"]["run_board_policy"] == expected


@pytest.mark.parametrize("approved", [False, True])
def test_v52_installed_and_registered_controllers_agree(assembly, approved):
    from zf.cli.project import init_flow_project
    from zf.runtime.workflow_controller_candidate import materialize_controller_candidate

    base, _, _, result, _ = assembly
    controller = "zaofu-prd-v5-2-production-codex"
    entry = controller_catalog()[controller]
    result["completion_profile"] = entry["completion_profile"]
    params = result["short_flow_spec"]["parameters"]
    params.update(controller_id=controller, controller_digest=entry["digest"])
    routing = {
        "prd_readiness": "approved", "plan_mode": "task_map_only",
        "skip_scan": True, "change_surface": "library",
        "plan_review": {"mode": "none", "reason": "approved PRD with numbered checks"},
    } if approved else {"prd_readiness": "raw"}
    params.update(routing)
    _, _, registered = _candidate(assembly)
    installed = base.parent / "new-project"
    init_flow_project(
        kind="prd", controller_id=controller, name="parcel", project_root=installed,
        state_dir=".parcel", create_root=True, git_init=True, workspace_register=False,
        with_instruction_docs=False,
    )
    initial = load_config(installed / "zf.yaml")
    assert initial.version == "5.2.0" and initial.project.state_dir == ".parcel"
    assert initial.workflow.flow_metadata["plan_mode"] == "full"
    retired = {"product-scan", "tech-scan", "planner", "plan-critic"}
    assert retired.isdisjoint(entry["roles"])
    for skill in ("zf-yoke-planner-role-context", "zf-document-reading", "zf-yoke-critic-role-context"):
        assert skill not in entry["skills"]
        assert not (installed / "yoke" / skill).exists()
    assert next(s for s in initial.workflow.stages if s.id == "prd-plan").roles == ["orchestrator"]
    assert all((installed / "yoke" / name / "SKILL.md").is_file()
               for role in initial.roles for name in role.skills)
    direct = materialize_controller_candidate(
        base_path=installed / "zf.yaml", request_id="parcel-routing",
        short_spec={"flow_family": "PrdFlow", "parameters": routing},
    )
    for config in [load_config(registered), load_config(direct)]:
        assert config.version == "5.2.0"
        meta = config.workflow.flow_metadata
        assert meta["prd_readiness"] == routing["prd_readiness"]
        assert meta["skip_scan"] is True and meta["plan_review"]["mode"] == "none"
        assert meta["plan_mode"] == ("task_map_only" if approved else "full")
        plan = next(stage for stage in config.workflow.stages if stage.id == "prd-plan")
        assert plan.roles == ["orchestrator"]
        assert retired.isdisjoint(role.name for role in config.roles)
        assert plan.trigger == "prd.requested" and not plan.aggregate.synth_role
        assert "prd-scan" not in {stage.id for stage in config.workflow.stages}
        assert config.workflow.admission_replan.resynth_trigger == plan.trigger
        assert "prd.scan.failed" not in config.workflow.rework_routing
        assert config.workflow.rework_routing["prd.plan.failed"] == "orchestrator"
        assert "zf-yoke-planner-role-context" not in " ".join(plan.criteria.instructions)
        if approved:
            assert meta["change_surface"] == "library"
        prompt = " ".join(plan.criteria.instructions)
        assert "completed PRD scan" not in prompt
        for field in ("plan_input_selection", "task-plan-input-selection.v1",
                      "task-verify", "real_e2e_matrix", "stage_skills_required"):
            assert field in prompt


@pytest.mark.parametrize("assembly", [("prd", "zaofu-prd-v5-2-production-codex")], indirect=True)
@pytest.mark.parametrize("override", [
    {"skip_scan": False},
    {"plan_critic_enabled": True},
    {"plan_review": {"mode": "full", "reason": "stale review selection"}},
    {"stage_teams": {"plan": {"author": "orchestrator", "members": [], "reason": "stale team"}}},
])
def test_registered_direct_prd_rejects_reintroducing_retired_planning_roles(assembly, override):
    from zf.runtime.workflow_registered_controller import assemble_controller

    base, _, _, result, _ = assembly
    short = result["short_flow_spec"]
    short["parameters"].update(override)
    with pytest.raises(ValueError, match="direct PRD planning"):
        assemble_controller(base_path=base, short_spec=short, requirement={"source_ref": "prd.md"})


def test_unapproved_prd_cannot_self_select_task_map_compilation(assembly):
    from zf.runtime.workflow_controller_candidate import apply_prd_routing

    for routing in ({"plan_mode": "task_map_only"}, {"prd_readiness": "raw", "plan_mode": "task_map_only"}):
        with pytest.raises(ValueError, match="approved PRD"):
            apply_prd_routing({}, routing)
    assembly[3]["short_flow_spec"]["parameters"].update(plan_mode="task_map_only")
    with pytest.raises((ValueError, WorkflowProposalError, WorkflowSynthesisError), match="approved PRD"):
        _candidate(assembly)


@pytest.mark.parametrize("assembly", [
    ("issue", "zaofu-issue-v5-2-production-codex"),
    ("prd", "zaofu-prd-light-v5-2-production-codex"),
], indirect=True)
def test_registered_light_uses_confirmed_input_without_plan(assembly):
    base, _, request, result, _ = assembly
    short = result["short_flow_spec"]
    params = short["parameters"]
    catalog = controller_catalog()
    entry = catalog[params["controller_id"]]
    assert entry["version"] == "5.2.0" and entry["topology"] == "light"
    for conflict in ({"approval_requirements": {"plan": "required", "source_quotes": ["Repair"]}},
                     {"plan_mode": "full"}, {"plan_review": {"mode": "none"}}, {"stage_teams": {}}):
        with pytest.raises(ValueError, match="light controller has no Plan"):
            selected_controller({**params, **conflict}, family=entry["flow_family"], catalog=catalog)
    _, _, path = _candidate(assembly)
    config = load_config(path)
    kind = request["kind"]
    assert config.version == "5.2.0" and config.browser.enabled
    assert config.workflow.flow_metadata["objective_ref"] == "prd.md"
    assert config.workflow.flow_metadata["target_root"] == "."
    assert not config.workflow.plan_approval_enabled
    assert [s.id for s in config.workflow.stages] == [
        f"{kind}-lanes-{stage}" for stage in ("impl", "verify", "final")
    ]
    assert not load_config(base).browser.enabled


def test_v52_respects_existing_browser_opt_out(assembly):
    base, _, _, result, _ = assembly
    base.write_text(base.read_text().replace(
        "  project:", "  browser: {enabled: false, recording: 'off', max_steps: 6}\n  project:",
    ))
    entry = controller_catalog()["zaofu-prd-v5-2-production-codex"]
    result["short_flow_spec"]["parameters"].update(controller_id=entry["id"], controller_digest=entry["digest"])
    _, _, path = _candidate(assembly)
    assert load_config(path).browser == load_config(base).browser


@pytest.mark.parametrize("assembly,template", [
    (("prd", CONTROLLER), "zf-prd-v5.yaml"),
    (("prd", "zaofu-prd-v5-2-production-codex"), "zf-prd-v5.2.yaml"),
], indirect=["assembly"])
def test_registered_v5_preserves_frozen_prd_route_and_project_providers(assembly, template):
    from zf.core.workflow.flow_metadata import flow_metadata_for
    from zf.runtime.workflow_controller_candidate import materialize_controller_candidate

    base, _, _, selection, _ = assembly
    flow, config = yaml.safe_load_all((Path(__file__).parents[1] / template).read_text())
    root = Path(__file__).parents[1]
    config["spec"]["profile_sources"] = [str(root / p) for p in config["spec"]["profile_sources"]]
    source = config["spec"]["skill_sources"][0]
    source["path"] = str(root / source["path"])
    flow["spec"]["roleDefaults"]["provider_session"] = {"sandbox": "workspace-write"}
    config["spec"]["project"]["state_dir"] = ".state-demo"
    oa = next(r for r in config["spec"]["roles"] if r["name"] == "orchestrator")
    for row in (oa, config["spec"]["orchestrator"]):
        row.update(backend="antigravity", model="gemini-4-neon-high")
    base.write_text(yaml.safe_dump_all([flow, config], sort_keys=False))
    spec = selection["short_flow_spec"]
    spec["parameters"].update(
        prd_readiness="approved", plan_mode="task_map_only", skip_scan=True,
        change_surface="library", plan_review={"mode": "none", "reason": "approved PRD"},
    )
    before = base.read_bytes()
    path = materialize_controller_candidate(
        base_path=base, request_id="approved-v5", short_spec=spec,
        requirement={"source_ref": "prd.md", "target_root": "."},
    )
    assert base.read_bytes() == before
    cfg = load_config(path)
    metadata = flow_metadata_for(cfg, "prd")
    assert metadata["plan_mode"] == "task_map_only" and metadata["skip_scan"]
    assert metadata["prd_readiness"] == "approved" and metadata["change_surface"] == "library"
    assert next(s.roles for s in cfg.workflow.stages if s.id == "prd-plan") == ["orchestrator"]
    assert "prd-scan" not in {s.id for s in cfg.workflow.stages}
    for actor in (cfg.orchestrator, next(r for r in cfg.roles if r.instance_id == "orchestrator")):
        assert (actor.backend, actor.model) == ("antigravity", "gemini-4-neon-high")
    assert next(r for r in cfg.roles if r.instance_id == "dev-lane-0").provider_session.sandbox == "workspace-write"


@pytest.mark.parametrize("assembly", [("prd", "zaofu-prd-v5-2-production-codex")], indirect=True)
@pytest.mark.parametrize("enabled", [True, False])
def test_v52_reselection_keeps_existing_plan_gate(assembly, enabled):
    base, _, _, result, _ = assembly
    docs = list(yaml.safe_load_all(Path("zf-prd-v5.2.yaml").read_text()))
    profiles = Path("controllers/common/profiles.yaml")
    (base.parent / profiles.parent).mkdir(parents=True)
    shutil.copyfile(profiles, base.parent / profiles)
    spec = next(d["spec"] for d in docs if d["kind"] == "ZfConfig")
    spec["project"].update(name="demo", state_dir=".state-demo")
    spec["workflow"]["plan_approval"] = enabled
    base.write_text(yaml.safe_dump_all(docs, sort_keys=False))
    assert result["short_flow_spec"]["parameters"]["approval_requirements"]["plan"] == "not_requested"
    assert load_config(base).workflow.plan_approval_enabled is enabled
    _, _, path = _candidate(assembly)
    assert load_config(path).workflow.plan_approval_enabled is enabled


@pytest.mark.parametrize("assembly", [("issue", "zaofu-issue-v5-2-production-codex")], indirect=True)
def test_project_issue_policy_survives_registered_preview(assembly):
    from zf.runtime.workflow_synthesis_support import admission_catalog
    base, state, _, selection, _ = assembly
    base.write_text(base.read_text().replace("  issueRef:", "  deliveryPolicy: ship_candidate\n  issueRef:"))
    catalog = admission_catalog(load_config(base), base.parent)
    entry = catalog["registered_controllers"][selection["short_flow_spec"]["parameters"]["controller_id"]]
    assert entry["completion_profile"]["delivery_policy"] == "ship_candidate"
    selection["completion_profile"] = entry["completion_profile"]
    _, _, candidate = _candidate(assembly)
    assert load_config(candidate).workflow.flow_metadata["delivery_policy"] == "ship_candidate"


def test_registered_prd_version_cannot_drift(assembly):
    from zf.runtime.workflow_registered_controller import assemble_controller
    base, _, _, result, _ = assembly
    with pytest.raises(ValueError, match="5.2"):
        assemble_controller(base_path=base, short_spec=result["short_flow_spec"],
                            requirement={"source_ref": "prd.md", "target_root": ".",
                                         "constraints": ["Workflow version: PRD 5.2"]})


def test_version_preserves_explicit_topology_and_rejects_cross_family_selection():
    from zf.runtime.workflow_registered_controller import check_workflow_version, workflow_version_quotes

    assert workflow_version_quotes("Python 3.11. Use Issue Light 5.2.") == ["Issue Light 5.2"]
    requirement = {"constraints": ["Workflow version: Issue Light 5.2"]}
    check_workflow_version(requirement, "IssueFlow", "5.2.0", "light")
    for family, version, topology in [("PrdFlow", "5.2.0", "light"), ("IssueFlow", "5.2.0", "fanout"),
                                      ("IssueFlow", "5.20.0", "light")]:
        with pytest.raises(ValueError, match="requires"):
            check_workflow_version(requirement, family, version, topology)


def test_registered_commands_preserve_runtime_shell_expansion(assembly, monkeypatch):
    command = 'test -n "${BASE_COMMIT:-}" && git rev-parse --verify "${BASE_COMMIT}^{commit}"'
    assembly[3]["short_flow_spec"]["parameters"]["verification_commands"] = [command]
    monkeypatch.delenv("BASE_COMMIT", raising=False)
    path = _candidate(assembly)[2]
    monkeypatch.setenv("BASE_COMMIT", "host-only-value")
    assert load_config(path).quality_gates["static"].required_checks == [command]
    assert "host-only-value" not in path.read_text()


def test_registered_checks_do_not_compare_approved_config_with_preview_head(assembly):
    base, _, _, result, _ = assembly
    for args in [("add", "--", base.name), ("-c", "user.name=Test", "-c", "user.email=test@example.test",
                                             "commit", "-m", "test: include workflow config", "--", base.name)]:
        subprocess.run(["git", "-C", str(base.parent), *args], check=True, capture_output=True)
    head = subprocess.check_output(["git", "-C", str(base.parent), "rev-parse", "HEAD"], text=True).strip()
    result["short_flow_spec"]["parameters"]["verification_commands"] = [
        f"git diff --exit-code {head} -- . ':(exclude)desk/sla.py' ':(exclude)tests/test_sla.py'"
    ]
    with pytest.raises((ValueError, WorkflowProposalError, WorkflowSynthesisError), match="pre-Apply HEAD"):
        _candidate(assembly)
    assert not list(assembly[1].glob("**/task_map.json"))


def test_pre_apply_guard_does_not_rewrite_scoped_or_historical_comparisons():
    from zf.runtime.workflow_registered_controller import _checks_pre_apply_tree

    head = "ab12cd34" * 5
    assert _checks_pre_apply_tree(f"git diff --quiet {head[:8]}", head)
    for args in [f"--exit-code {head} -- desk tests", f"{head} -- .", "--quiet 12345abcd",
                 f"--quiet {head} -- . ':(exclude)zf.yaml'", f"--quiet {head} HEAD -- .",
                 f"--quiet {head} || echo changed", "--exit-code HEAD"]:
        assert not _checks_pre_apply_tree(f"git diff {args}", head)


@pytest.mark.parametrize("kind", ["prd", "auto"])
def test_synthesis_catalog_uses_registered_writer_limits_for_task_bound_prd(assembly, kind):
    from zf.runtime.workflow_registered_controller import check_workflow_version
    from zf.runtime.workflow_synthesis_support import admission_catalog, admission_contract

    base = assembly[0]
    config = load_config(base)
    light = "zaofu-prd-light-v5-2-production-codex"
    standard = "zaofu-prd-v5-2-production-codex"

    def offered(count, *, bound=True):
        requirement = {
            "kind": kind, "confirmed": True,
            "task_input_binding": {"task_id": "TASK-1"} if bound else {},
            "acceptance": [f"AC-{i:02}: condition {i}" for i in range(1, count + 1)],
            "scope": ["desk/due.py", "tests/test_due.py"],
        }
        catalog = admission_catalog(config, base.parent, requirement=requirement)
        return admission_contract(catalog)["registered_controllers"]

    assert light in offered(8)
    assert light in offered(17, bound=False)
    eligible = offered(17)
    assert light not in eligible and standard in eligible
    assert any(v["flow_family"] == "IssueFlow" for v in eligible.values())
    with pytest.raises(ValueError, match="requires PRD Light"):
        check_workflow_version({"constraints": ["Workflow version: PRD Light 5.2"]},
                               "PrdFlow", eligible[standard]["version"], eligible[standard]["topology"])
