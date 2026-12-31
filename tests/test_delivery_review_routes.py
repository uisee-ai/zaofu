"""Authenticated re-review, delivery sign-off, and gate re-validation."""

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest

from tests.test_goal_delivery_recovery import _pending
from tests.test_ship import _git, _init_repo
from zf.core.config.project_context import ProjectContext
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.runtime.delivery_review import DeliveryReview
from zf.runtime.run_manager import run_goal_completion_gate_event
from zf.web.delivery_review_routes import delivery_review_router

URL = "/api/projects/lab/workflow-delivery-review"
RUN = "RUN-RECOVER"
HEADERS = {"x-zf-web-token": "fixture"}


def _client(ctx, read_only=False):
    def auth(name, request, authorization, token):
        if token != "fixture":
            return JSONResponse({"ok": False}, 403)

    app = FastAPI()
    app.include_router(delivery_review_router(lambda project: ctx, auth, read_only))
    return TestClient(app)


def _settled(tmp_path):
    sha = _init_repo(tmp_path)
    runtime, old, _ = _pending(tmp_path, target=sha)
    runtime.config.runtime.git.ship_target_branch = "main"
    state = tmp_path / "settled"
    state.mkdir()
    ctx = ProjectContext(tmp_path, tmp_path / "zf.yaml", runtime.config, state)
    ctx.config_path.write_text("project:\n  name: goal-gate-runtime\n  state_dir: settled\n")
    log = EventLog(state / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")
    for event in old.read_all()[:-1]:
        if event.type == "flow.goal.closed":
            event.payload["post_delivery_claims"] = {"DEL": {"owner": "human", "acceptance_id": "DEL",
                                                               "statement": "Review local delivery"}}
        if event.type == "run.goal.completion.claimed":
            event.payload["goal_coverage"] = [{"goal_claim_id": "DEL", "status": "open",
                                               "evidence_stage": "post_delivery"}]
        writer.append(event)
    claim = log.read_all()[-1]

    def gate():
        return run_goal_completion_gate_event(log.read_all(), claim=claim, delivery_policy="ship_candidate",
                                               state_dir=state)

    request = writer.append(gate())
    assert request.type == "run.delivery.requested"
    writer.append(ZfEvent(type="run.delivery.settled", causation_id=request.id, correlation_id=RUN, payload={
        **request.payload, "ship_result": {"target_branch": "main", "source_commit": sha, "final_commit": sha},
        "ship_event_type": "ship.completed"}))
    hold = writer.append(gate())
    assert hold.payload["blockers"] == ["post_delivery_human_review"]
    return ctx, log, gate


def test_delivery_snapshot_reuses_the_read_only_ledger(tmp_path, monkeypatch):
    ctx, log, _ = _settled(tmp_path)
    expected = log.read_all()
    monkeypatch.setattr(log, "read_all", lambda: pytest.fail("A read-only review must not clone the ledger"))
    service = DeliveryReview(ctx, log)
    assert service.snapshot("other") == {}
    assert service.snapshot(RUN)["action"] == "confirm_delivery"
    assert list(log.read_all_readonly()) == expected


def test_web_confirmation_is_bound_to_the_current_receipt(tmp_path):
    ctx, log, gate = _settled(tmp_path)
    client = _client(ctx)
    count = len(log.read_all())
    assert client.get(URL, params={"run_id": "other"}).json() == {}
    view = client.get(URL, params={"run_id": RUN}).json()
    assert view["action"] == "confirm_delivery", view
    assert len(log.read_all()) == count
    body = {**view, "evidence": "signed-audit-1", "acknowledged": True, "reviewed_claim_ids": ["DEL"]}
    assert client.post(URL, json=body).status_code == 403
    readonly = _client(ctx, read_only=True)
    assert "action" not in readonly.get(URL, params={"run_id": RUN}).json()
    assert readonly.post(URL, json=body, headers=HEADERS).status_code == 403
    for changed in ({"target_commit": "moved"}, {"run_id": "x"}, {"event_id": "old"}, {"evidence": "   "},
                    {"acknowledged": False}, {"delivery_event_id": "other"}, {"reviewed_claim_ids": []}):
        assert client.post(URL, json={**body, **changed}, headers=HEADERS).status_code == 409
    assert len(log.read_all()) == count
    reply = client.post(URL, json=body, headers=HEADERS)
    assert reply.status_code == 200, reply.text
    assert client.post(URL, json=body, headers=HEADERS).status_code == 409
    assert len(log.read_all()) == count + 1
    final = gate()
    assert final.type == "run.goal.completed"
    assert final.payload["delivery_review_event_id"] == reply.json()["review_event_id"]


def test_moved_target_invalidates_open_review(tmp_path):
    ctx, log, _ = _settled(tmp_path)
    service = DeliveryReview(ctx, log)
    view = service.snapshot(RUN)
    assert view["action"] == "confirm_delivery"
    _git(tmp_path, "commit", "--allow-empty", "-m", "later")
    assert service.snapshot(RUN)["reason"] == "delivery_commit_mismatch"
    with pytest.raises(ValueError, match="stale_review"):
        service.apply({**view, "evidence": "audit", "acknowledged": True, "reviewed_claim_ids": ["DEL"]})


def test_review_wakes_completion_once_without_shipping_again(tmp_path):
    from types import SimpleNamespace
    from zf.runtime.goal_completion_gate import maybe_complete_run_goal

    ctx, log, _ = _settled(tmp_path)
    service = DeliveryReview(ctx, log)
    snapshot = service.snapshot(RUN)
    service.apply({**snapshot, "evidence": "fixture receipt", "acknowledged": True, "reviewed_claim_ids": ["DEL"]})
    review = log.read_all()[-1]
    runtime = SimpleNamespace(config=ctx.config, event_log=log, state_dir=ctx.state_dir,
                              project_root=ctx.project_root, event_writer=EventWriter(log, default_origin="kernel"))
    for _ in range(2):
        maybe_complete_run_goal(runtime, review)
    types = [e.type for e in log.read_all()]
    assert types.count("run.delivery.requested") == types.count("run.goal.completed") == 1
    assert service.snapshot(RUN) == {}


def test_signoff_history_is_bound_to_the_reviewed_delivery(tmp_path):
    from zf.runtime.operator_inbox import build_operator_inbox

    ctx, log, gate = _settled(tmp_path)
    client = _client(ctx)
    view = client.get(URL, params={"run_id": RUN}).json()
    reply = client.post(URL, json={**view, "evidence": "checked", "acknowledged": True,
                                  "reviewed_claim_ids": ["DEL"]}, headers=HEADERS)
    assert reply.status_code == 200
    invoke = ZfEvent(type="workflow.invoke.accepted", origin="kernel",
                     payload={"workflow_run_id": RUN, "request_id": "original"})
    events = [invoke, *log.read_all(), gate()]
    inbox = build_operator_inbox(ctx.state_dir, events)
    item, = [v for v in inbox["items"] if v.get("owner_route") == "delivery_review"]
    assert item["resolved_event_id"] == reply.json()["review_event_id"]
    assert item["status"] == "approved" and not item["actions"] and not inbox["pending"]
    events[-2].payload["delivery_operation_id"] = "different"
    assert not any(v.get("owner_route") == "delivery_review"
                   for v in build_operator_inbox(ctx.state_dir, events)["items"])
