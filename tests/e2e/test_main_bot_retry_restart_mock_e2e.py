"""Main Agent retry through the real route, restarted kernel, Git checkout and local command."""

import json
import multiprocessing
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.e2e.test_replan_checkpoint_closure_mock_e2e import (
    RUN, _RecordingTransport, _admit, _check_result, _dispatches, _map, _runtime, _submit,
)
from tests.test_main_bot_recovery import AUTH, URL, confirm, isolated, view  # noqa: F401
from tests.test_main_bot_review import git
from zf.core.events import ZfEvent
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.workflow_operation import reduce_workflow_operations
from zf.runtime.workflow_origin import build_workflow_origin_binding
from zf.web.server import create_app

pytestmark = pytest.mark.mock_e2e


def _resume(state, config):
    kernel = Orchestrator(state, config, _RecordingTransport(), project_root=state.parent)
    kernel.run_once()
    kernel.run_once(events=[])
    impl, verify, retry = [e for e in _dispatches(kernel) if e.task_id == "TASK-1"]
    assert retry.payload["task_pipeline_stage"] == "verify"
    assert retry.payload["operation_generation"] == verify.payload["operation_generation"] + 1
    target = verify.payload["target_commit"]
    assert retry.payload["target_commit"] == git(Path(retry.payload["workdir"]), "rev-parse", "HEAD") == target
    result = _check_result(kernel, retry)
    report = json.loads((state / result["evidence_refs"][0]).read_text())
    assert [c["command"] for c in report["commands"]] == ["test -f slice-1.txt"]
    assert report["exit_code"] == 0 and report["target_commit"] == target
    passed = _submit(kernel, retry, result)
    assert passed.type == "task.pipeline.verify.completed"
    assert kernel.task_store.get(impl.task_id).status == "done"


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="Workspace process fencing requires Linux procfs")
def test_retry_runs_one_fresh_verifier_on_the_accepted_commit_after_restart(tmp_path):
    kernel = _runtime(tmp_path)
    state, config = kernel.state_dir, kernel.config
    kernel.event_writer.append(ZfEvent(type="workflow.invoke.accepted", origin="kernel", payload={
        "workflow_run_id": RUN, "request_id": "req", "request_revision": 1,
        "origin_binding": build_workflow_origin_binding(
            source="workflow-submit", project_id="default", conversation_id="kanban-agent:default", thread_key="orders",
        ),
    }))
    body = _map()
    task = body["tasks"][0]
    task["acceptance_criteria"].pop()
    task["validation"]["commands"].pop()
    command = task["validation"]["commands"][0]
    command.update(owner="task_verify", reusable=False)
    _admit(kernel, body, "g1")
    impl, = _dispatches(kernel)
    cwd = Path(impl.payload["workdir"])
    (cwd / "slice-1.txt").write_text("retained implementation\n")
    git(cwd, "add", "--", "slice-1.txt")
    assert git(cwd, "diff", "--cached", "--name-only") == "slice-1.txt"
    git(cwd, "commit", "-qm", "feat: retain first slice", "--", "slice-1.txt")
    target = git(cwd, "rev-parse", "HEAD")
    _submit(kernel, impl, _check_result(kernel, impl))
    _, verify = _dispatches(kernel)
    assert verify.payload["target_commit"] == target
    with pytest.raises(FileNotFoundError):
        subprocess.run([str(tmp_path / "missing-runner")], cwd=verify.payload["workdir"], check=True)
    failure = _submit(kernel, verify, {
        "schema_version": "verification-result.v1", "execution_status": "failed",
        "verification_owner": verify.payload["verification_owner"],
        "verification_tier": verify.payload["verification_tier"],
        "verdict": "abstained", "target_commit": target, "summary": "verification runner missing",
        "requirement_results": [], "evidence_refs": [],
    })
    assert failure.type == "task.pipeline.verify.failed"
    kernel.run_once(events=[])
    evidence = state / failure.payload["control_result_ref"]["ref"]
    previous = evidence.read_bytes()
    with TestClient(create_app(state, config=config, project_root=tmp_path)) as web:
        workers = view(web)["workers"]
        assert any("retry" in worker for worker in workers), workers
        retry, = [worker["retry"] for worker in workers if "retry" in worker]
        assert retry["next_stage"] == "verify" and retry["target_commit"] == target
        requested = web.post(URL + "/retry", headers=AUTH, json=confirm(retry)).json()
        assert requested["status"] == "requested", requested
    process = multiprocessing.get_context("spawn").Process(target=_resume, args=(state, config))
    process.start()
    process.join(timeout=90)
    if process.is_alive():
        process.terminate()
        process.join()
        pytest.fail("Timed out waiting for the restarted verifier")
    assert process.exitcode == 0
    replay = Orchestrator(state, config, _RecordingTransport(), project_root=tmp_path)
    receipt, = replay.event_log.query(type="workflow.operation.superseded")
    assert receipt.id == requested["event_id"]
    passed, = replay.event_log.query(type="task.pipeline.verify.completed")
    attempts = [e for e in _dispatches(replay) if e.task_id == impl.task_id]
    assert [e.payload["task_pipeline_stage"] for e in attempts] == ["impl", "verify", "verify"]
    new = attempts[-1]
    replay.run_once(events=[receipt, passed])
    replay.run_once(events=[])
    assert [e.id for e in _dispatches(replay) if e.task_id == impl.task_id] == [e.id for e in attempts]
    ops = reduce_workflow_operations(replay.event_log.read_all())
    assert [ops[e.payload["operation_id"]]["status"] for e in attempts] == ["settled", "superseded", "settled"]
    assert evidence.read_bytes() == previous
    with TestClient(create_app(state, config=config, project_root=tmp_path)) as web:
        now = view(web)["workers"]
        assert any(row["operation_id"] == new.payload["operation_id"] and row["verdict"] == "passed" for row in now)
        duplicate = web.post(URL + "/retry", headers=AUTH, json=confirm(retry)).json()
        assert duplicate["status"] == "already_requested" and duplicate["event_id"] == receipt.id
