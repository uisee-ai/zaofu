"""An idle resident planner can read its exact prior checkout without a reset."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_role_lifecycle_runtime import _runtime
from zf.core.events import ZfEvent
from zf.runtime.environment_usage import EnvironmentResourceBusy, environment_in_use, environment_mutation
from zf.runtime.workdirs import WorkdirManager


@pytest.mark.parametrize("fault", [
    "", "dirty", "untracked", "index", "moved", "attached", "different_role", "different_run",
    "different_stage", "prior_commit", "no_result", "unsettled", "foreign_event", "other_call",
    "expired_metadata", "unowned", "unknown_cwd", "provider_busy", "turn", "exclusive", "setup",
    "untrusted", "resource_busy", "timeout", "foreign_result", "foreign_settlement", "wrong_request", "busy_task",
])
def test_resident_reader_pin_preserves_workspace_and_lifecycle(tmp_path, monkeypatch, fault):
    runtime, role, transport = _runtime(tmp_path)
    role.name = role.instance_id = "orchestrator"
    role.lifecycle = replace(role.lifecycle, mode="resident")
    role.role_kind = "reader"
    workdirs = runtime.config.runtime.workdirs
    workdirs.enabled = True
    workdirs.mode = "worktree"
    workdirs.reader_checkout_mode = "auto"
    workdirs.provision_paths = []
    manager = WorkdirManager(state_dir=runtime.state_dir, project_root=tmp_path, config=runtime.config)
    git = manager._git
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.org")
    (tmp_path / "file").write_text("base")
    git(tmp_path, "add", "file")
    git(tmp_path, "commit", "-qm", "base")
    target = "refs/heads/candidate/test"
    git(tmp_path, "update-ref", target, "HEAD")
    git(tmp_path, "commit", "--allow-empty", "-qm", "next")
    pinned = manager.pin_reader_target(role, target)
    plan = manager.plan(role)
    path = Path(plan.project_path)
    meta = path.parent / "meta.json"
    transport.alive.add(role.instance_id)
    transport.lifecycle_snapshot = lambda name: SimpleNamespace(
        alive=True, role_name=name, current_path="" if fault == "unknown_cwd" else str(path))
    monkeypatch.setattr(runtime, "_active_provider_turn", lambda _: fault == "turn")
    context = SimpleNamespace(stage_id="plan", trace_id="run", fanout_id="next")
    child = SimpleNamespace(child_id="planner", payload={"untrusted_source": fault == "untrusted"})
    prior = dict(role_instance=role.instance_id, workflow_run_id="run", operation_id="last",
                 active_attempt_id="previous", operation_type="fanout_reader_child",
                 parent_stage_id="plan", request_hash="hash")
    sent = dict(prior, fanout_id="first", run_id="previous", child_id="planner", stage_id="plan",
                target_ref=target, target_commit=pinned, attempt_id="previous")
    if fault in {"different_role", "different_run", "different_stage", "prior_commit"}:
        sent[{"different_role": "role_instance", "different_run": "workflow_run_id",
              "different_stage": "stage_id", "prior_commit": "target_commit"}[fault]] = "elsewhere"

    def record(kind, payload, origin="kernel"):
        runtime.event_writer.append(ZfEvent(type=kind, payload=payload, origin=origin))

    record("workflow.operation.requested", prior)
    record("fanout.child.dispatched", sent, "external" if fault == "foreign_event" else "kernel")
    if fault != "no_result":
        record("workflow.call.result.admitted", sent, "external" if fault == "foreign_result" else "kernel")
    if fault != "unsettled":
        record("workflow.operation.settled", prior, "external" if fault == "foreign_settlement" else "kernel")
    record("fanout.child.completed", sent)
    if fault == "other_call":
        record("workflow.operation.requested", dict(prior, operation_id="other"))
    if fault == "provider_busy":
        runtime._last_worker_state[role.instance_id] = "busy"
    if fault == "busy_task":
        monkeypatch.setattr(runtime, "_active_task_for_instance", lambda _: SimpleNamespace(id="live"))
    if fault == "wrong_request":
        record("workflow.call.result.admitted", dict(sent, request_hash="other"))
    if fault in {"dirty", "index", "untracked"}:
        (path / ("new" if fault == "untracked" else "file")).write_text("work")
        if fault == "index":
            git(path, "add", "file")
    if fault == "moved":
        git(tmp_path, "update-ref", target, "HEAD")
        # Keep the new target distinct from the primary zero-checkout baseline.
        git(tmp_path, "commit", "--allow-empty", "-qm", "third")
    if fault == "attached":
        git(path, "checkout", "-qb", "other")
    if fault == "expired_metadata":
        meta.write_text("{}")
    if fault == "unowned":
        (path.parent / ".zf-workdir-owner.json").unlink()
    if fault == "setup":
        workdirs.required_paths = ["missing"]
    if fault in {"resource_busy", "timeout"}:
        def blocked(*args, **kwargs):
            if fault == "resource_busy":
                raise EnvironmentResourceBusy("exclusive environment operation")
            raise TimeoutError("installer timed out")
        monkeypatch.setattr(WorkdirManager, "pin_reader_target", blocked)
    def snapshot():
        return (meta.read_bytes(), meta.stat().st_mtime_ns, git(path, "status", "--porcelain"),
                git(path, "rev-parse", "HEAD"), (path / "file").read_bytes())
    before = snapshot()
    with (environment_mutation if fault == "exclusive" else environment_in_use)(path):
        result = runtime._pin_reader_target_or_reject(
            role=role, target_ref=target, context=context, child=child, run_id="next", causation_id="retry")
    assert result is (not fault)
    assert child.payload.get("target_commit") == (None if fault else pinned)
    assert snapshot() == before
    assert not transport.terminated
    events = runtime.event_log.read_all()
    waits = [e.payload["reason"] for e in events if e.type == "fanout.child.dispatch_deferred"]
    failures = [e.payload["failure_class"] for e in events if e.type == "fanout.child.failed"]
    assert waits == (["reader_environment_busy"] if fault and fault != "timeout" else [])
    assert failures == (["reader_pin_timeout"] if fault == "timeout" else [])
