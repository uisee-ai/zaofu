"""An approved tracker request must survive a blocked first launch."""

from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from tests.test_project_integrations import AUTH, URL, Fake, bind, context
from zf.cli.main import main
from zf.core.config.loader import load_config
from zf.core.events.factory import event_log_from_project
from zf.integrations.trackers import IntegrationError
from zf.runtime import workflow_runtime_start
from zf.runtime.environment_usage import EnvironmentResourceBusy
from zf.runtime.integration_delivery import available
from zf.runtime.project_integrations import ProjectIntegrations
from zf.runtime.workflow_requests import load_workflow_request


@pytest.fixture
def handoff(tmp_path, context, monkeypatch, workflow_runtime_launcher):
    root = tmp_path / "handoff"
    assert main([
        "project", "init", "--name", "handoff", "--root", str(root),
        "--create", "--git-init", "--backend", "mock", "--skip-instruction-docs",
        "--no-workspace-register",
    ]) == 0
    config = load_config(root / "zf.yaml")
    service = ProjectIntegrations(
        root, root / config.project.state_dir, "handoff", context.actor, config=config, client=Fake(),
    )
    bind(service)
    item = service.view()["items"][0]
    ref = {"key": item["key"], "digest": item["digest"]}
    prepared = service.execute({
        **ref, "operation": "prepare", "reviewed": True,
        "route": next(r["route_id"] for r in available(config) if r["kind"] == "issue"),
        "objective": "Repair date picker", "scope": "src", "acceptance": "Choose a day",
        "reproducer": "Open the date picker",
    })

    def blocked(*args, **kwargs):
        raise EnvironmentResourceBusy("environment resource in use")

    monkeypatch.setattr(workflow_runtime_start, "register_with_recovery", blocked)
    workflow_runtime_launcher.side_effect = workflow_runtime_launcher.real
    return service, {**ref, "operation": "review", "request_id": prepared["request_id"], "confirmed": True}


def events(service):
    with closing(event_log_from_project(service.state, config=service.config)) as log:
        return log.read_all()


def test_work_item_retry_keeps_one_invocation_and_one_review(handoff, monkeypatch, workflow_runtime_launcher):
    from zf.web.server import create_app

    s, grant = handoff
    monkeypatch.setattr("zf.web.integration_routes.ProjectIntegrations", lambda *a, **kw: s)
    with TestClient(create_app(s.state, s.config, s.root)) as client:
        first = client.post(URL, headers=AUTH, json=grant)
        assert first.status_code == 200, first.text
        result = first.json()
        assert result["status"] == "runtime_start_failed"
        link = client.get(URL, headers=AUTH).json()["items"][0]["link"]
        assert link["runtime_start"] == result["runtime_start"]
        assert link["runtime_start"]["failure_class"] == "environment_resource_busy"
        assert "environment resource in use" in link["runtime_start"]["reason"]
        failure_id = link["runtime_start"]["failure_event_id"]
        assert failure_id == next(e.id for e in events(s) if e.type == "runtime.start.failed")
        retry = {**grant, "retry_start": failure_id}
        assert client.post(URL, json=retry).status_code == 403
        for invalid in ({"digest": "old"}, {"confirmed": False}, {"retry_start": "old"}):
            assert client.post(URL, headers=AUTH, json={**retry, **invalid}).status_code == 409
        assert client.post(URL, headers=AUTH, json=grant).json() == result
        assert workflow_runtime_launcher.call_count == 1
        failed_again = client.post(URL, headers=AUTH, json=retry).json()
        assert failed_again["status"] == "runtime_start_failed"
        assert client.post(URL, headers=AUTH, json=retry).status_code == 409
        assert workflow_runtime_launcher.call_count == 2
        retry["retry_start"] = failed_again["runtime_start"]["failure_event_id"]
        workflow_runtime_launcher.side_effect = None
        recovered = client.post(URL, headers=AUTH, json=retry)
        assert recovered.json() == {"run_id": result["run_id"], "status": "submitted"}
        current = client.get(URL, headers=AUTH).json()["items"][0]["link"]
        assert "runtime_start" not in current
        assert current["request_revision"] == link["request_revision"]
        assert client.post(URL, headers=AUTH, json=retry).status_code == 409
        assert workflow_runtime_launcher.call_count == 3
    trace = events(s)
    assert sum(e.type == "workflow.submit.accepted" for e in trace) == 1
    invoke, = [e for e in trace if e.type == "workflow.invoke.requested"]
    assert {call.kwargs["causation_id"] for call in workflow_runtime_launcher.call_args_list} == {invoke.id}


def test_existing_work_item_failure_is_scoped_and_clears_on_admission(handoff, workflow_runtime_launcher):
    from zf.core.events import EventWriter
    from zf.runtime.integration_startup import pending_starts

    s, grant = handoff
    first = s.execute(grant)
    with s.records() as (_, state):
        old = dict(state["links"][grant["key"]])
    old.pop("startup_attempt")
    invoke, = [e for e in events(s) if e.type == "workflow.invoke.requested"]
    with closing(event_log_from_project(s.state, config=s.config)) as log:
        writer = EventWriter(log)
        writer.emit("runtime.start.failed", actor="kernel", causation_id="other", payload={"reason": "private"})
        assert pending_starts(s, {grant["key"]: old}) == {grant["key"]: first["runtime_start"]}
        assert pending_starts(s, {"other": old}) == {}
        assert pending_starts(s, {grant["key"]: {**old, "run_id": "other"}}) == {}
        writer.emit("workflow.invoke.accepted", actor="zf-cli", causation_id=invoke.id,
                    payload={"source_event_id": invoke.id, "run_id": first["run_id"]})
    assert "runtime_start" not in s.view()["items"][0]["link"]
    with pytest.raises(IntegrationError, match="failure changed"):
        s.execute({**grant, "retry_start": first["runtime_start"]["failure_event_id"]})
    assert workflow_runtime_launcher.call_count == 1


def test_approved_work_item_rechecks_snapshot_and_live_route(handoff, workflow_runtime_launcher):
    from tests.test_project_integrations import issue

    s, grant = handoff
    failed = s.execute(grant)
    retry = {**grant, "retry_start": failed["runtime_start"]["failure_event_id"]}
    s.client.rows[0] = issue(updated_at="2026-10-12T12:01:10Z")
    with pytest.raises(IntegrationError, match="Issue changed"):
        s.execute(retry)
    s.client.rows[0] = issue()
    request = load_workflow_request(s.state, grant["request_id"])
    manifest = s.state / request["workflow_input_manifest_ref"]
    body = manifest.read_bytes()
    manifest.write_bytes(body + b" ")
    with pytest.raises(IntegrationError, match="reviewed input"):
        s.execute(retry)
    manifest.write_bytes(body)
    config = s.root / "zf.yaml"
    text = config.read_text()
    assert "name: handoff" in text
    config.write_text(text.replace("name: handoff", "name: changed"))
    with pytest.raises(IntegrationError, match="Workflow request changed"):
        s.execute(retry)
    assert workflow_runtime_launcher.call_count == 1


def test_retry_attaches_to_pending_launch_without_offering_stale_failure(handoff, workflow_runtime_launcher):
    s, grant = handoff
    failed = s.execute(grant)
    retry = {**grant, "retry_start": failed["runtime_start"]["failure_event_id"]}
    workflow_runtime_launcher.side_effect = None
    workflow_runtime_launcher.return_value = {"status": "starting", "ok": False, "launched": False}
    pending = s.execute(retry)
    assert pending["status"] == "starting"
    assert s.view()["items"][0]["link"]["runtime_start"] == {"status": "starting"}
    with pytest.raises(IntegrationError):
        s.execute(retry)
    assert workflow_runtime_launcher.call_count == 2
