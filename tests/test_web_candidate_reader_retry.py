"""Workflow detail offers one authenticated retry for a failed frozen candidate."""
import json

import pytest
from fastapi.testclient import TestClient

from tests.test_candidate_retained_tasks import mixed
from zf.core.config.schema import FanoutAggregateConfig, WorkflowStageConfig
from zf.web.server import create_app


DETAIL = "/api/projects/default/workflow-requests/check"
RETRY = "/api/projects/default/actions/stage-replan-new-generation"
HEADERS = {"X-ZF-Web-Token": "test-token"}


@pytest.fixture
def blocked(mixed, monkeypatch):
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")
    monkeypatch.delenv("ZF_WEB_TRUSTED_SESSION", raising=False)
    writer = mixed.event_writer
    writer.default_origin = "kernel"
    frozen = next(e for e in mixed.event_log.read_all() if e.type == "candidate.ready")
    run = frozen.payload["workflow_run_id"]
    mixed.config.workflow.stages = [WorkflowStageConfig(
        id="candidate-verify", trigger="candidate.ready", topology="fanout_reader",
        attempt_domain="verify", roles=["verify-lane-0"],
        aggregate=FanoutAggregateConfig(success_event="test.passed", failure_event="test.failed"),
    )]
    request = {"request_id": "check", "run_id": run, "status": "submitted"}
    requests = mixed.state_dir / "workflow-requests"
    requests.mkdir(exist_ok=True)
    (requests / "check.json").write_text(json.dumps(request))
    writer.emit("run.admission.admitted", correlation_id=run, payload=request)
    common = {"workflow_run_id": run, "stage_id": "candidate-verify", "fanout_id": "verify-1"}
    writer.emit("fanout.started", correlation_id=run, payload={**common, "trigger_event_id": frozen.id})
    failed = writer.emit("test.failed", correlation_id=run, payload={
        **common, "status": "failed", "failure_kind": "infra", "reason": "Browser unavailable",
    })
    client = TestClient(create_app(mixed.state_dir, config=mixed.config, project_root=mixed.project_root))
    return client, mixed, frozen, failed


def test_retry_is_read_only_until_authorized_and_consumed_once(blocked):
    client, rt, frozen, failed = blocked
    original = rt.event_log.read_all()
    preview = client.get(DETAIL).json()["candidate_reader_retry"]
    assert preview == {
        "run_id": "run-1", "stage_id": "candidate-verify", "failure_event_id": failed.id,
        "candidate_event_id": frozen.id, "target_commit": frozen.payload["candidate_head_commit"],
        "reason": "Browser unavailable",
    }
    assert rt.event_log.read_all() == original
    key = "web-reader-retry-" + failed.id
    body = {"project_id": "default", "idempotency_key": key, "payload": {
        "workflow_run_id": "run-1", "repaired_failure_event_id": failed.id,
        "approval_ref": "web:reader-retry:" + failed.id, "reason": "Browser restored",
        "idempotency_key": key,
    }}
    assert client.post(RETRY, json=body).status_code == 403
    assert client.get(DETAIL).json()["candidate_reader_retry"] == preview
    response = client.post(RETRY, headers=HEADERS, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "applied"
    assert client.get(DETAIL).json()["candidate_reader_retry"] is None
    client.post(RETRY, headers=HEADERS, json=body)
    retry, = [e for e in rt.event_log.read_all() if e.type == "candidate.ready" and e.id != frozen.id]
    assert retry.payload["candidate_snapshot_event_id"] == frozen.id
    assert retry.payload["repaired_failure_event_id"] == failed.id
    assert retry.payload["candidate_head_commit"] == preview["target_commit"]


def test_retry_excludes_superseded_untrusted_and_non_infrastructure_failures(blocked):
    from dataclasses import replace
    from zf.web.projections.candidate_reader_retry import candidate_reader_retry

    _, rt, frozen, failed = blocked
    events = rt.event_log.read_all()
    assert events[-1].id == failed.id

    def project(rows):
        return candidate_reader_retry(rt.state_dir, rt.config, rows, "run-1")

    assert project(events)
    for kind in ("quality", "mixed", "unknown"):
        other = replace(failed, payload={**failed.payload, "failure_kind": kind})
        assert project([*events[:-1], other]) is None
    for key in ("candidate_event_id", "candidate_head_commit", "target_commit", "task_map_generation", "freeze_id"):
        drift = replace(failed, payload={**failed.payload, key: "wrong"})
        assert project([*events[:-1], drift]) is None
    assert project([*events[:-1], replace(failed, origin="worker")]) is None
    assert project([e for e in events if e.id != frozen.id]) is None
    assert candidate_reader_retry(rt.state_dir, rt.config, events, "other") is None
    for kind in ("test.passed", "candidate.ready", "plan.artifact_package.admitted", "run.goal.completed",
                 "run.cancelled", "run.paused", "fanout.started"):
        newer = replace(failed, id="later", type=kind)
        assert project([*events, newer]) is None, kind


def test_retry_is_not_offered_by_read_only_server_or_different_request(blocked):
    client, rt, _, _ = blocked
    read_only = TestClient(create_app(rt.state_dir, config=rt.config, project_root=rt.project_root, read_only=True))
    assert read_only.get(DETAIL).json()["candidate_reader_retry"] is None
    (rt.state_dir / "workflow-requests" / "other.json").write_text(json.dumps({
        "request_id": "other", "run_id": "run-1", "status": "submitted",
    }))
    assert client.get(DETAIL.replace("/check", "/other")).json()["candidate_reader_retry"] is None
