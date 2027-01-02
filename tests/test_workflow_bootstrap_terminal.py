"""A bootstrap parent receives one run-scoped receipt, including on restart."""

from dataclasses import replace

import pytest

from tests.test_orchestrator_lifecycle_handlers import legacy_config, state_dir, transport
from zf.core.events.model import ZfEvent
from zf.core.state.session import SessionStore
from zf.core.task.schema import Task, TaskContract
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.workflow_anchor import mark_workflow_fanout_anchor
from zf.runtime.workflow_task_lifecycle import WORKFLOW_TASK_TERMINAL_SOURCE


@pytest.fixture
def workflow(state_dir, legacy_config, transport):
    runtime = Orchestrator(state_dir, legacy_config, transport)
    run, parent = "workflow-8becb5fca3a790bc", "PRD-WORKFLOW-8BECB5FCA3A790BC"
    request = {"workflow_run_id": run, "request_id": "REQ-7", "request_revision": 2}
    invoke = runtime.event_writer.emit(
        "workflow.invoke.requested", actor="zf-cli", task_id=parent, correlation_id=run,
        payload={**request, "workflow_input_manifest_ref": "artifacts/input.json"},
    )
    root = runtime._bootstrap_invoke_task(invoke, invoke.payload, parent)
    assert root is not None
    runtime.task_store.add(Task(id="PULSE-ATTENTION", contract=TaskContract(feature_id="F-7")))
    runtime.task_store.add(mark_workflow_fanout_anchor(Task(id="OTHER"), workflow_run_id="other"))
    accepted = ZfEvent(
        type="workflow.invoke.accepted", actor="zf-cli", origin="kernel", task_id=parent,
        correlation_id=run, causation_id=invoke.id,
        payload={**request, "task_id": parent, "topology": "fanout_reader"},
    )
    goal = ZfEvent(
        type="run.goal.completed", actor="zf-cli", origin="kernel", correlation_id=run,
        payload={"workflow_run_id": run, "run_id": run, "request_revision": 2,
                 "pdd_id": "PDD-7", "feature_id": "F-7", "completed_task_ids": ["PULSE-ATTENTION"],
                 "evidence_refs": ["artifact:claim"]},
    )
    return runtime, accepted, goal


def _assert_receipt(runtime, goal, parent):
    task = runtime.task_store.get(parent)
    assert task.status == "done"
    rows = [e for e in runtime.event_log.read_all() if e.task_id == parent]
    move, = [e for e in rows if e.type == "task.status_changed" and e.payload["to"] == "done"]
    proof, = [e for e in rows if e.type == "task.done.evidence"]
    assert task.completed_at == goal.ts
    assert move.causation_id == goal.id
    assert proof.causation_id == move.id
    for row in move, proof:
        assert row.origin == "kernel"
        assert row.payload["source"] == WORKFLOW_TASK_TERMINAL_SOURCE
        assert row.payload["trigger_event_id"] == goal.id
        assert row.payload["trigger_event"] == goal.type
        assert row.payload["workflow_run_id"] == row.correlation_id == goal.payload["workflow_run_id"]
    assert proof.payload["evidence_refs"] == [goal.id, "artifact:claim"]
    assert runtime.task_store.get("OTHER").status == "backlog"


def test_distinct_bootstrap_and_run_ids_settle_on_live_and_replayed_goal(workflow):
    runtime, accepted, goal = workflow
    runtime.event_writer.append(accepted)
    runtime.event_writer.append(goal)
    runtime.run_once(events=[goal])
    _assert_receipt(runtime, goal, accepted.task_id)
    assert runtime.task_store.get("PULSE-ATTENTION").status == "done"
    runtime.run_once(events=[goal])
    runtime._settle_candidate_tasks_done(goal)
    _assert_receipt(runtime, goal, accepted.task_id)


@pytest.mark.parametrize("fault", ["conflict", "missing", "worker", "stale", "request", "foreign", "late"])
def test_unsafe_goal_never_closes_anchor_via_generic_move(workflow, fault):
    runtime, accepted, goal = workflow
    if fault == "conflict":
        runtime.event_writer.append(replace(accepted, id="other", task_id="OTHER",
                                            payload={**accepted.payload, "task_id": "OTHER"}))
    elif fault == "worker":
        accepted.origin = "worker"
    elif fault == "stale":
        goal.payload["request_revision"] = 1
    elif fault == "request":
        accepted.payload["request_id"] = "OLD"
    elif fault == "foreign":
        goal.payload["pdd_id"] = "OTHER"
    if fault not in {"missing", "late"}:
        runtime.event_writer.append(accepted)
    runtime.event_writer.append(goal)
    if fault == "late":
        runtime.event_writer.append(accepted)
    runtime.run_once(events=[goal])
    assert runtime.task_store.get("OTHER").status == "backlog"
    if fault == "foreign":
        _assert_receipt(runtime, goal, accepted.task_id)
    else:
        assert runtime.task_store.get(accepted.task_id).status == "backlog"
        assert not any(e.task_id == accepted.task_id and e.type in {"task.status_changed", "task.done.evidence"}
                       for e in runtime.event_log.read_all())


def test_restart_finishes_only_interrupted_bootstrap_receipt(workflow, monkeypatch, state_dir, legacy_config, transport):
    runtime, accepted, goal = workflow
    runtime.event_writer.append(accepted)
    runtime.event_writer.append(goal)
    append = runtime.event_writer.append

    class Interrupted(BaseException):
        pass

    def interrupt(event, **kwargs):
        if event.type == "task.done.evidence" and event.task_id == accepted.task_id:
            raise Interrupted
        return append(event, **kwargs)

    monkeypatch.setattr(runtime.event_writer, "append", interrupt)
    with pytest.raises(Interrupted):
        runtime.run_once(events=[goal])
    assert runtime.task_store.get(accepted.task_id).status == "backlog"
    SessionStore(state_dir / "session.yaml").update(latest_event_offset=runtime.event_log.current_offset())
    for _ in range(2):
        restarted = Orchestrator(state_dir, legacy_config, transport)
        restarted.run_once(events=[])
        _assert_receipt(restarted, goal, accepted.task_id)
    assert not any(e.type in {"ship.completed", "run.delivery.requested", "fanout.child.dispatched"}
                   for e in runtime.event_log.read_all())


def test_graph_matches_bootstrap_receipt_to_current_request_only(workflow):
    from tests.test_sdlc_graph import sources
    from zf.runtime.sdlc_graph import build_sdlc_graph

    runtime, accepted, goal = workflow
    goal.payload["task_map_generation"] = "G2"
    runtime.event_writer.append(accepted)
    runtime.event_writer.append(goal)
    runtime.run_once(events=[goal])
    events = runtime.event_log.read_all()
    proof, = [e for e in events if e.type == "task.done.evidence" and e.task_id == accepted.task_id]
    for revision, expected in [(1, []), (2, [goal.id, proof.id])]:
        source = sources(
            tasks={accepted.task_id: runtime.task_store.get(accepted.task_id)},
            versions=[{"body": {}, "task_map_generation": "G2"}],
            events=list(enumerate(events, 1)),
        )
        source["scope"].update(run_id=accepted.correlation_id, request_id="REQ-7", revision=revision)
        graph = build_sdlc_graph(source)
        parent = next(n for n in graph["nodes"] if n["id"] == f"task:{accepted.task_id}")
        assert parent["data"]["accepted_event_ids"] == expected
        assert parent["status"] == ("done" if expected else "evidence_missing")


def test_release_observer_accepts_parent_receipt_written_by_runtime(state_dir, legacy_config, transport, tmp_path):
    from tests.e2e.observe_delivery import audit
    from tests.e2e.test_observe_delivery import _events
    from tests.test_ship import _git, _init_repo

    # Keep the release gate and tree check intact. Discard both synthetic
    # parent events so only the runtime can produce the required chain.
    project = tmp_path / "delivery"
    project.mkdir()
    commit = _init_repo(project)
    _git(project, "branch", "dev")
    events = _events("fanout_reader")[:-2]
    accepted, goal = events[0], events[-1]
    runtime = Orchestrator(state_dir, legacy_config, transport)
    runtime.task_store.add(mark_workflow_fanout_anchor(
        Task(id=accepted.task_id), workflow_run_id=goal.payload["workflow_run_id"],
    ))
    for row in events:
        for key in ("source_commit", "target_commit", "final_commit", "candidate_head_commit", "verified_target_commit"):
            if key in row.payload:
                row.payload[key] = commit
        runtime.event_writer.append(row)
    runtime.run_once(events=[goal])
    report = audit(runtime.event_log.read_all(), project, state_dir, "dev", 1)
    assert not report["issues"], report
    assert report["runs"][0]["goal"] == goal.id


def test_restart_binds_delivery_task_to_progress_and_terminal_even_after_unscoped_update(workflow):
    from zf.autoresearch.failure_signals import detect_completion_without_gate
    from zf.runtime.shutdown import requeue_stale_inflight_tasks

    runtime, accepted, goal = workflow
    child = "PULSE-ATTENTION"
    runtime.task_store.update(child, status="in_progress", active_dispatch_id="d1")
    runtime.event_writer.append(accepted)
    progress = runtime.event_writer.emit(
        "dev.build.done", task_id=child, actor="dev", correlation_id=goal.correlation_id,
        payload={"dispatch_id": "d1"},
    )
    assert not requeue_stale_inflight_tasks(
        runtime.state_dir, runtime.event_log, source="startup", reason="restart",
    )
    skipped, = [e for e in runtime.event_log.read_all() if e.type == "task.requeue.skipped"]
    # Even a later projection without a trace must not determine the terminal run.
    runtime.event_log.append(ZfEvent(type="task.doc.updated", task_id=child, actor="zf-cli"))
    runtime.event_writer.append(goal)
    runtime._settle_candidate_tasks_done(goal)
    runtime._settle_candidate_tasks_done(goal)
    events = runtime.event_log.read_all()
    move, = [e for e in events if e.type == "task.status_changed" and e.task_id == child]

    def alerts(changes):
        return {i for signal in detect_completion_without_gate(changes, state_dir=runtime.state_dir)
                for i in signal.event_ids}

    assert move.id not in alerts(events)
    assert move.correlation_id == skipped.correlation_id == goal.correlation_id
    assert skipped.causation_id == progress.id
    assert move.causation_id == move.payload["trigger_event_id"] == goal.id
    assert move.id in alerts([e for e in events if e.id != progress.id])
    for invalid in (replace(progress, correlation_id="other"), replace(progress, task_id="OTHER")):
        assert move.id in alerts([invalid if e.id == progress.id else e for e in events])
