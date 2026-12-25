"""Workflow list reads share admission work without mixing Request identities."""
import json
from types import SimpleNamespace
from pathlib import Path

import pytest

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime import run_admission
from tests.test_web_workflow_proposals import _client


def test_workflow_list_reduces_admission_once_for_all_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, state = _client(tmp_path, monkeypatch)
    requests = state / "workflow-requests"
    requests.mkdir()
    writer = EventWriter(EventLog(state / "events.jsonl"))
    for index in range(20):
        request_id, run_id = f"REQ-{index}", f"RUN-{index}"
        (requests / f"{request_id}.json").write_text(json.dumps({
            "request_id": request_id, "run_id": run_id, "status": "proposed",
        }), encoding="utf-8")
        if index == 19:
            continue  # This Request has no admission fact yet.
        writer.append(ZfEvent(
            type={0: "run.admission.admitted", 2: "run.cancelled"}.get(index, "run.admission.queued"),
            actor="test", correlation_id=run_id,
            payload={"run_id": run_id, "request_id": request_id},
        ))
    calls = []
    original = run_admission.build_run_admission_projection

    def counted(events):
        calls.append(1)
        return original(events)

    monkeypatch.setattr(run_admission, "build_run_admission_projection", counted)
    response = client.get("/api/projects/default/workflow-requests")
    assert response.status_code == 200
    items = {item["request_id"]: item for item in response.json()["items"]}
    assert len(items) == 20
    assert items["REQ-0"]["status"] == "running"
    assert items["REQ-1"]["status"] == "queued"
    assert items["REQ-2"]["status"] == "cancelled"
    assert items["REQ-19"]["status"] == "proposed"
    assert items["REQ-19"]["run_admission"]["status"] == ""
    assert all(item["run_admission"]["request_id"] == key for key, item in items.items() if key != "REQ-19")
    assert len(calls) == 1
    for request_id in ("REQ-0", "REQ-1", "REQ-2", "REQ-19"):
        detail = client.get(f"/api/projects/default/workflow-requests/{request_id}")
        assert detail.status_code == 200
        assert detail.json()["lifecycle"]["admission"] == items[request_id]["run_admission"]


def test_start_failure_is_scoped_to_the_current_invocation_and_retry(tmp_path, monkeypatch):
    client, state = _client(tmp_path, monkeypatch)
    requests = state / "workflow-requests"
    requests.mkdir()
    identity = {"request_id": "REQ-1", "run_id": "RUN-1"}
    (requests / "REQ-1.json").write_text(json.dumps({**identity, "status": "submitted"}))
    writer = EventWriter(EventLog(state / "events.jsonl"))

    def lifecycle():
        response = client.get("/api/projects/default/workflow-requests/REQ-1")
        assert response.status_code == 200
        return response.json()["lifecycle"]

    def emit(kind, cause=None, **payload):
        event = ZfEvent(type=kind, actor="kernel", causation_id=cause, payload=payload)
        writer.append(event)
        return event.id

    emit("workflow.submit.accepted", **identity)
    first = emit("workflow.invoke.requested", **identity)
    emit("runtime.start.failed", "different-invocation")
    assert not lifecycle()["runtime_start_failed"]
    failure = emit("runtime.start.failed", first, failure_class="environment_resource_busy",
                   resource_paths=["/work/project"], holder_pids=[144], reason="internal only")
    result = lifecycle()
    assert result["runtime_start_failure_event_id"] == failure
    assert result["runtime_start_resources"] == ["/work/project"]
    assert result["runtime_start_holder_pids"] == [144]
    assert "internal only" not in json.dumps(result)
    assert result["runtime_start_failed"] and result["submitted"] and not result["terminal"]
    emit("runtime.start.requested", first)
    cleared = lifecycle()
    assert not cleared["runtime_start_failed"]
    assert not cleared["runtime_start_failure_event_id"] and not cleared["runtime_start_resources"]
    assert not cleared["runtime_start_holder_pids"]
    second = emit("workflow.invoke.requested", **identity)
    emit("runtime.start.failed", first)
    assert not lifecycle()["runtime_start_failed"]
    emit("runtime.start.failed", second)
    assert lifecycle()["runtime_start_failed"]
    emit("run.admission.admitted", **identity)
    assert not lifecycle()["runtime_start_failed"]


@pytest.mark.parametrize("change", [
    "", "run", "claim", "commit", "receipt", "unsettled", "no_ship", "worker_goal", "worker_result",
])
def test_workflow_delivery_projects_only_the_bound_shipped_commit(tmp_path, monkeypatch, change):
    client, state = _client(tmp_path, monkeypatch)
    requests = state / "workflow-requests"
    requests.mkdir()
    identity = {"request_id": "REQ-1", "run_id": "RUN-1"}
    (requests / "REQ-1.json").write_text(json.dumps({**identity, "status": "submitted"}))
    writer = EventWriter(EventLog(state / "events.jsonl"), default_origin="kernel")
    source, final = "a" * 40, "b" * 40
    common = {**identity, "target_commit": source, "claim_id": "claim-1"}
    delivery = ZfEvent(type="run.delivery.settled", actor="zf-cli", payload={
        **common, "run_id": "RUN-2" if change == "run" else "RUN-1",
        "claim_id": "other" if change == "claim" else "claim-1",
        "ship_event_type": "ship.completed",
        "ship_result": {"source_commit": "c" * 40 if change == "commit" else source,
                        "target_branch": "dev", "final_commit": "" if change == "no_ship" else final},
    })
    if change == "worker_result":
        delivery.origin = "worker"
    writer.append(delivery)
    url = "/api/projects/default/workflow-requests/REQ-1"
    assert not client.get(url).json()["lifecycle"].get("shipped")
    writer.append(ZfEvent(type="run.goal.completed", actor="zf-cli", origin="worker" if change == "worker_goal" else "kernel", payload={
        **common, "delivery_status": "not_required" if change == "unsettled" else "settled",
        "delivery_event_id": "missing" if change == "receipt" else delivery.id,
    }))
    result = client.get(url).json()["lifecycle"].get("shipped")
    if change:
        assert not result
    else:
        assert result == {"target_branch": "dev", "final_commit": final}


@pytest.mark.parametrize("light", [True, False])
def test_original_chat_can_identify_a_prepared_light_issue(tmp_path, monkeypatch, light):
    from tests import test_web_workflow_proposals as proposals

    original = proposals._write_config

    def configure(path):
        original(path)
        topology = "light" if light else "fanout"
        path.write_text(path.read_text().replace("lanes: 1", f"topology: {topology}"))

    monkeypatch.setattr(proposals, "_write_config", configure)
    client, state = _client(tmp_path, monkeypatch)
    key = "REQ-COUPON"
    response = client.post(
        "/api/projects/default/actions/workflow-request",
        headers={"x-zf-web-token": "test-token", "x-idempotency-key": key},
        json=proposals._action_body(key, dict(
            request_id=key, conversation_id="kanban-agent:default", thread_key="orders", kind="issue",
            objective="Apply the SUNSET coupon", scope=["index.html"], acceptance=["Show ¥298"],
            backend="mock", allow_missing_env=True,
        )),
    )
    assert response.status_code == 202 and response.json()["status"] == "proposal_ready", response.text
    data = client.get("/api/projects/default/workflow-requests/" + key).json()
    assert data["light_delivery"] is light
    assert data["result"]["origin_binding"]["thread_key"] == "orders"
    assert data["proposal"]["risk_class"] == "parameter_only"
    assert data["requirement"]["scope"] == ["index.html"]
    if light:
        request = data["result"]
        from zf.web.main_bot_deliveries import _accepted_objective

        accepted = ZfEvent(type="workflow.invoke.accepted", origin="kernel",
                           payload={**request, "request_revision": request["revision"]})
        ctx = SimpleNamespace(state_dir=state)
        assert _accepted_objective(ctx, accepted) == "Apply the SUNSET coupon"
        accepted.payload["request_revision"] += 1
        assert not _accepted_objective(ctx, accepted)
        ref = Path(request["requirement_spec_ref"])
        ref.write_text(ref.read_text().replace("SUNSET", "OTHER"))
        assert not client.get("/api/projects/default/workflow-requests/" + key).json()["light_delivery"]


def test_work_items_use_pinned_run_receipts_and_bounded_activity(tmp_path, monkeypatch):
    from zf.core.cost.tracker import CostTracker
    from zf.runtime.housekeeping import apply_agent_usage_event

    client, state = _client(tmp_path, monkeypatch)
    requests = state / "workflow-requests"
    requests.mkdir()
    for run in ("A", "B", "empty"):
        (requests / f"REQ-{run}.json").write_text(json.dumps({
            "request_id": "REQ-" + run, "run_id": run, "status": "running",
        }))
    writer = EventWriter(EventLog(state / "events.jsonl"))
    tracker = CostTracker(state / "cost.jsonl")
    writer.append(ZfEvent(type="run.admission.admitted", actor="kernel",
                         payload={"run_id": "A", "request_id": "REQ-A"}))
    for i in range(101):
        writer.append(ZfEvent(type="workflow.operation.started", actor="kernel", payload={
            "workflow_run_id": "A", "parent_stage_id": "implement", "operation_id": f"op-{i}",
            "role_instance": "worker-1", "message": "private input",
        }))
    for i, run in enumerate(("A", "A", "B", "")):
        event = writer.append(ZfEvent(type="agent.usage", actor="worker-1", payload={
            "backend": "codex", "model": "unknown-model", "workflow_run_id": run,
            "stage_id": "implement", "operation_id": "op-1", "instance_id": "worker-1",
            "usage_semantics": "cumulative", "usage_series_id": "series-" + run,
            "usage_sample_id": f"sample-{i}",
            "usage": {"input_tokens": 100 * (i + 1), "output_tokens": 15},
        }))
        apply_agent_usage_event(tracker, event)
        apply_agent_usage_event(tracker, event)
    writer.append(ZfEvent(type="run.completed", actor="kernel", payload={
        "run_id": "A", "completion_receipt_ref": "receipts/current",
    }))
    writer.append(ZfEvent(type="run.failed", actor="kernel", payload={
        "run_id": "older", "request_id": "REQ-A", "completion_receipt_ref": "receipts/older",
    }))
    writer.append(ZfEvent(type="workflow.operation.started", actor="kernel",
                         payload={"workflow_run_id": "older", "request_id": "REQ-A", "operation_id": "foreign"}))
    url = "/api/projects/default/workflow-requests"
    assert all("observations" not in row for row in client.get(url).json()["items"])
    result = client.get(url, params={"observations": "true"})
    assert result.status_code == 200
    observations = {row["run_id"]: row["observations"] for row in result.json()["items"]}
    a = observations["A"]
    assert a["agents"] == 1 and a["stages"] == ["implement"]
    assert a["started_at"] <= a["ended_at"]
    assert a["tokens"] == 215 and a["stage_tokens"] == {"implement": 215}
    assert a["operation_tokens"] == {"op-1": 215}
    assert observations["B"]["tokens"] == 315
    assert "tokens" not in observations["empty"]
    lifecycle = client.get(url + "/REQ-A").json()["lifecycle"]
    assert lifecycle["refs"]["completion_receipt_ref"] == "receipts/current"
    assert lifecycle["terminal"] == "run.completed"
    activity = lifecycle["activity"]
    assert len(activity) == 100 and activity[0]["type"] == "run.completed"
    assert activity[1]["operation"] == "op-100"
    assert "private input" not in str(activity) and "foreign" not in str(activity)


def test_workflow_activity_rejects_unbound_siblings():
    from zf.web.projections.workflow_index import workflow_activity

    shared = {"proposal_digest": "shared"}
    events = [
        ZfEvent(type="workflow.submit.accepted", actor="kernel", payload=dict(shared, request_id="A")),
        ZfEvent(type="workflow.submit.accepted", actor="kernel", payload=dict(shared, request_id="B")),
        ZfEvent(type="workflow.operation.started", actor="kernel", payload=dict(shared, run_id="other")),
    ]
    assert [row["id"] for row in workflow_activity(events, "A", "")] == [events[0].id]
