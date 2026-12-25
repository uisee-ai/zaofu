"""Reproduce the two independent clocks and the delivery view of a repaired reader."""
from datetime import datetime, timedelta, timezone

import pytest

from tests.test_fanout_hardening import _state, _start
from tests.test_main_bot_deliveries import _binding, app, feed, isolated  # noqa: F401
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.runtime.task_attempt_runtime import task_attempt_store


def _load(dispatch, when, **overrides):
    return ZfEvent(
        type="worker.runtime.observed", origin="kernel", actor="review-a", task_id="T1",
        ts=when.isoformat(), payload={
            "actor": "review-a", "workflow_run_id": "trace-1", "task_id": "T1",
            "operation_id": "op", "dispatch_id": dispatch, "attempt_id": dispatch,
            "manifest_digest": "a" * 64,
            "worker_load_ref": {"ref": "diagnostics/worker-load/probe.json", "kind": "worker-load", "created_by": "review-a",
                                "sha256": "b" * 64, "schema_version": "worker-load.v1"},
            **overrides,
        },
    )


@pytest.mark.parametrize("invalid", ["", "actor", "attempt_id", "operation_id", "dispatch_id",
                                      "workflow_run_id", "task_id", "lease_id", "future",
                                      "untrusted", "no_receipt", "hard_limit"])
def test_reader_authenticated_cli_activity_in_idle_sweep(tmp_path, invalid):
    _, log, _, runtime = _state(tmp_path, timeout_seconds=900 if invalid == "hard_limit" else 0,
                                idle_threshold=900)
    _start(runtime)
    first = next(e for e in log.read_all() if e.type == "fanout.child.dispatched")
    dispatch = first.payload["run_id"]
    writer = EventWriter(log)
    writer.append(ZfEvent(type=first.type, origin="kernel", actor="zf-cli", task_id="T1", payload={
        **first.payload, "task_id": "T1", "attempt_id": dispatch, "operation_id": "op", "dispatch_id": dispatch,
    }))
    start = datetime.now(timezone.utc)
    obs = _load(dispatch, start + timedelta(seconds=290))
    if invalid == "future":
        obs.ts = (start + timedelta(days=1)).isoformat()
    elif invalid == "untrusted":
        obs.origin = "worker"
    elif invalid == "no_receipt":
        obs.payload.pop("worker_load_ref")
    elif invalid and invalid != "hard_limit":
        obs.payload[invalid] = "other"
    writer.append(obs)
    runtime._now = lambda: start.timestamp() + 905
    runtime.run_once(events=[])
    failed = [e for e in log.read_all() if e.type == "fanout.child.failed"]
    assert bool(failed) == bool(invalid)
    if not invalid:
        runtime._now = lambda: start.timestamp() + 1195
        runtime.run_once(events=[])
        assert any(e.type == "fanout.child.failed" and e.payload["reason"] == "idle" for e in log.read_all())


@pytest.mark.parametrize("mode", ["shadow", "enforce"])
def test_renew_only_current_bound_cli_attempt_and_never_extend_by_replay(tmp_path, mode):
    from zf.core.state.role_sessions import RoleSessionRegistry

    _, log, _, runtime = _state(tmp_path)
    runtime.config.workflow.task_attempt.mode = mode
    registry = RoleSessionRegistry(runtime.state_dir / "role_sessions.yaml", str(tmp_path))
    registry.record_heartbeat("review-a", {"current_task_id": "T1", "state": "busy"})
    store = task_attempt_store(runtime)
    start = datetime.now(timezone.utc) - timedelta(seconds=300)
    old_expiry = (start + timedelta(seconds=900)).isoformat()
    row = store.ensure_for_dispatch(run_id="trace-1", task_id="T1", dispatch_id="dispatch",
        operation_id="op", role="review-a", instance_id="review-a", briefing_ref="T1.md",
        created_at=start.isoformat(), lease_expires_at=old_expiry, max_attempts=3).attempt
    attempt = row["attempt_id"]
    assert attempt != "dispatch"
    store.claim_delivery(attempt, updated_at=start.isoformat())
    store.mark_sent(attempt, updated_at=start.isoformat())
    now = datetime.now(timezone.utc)
    for key in ("task_id", "actor", "operation_id", "attempt_id", "dispatch_id", "workflow_run_id", "lease_id"):
        runtime._apply_housekeeping(_load("dispatch", now, **{key: "stale"}))
    for seen in (start - timedelta(seconds=1), now + timedelta(days=1)):
        runtime._apply_housekeeping(_load("dispatch", seen))
    assert store.get(attempt)["lease_expires_at"] == old_expiry
    event = _load("dispatch", now)
    runtime._apply_housekeeping(event)
    expiry = store.get(attempt)["lease_expires_at"]
    assert expiry > old_expiry
    runtime._apply_housekeeping(event)
    assert store.get(attempt)["lease_expires_at"] == expiry
    heartbeats = [e for e in log.read_all() if e.type == "task.attempt.heartbeat"]
    assert len(heartbeats) == 1 and heartbeats[0].payload["attempt_id"] == attempt
    store.update(attempt, updated_at=now.isoformat(), status="failed")
    runtime._apply_housekeeping(_load("dispatch", datetime.now(timezone.utc)))
    assert store.get(attempt)["status"] == "failed" and store.get(attempt)["lease_expires_at"] == expiry


def test_only_the_reader_replaced_by_an_authorized_repair_stops_blocking_chat(tmp_path):
    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    web = app(state)

    def emit(kind, **data):
        event = ZfEvent(type=kind, origin="kernel", task_id="T1",
                        payload={"workflow_run_id": "run", **data})
        log.append(event)
        return event

    def reader(name, *, replaces=""):
        identity = dict(operation_id=name, task_id="T1", operation_type="fanout_reader_child",
                        parent_stage_id="prd-plan", role_instance="orchestrator",
                        request_hash="hash-" + name, active_attempt_id="attempt-" + name)
        for phase in ("requested", "started"):
            emit("workflow.operation." + phase, **identity)
        emit("fanout.child.dispatched", fanout_id="fan-" + name, stage_id="prd-plan",
             child_id="orchestrator", stage_replan_generation_source_event_id=replaces,
             stage_replan_generation="repair-auth" if replaces else "", **identity)
        return identity

    emit("workflow.invoke.accepted", origin_binding=_binding("orders"))
    old = reader("old")
    emit("workflow.operation.failed", reason="fanout_timeout", **old)
    failure = emit("prd.plan.failed", stage_id="prd-plan", fanout_id="fan-old")
    reader("unrelated")
    assert feed(web)["items"][0]["status"] == "blocked"
    reader("replacement", replaces=failure.id)
    row, = feed(web)["items"]
    assert row["status"] == "running" and row["operation_id"] == "replacement"
    assert any(step["state"] == "failed" for step in row["history"])
    emit("workflow.operation.failed", **reader("independent"))
    assert feed(web)["items"][0]["status"] == "blocked"


@pytest.mark.parametrize("case", ["matching", "unrelated", "other_commit", "other_generation",
                                  "other_attempt", "untrusted", "missing_request", "other_slot"])
def test_discovery_replan_clears_only_the_bound_reader_in_delivery(tmp_path, case):
    state = tmp_path / "state"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    web = app(state)
    stage = "prd-post-verify-discovery"

    def emit(kind, *, origin="kernel", cause=None, **data):
        event = ZfEvent(type=kind, origin=origin, causation_id=cause, task_id="T1",
                        payload={"workflow_run_id": "run", "task_map_generation": "revision", **data})
        log.append(event)
        return event

    def operation(key):
        fields = dict(operation_id=key, task_id="T1", operation_type="fanout_reader_child",
                      parent_stage_id=stage, role_instance="flow-discovery",
                      request_hash="hash-" + key, active_attempt_id="attempt-" + key)
        for phase in ("requested", "started"):
            emit("workflow.operation." + phase, **fields)
        return fields

    emit("workflow.invoke.accepted", origin_binding=_binding("orders"))
    old = operation("first")
    emit("fanout.child.dispatched", fanout_id="first-group", stage_id=stage, child_id="flow",
         attempt_id="attempt-first", target_commit="abc", **old)
    emit("workflow.operation.failed", reason="invalid discovery gap task", **old)
    failed = emit("flow.discovery.failed", stage_id=stage, fanout_id="first-group", candidate_head_commit="abc")
    retry = emit("flow.discovery.requested", cause=failed.id, rework_of=failed.id, rework_attempt=1,
                 candidate_head_commit="abc", origin="" if case == "untrusted" else "kernel")
    assert feed(web)["items"][0]["status"] == "blocked"
    new = operation("next")
    emit("fanout.child.dispatched", fanout_id="second-group", stage_id=stage, rework_attempt=1,
         cause=None if case == "missing_request" else retry.id,
         rework_of="another" if case == "unrelated" else failed.id,
         target_commit="def" if case == "other_commit" else "abc",
         task_map_generation="other" if case == "other_generation" else "revision",
         attempt_id="other" if case == "other_attempt" else "attempt-next",
         child_id="different" if case == "other_slot" else "flow", **new)
    row, = feed(web)["items"]
    if case == "matching":
        assert row["status"] == "running" and row["operation_id"] == "next"
        assert any(step["state"] == "failed" for step in row["history"])
    else:
        assert row["status"] == "blocked" and row["operation_id"] == "first"
