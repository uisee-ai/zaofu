"""A revised plan can show CLI activity without admitting the draft or inventing a heartbeat."""

import json
from types import SimpleNamespace

import pytest

from tests.test_result_submit import _plan_candidate, _running_plan_candidate_operation
from zf.cli import result as cli
from zf.core.events import EventLog
from zf.runtime.artifact_input_index import load_attempt_source_manifest
from zf.runtime.worker_load_receipt import matches_worker_load, record_worker_cli_load


@pytest.mark.parametrize("fault", ["", "wrong_role", "no_receipt", "stale_dispatch", "wrong_operation",
                                   "other_run", "wrong_source", "invalid_credential"])
def test_plan_cli_counts_each_authenticated_draft_once(tmp_path, monkeypatch, fault):
    runtime, prepared, service, token = _running_plan_candidate_operation(tmp_path, extra_payload={"task_id": "T1"})
    if fault == "invalid_credential":
        token = "not-issued"
    state = runtime.state_dir
    op_id, attempt = prepared.operation_id, "attempt-plan-candidate"
    manifest = load_attempt_source_manifest(state, attempt)
    if fault == "other_run":
        manifest["workflow_run_id"] = "other"
    if fault == "stale_dispatch":
        manifest["dispatch_id"] = "previous"
    if fault == "wrong_source":
        manifest["sources"] = [{"source_id": "stale"}]
    if fault != "no_receipt":
        record_worker_cli_load(state, runtime.event_log, manifest,
                               {"actor": "planner", "operation_id": "old" if fault == "wrong_operation" else op_id},
                               _plan_candidate)
    context = SimpleNamespace(state_dir=state, config=None)
    monkeypatch.setattr(cli, "resolve_project_context", lambda **_: context)
    monkeypatch.setattr(cli, "event_log_from_project", lambda *a, **kw: runtime.event_log)
    role = "other" if fault == "wrong_role" else "planner"
    monkeypatch.setattr(cli, "credential_from_environment", lambda: (role, token))
    monkeypatch.chdir(runtime.project_root)
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(
        buffer=SimpleNamespace(read=lambda: json.dumps(draft).encode()),
    ))
    args = SimpleNamespace(state_dir=state, operation=op_id, stdin=True, result_file=None, scratch=False,
                           submit=False, summary=True)
    draft = _plan_candidate()
    ac = draft["task_map"]["tasks"][0]["acceptance_criteria"][0]
    commands = ac.pop("verification_command_ids")
    assert cli._run_validate(args) == 1
    assert cli._run_validate(args) == 1
    ac["verification_command_ids"] = commands
    assert cli._run_validate(args) == (1 if fault in {"wrong_role", "invalid_credential"} else 0)
    ac.pop("verification_command_ids")
    assert cli._run_validate(args) == 1
    events = EventLog(state / "events.jsonl").read_all()
    assert not any(e.type in {"worker.heartbeat", "workflow.call.result.admitted"} for e in events)
    activity = [e for e in events if e.type == "worker.runtime.observed" and e.payload.get("validation_digest")]
    assert len(activity) == (0 if fault else 2)
    assert len({e.payload["validation_digest"] for e in activity}) == len(activity)
    for e in activity:
        assert matches_worker_load(e, run="run-plan-candidate", task="T1", operation=op_id,
                                   dispatch=attempt, actor="planner", attempt=attempt)
    if not fault:
        service.authorize_running_operation(op_id, role_instance=role, credential=token)
