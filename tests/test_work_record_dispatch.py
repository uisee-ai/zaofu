"""Real request normalization must not erase the dispatch workspace authority."""
import json
from types import SimpleNamespace

import pytest

from zf.core.events import EventWriter, ZfEvent
from zf.runtime.worker_execution_envelope import build_worker_execution_envelope
from tests.test_work_record import setup, publish


def dispatch(log, record, *, fault="", placement_epoch=1):
    payload = {
        "workflow_run_id": "r", "task_id": "T7", "operation_id": "op",
        "attempt_id": "a", "dispatch_id": "a", "lease_id": "operation-lease",
        "task_pipeline_stage": "impl", "task_map_generation": "map-g1",
        "operation_generation": 1, "placement_epoch": placement_epoch,
        "workspace_generation": 1, "role_instance": "dev-1",
        "task_stage_session_binding": "binding",
        "workdir": str(record.parent), "source_branch": "task/T7",
        "base_commit": "a" * 40, "target_ref": "a" * 40,
        "canonical_success_event": "dev.build.done", "canonical_failure_event": "dev.blocked",
        "output_profile_id": "implementation", "output_profile_revision": "1",
    }
    role = SimpleNamespace(instance_id="dev-1", name="dev", backend="mock", skills=[])
    profile = SimpleNamespace(profile_id="bounded-direct-v1", profile_digest="profile")
    payload["worker_execution_envelope"] = build_worker_execution_envelope(
        payload=payload, role=role, execution_profile=profile,
    )
    if fault in {"attempt_id", "lease_id", "role_instance", "workflow_run_id", "task_id",
                 "task_map_generation", "placement_epoch", "workspace_generation", "task_stage_session_binding"}:
        payload[fault] = "stale"
    if fault == "digest":
        payload["worker_execution_envelope"]["workspace"]["workdir"] = "/tmp/foreign"
    if fault == "directory":
        payload["workdir"] = "/tmp/foreign"
    if fault == "missing_digest":
        payload["worker_execution_envelope"].pop("envelope_digest")
    EventWriter(log).append(ZfEvent(
        type="task.pipeline.stage.dispatched", actor="orchestrator",
        origin="worker" if fault == "origin" else "kernel", task_id="T7", payload=payload,
    ))
    return payload


def test_normalized_request_can_publish_and_show_via_public_cli(tmp_path, monkeypatch, capsys):
    from zf.cli.main import main
    state = tmp_path / "state"
    manifest, task, log, record, token = setup(state, canonical_request=True)
    dispatch(log, record)
    monkeypatch.setenv("ZF_ROLE_INSTANCE", "dev-1")
    monkeypatch.setenv("ZF_RESULT_SUBMIT_TOKEN", token)
    assert main(["artifact", "work-record", "publish", "--operation", "op", "--file", str(record),
                 "--request-id", "one", "--state-dir", str(state)]) == 0
    first = json.loads(capsys.readouterr().out)
    assert main(["artifact", "work-record", "show", "--operation", "op", "--state-dir", str(state)]) == 0
    assert json.loads(capsys.readouterr().out)["sha256"] == first["work_record_ref"]["sha256"]
    assert publish(state, log, record, token)["replayed"]


@pytest.mark.parametrize("fault", ["attempt_id", "lease_id", "role_instance", "workflow_run_id",
                                  "task_id", "origin", "digest", "directory", "missing_digest",
                                  "task_map_generation", "placement_epoch", "workspace_generation",
                                  "task_stage_session_binding"])
def test_dispatch_workdir_rejects_untrusted_or_stale_binding(tmp_path, fault):
    state = tmp_path / "state"
    _, _, log, record, token = setup(state, canonical_request=True)
    dispatch(log, record, fault=fault)
    with pytest.raises(ValueError):
        publish(state, log, record, token)
    assert not any(e.type == "worker.work_record.published" for e in log.read_all())


def test_newer_conflicting_dispatch_cannot_resurrect_old_directory(tmp_path):
    state = tmp_path / "state"
    _, _, log, record, token = setup(state, canonical_request=True)
    dispatch(log, record)
    dispatch(log, record, fault="directory")
    with pytest.raises(ValueError):
        publish(state, log, record, token)


def place_current_operation(log, *, sent_fault=""):
    identity = {"workflow_run_id": "r", "task_id": "T7", "operation_id": "op",
                "attempt_id": "a", "dispatch_id": "a", "lease_id": "operation-lease"}
    sent = {**identity, "placement_epoch": 7}
    if sent_fault:
        sent[sent_fault] = "foreign"
    writer = EventWriter(log)
    writer.append(ZfEvent(type="task.attempt.sent", task_id="T7", origin="kernel", payload=sent))
    writer.append(ZfEvent(type="workflow.operation.started", task_id="T7", origin="kernel",
        payload={**identity, "active_attempt_id": "a", "role_instance": "dev-1", "task_pipeline_stage": "impl"}))


def test_relocated_operation_uses_current_placement_via_public_cli(tmp_path, monkeypatch, capsys):
    from zf.cli.main import main
    from zf.runtime.workflow_operation import load_workflow_operation
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    state = tmp_path / "state"
    _, _, log, record, token = setup(state, canonical_request=True)
    operation = load_workflow_operation(log, "op")
    request = state / operation["request_ref"]["ref"]
    before = request.read_bytes()
    place_current_operation(log)
    assert load_workflow_operation(log, "op")["placement_epoch"] == 7
    dispatch(log, record, placement_epoch=7)
    monkeypatch.setenv("ZF_ROLE_INSTANCE", "dev-1")
    monkeypatch.setenv("ZF_RESULT_SUBMIT_TOKEN", token)
    assert main(["artifact", "work-record", "publish", "--operation", "op", "--file", str(record),
                 "--request-id", "one", "--state-dir", str(state)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert hydrate_sidecar_ref(state, result["work_record_ref"]).payload["authorizes_execution"] is False
    assert publish(state, log, record, token)["replayed"]
    assert main(["artifact", "work-record", "show", "--operation", "op", "--state-dir", str(state)]) == 0
    assert json.loads(capsys.readouterr().out)["sha256"] == result["work_record_ref"]["sha256"]
    assert request.read_bytes() == before


@pytest.mark.parametrize("fault", ["old_dispatch", "workflow_run_id", "task_id", "dispatch_id", "lease_id"])
def test_relocated_record_rejects_stale_or_unattested_placement(tmp_path, fault):
    state = tmp_path / "state"
    _, _, log, record, token = setup(state, canonical_request=True)
    place_current_operation(log, sent_fault="" if fault == "old_dispatch" else fault)
    # The stale request and stale dispatch agree: they must not override the
    # current operation's epoch (7, or 0 when the sent witness is invalid).
    dispatch(log, record, placement_epoch=1)
    with pytest.raises(ValueError, match="placement|dispatch identity"):
        publish(state, log, record, token)
    assert not any(e.type == "worker.work_record.published" for e in log.read_all())


@pytest.mark.parametrize("fault", [
    "", "forged", "wrong_task", "wrong_lease", "wrong_attempt", "wrong_hash", "wrong_dispatch",
    "conflicting", "stale", "relative", "foreign_request", "redirect", "missing_sent", "closed",
])
def test_writer_placement_binds_task_transport_and_operation(tmp_path, fault):
    from zf.runtime.work_record import _operation_workdir

    common = dict(workflow_run_id="run", task_id="task", operation_id="op",
                  dispatch_id="dispatch", role_instance="dev")
    op = dict(common, request_hash="hash", active_attempt_id="attempt", lease_id="op-lease",
              operation_type="fanout_writer_child")
    identity = dict(attempt_id="transport-attempt", lease_id="transport-lease")
    child = dict(fanout_id="f", stage_id="impl", child_id="child", task_map_generation="map")
    request = dict(child, active_attempt_id="attempt", lease_id="op-lease")
    sent = ZfEvent(type="task.attempt.sent", task_id="task", origin="kernel", payload=dict(common, **identity))
    payload = dict(common, **child, request_hash="hash", attempt_id="attempt", run_id="dispatch",
                   lease_id="transport-lease", workdir=str(tmp_path))
    event = ZfEvent(type="fanout.child.dispatched", origin="kernel", payload=payload)
    events = [ZfEvent(type="fanout.started", origin="kernel", payload=child), sent, event]
    changes = dict(wrong_task="task_id", wrong_lease="lease_id", wrong_attempt="attempt_id",
                   wrong_hash="request_hash", wrong_dispatch="dispatch_id")
    if fault in changes:
        event.payload[changes[fault]] = "mismatch"
    elif fault == "forged":
        events[2] = ZfEvent(type=event.type, origin="agent", payload=payload)
    elif fault == "missing_sent":
        events.pop(1)
    elif fault == "relative":
        event.payload["workdir"] = "."
    elif fault == "foreign_request":
        request["workdir"] = str(tmp_path.parent)
    elif fault == "redirect":
        (tmp_path / "link").symlink_to(tmp_path.parent, target_is_directory=True)
        event.payload["workdir"] = str(tmp_path / "link")
    elif fault == "conflicting":
        events.append(ZfEvent(type=event.type, origin="kernel", payload=dict(payload, workdir=str(tmp_path.parent))))
    elif fault in {"stale", "closed"}:
        events.append(ZfEvent(type="fanout.child.failed" if fault == "stale" else "fanout.cancelled",
                              origin="kernel", payload=child))
    if fault:
        with pytest.raises(ValueError, match="fanout"):
            _operation_workdir(events, op, request, identity=identity)
    else:
        assert _operation_workdir(events, op, request, identity=identity) == tmp_path
