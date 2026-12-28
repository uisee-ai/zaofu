from pathlib import Path

import yaml

from zf.core.config.loader import load_config


def test_versioned_prd_v5_production_config_loads_the_blocking_pipeline(
    monkeypatch,
) -> None:
    monkeypatch.setenv("ZF_TASK_PIPELINE_MODE", "shadow")
    monkeypatch.setenv("ZF_CODEX_MODEL", "unrelated-host-default")
    source = Path(__file__).parents[1] / "zf-prd-v5.yaml"
    config = load_config(source)
    documents = list(yaml.safe_load_all(source.read_text(encoding="utf-8")))

    assert config.version == "5.1.0"
    assert documents[0]["metadata"]["name"] == "zaofu-prd/v5-production"
    assert documents[1]["metadata"]["name"] == "zaofu-prd-v5-production"
    assert documents[1]["metadata"]["zaofu"]["catalog"]["preferred"] is True
    assert documents[0]["spec"]["backend"] == "codex"
    assert documents[0]["spec"]["lanes"] == 8
    assert documents[0]["spec"]["roleDefaults"]["model"] == "gpt-6.2-sol"
    assert documents[0]["spec"]["roleDefaults"]["model_reasoning_effort"] == "high"
    assert documents[1]["metadata"]["zaofu"]["catalog"]["backend"] == "codex"
    assert config.project.name == "zaofu"
    assert config.workflow.harness_profile == "strict"
    assert config.workflow.orchestration.oa_profile == "orchestrator"
    assert config.workflow.orchestration.normal_frontier_owner == "wrc"
    assert config.orchestrator.backend == "codex"
    assert config.runtime.run_manager.backend == "codex"
    assert {role.backend for role in config.roles} == {"codex"}
    oa = config.workflow.orchestration.oa_profile
    assert {role.instance_id for role in config.roles if role.model == "gpt-6.2-astra"} == {oa}
    assert {role.model for role in config.roles if role.instance_id != oa} == {"gpt-6.2-sol"}
    assert config.orchestrator.model == "gpt-6.2-astra"
    assert config.runtime.run_manager.resident_agent.model == "gpt-6.2-sol"
    assert config.runtime.run_manager.resident_agent.model_reasoning_effort == "high"
    assert config.runtime.run_manager.source_repair.model == "gpt-6.2-sol"
    assert config.runtime.run_manager.source_repair.model_reasoning_effort == "high"
    assert config.runtime.evolution.model == "gpt-6.2-sol"
    assert config.runtime.evolution.model_reasoning_effort == "high"
    assert config.channel.skill_guidance_policy == "phase-v2"
    for role_id in ("product_analyst", "technical_analyst", "risk_critic", "synthesizer"):
        assert next(role.skills for role in config.roles if role.instance_id == role_id) == ["zf-project-suggest"]
    assert config.channel.codex_model == "gpt-6.2-sol"
    assert config.channel.codex_reasoning_effort == "high"
    assert {
        next(role for role in config.roles if role.instance_id == instance).model_reasoning_effort
        for instance in {"product-scan", "tech-scan", "planner", "plan-critic", "dev-lane-0", "verify-lane-0"}
    } == {"high"}
    assert {
        role.name for role in config.roles
        if role.name in {
            "research_root",
            "source_researcher",
            "product_analyst",
            "technical_analyst",
            "risk_critic",
            "synthesizer",
        }
    } == {
        "research_root",
        "source_researcher",
        "product_analyst",
        "technical_analyst",
        "risk_critic",
        "synthesizer",
    }
    assert config.runtime.run_manager.resident_agent.enabled is True
    assert config.runtime.run_manager.resident_agent.session_mode == "dedicated"
    assert config.runtime.workdirs.mode == "worktree"
    assert config.workflow.flow_metadata["milestone_handoff"] is True
    assert config.workflow.flow_metadata["artifact_worker_cgroups"] == {}

    task_pipeline = config.workflow.flow_metadata["task_pipeline"]
    assert task_pipeline["profile_id"] == "prd-flow-v4-task-pipeline"
    assert task_pipeline["mode"] == "blocking"
    assert task_pipeline["max_active_task_pipelines"] == 16
    assert task_pipeline["pools"]["impl"]["capacity"] == 8
    assert task_pipeline["pools"]["verify"]["capacity"] == 8
    assert task_pipeline["backpressure"]["max_unverified_tasks"] == 8
    assert task_pipeline["worker_lifecycle"]["mode"] == "on_demand"
    assert task_pipeline["candidate"]["final_verify_target"] == "frozen_exact_commit"

    prd_policy = config.workflow.orchestration.flow_policies["prd"]
    assert "reassess_reader_evidence" in prd_policy.autonomous_actions
    assert "rebind" not in prd_policy.autonomous_actions
    assert prd_policy.checkpoint_policies["pre_impl"] == "shadow"
    assert prd_policy.checkpoint_policies["semantic_failure"] == "blocking"
    assert prd_policy.shadow_sample_percent == 100

    orchestrator = next(
        role for role in config.roles if role.name == "orchestrator"
    )
    assert "orchestrator.semantic.checkpoint.requested" in orchestrator.triggers
    assert orchestrator.backend == "codex"
    assert orchestrator.execution.default_profile == "bounded-direct-v1"
    assert config.workflow.execution_profiles["bounded-direct-v1"].limits.timeout_seconds == 0
    assert config.workflow.run_limits.timeout_seconds == 0
    assert config.workflow.execution_profiles["bounded-direct-v1"].limits.token_budget == 0
    assert config.workflow.run_limits.token_budget == 0
    assert config.workflow.execution_profiles["bounded-direct-v1"].limits.cost_budget_usd == 0
    assert config.workflow.execution_profiles["bounded-direct-v1"].limits.max_usage_samples == 0
    assert config.workflow.run_limits.cost_budget_usd == 0
    assert task_pipeline["worker_lifecycle"]["idle_seconds"] == 600
    for role in config.roles:
        if role.flow_kind != "prd" and role.instance_id != "orchestrator":
            continue  # Collaboration/research routes retain their separate policies.
        assert role.stuck_threshold_seconds == 600, role.instance_id
        if role.lifecycle.mode == "on_demand":
            assert role.lifecycle.idle_seconds == 600, role.instance_id
    assert orchestrator.lifecycle.mode == "resident"


def test_v5_preview_resolves_profile_sources_and_inherited_skills():
    from zf.runtime.workflow_review_fields import flow_input_roles, config_review_fields
    source = Path(__file__).parents[1] / "zf-prd-v5.yaml"
    documents = list(yaml.safe_load_all(source.read_text()))
    roles = flow_input_roles(documents, 0, "prd", config_path=source)
    assert roles["planner"] == ["zf-yoke-planner-role-context"]
    assert "zf-yoke-dev-worker-role-context" in roles["impl"]
    fields = config_review_fields(0, documents[0]["spec"], role_names=list(roles), family="prd", inherited_skills=roles)
    assert fields["config.0.taskPipeline"]["value"]["mode"] == "blocking"
    assert fields["config.0.roleSkillBundles.planner"]["value"] == roles["planner"]


def test_v5_runtime_does_not_block_on_previous_budget_caps(tmp_path):
    from tests.test_workflow_budget_guard import _runtime, _start_operation, _epoch
    from zf.runtime.workflow_budget_guard import enforce_active_workflow_budgets
    from zf.runtime.workflow_operation import load_workflow_operation

    config = load_config(Path(__file__).parents[1] / "zf-prd-v5.yaml")
    runtime, transport = _runtime(
        tmp_path,
        operation_limits=config.workflow.execution_profiles["bounded-direct-v1"].limits,
        run_limits=config.workflow.run_limits,
    )
    operation_id, _ = _start_operation(runtime)
    operation = load_workflow_operation(runtime.event_log, operation_id)
    runtime.cost_tracker.record_usage(
        "dev", 100_000, 1000, cache_read_tokens=10_000_000,
        instance_id="dev", source_event_id="v5-unlimited-usage", provider_cost_usd=50,
    )
    emitted = enforce_active_workflow_budgets(
        runtime, now_epoch=_epoch(operation["started_at"]) + 86_400,
    )
    assert not any(event.type == "workflow.budget.exceeded" for event in emitted)
    assert not transport.terminated
    assert load_workflow_operation(runtime.event_log, operation_id)["status"] == "running"


def test_default_oa_uses_the_checkpoint_profile_and_preserves_explicit_skill_loading(tmp_path):
    from dataclasses import replace
    from zf.core.skills.materialize import materialize_role_skills
    from zf.runtime.injection import generate_role_instructions

    root = Path(__file__).parents[1]
    config = load_config(root / "zf-prd-v5.yaml")
    role = next(r for r in config.roles if r.instance_id == "orchestrator")
    method = "zf-yoke-orchestrator-role-context"
    sync = "zf-harness-state-sync"
    pack = materialize_role_skills(config=config, role=role, project_root=root, state_dir=tmp_path / "new")
    entries = {e.name: e for e in pack.skills}
    assert method in entries and not entries[method].auto_inject
    assert sync not in entries and not any(e.auto_inject for e in entries.values())
    manual = pack.materialized_paths_under(root)[method] / "SKILL.md"
    assert manual.is_file()
    instructions = generate_role_instructions(config, role, skill_entries=pack.skills)
    assert all(hint in instructions for hint in role.guardrails)
    assert f"`/{method}`" in instructions.partition("## Load-On-Demand Skills")[2]

    explicit = replace(role, skills=[method, sync], skill_loading={method: "required"}, guardrails=[])
    old = materialize_role_skills(config=config, role=explicit, project_root=root, state_dir=tmp_path / "explicit")
    old_entries = {e.name: e for e in old.skills}
    assert old_entries[method].auto_inject and old_entries[sync].status == "resolved"
    assert old_entries[method].sha256 == entries[method].sha256


def test_v5_codex_launch_and_resume_use_the_configured_role_model():
    from zf.runtime.backend import get_adapter

    config = load_config(Path(__file__).parents[1] / "zf-prd-v5.yaml")
    for role in config.roles:
        expected = "gpt-6.2-astra" if role.instance_id == "orchestrator" else "gpt-6.2-sol"
        adapter = get_adapter(role.backend)
        for resume in (False, True):
            argv = adapter.build_command(role, is_resume=resume, session_id="model-replay")
            assert argv[argv.index("--model") + 1] == expected



def test_candidate_seats_follow_the_stage_pattern_even_when_the_role_pool_is_reordered():
    from zf.core.config.workflow_profiles import expand_prd_flow
    from zf.runtime.candidate_reader_assignments import configured_candidate_reader_seats

    source = Path(__file__).parents[1] / "zf-prd-v5.yaml"
    flow, _ = yaml.safe_load_all(source.read_text())
    spec = flow["spec"]
    spec["verifyRolePattern"] = "reviewer-{lane}"
    spec["taskPipeline"]["candidate"]["verifyWidth"] = 2
    spec["taskPipeline"]["pools"]["verify"]["roleInstances"] = ["reviewer-7", "custom-reader"]
    metadata = expand_prd_flow(spec)["metadata"]
    assert configured_candidate_reader_seats(metadata) == ["reviewer-0", "reviewer-1"]
