"""Use the first wait as an exact Web identity before a Reader has an operation."""
from dataclasses import replace

from fastapi.testclient import TestClient

from tests.test_reader_unprepared_wait import _unprepared
from tests.test_web_workflow_proposals import _action_body
from zf.core.events import ZfEvent
from zf.runtime.fanout import FanoutManifestProjector
from zf.runtime.reader_rebuild_admission import reader_request_error
from zf.web.server import create_app


def test_reader_wait_rebuild_web_identity_and_first_delivery(tmp_path, monkeypatch):
    runtime, _, failed, action = _unprepared(tmp_path)
    aggregate = runtime.event_writer.append(ZfEvent(
        type="fanout.aggregate.completed", origin="kernel",
        payload={"fanout_id": action["fanout_id"], "status": "failed"}))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")
    monkeypatch.setenv("ZF_WEB_TRUSTED_SESSION", "1")
    url = "/api/projects/default/actions/child-rebuild"
    headers = {"X-ZF-Web-Token": "test-token"}
    app = create_app(runtime.state_dir, config=runtime.config, project_root=runtime.project_root)
    client = TestClient(app)
    identity = dict(action, reason="retry the verified pre-delivery wait")
    first = failed.payload["first_wait_event_id"]
    scope = dict(identity, first_wait_event_id=first)
    valid = _action_body("wait", scope)
    assert client.post(url, json=valid).status_code == 403

    def submit(key, payload):
        return client.post(url, json=_action_body(key, payload), headers=headers)

    assert submit("missing", identity).status_code == 422
    assert submit("blank", dict(identity, first_wait_event_id=" ")).status_code == 422
    assert submit("mixed", dict(scope, target_operation_id="op")).status_code == 422
    assert submit("stale", dict(scope, first_wait_event_id="other")).status_code == 409
    assert not any(e.type == "repair.action.requested" for e in runtime.event_log.read_all())
    for _ in range(2):
        response = submit("wait", scope)
        assert response.status_code == 200 and response.json()["ok"], response.text
    events = runtime.event_log.read_all()
    repair, = [e for e in events if e.type == "repair.action.requested"]
    assert repair.payload["first_wait_event_id"] == first
    assert not repair.payload.get("target_operation_id")
    assert reader_request_error(runtime.state_dir, events, repair, runtime.config) == ""
    altered = replace(repair, payload=dict(repair.payload, first_wait_event_id="other"))
    assert reader_request_error(runtime.state_dir, events, altered, runtime.config)
    runtime.run_once(events=[repair])
    sent, = [e for e in runtime.event_log.read_all() if e.type == "fanout.child.dispatched"]
    assert sent.causation_id == failed.id
    assert sent.payload["retry_of_run_id"] == action["active_attempt_id"]
    projector = FanoutManifestProjector(runtime.state_dir)
    before = runtime.event_log.read_all()
    before = before[:before.index(sent)]

    def replay(dispatch):
        return projector.rebuild(action["fanout_id"], [*before, dispatch])

    for wrong in (replace(sent, origin="external"), replace(sent, causation_id="other"),
                  replace(sent, payload=dict(sent.payload, stage_id="other")),
                  replace(sent, payload=dict(sent.payload, operation_id="other")),
                  replace(sent, payload=dict(sent.payload, retry_of_run_id="other"))):
        assert replay(wrong)["aggregate"]["status"] == "failed"
    recovered = replay(sent)
    assert recovered["status"] == "started"
    assert recovered["aggregate"]["status"] == "pending"
    assert recovered["aggregate"]["recovered_from_event_id"] == aggregate.id
    assert not recovered["children"][0].get("failure_class")
    assert submit("stale-source", scope).status_code == 409
    assert len(runtime.transport.sent) == 1
