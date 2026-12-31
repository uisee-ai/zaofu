"""Controlled operator waits rejoin an existing attempt through workflow schedule claims."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from tests.test_worker_reply_binding import _runtime
from zf.runtime.project_schedules import ProjectSchedules
from zf.runtime.workflow_schedule import reconcile_schedules


def setup(tmp_path, monkeypatch):
    runtime, operations, target, sends = _runtime(tmp_path, monkeypatch)
    peer = operations.ensure_operation(
        workflow_run_id="run-1",
        operation_id="op-2",
        operation_type="agent",
        request={"purpose": "review"},
        task_id="T2",
        role_instance="dev-lane-3",
        active_attempt_id="attempt-2",
    )
    identity = dict(
        operation_id="op-2",
        request_hash=peer.request_hash,
        workflow_run_id="run-1",
        task_id="T2",
    )
    operations.mark_started(
        **identity,
        dispatch_id="dispatch-2",
        lease_id="lease-2",
        role_instance="dev-lane-3",
        active_attempt_id="attempt-2",
    )
    s = ProjectSchedules(tmp_path, runtime.state_dir, runtime.config, "demo")
    now = datetime.now(timezone.utc)
    request = dict(
        task_id="T1",
        operation_id="op-1",
        source_operation_id="op-2",
        mode="resume",
        deadline=(now + timedelta(minutes=5)).isoformat(),
        request_id="req",
    )
    return runtime, operations, s, now, request, identity, target, sends


def register(s, req, now):
    from zf.runtime.schedule_follow import choices

    targets = choices(s, req["task_id"])
    req.update(
        binding=targets[0]["binding"],
        source_binding=next(
            x["binding"]
            for x in targets[0]["sources"]
            if x["operation_id"] == req["source_operation_id"]
        ),
    )
    return s.change("follow", req, now=now)["follow"]


def settle(ops, source):
    return ops.settle(
        **source,
        admitted_call_result_ref={"ref": "results/approved.json", "sha256": "a" * 64},
    )


def test_wait_replays_and_continues_once_with_bound_evidence(tmp_path, monkeypatch):
    from zf.runtime.task_attempt_continuation import validate_task_continuation

    rt, ops, s, now, req, src, target, sends = setup(tmp_path, monkeypatch)
    row = register(s, req, now)
    assert register(s, req, now)["id"] == row["id"]
    assert not reconcile_schedules(rt, now=now)
    assert not sends and not s.ledger.read().runs
    evidence = settle(ops, src)
    s.log.append(replace(evidence, id="evt-duplicate"))
    future = now + timedelta(minutes=5)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda _: reconcile_schedules(rt, now=future), range(3)))
    assert not reconcile_schedules(rt, now=future)
    [wake] = [e for e in s.log.read_all() if e.type == "worker.reply.requested"]
    assert wake.payload["operation_id"] == "op-1"
    assert wake.payload["evidence_event_id"] == evidence.id
    assert not any(e.type == "workflow.invoke.requested" for e in s.log.read_all())
    monkeypatch.setattr(rt.transport, "is_alive", lambda _: True)
    assert rt._apply_worker_reply_request(
        wake, instance_id="dev-lane-2", payload=wake.payload
    )
    assert len(sends) == 1
    ctx = sends[0][-1]
    assert ctx.continuation and ctx.attempt_id == "attempt-1"
    validate_task_continuation(rt, "dev-lane-2", ctx)
    assert s.view()["follows"][0]["status"] == "sent"


@pytest.mark.parametrize("reason", ["deadline", "cancelled", "stale", "notify"])
def test_project_timer_resolves_once_without_new_workers(tmp_path, monkeypatch, reason):
    rt, ops, s, now, req, src, target, sends = setup(tmp_path, monkeypatch)
    if reason == "notify":
        req.update(mode="notify", source_operation_id="op-1")
    row = register(s, req, now)
    if reason == "cancelled":
        s.change("unfollow", dict(id=row["id"], binding=row["binding"]))
    if reason == "stale":
        ops.cancel(**target, reason="closed")
    if reason == "notify":
        settle(ops, target)
    late = now + timedelta(minutes=10)
    resumed = ProjectSchedules(tmp_path, s.state, s.config, "demo")
    if reason == "deadline":
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda _: resumed.tick(late), range(3)))
    else:
        resumed.tick(late)
    from zf.runtime.operator_inbox import build_operator_inbox

    if reason == "deadline":
        [pending] = build_operator_inbox(s.state, s.log.read_all())["pending"]
        assert pending["deep_link"] == "?page=task&task=T1"
    settle(ops, src)
    resumed.tick(late)
    if reason == "deadline":
        inbox = build_operator_inbox(s.state, s.log.read_all())
        assert not inbox["pending"] and inbox["items"][0]["status"] == "resolved"
    reconcile_schedules(rt, now=late)
    events = s.log.read_all()
    assert not sends and not any(e.type == "worker.reply.requested" for e in events)
    assert len(
        [e for e in events if e.type == "owner.visible_message.requested"]
    ) == int(reason in ("deadline", "notify"))
    assert resumed.view()["follows"][0]["status"] == {
        "notify": "notified",
        "deadline": "expired",
    }.get(reason, reason)


def test_forged_event_stale_binding_and_changed_authority(tmp_path, monkeypatch):
    from zf.core.events import ZfEvent

    rt, ops, s, now, req, src, target, sends = setup(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        s.change("follow", dict(req, binding="wrong"), now=now)
    register(s, req, now)
    with pytest.raises(ValueError):
        s.change(
            "follow", dict(req, source_operation_id="op-1", request_id="other"), now=now
        )
    s.log.append(
        ZfEvent(
            type="workflow.operation.settled",
            origin="worker",
            actor="outsider",
            payload={
                **src,
                "admitted_call_result_ref": {"ref": "fake", "sha256": "a" * 64},
            },
        )
    )
    assert not reconcile_schedules(rt, now=now + timedelta(seconds=1))
    rt.config.workflow.flow_metadata["schedule_policy"] = {"enabled": False}
    reconcile_schedules(rt, now=now + timedelta(seconds=2))
    assert not sends and s.view()["follows"][0]["status"] == "stale"


@pytest.mark.parametrize(
    "state", ["terminal", "closed_before_delivery", "cancel_before_delivery"]
)
def test_late_run_closure_and_revocation_before_transport(tmp_path, monkeypatch, state):
    from zf.core.events import ZfEvent
    from zf.runtime.worker_reply_binding import notification_authority

    rt, ops, s, now, req, src, target, sends = setup(tmp_path, monkeypatch)
    row = register(s, req, now)
    settle(ops, src)
    later = now + timedelta(seconds=5)
    closed = ZfEvent(
        type="workflow.run.completed",
        actor="zf-cli",
        origin="kernel",
        payload={"workflow_run_id": "run-1"},
    )
    if state == "terminal":
        s.log.append(closed)
        reconcile_schedules(rt, now=later)
        assert s.view()["follows"][0]["status"] == "stale"
        assert not any(e.type == "worker.reply.requested" for e in s.log.read_all())
        return
    reconcile_schedules(rt, now=later)
    [wake] = [e for e in s.log.read_all() if e.type == "worker.reply.requested"]
    if state == "closed_before_delivery":
        s.log.append(closed)
    else:
        s.change("unfollow", dict(id=row["id"], binding=row["binding"]))
    with pytest.raises(ValueError):
        notification_authority(
            rt, wake.id, "dev-lane-2", wake.payload, s.log.read_all()
        )
    assert not sends
