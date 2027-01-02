"""Trace verified Plan coverage gaps from result validation to the operator's hold."""

import json
from types import SimpleNamespace

import pytest

from tests.test_plan_candidate_preflight import _product_acceptance_spec
from tests.test_result_submit import _plan_candidate, _running_plan_candidate_operation
from tests.test_workflow_owner_wait import event, start
from zf.cli import result as cli
from zf.core.events import EventLog
from zf.runtime.artifact_input_index import load_attempt_source_manifest
from zf.runtime.fanout_failure_findings import fanout_failure_context
from zf.runtime.reader_aggregate_publication import publication_payload
from zf.runtime.worker_load_receipt import record_worker_cli_load
from zf.runtime.workflow_activity import project_workflow_activity
from zf.runtime.workflow_owner_wait import owner_waits
from zf.web.projections import read_model

CODE = "candidate_container_coverage_incomplete"
GAPS = ["VIEW/view", "VIEW/compose", "VIEW/health", "HANDOVER/filter", "HANDOVER/timing", "VIEW/regression"]
KEY = "candidate_container_coverage"
COVERAGE = [{"reader": "verify-lane-0", "missing_checks": GAPS}]


def test_authenticated_preflight_records_only_coverage_identifiers(tmp_path, monkeypatch, capsys):
    browser = "node qa/screen.cjs"
    policy = {"frozen_candidate_reader": True, "host_verification_commands": [browser],
              "execution": {"container_commands": [browser]}}
    context = {"schema_version": "plan-candidate-validation-context.v1",
               "manifest": {"fanout_id": "fanout-plan-candidate", "stage_id": "issue-triage",
                            "trigger_payload": {"flow_kind": "issue", "issue_ref": "docs/issues/one.md"}},
               "metadata": {"flow_kind": "issue"}, "writer_policy": policy}
    rt, prepared, _, token = _running_plan_candidate_operation(
        tmp_path, extra_payload={"task_id": "T1", "plan_candidate_validation": context})
    state = rt.state_dir
    manifest = load_attempt_source_manifest(state, "attempt-plan-candidate")
    record_worker_cli_load(state, rt.event_log, manifest, {"actor": "planner", "operation_id": prepared.operation_id},
                           _plan_candidate)
    draft = _plan_candidate()
    task = draft["task_map"]["tasks"][0]
    task["verification_read_paths"] = ["qa/screen.cjs"]
    task["validation"]["commands"].append({
        "id": "screen", "command": browser, "owner": "candidate_verify", "tier": "e2e", "acceptance_ids": ["AC-1"],
    })
    task["acceptance_criteria"][0]["verification_command_ids"].append("screen")
    assignment = {"role_instance": "verify-lane-0", "journey_ids": ["journey-cli"],
                  "acceptance": [{"task_id": "TASK-1", "acceptance_id": "AC-1"}]}
    draft["plan_ports"] = [{"logical_name": "product_acceptance_spec",
                            "body": {**_product_acceptance_spec(), "candidate_reader_assignments": [assignment]}}]
    monkeypatch.setattr(cli, "resolve_project_context", lambda **_: SimpleNamespace(state_dir=state, config=None))
    monkeypatch.setattr(cli, "event_log_from_project", lambda *a, **kw: rt.event_log)
    monkeypatch.setattr(cli, "credential_from_environment", lambda: ("planner", token))
    monkeypatch.chdir(rt.project_root)
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(buffer=SimpleNamespace(read=lambda: json.dumps(draft).encode())))
    args = SimpleNamespace(state_dir=state, operation=prepared.operation_id, stdin=True,
                           result_file=None, scratch=False, submit=False, summary=False)
    assert cli._run_validate(args) == 1
    result = json.loads(capsys.readouterr().out)
    assert [e["code"] for e in result["errors"]] == [CODE], result["errors"]
    row, = [e for e in rt.event_log.read_all() if e.type == "worker.runtime.observed" and e.payload.get("validation_digest")]
    assert row.payload[KEY] == [{"reader": "verify-lane-0", "missing_checks": ["TASK-1/test-command"]}]
    assert browser not in str(row.payload) and "pytest" not in str(row.payload)

    # The Planner submits a typed execution failure with its unfinished ports still attached.
    draft.update(status="failed", execution_status="failed", recommendation="abstain",
                 summary="The assigned checks lack authorization.")
    assert cli._run_validate(args) == 0
    failure = json.loads(capsys.readouterr().out)
    assert failure["schema_version"] == "semantic-result-preflight.v1"
    assert failure["execution_status"] == "failed"
    latest = next(e for e in reversed(rt.event_log.read_all()) if e.payload.get("validation_digest"))
    assert latest.payload.get(KEY) == row.payload[KEY]

    # A subsequent real Plan draft, even an invalid one, supersedes the old diagnostic.
    draft.pop("execution_status")
    draft.update(status="passed", recommendation="approve")
    task["validation"]["commands"] = []
    assert cli._run_validate(args) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["schema_version"] == "plan-candidate-preflight.v1"
    assert CODE not in {error["code"] for error in result["errors"]}
    latest = next(e for e in reversed(rt.event_log.read_all()) if e.payload.get("validation_digest"))
    assert latest.id != row.id and KEY not in latest.payload


def _failed_reader(mutation):
    binding = dict(fanout_id="plan", stage_id="prd-plan", role_instance="planner", child_id="planner",
                   operation_id="operation", task_id="parent", attempt_id="attempt", run_id="attempt")
    terminal = event("fanout.child.failed", "child", **binding, failure_class="reader_execution_failure",
                     semantic_verdict="abstained", control_result_schema="workflow-read-result.v1",
                     report={KEY: COVERAGE, "summary": "unsafe agent text"})
    observed = event("worker.runtime.observed", "load", task="parent", actor="planner", task_id="parent",
                     operation_id="operation", dispatch_id="attempt", attempt_id="attempt", manifest_digest="source",
                     validation_digest="a" * 64, **{KEY: COVERAGE}, worker_load_ref={
                         "ref": "diagnostics/worker-load/run.json", "kind": "worker-load", "sha256": "b" * 64,
                         "schema_version": "worker-load.v1", "created_by": "planner"})
    observed.payload["actor"] = observed.actor
    events = [observed, terminal]
    if mutation == "worker":
        observed.origin = "worker"
    elif mutation == "attempt":
        observed.payload["attempt_id"] = "old"
    elif mutation == "other_run":
        observed.payload["workflow_run_id"] = "unknown"
    elif mutation == "newer":
        newer = event("worker.runtime.observed", "new", task="parent", actor="planner")
        newer.payload.update(observed.payload)
        newer.payload["validation_digest"] = "c" * 64
        newer.payload.pop(KEY)
        events.insert(1, newer)
    elif mutation == "forged":
        events.pop(0)
    elif mutation == "secret":
        observed.payload[KEY] = [{"reader": "verify-lane-0", "missing_checks": ["VIEW/sk-" + "a" * 32]}]
    elif mutation == "late":
        events.reverse()
    child = {**terminal.payload, "status": "failed", "last_event_id": terminal.id}
    manifest = {"stage_id": "prd-plan", "workflow_run_id": "R", "topology": "fanout_reader",
                "pdd_id": "parent", "fanout_id": "plan", "children": [child]}
    owner = SimpleNamespace(event_log=SimpleNamespace(read_all=lambda: events), _fanout_child_payloads=lambda _: [])
    findings, recovery = fanout_failure_context(owner, manifest, failed=True)
    return publication_payload(
        manifest=manifest, artifact_payload={"workflow_run_id": "R"}, final_status="failed",
        publish_event="prd.plan.failed", rebuild_request=None, rebuild_of="", recovery_generation="",
        failure_recovery={**recovery, "failure_kind": "infra"}, failure_findings=findings,
        aggregate_payload={"failed_children": ["planner"]})


@pytest.mark.parametrize("mutation", ["worker", "attempt", "other_run", "newer", "forged", "late", "secret"])
def test_unbound_or_unsafe_coverage_is_not_promoted(mutation):
    assert KEY not in _failed_reader(mutation)


def test_coverage_reaches_inbox_and_studio_without_an_approval(tmp_path):
    payload = _failed_reader("")
    assert payload[KEY] == COVERAGE
    failure = event("prd.plan.failed", "failure", **payload)
    hold = event("human.escalate", "hold", task="parent", actor="orchestrator", origin="", cause="failure",
                 source_event_id="failure", reason="Repair infrastructure")
    events = [start(), failure, hold]
    log = EventLog(tmp_path / "events.jsonl")
    for row in events:
        log.append(row)
    inbox = read_model.operator_inbox(tmp_path)
    assert not inbox["pending"]
    wait, = inbox["workflow_waits"]
    assert [wait] == project_workflow_activity(events, "R")[0]["owner_waits"]
    assert all(item in wait["reason"] for item in ("verify-lane-0", "6", *GAPS))
    assert "runtime.host_verification.commands" in wait["reason"]
    assert "unsafe agent text" not in str(wait) and "actions" not in wait
    failure.payload.pop(KEY)
    assert owner_waits(events)[0]["reason"] == "Repair infrastructure"
