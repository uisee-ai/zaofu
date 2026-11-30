"""Crash a real Git integrator at the ref/receipt boundary, then resume its issued request."""

import multiprocessing
import os
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tests.test_candidate_incremental import _git, _integrate, _setup
from zf.runtime import candidate_incremental
from zf.runtime.candidate_integration_ack import PREPARED, pending_acknowledgement
from zf.runtime.workflow_operation import reduce_workflow_operations


def _interrupt(boundary, repo, state, config, log, writer, base):
    update = candidate_incremental._update_candidate_ref
    append = writer.append
    def stop_at_ref(*args, **kwargs):
        if boundary == "before_ref":
            os._exit(86)
        update(*args, **kwargs)
        if boundary == "after_ref":
            os._exit(86)
    def stop_at_event(event, **kwargs):
        result = append(event, **kwargs)
        if event.type == boundary:
            os._exit(86)
        return result
    with patch.object(candidate_incremental, "_update_candidate_ref", stop_at_ref), patch.object(writer, "append", stop_at_event):
        _integrate(repo, state, config, log, writer, base)


@pytest.mark.parametrize("boundary", ["before_ref", "after_ref", "workflow.operation.settled", "integration.queue.integrated"])
def test_lost_ack_replays_one_real_ref_update(tmp_path, boundary):
    state, config, log, writer, base, _ = _setup(tmp_path)
    child = multiprocessing.get_context("fork").Process(target=_interrupt, args=(boundary, tmp_path, state, config, log, writer, base))
    child.start()
    child.join(15)
    assert child.exitcode == 86
    prepared, = log.query(type=PREPARED)
    args = (log.read_all(), {"TASK-A": prepared.payload}, list(reduce_workflow_operations(log.read_all()).values()))
    assert pending_acknowledgement(*args)["operation_id"] == prepared.payload["operation_id"]
    branch = "refs/heads/candidate/F-11111111"
    advanced = None if boundary == "before_ref" else _git(tmp_path, "rev-parse", branch)
    from zf.core.task.store import TaskStore
    from zf.runtime.task_pipeline_integration import reconcile_task_pipeline_integration
    runtime = SimpleNamespace(state_dir=state, project_root=tmp_path, config=config, event_log=log,
                              event_writer=writer, task_store=TaskStore(state / "kanban.json"))
    context = {**prepared.payload, "dispatch_base_commit": base}
    decision, = reconcile_task_pipeline_integration(runtime, projection={"queues": {}}, generation_contexts={"TASK-A": context},
                operation_rows=args[2], events=args[0])
    assert decision.action == "task_pipeline_integrated"
    first = _integrate(tmp_path, state, config, log, writer, base)
    assert first.status == "integrated"
    assert first.payload["receipt_digest"] == log.query(type="integration.queue.integrated")[0].payload["receipt_digest"]
    actual = _git(tmp_path, "rev-parse", branch)
    assert advanced in (None, actual) and first.payload["candidate_head"] == actual
    assert len(_git(tmp_path, "reflog", "show", "--format=%H", branch).splitlines()) == 1
    for kind in (PREPARED, "workflow.operation.settled", "integration.queue.integrated", "candidate.updated"):
        event, = log.query(type=kind)
        assert event.payload["operation_id"] == prepared.payload["operation_id"]
    assert not pending_acknowledgement(log.read_all(), args[1], list(reduce_workflow_operations(log.read_all()).values()))


def test_prepared_effect_cannot_overwrite_an_unrelated_branch_advance(tmp_path):
    state, config, log, writer, base, _ = _setup(tmp_path)
    child = multiprocessing.get_context("fork").Process(target=_interrupt,
        args=("after_ref", tmp_path, state, config, log, writer, base))
    child.start()
    child.join(15)
    assert child.exitcode == 86
    branch = "refs/heads/candidate/F-11111111"
    head = _git(tmp_path, "rev-parse", branch)
    other = _git(tmp_path, "commit-tree", head + "^{tree}", "-p", head, "-m", "unadmitted change")
    _git(tmp_path, "update-ref", branch, other, head)
    result = _integrate(tmp_path, state, config, log, writer, base)
    assert result.status == "needs_review" and "cas_mismatch" in result.payload["reason"]
    assert _git(tmp_path, "rev-parse", branch) == other and not log.query(type="integration.queue.integrated")
