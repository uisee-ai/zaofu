"""Plan admission must honor each Candidate Reader's actual container handoff."""

import pytest

from tests.test_plan_candidate_preflight import _PlanSynthHarness, _product_acceptance_spec, _source_index, _task_map
from zf.core.config.schema import FanoutAggregateConfig, WorkflowStageConfig
from zf.runtime.plan_candidate_preflight import evaluate_plan_candidate_preflight, plan_candidate_writer_policy


BROWSER = "node qa/screen.cjs"
LOCAL = "pytest -q tests/test_command.py"


def _plan(tmp_path):
    task_map = _task_map()
    task = task_map["tasks"][0]
    task["verification_read_paths"] = ["qa/screen.cjs"]
    task["validation"]["commands"].append({
        "id": "screen", "command": BROWSER, "owner": "candidate_verify", "tier": "e2e",
        "acceptance_ids": ["AC-2"],
    })
    task["acceptance_criteria"].append({
        "id": "AC-2", "statement": "The screen renders.", "mandatory": True,
        "verification_owner": "candidate_verify", "verification_tier": "e2e",
        "verification_command_ids": ["screen"],
    })
    report = {"task_map": task_map, "source_index": _source_index(), "plan_md": "# Plan"}
    harness = _PlanSynthHarness(tmp_path, [{"child_id": "planner", "report": report}])
    harness.config.workflow.stages.append(WorkflowStageConfig(
        id="issue-verify", trigger="candidate.ready", topology="fanout_reader", roles=["plan-critic"],
        aggregate=FanoutAggregateConfig(child_success_event="verify.child.completed", success_event="test.passed"),
    ))
    host = harness.config.runtime.host_verification
    host.enabled = True
    host.commands = [BROWSER]
    harness.config.runtime.execution_preflight.container_commands = [BROWSER]
    return harness


def _preflight(harness, **trigger):
    return evaluate_plan_candidate_preflight(
        state_dir=harness.state_dir, project_root=harness.project_root, reports=harness.reports,
        manifest={"stage_id": "issue-triage", "trigger_payload": {"flow_kind": "issue", "issue_ref": "docs/issue.md", **trigger}},
        metadata={"flow_kind": "issue"},
        writer_policy=plan_candidate_writer_policy(harness.config),
    )


def test_incomplete_container_handoff_fails_before_plan_critic_dispatch(tmp_path):
    harness = _plan(tmp_path)
    harness._dispatch_fanout_synth("fanout-plan", {
        "fanout_id": "fanout-plan", "trace_id": "run", "stage_id": "issue-triage",
        "trigger_event_id": "evt-input", "trigger_payload": {"flow_kind": "issue", "issue_ref": "docs/issue.md"},
        "aggregate_config": {"success_event": "task_map.ready", "synth_role": "plan-critic"},
        "children": [],
    }, "wait_for_all", "plan-critic")
    assert not harness.critic_dispatch_attempted
    assert harness.finalized.payload["failure_class"] == "plan_candidate_preflight"
    findings = harness.finalized.payload["report"]["findings"]
    assert [f["code"] for f in findings] == ["candidate_container_coverage_incomplete"]
    assert all(word in findings[0]["message"] for word in ("TASK-1", "test-command", "screen", "host_verification"))


@pytest.mark.parametrize("mode", ["complete", "no_route", "other_container", "no_candidate"])
def test_only_a_required_container_handoff_needs_complete_coverage(tmp_path, mode):
    harness = _plan(tmp_path)
    runtime = harness.config.runtime
    if mode == "complete":
        runtime.host_verification.commands.extend([LOCAL, "unused command"])
    elif mode == "no_route":
        runtime.execution_preflight.container_commands = []
    elif mode == "other_container":
        runtime.host_verification.commands.append("unused command")
        runtime.execution_preflight.container_commands = ["unused command"]
    elif mode == "no_candidate":
        harness.config.workflow.stages.pop()
    report = _preflight(harness)
    assert report["status"] == "passed", report["errors"]


@pytest.mark.parametrize("shared", [True, False])
def test_container_coverage_is_bound_per_reader_after_task_promotion(tmp_path, shared):
    harness = _plan(tmp_path)
    plan = harness.reports[0]["report"]
    local = {"task_id": "TASK-1", "acceptance_id": "AC-1"}
    browser = {"task_id": "TASK-1", "acceptance_id": "AC-2"}
    readers = [
        {"role_instance": "local-review", "journey_ids": [], "acceptance": [local]},
        {"role_instance": "browser-review", "journey_ids": ["journey-cli"],
         "acceptance": [browser, local] if shared else [browser]},
    ]
    plan["plan_ports"] = [{"logical_name": "product_acceptance_spec",
                           "body": {**_product_acceptance_spec(), "candidate_reader_assignments": readers}}]
    result = _preflight(harness)
    if not shared:
        assert result["status"] == "passed", result["errors"]
        return
    assert [e["code"] for e in result["errors"]] == ["candidate_container_coverage_incomplete"]
    assert "browser-review" in result["errors"][0]["message"]
    assert "local-review" not in result["errors"][0]["message"]


def test_exact_host_coverage_excludes_human_and_unbound_impl_commands(tmp_path):
    harness = _plan(tmp_path)
    task = harness.reports[0]["report"]["task_map"]["tasks"][0]
    commands = task["validation"]["commands"]
    task["acceptance_criteria"][1]["verification_command_ids"].append("manual")
    commands.extend([
        {"id": "manual", "command": "echo inspect", "owner": "human", "tier": "runtime",
         "acceptance_ids": ["AC-2"]},
        {"id": "fast", "command": "echo quick", "owner": "impl_self_check", "tier": "static"},
    ])
    commands[1]["command"] = f"  {BROWSER}  "
    harness.config.runtime.host_verification.commands.append(LOCAL)
    result = _preflight(harness)
    assert result["status"] == "passed", result["errors"]
    commands[0]["command"] += " -v"
    result = _preflight(harness)
    assert [e["code"] for e in result["errors"]] == ["candidate_container_coverage_incomplete"]
    assert "test-command" in result["errors"][0]["message"]


@pytest.mark.parametrize("tampered", [True, False])
def test_legacy_plan_submission_uses_digest_bound_route(tmp_path, tampered):
    from zf.runtime.call_result_envelope import write_immutable_json_sidecar

    harness = _plan(tmp_path)
    policy = plan_candidate_writer_policy(harness.config)
    policy["execution"].pop("container_commands")
    descriptor = write_immutable_json_sidecar(
        harness.state_dir,
        {"schema_version": "effective-config-snapshot.v1",
         "config": {"runtime": {"execution_preflight": {"container_commands": [BROWSER]}}}},
        root="fixtures/config", kind="effective_config_snapshot",
        schema_version="effective-config-snapshot.v1", created_by="test",
    )
    result = evaluate_plan_candidate_preflight(
        state_dir=harness.state_dir, project_root=harness.project_root, reports=harness.reports,
        manifest={"trigger_payload": {
            "flow_kind": "issue", "issue_ref": "docs/issue.md", "effective_config_ref": descriptor,
            "effective_config_digest": "a" * 64 if tampered else descriptor["sha256"],
        }},
        metadata={"flow_kind": "issue"}, writer_policy=policy,
    )
    expected = "candidate_container_scope_invalid" if tampered else "candidate_container_coverage_incomplete"
    assert [e["code"] for e in result["errors"]] == [expected]


def test_planner_can_see_container_only_commands_before_authoring(tmp_path):
    from zf.runtime.plan_execution_review import planning_execution_context

    harness = _plan(tmp_path)
    briefing = "\n".join(planning_execution_context(harness.config, flow_kind="issue"))
    assert '"container_commands": [' in briefing and BROWSER in briefing
    assert "entire frozen command set" in briefing
    assert '"authorizes_execution": false' in briefing


def test_malformed_reader_assignments_keep_the_spec_diagnostic(tmp_path):
    harness = _plan(tmp_path)
    harness.reports[0]["report"]["plan_ports"] = [{
        "logical_name": "product_acceptance_spec",
        "body": {**_product_acceptance_spec(), "candidate_reader_assignments": [{"acceptance": "AC-2"}]},
    }]
    result = _preflight(harness)
    assert [e["code"] for e in result["errors"]] == ["product_acceptance_spec_invalid"]


def test_legacy_request_without_an_explicit_route_cannot_activate_the_guard(tmp_path):
    harness = _plan(tmp_path)
    policy = plan_candidate_writer_policy(harness.config)
    policy["execution"].pop("container_commands")
    result = evaluate_plan_candidate_preflight(
        state_dir=harness.state_dir, project_root=harness.project_root, reports=harness.reports,
        manifest={"trigger_payload": {
            "flow_kind": "issue", "issue_ref": "docs/issue.md", "container_commands": [BROWSER],
        }},
        metadata={"flow_kind": "issue"}, writer_policy=policy,
    )
    assert result["status"] == "passed", result["errors"]


def test_independent_preview_owner_is_reviewed_before_the_container_exits(tmp_path):
    harness = _plan(tmp_path)
    harness.config.runtime.host_verification.commands.append(LOCAL)
    spec = _product_acceptance_spec()
    entry = spec["entrypoints"][0]
    url = "http://127.0.0.1:34011/app"
    entry.update(browser_url=url, execution_policy="The frozen probe owns a short-lived preview.")
    spec["independent_checks"] = {"entrypoint_id": entry["entrypoint_id"], "browser_url": url}
    harness.reports[0]["report"]["plan_ports"] = [{"logical_name": "product_acceptance_spec", "body": spec}]
    result = _preflight(harness)
    assert result["status"] == "passed", result["errors"]
    assert [row["code"] for row in result["warnings"]] == ["independent_preview_owner_unconfirmed"]
    assert "after the container exits" in result["warnings"][0]["message"]
    entry["start_owner"] = "external_qa_or_protected_kernel_script"
    assert not _preflight(harness).get("warnings")
    del entry["start_owner"]
    harness.config.runtime.execution_preflight.container_commands.clear()
    assert not _preflight(harness).get("warnings")


def test_browser_journey_without_a_configured_reader_or_host_warns_before_approval(tmp_path):
    harness = _plan(tmp_path)
    runtime = harness.config.runtime
    runtime.host_verification.enabled = False
    runtime.execution_preflight.container_commands.clear()
    assert not _preflight(harness).get("warnings")
    spec = _product_acceptance_spec()
    entry = spec["entrypoints"][0]
    spec["independent_checks"] = {
        "entrypoint_id": entry["entrypoint_id"], "browser_url": "http://127.0.0.1:19748/attention",
    }
    harness.reports[0]["report"]["plan_ports"] = [{"logical_name": "product_acceptance_spec", "body": spec}]
    result = _preflight(harness)
    assert result["status"] == "passed", result["errors"]
    warning, = result["warnings"]
    assert warning["code"] == "browser_execution_unconfirmed"
    assert "doctor execution" in warning["message"]
    runtime.reader_browser.enabled = True
    assert not _preflight(harness).get("warnings")
