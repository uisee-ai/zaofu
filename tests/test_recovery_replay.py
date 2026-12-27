"""Crash boundaries of the lease-owned recovery receipt loop."""

import subprocess
import sys

import pytest

from tests.test_run_manager import _lane_resume_config, _state
from zf.core.events import EventWriter
from zf.runtime.recovery_case import build_recovery_case_projection
from zf.runtime.run_manager import run_manager_tick

_ACTION = "worker-lifecycle-recover"


def _tick(state, writer):
    return run_manager_tick(state_dir=state, writer=writer, config=_lane_resume_config(),
        event_log=writer.event_log, action_filter={_ACTION}, spawn_repairs=False)


def _start(state):
    (state / "role_sessions.yaml").write_text(
        "project_root: /tmp/project\nroles:\n  dev-lane-0: 11111111-1111-1111-1111-111111111111\n"
        "instance_meta:\n  dev-lane-0:\n    pid: not-a-pid\n"
        "    last_heartbeat_payload:\n      current_task_id: T1\n")


@pytest.mark.parametrize("cut", ["run.manager.action.planned", "worker.respawn.requested",
                                  "run.manager.action.applied", "run.manager.action.verify.passed"])
def test_fresh_process_replays_interrupted_tick_once(tmp_path, cut):
    state, log, _ = _state(tmp_path)
    _start(state)
    # Exit immediately after the durable append, without stack unwinding or a clean shutdown.
    code = """
import os, sys
from pathlib import Path
from tests.test_recovery_replay import _tick
from tests.test_run_manager import EventLog, EventWriter
class Crash(EventWriter):
    def append(self, event):
        receipt = super().append(event)
        if receipt.type == sys.argv[2]:
            os._exit(31)
        return receipt
state = Path(sys.argv[1])
_tick(state, Crash(EventLog(state/'events.jsonl'), default_origin='kernel'))
"""
    assert subprocess.run([sys.executable, "-c", code, str(state), cut], timeout=45).returncode == 31
    writer = EventWriter(log, default_origin="kernel")
    if cut != "run.manager.action.planned":
        request = next(e for e in log.read_all() if e.type == "worker.respawn.requested")
        writer.emit("worker.respawn.completed", causation_id=request.id, payload={"instance_id": "dev-lane-0"})
    for _ in range(2):
        _tick(state, writer)
    rows = log.read_all()
    for kind in ("worker.respawn.requested", "run.manager.action.applied",
                 "run.manager.action.verify.passed", "run.manager.action.effect.pending"):
        assert sum(e.type == kind for e in rows) == 1, [e.type for e in rows]
    if cut != "run.manager.action.planned":
        assert sum(e.type == "run.manager.action.effect.passed" for e in rows) == 1


@pytest.mark.parametrize("fence", ["run.paused", "run.cancelled", "task.pipeline.generation.admitted",
                                    "foreign_request", "duplicate", "worker"])
def test_replay_does_not_credit_unbound_requests(tmp_path, fence):
    state, log, _ = _state(tmp_path)
    writer = EventWriter(log, default_origin="kernel")
    identity = dict(workflow_run_id="run", task_id="T", checkpoint_id="marker",
                    instance_id="dev", task_map_generation="g1")
    writer.emit("run.admission.admitted", payload={"workflow_run_id": "run"})
    plan = writer.emit("run.manager.action.planned", actor="run-manager", payload={
        **identity, "action": _ACTION, "recovery_case_id": "case",
        "expected_downstream_events": ["worker.respawn.requested"]})
    if "." in fence:
        writer.emit(fence, payload={"workflow_run_id": "run", "task_map_generation": "g2"})
    if fence == "foreign_request":
        identity["workflow_run_id"] = "wrong"
    source = EventWriter(log, default_origin="worker") if fence == "worker" else writer
    for _ in range(2 if fence == "duplicate" else 1):
        source.emit("worker.respawn.requested", actor="run-manager", causation_id=plan.id, payload=identity)
    _tick(state, writer)
    assert not any(e.type in {"run.manager.action.applied", "run.manager.action.verify.passed"}
                   for e in log.read_all())
    assert build_recovery_case_projection(log.read_all())["summary"]["by_status"].get("resolved", 0) == 0


def test_version_fences_agree_across_recovery_and_activity(tmp_path):
    from zf.runtime.recovery_signal_gate import outer_recovery_mutation_blocked
    from zf.runtime.workflow_activity import project_workflow_activity

    state, log, _ = _state(tmp_path)
    writer = EventWriter(log, default_origin="kernel")
    writer.emit("run.admission.admitted", payload={"workflow_run_id": "A"})
    writer.emit("run.manager.action.planned", actor="run-manager", payload={
        "action": _ACTION, "recovery_case_id": "old", "workflow_run_id": "A", "task_map_generation": "v1"})

    def snapshot():
        events = log.read_all()
        activity, _ = project_workflow_activity(events, "A")
        blocked, _, _ = outer_recovery_mutation_blocked(state, events, source="stall_detector")
        return activity["phase"], blocked

    writer.emit("task.pipeline.generation.admitted", payload={"workflow_run_id": "B", "task_map_generation": "v2"})
    assert snapshot() == ("recovering", True)
    writer.emit("task.pipeline.generation.admitted", payload={"workflow_run_id": "A", "task_map_generation": "v2"})
    assert snapshot() == ("waiting", False)
    assert build_recovery_case_projection(log.read_all())["cases"][0]["status"] == "superseded"


def test_semantic_request_is_reconciled_from_ledger_without_second_plan(tmp_path):
    state, log, _ = _state(tmp_path)
    writer = EventWriter(log, default_origin="kernel")
    identity = dict(workflow_run_id="run", task_id="T", task_map_ref="map", checkpoint_id="checkpoint",
                    request_id="req")
    writer.emit("run.admission.admitted", payload={"workflow_run_id": "run"})
    planned = writer.emit("run.manager.action.planned", actor="run-manager", payload={
        **identity, "action": "semantic-replan-request", "recovery_case_id": "case",
        "expected_downstream_events": ["prd.plan.requested"]})
    request = writer.emit("prd.plan.requested", actor="run-manager", causation_id=planned.id, payload={
        **identity, "source": "run_manager_semantic_replan", "schema_version": "semantic-replan-request.v1"})
    writer.emit("task_map.ready", payload={**identity, "workflow_run_id": "wrong"})
    EventWriter(log, default_origin="worker").emit("task_map.ready", payload=identity, causation_id=request.id)
    correct = writer.emit("task_map.ready", payload=identity, causation_id=request.id)
    for _ in range(2):
        run_manager_tick(state_dir=state, writer=writer, config=_lane_resume_config(),
                         action_filter={"semantic-replan-request"}, spawn_repairs=False)
    events = log.read_all()
    assert sum(e.type == "prd.plan.requested" for e in events) == 1
    passed, = [e for e in events if e.type == "run.manager.action.effect.passed"]
    assert passed.payload["observed_event_id"] == correct.id
