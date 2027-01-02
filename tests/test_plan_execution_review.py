from pathlib import Path
import json

from zf.core.config.schema import ZfConfig
from zf.runtime.plan_execution_review import execution_policy, review_execution


def test_planner_receives_compiled_policy_without_future_approval_claim():
    from zf.runtime.plan_execution_review import planning_execution_context

    config = ZfConfig()
    config.workflow.plan_approval_enabled = True
    config.runtime.host_verification.enabled = True
    config.runtime.host_verification.commands = ["npm run build && node checks.cjs"]
    config.workflow.flow_metadata_by_kind = {"prd": {"task_pipeline": {"mode": "blocking"}}}
    lines = planning_execution_context(config, flow_kind="prd")
    facts = json.loads(lines[lines.index("```json") + 1])
    assert facts["plan_approval_required"] is True
    assert facts["host_verification_commands"] == ["npm run build && node checks.cjs"]
    assert facts["task_pipeline"]["mode"] == "blocking"
    assert facts["authorizes_execution"] is False
    assert facts["effective_policy_digest"] == execution_policy(config)["effective_policy_digest"]


def test_planner_scopes_the_reader_checklist_to_registered_candidate_seats():
    from zf.runtime.plan_execution_review import planning_execution_context

    config = ZfConfig()
    config.workflow.flow_metadata_by_kind = {
        "prd": {"task_pipeline": {"mode": "blocking"}, "candidate_reader_stage_roles": ["verify-lane-0"]},
        "issue": {"task_pipeline": {"mode": "off"}},
    }
    briefing = "\n".join(planning_execution_context(config, flow_kind="prd"))
    assert "configured seats: verify-lane-0" in briefing
    assert "before the first preflight" in briefing
    assert "including task-local task_verify" in briefing
    assert '{"task_id":"T1","acceptance_id":"A"} and {"task_id":"T2","acceptance_id":"A"}' in briefing
    assert "Keep the original verification_owner" in briefing
    assert "every mandatory journey_id" in briefing
    assert "candidate_reader_assignments" not in "\n".join(planning_execution_context(config, flow_kind="issue"))


def test_planner_separates_candidate_browser_proof_from_later_qa_startup():
    from zf.core.config.loader import load_config
    from zf.core.config.host_verification import parse_host_verification
    from zf.runtime.plan_execution_review import planning_execution_context

    config = load_config(Path(__file__).parents[1] / "zf-prd-v5.2.yaml")
    command = "node qa/screen.cjs"
    config.runtime.host_verification = parse_host_verification({
        "enabled": True, "image": "sha256:" + "a" * 64, "approval_ref": "operator",
        "max_executions_per_run": 1, "commands": [command], "browser_commands": [command],
        "protected_files": {"qa/screen.cjs": "b" * 64},
    })
    config.runtime.execution_preflight.container_commands = [command]
    briefing = "\n".join(planning_execution_context(config, flow_kind="prd"))
    assert "Split mixed browser ACs by stage" in briefing
    assert "assertions[].stage=candidate_verify" in briefing
    assert "verification_owner=candidate_verify" in briefing and "observation_kind" in briefing
    assert "assertions[].stage=product-acceptance" in briefing
    assert "independent_checks.journey_id" in briefing and "entrypoint_id" in briefing
    assert "candidate_verify" in briefing and "mandatory journey" in briefing
    assert "product-acceptance" in briefing and "external_qa" in briefing
    assert "independent_checks" in briefing and "real interaction" in briefing
    config.runtime.host_verification.browser_commands.clear()
    assert "Split mixed browser ACs" not in "\n".join(planning_execution_context(config, flow_kind="prd"))


def test_reports_execution_mismatch_without_semantic_verdict():
    task_map = {
        "shared_conventions": {"setup_commands": ["make setup"]},
        "tasks": [
            {"task_id": "register", "blocked_by": [], "validation": {
                "commands": [{"owner": "task_verify"}]}},
            {"task_id": "publish", "blocked_by": ["register"]},
        ],
    }
    policy = execution_policy(ZfConfig())
    policy["stages"] = [{"id": "prd-verify", "trigger": "candidate.ready"}]
    result = review_execution(task_map, ports={}, policy=policy,
                              metadata={})
    assert result["graph"]["longest_dependency_chain"] == 2
    assert result["verification"]["independent_task_verify"] is False
    assert "setup_not_wired" in result["review_items"]
    assert "task_verify_after_candidate" in result["review_items"]
    assert "verdict" not in result
    assert "passed" not in result


def test_task_pipeline_and_cycles_are_reported_as_facts():
    policy = execution_policy(ZfConfig())
    policy["setup_declared"] = True
    policy["impl_self_check_required"] = True
    result = review_execution(
        {"tasks": [{"task_id": "a", "blocked_by": ["b"]},
                   {"task_id": "b", "blocked_by": ["a"]}]},
        ports={}, policy=policy,
        metadata={"task_pipeline": {"mode": "blocking"}},
    )
    assert result["verification"]["independent_task_verify"] is True
    assert result["graph"]["longest_dependency_chain"] is None
    assert result["graph"]["unresolved_task_ids"] == ["a", "b"]


def test_review_binds_actual_task_map_policy_and_generation_without_selecting_route():
    from copy import deepcopy
    from zf.core.config.schema import RoleConfig

    config = ZfConfig(roles=[RoleConfig(name="worker", role_kind="writer", flow_kind="prd")])
    task_map = {"tasks": [
        {"task_id": "a", "allowed_paths": ["app/**"]},
        {"task_id": "b", "allowed_paths": ["app/index.py"]},
    ]}
    identity = {"workflow_run_id": "run", "task_map_generation": "g2"}
    policy = execution_policy(config)
    report = review_execution(task_map, ports={}, policy=policy,
                              metadata={"flow_kind": "prd"}, identity=identity)
    assert report["input_binding"]["task_map_generation"] == "g2"
    assert report["capacity"]["configured_writer_count"] == 1
    assert report["capacity"]["dependency_level_peak_width"] == 2
    assert report["capacity"]["write_scope_validation"]["status"] == "failed"
    changed = deepcopy(task_map)
    changed["tasks"][1]["allowed_paths"] = ["tests/test_app.py"]
    next_report = review_execution(changed, ports={}, policy=policy, metadata={})
    assert next_report["input_binding"]["task_map_digest"] != report["input_binding"]["task_map_digest"]
    assert next_report["capacity"]["write_scope_validation"]["status"] == "passed"
    config.workflow.impl_self_check_required = not config.workflow.impl_self_check_required
    assert execution_policy(config)["effective_policy_digest"] != policy["effective_policy_digest"]
    assert "recommended_route" not in report
    assert "verdict" not in report


def test_cli_inspection_is_read_only(tmp_path: Path, capsys):
    from zf.cli.main import main
    (tmp_path / "zf.yaml").write_text("project:\n  name: sample\n  state_dir: state\n")
    plan = tmp_path / "task_map.json"
    plan.write_text('{"tasks": [{"task_id":"a","blocked_by":[]}]}')
    assert main(["plan", "inspect-execution", "--config", str(tmp_path / "zf.yaml"),
                 "--task-map", str(plan), "--flow-kind", "prd"]) == 0
    assert '"longest_dependency_chain": 1' in capsys.readouterr().out
    assert not (tmp_path / "state").exists()


def test_cli_package_inspection_preserves_generation_and_rejects_other_map(tmp_path, capsys):
    from zf.cli.main import main
    from zf.runtime.plan_artifact_package import write_plan_artifact_package
    from tests.test_plan_artifact_package import _package

    state = tmp_path / "state"
    state.mkdir()
    config = tmp_path / "zf.yaml"
    config.write_text("project:\n  name: sample\n  state_dir: state\n")
    package = _package(state, revision="plan-r2", generation="generation-2")
    descriptor = write_plan_artifact_package(state, package)
    task_map = next(port for port in package["produced"] if port["logical_name"] == "task_map")
    plan_path = tmp_path / "task_map.json"
    plan_path.write_bytes((state / task_map["ref"]).read_bytes())
    args = ["plan", "inspect-execution", "--config", str(config), "--task-map", str(plan_path),
            "--flow-kind", "prd", "--plan-package", str(state / descriptor["ref"])]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["input_binding"]["workflow_run_id"] == "run-1"
    assert report["input_binding"]["task_map_generation"] == "generation-2"
    assert report["input_binding"]["plan_revision"] == "plan-r2"
    assert report["config_scope"] == "current_file_not_frozen_run"
    plan_path.write_text('{"tasks": []}')
    assert main(args) == 1
    assert "task map differs" in capsys.readouterr().out


def test_new_drafts_do_not_force_ac_chunking_but_require_self_check():
    from zf.cli.flow_draft_support import draft_runtime_profile_doc
    from zf.runtime.writer_fanout_admission import writer_task_map_policy_errors

    items = [{"task_id": "atomic-transfer", "allowed_paths": ["app/transfer/**"],
              "verification": "make test-transfer", "acceptance_criteria": list(range(9))}]
    for kind in ("issue", "prd", "refactor", ""):
        workflow = draft_runtime_profile_doc(name="test", backend="codex", kind=kind)["spec"]["workflow"]
        assert workflow["work_units"]["split_quality"]["max_acceptance_criteria"] == 0
        assert workflow["impl_self_check_required"] is True
        assert writer_task_map_policy_errors(
            items, candidate_quality_source=workflow["candidate_quality_source"],
            work_units_config=workflow["work_units"],
        ) == []
        workflow["work_units"]["split_quality"]["max_acceptance_criteria"] = 8
        assert "max is 8" in writer_task_map_policy_errors(
            items, work_units_config=workflow["work_units"],
        )[0]


def test_readiness_evidence_is_a_required_critic_input(tmp_path):
    from zf.runtime.plan_execution_review import attach_execution_review
    from zf.runtime.artifact_read_ledger import source_manifest_from_payload
    from zf.runtime.artifact_read_requirements import build_canonical_required_reads
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    payload = {}
    review = review_execution({"tasks": []}, ports={}, policy={}, metadata={})
    attach_execution_review(state_dir=tmp_path, payload=payload, review=review, source_event_id="evt")
    descriptor = payload["input_refs"][0]
    assert hydrate_sidecar_ref(tmp_path, descriptor).payload == review
    manifest, _ = source_manifest_from_payload(state_dir=tmp_path, project_root=tmp_path,
                                            payload=payload, workflow_run_id="run", task_id="T",
                                            attempt_id="attempt", dispatch_id="dispatch")
    reads = build_canonical_required_reads(manifest, output_profile_id="plan-synth")
    assert any(r["source_id"] == "plan-execution-review" for r in reads)


def test_cli_exposes_actual_selection_despite_planned_stage_annotations(tmp_path, capsys):
    from zf.cli.main import main

    config = tmp_path / "zf.yaml"
    config.write_text("project:\n  name: sample\n  state_dir: state\n")
    plan = tmp_path / "task_map.json"
    plan.write_text(json.dumps({"tasks": [{
        "task_id": "release",
        "validation": {"commands": [
            {"id": "local", "owner": "impl_self_check", "producer_task_id": "release"},
            {"id": "audit", "owner": "candidate_verify", "producer_task_id": "release",
             "execution_stage": "after_independent_verify"},
            {"id": "sign", "owner": "human", "producer_task_id": "release"},
            {"id": "upstream", "owner": "task_verify", "producer_task_id": "other"},
        ]},
        "acceptance_criteria": [
            {"id": "AC-audit", "verification_owner": "candidate_verify",
             "verification_command_ids": ["audit"], "execution_stage": "after_independent_verify"},
            {"id": "AC-sign", "verification_owner": "human"},
        ],
    }]}))
    assert main(["plan", "inspect-execution", "--config", str(config),
                 "--task-map", str(plan), "--flow-kind", "prd"]) == 0
    report = json.loads(capsys.readouterr().out)
    row = report["verification"]["task_requirements"][0]
    commands = {c["command_id"]: c for c in row["commands"]}
    assert commands["local"]["required_by_verification_owner"] == [
        "impl_self_check", "task_verify", "candidate_verify",
    ]
    assert commands["audit"]["declared_execution_stage"] == "after_independent_verify"
    assert commands["audit"]["required_by_verification_owner"] == ["candidate_verify"]
    assert commands["sign"]["required_by_verification_owner"] == []
    assert commands["upstream"]["required_by_verification_owner"] == []
    criteria = {a["acceptance_id"]: a for a in row["acceptance_criteria"]}
    assert criteria["AC-audit"]["required_by_verification_owner"] == ["candidate_verify"]
    assert criteria["AC-audit"]["command_ids"] == ["audit"]
    assert criteria["AC-sign"]["required_by_verification_owner"] == []
    assert "verdict" not in report
    assert not (tmp_path / "state").exists()


def test_cli_single_flow_reads_legacy_metadata_like_runtime(tmp_path, capsys):
    from zf.cli.main import main

    config = tmp_path / "zf.yaml"
    config.write_text("""project:
  name: single-flow
  state_dir: state
workflow:
  _flow_metadata:
    flow_kind: prd
    task_pipeline:
      mode: blocking
""")
    plan = tmp_path / "task_map.json"
    plan.write_text(json.dumps({"tasks": [{"task_id": "a", "validation": {
        "commands": [{"owner": "task_verify"}],
    }}]}))
    assert main(["plan", "inspect-execution", "--config", str(config),
                 "--task-map", str(plan), "--flow-kind", "prd"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["verification"]["task_pipeline_mode"] == "blocking"
    assert report["verification"]["independent_task_verify"] is True
    assert "verify_wiring_unconfirmed" not in report["review_items"]
    assert not (tmp_path / "state").exists()


def test_cli_scoped_flow_metadata_takes_precedence(tmp_path, capsys):
    from zf.cli.main import main

    config = tmp_path / "zf.yaml"
    config.write_text("""project:
  name: multiple-flows
  state_dir: state
workflow:
  _flow_metadata:
    task_pipeline:
      mode: off
  _flow_metadata_by_kind:
    prd:
      flow_kind: prd
      task_pipeline:
        mode: blocking
    issue:
      flow_kind: issue
      task_pipeline:
        mode: off
""")
    plan = tmp_path / "task_map.json"
    plan.write_text('{"tasks": []}')
    for kind, expected in (("prd", True), ("issue", False)):
        assert main(["plan", "inspect-execution", "--config", str(config),
                     "--task-map", str(plan), "--flow-kind", kind]) == 0
        report = json.loads(capsys.readouterr().out)
        assert report["verification"]["independent_task_verify"] is expected
    assert not (tmp_path / "state").exists()


def test_blocking_pipeline_previews_baseline_audit_without_waiving_its_browser():
    from zf.runtime.plan_execution_review import review_execution

    def criterion(name):
        return {"id": name, "statement": name, "verification_owner": "candidate_verify",
                "verification_command_ids": [name]}

    def probe(name):
        return {"id": name, "command": "run " + name, "owner": "candidate_verify"}

    audit = {"task_id": "AUDIT", "execution_mode": "runtime_only", "allowed_paths": [],
             "runtime_only": True, "write_free": True,
             "immutable_baseline": "git:frozen", "acceptance_criteria": [criterion("MODULE"), criterion("BROWSER")],
             "validation": {"commands": [probe("MODULE"), probe("BROWSER")]}}
    def projection(task):
        report = review_execution({"tasks": [task]}, ports={}, policy={},
                                  metadata={"task_pipeline": {"mode": "blocking"}})
        return report["verification"]["task_requirements"][0]["initial_readonly_verify"]

    before = projection(audit)
    assert before["verification_owner"] == "candidate_verify"
    assert before["mandatory_acceptance_ids"] == before["command_ids"] == ["MODULE", "BROWSER"]
    assert before["declared_baseline"] == "git:frozen"
    assert "verdict" not in before
    # A genuine baseline browser audit stays locally required.
    browser_audit = {**audit, "acceptance_criteria": [criterion("BROWSER")],
                     "validation": {"commands": [probe("BROWSER")]}}
    assert projection(browser_audit)["command_ids"] == ["BROWSER"]


def test_review_reports_exact_candidate_host_command_mismatches_without_a_verdict():
    cfg = ZfConfig()
    cfg.runtime.host_verification.enabled = True
    cfg.runtime.host_verification.commands = ["node unit.cjs", "npm run build && node browser.cjs"]
    plan = {"tasks": [{"task_id": "audit", "validation": {"commands": [
        {"id": "unit", "command": "node unit.cjs", "owner": "candidate_verify"},
        {"id": "browser", "command": "node browser.cjs", "owner": "candidate_verify"},
        {"id": "local", "command": "node dev.cjs", "owner": "impl_self_check"},
    ]}}]}
    review = review_execution(plan, ports={}, policy=execution_policy(cfg), metadata={})
    assert review["verification"]["candidate_commands_outside_host_registry"] == [
        {"task_id": "audit", "command_id": "browser", "command": "node browser.cjs"}]
    assert "candidate_commands_outside_host_registry" in review["review_items"]
    cfg.runtime.host_verification.enabled = False
    disabled = review_execution(plan, ports={}, policy=execution_policy(cfg), metadata={})
    assert "candidate_commands_outside_host_registry" not in disabled["review_items"]
    assert "verdict" not in review
