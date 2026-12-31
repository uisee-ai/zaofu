"""A current Reader must still be able to submit evidence during its bounded turn."""
from datetime import datetime, timedelta, timezone

import pytest

from tests import test_reader_fanout_runtime as fanout
from tests.test_reader_work_record import reader, publish
from zf.core.events import ZfEvent
from zf.runtime import reader_work_record
from zf.runtime.task_attempt_runtime import task_attempt_store


def _bound_reader(tmp_path, monkeypatch, *, backend="antigravity"):
    build = fanout.RoleConfig

    def role(**kw):
        return build(**{**kw, "backend": backend, "stuck_threshold_seconds": 600})

    monkeypatch.setattr(fanout, "RoleConfig", role)
    values = reader(tmp_path)
    _, log, runtime, op, *_ = values
    log.append(ZfEvent(type="run.started", actor="zf-cli", origin="kernel",
                       payload={"workflow_run_id": op["workflow_run_id"]}))
    store = task_attempt_store(runtime)
    row, = store.current_rows()
    actor = row["instance_id"]
    seen = datetime.now(timezone.utc)
    observation = ZfEvent(
        type="worker.runtime.observed", origin="kernel", actor=actor, task_id=row["task_id"],
        ts=seen.isoformat(), payload={
            "actor": actor, "workflow_run_id": row["run_id"], "task_id": row["task_id"],
            "operation_id": row["operation_id"], "dispatch_id": row["dispatch_id"],
            "attempt_id": row["dispatch_id"], "manifest_digest": "a" * 64,
            "worker_load_ref": {"ref": "diagnostics/worker-load/probe.json", "kind": "worker-load",
                                "created_by": actor, "sha256": "b" * 64, "schema_version": "worker-load.v1"},
        },
    )
    return values, store, row, observation


def _clock(monkeypatch, when):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return when
    monkeypatch.setattr(reader_work_record, "datetime", Clock)


@pytest.mark.parametrize("mode", ["shadow", "enforce"])
def test_observed_reader_can_publish_but_cannot_extend_turn_by_replay(tmp_path, monkeypatch, mode):
    values, store, row, observed = _bound_reader(tmp_path, monkeypatch)
    runtime = values[2]
    runtime.config.workflow.task_attempt.mode = mode
    start = datetime.fromisoformat(row["sent_at"])
    runtime._apply_housekeeping(observed)
    runtime._apply_housekeeping(observed)
    # A later genuine load and an ordinary heartbeat must not slide or shorten the turn.
    from dataclasses import replace

    runtime._apply_housekeeping(replace(observed, ts=datetime.now(timezone.utc).isoformat()))
    runtime._apply_housekeeping(ZfEvent(
        type="worker.heartbeat", actor=row["instance_id"], task_id=row["task_id"],
        payload={"workflow_run_id": row["run_id"], **{
            k: row[k] for k in ("attempt_id", "dispatch_id", "lease_id", "operation_id", "instance_id")
        }},
    ))
    _clock(monkeypatch, start + timedelta(seconds=1193))
    publish(values)
    assert datetime.fromisoformat(store.get(row["attempt_id"])["lease_expires_at"]) == start + timedelta(seconds=2400)
    _clock(monkeypatch, start + timedelta(seconds=2401))
    with pytest.raises(ValueError, match="unexpired"):
        publish(values, request_id="after-limit")


@pytest.mark.parametrize("guard", ["stale", "untrusted", "expired", "paused", "closed", "mock", "codex"])
def test_cli_observation_cannot_grant_a_foreign_or_stale_turn(tmp_path, monkeypatch, guard):
    values, store, row, observed = _bound_reader(
        tmp_path, monkeypatch, backend=guard if guard in {"mock", "codex"} else "antigravity",
    )
    _, log, runtime, op, *_ = values
    if guard == "expired":
        store.renew_lease(row["attempt_id"], updated_at=row["updated_at"], lease_expires_at="2000-01-01T00:00:00Z")
    elif guard == "stale":
        observed.payload["operation_id"] = "other"
    elif guard == "untrusted":
        observed.origin = "worker"
    elif guard == "paused":
        runtime.event_writer.emit("run.paused", payload={"workflow_run_id": op["workflow_run_id"]})
    elif guard == "closed":
        runtime.event_writer.emit("workflow.operation.settled", payload={
            "operation_id": op["operation_id"], "status": "completed",
        })
    runtime._apply_housekeeping(observed)
    expiry = datetime.fromisoformat(store.get(row["attempt_id"])["lease_expires_at"])
    assert expiry <= datetime.fromisoformat(observed.ts) + timedelta(seconds=900)
    if guard == "expired":
        assert expiry.year == 2000
