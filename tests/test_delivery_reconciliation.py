"""Recover only proven local merge results through an authenticated owner decision."""

from collections import Counter

import pytest

from tests.test_delivery_review_routes import HEADERS, RUN, URL
from tests.test_light_delivery_approval import _ready
from tests.test_ship import _git
from zf.core.events import ZfEvent
from zf.runtime.goal_completion_gate import reconcile_run_goal_completion
from zf.runtime.ship import MainLock, ShipService


def _interrupt(root, monkeypatch, *, after_tag=False):
    runtime, client, base, target = _ready(root, kind="issue")
    reconcile_run_goal_completion(runtime)
    approval = client.get(URL, params={"run_id": RUN}).json()
    assert approval["action"] == "approve_delivery"
    assert client.post(URL, headers=HEADERS, json={
        **approval, "acknowledged": True, "evidence": "Original candidate verified",
    }).status_code == 200

    def interrupted(*args, **kwargs):
        raise SystemExit("simulated crash")

    with monkeypatch.context() as patch:
        if after_tag:
            emit = ShipService._emit
            def emit_until_tag(writer, event_type, *args, **kwargs):
                if event_type == "ship.completed":
                    interrupted()
                return emit(writer, event_type, *args, **kwargs)
            patch.setattr(ShipService, "_emit", staticmethod(emit_until_tag))
        else:
            patch.setattr(ShipService, "_run_final_gate", interrupted)
        with pytest.raises(SystemExit):
            reconcile_run_goal_completion(runtime)
    merged = _git(root, "rev-parse", "main")
    assert _git(root, "show", "-s", "--format=%P", merged) == f"{base} {target}"
    monkeypatch.setattr(ShipService, "ship", lambda *a, **k: pytest.fail("unexpected second ship"))
    for _ in range(3):
        reconcile_run_goal_completion(runtime)
    blocked, = (e for e in runtime.event_log.read_all() if e.type == "run.delivery.blocked")
    assert blocked.payload["effect_state"] == "unknown"
    view = client.get(URL, params={"run_id": RUN}).json()
    assert view.get("action") == "reconcile_delivery", view
    assert view["delivered_commit"] == merged and view["original_head"] == base
    assert view["delivery_event_id"] == blocked.id
    return runtime, client, {**view, "acknowledged": True, "evidence": "Both parents and tree verified"}


@pytest.mark.parametrize("after_tag", [True, False])
def test_reconcile_approved_merge_once(tmp_path, monkeypatch, after_tag):
    runtime, client, data = _interrupt(tmp_path, monkeypatch, after_tag=after_tag)
    assert client.post(URL, json=data).status_code == 403
    for field in ("event_id", "run_id", "target_commit", "original_head", "delivered_commit",
                  "branch", "delivery_event_id", "delivery_operation_id", "acknowledged"):
        assert client.post(URL, json={**data, field: "stale"}, headers=HEADERS).status_code == 409
    with MainLock(runtime.state_dir / "locks/main.lock"):
        assert client.post(URL, json=data, headers=HEADERS).status_code == 409
    assert not any(e.type == "ship.completed" for e in runtime.event_log.read_all())
    response = client.post(URL, json=data, headers=HEADERS)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "reconciled"
    assert client.post(URL, json=data, headers=HEADERS).status_code == 409
    for _ in range(3):
        reconcile_run_goal_completion(runtime)
    events = runtime.event_log.read_all()
    counts = Counter(e.type for e in events)
    for kind in ("ship.started", "ship.completed", "run.delivery.requested", "run.delivery.approved",
                 "run.delivery.blocked", "run.delivery.settled", "run.goal.completed"):
        assert counts[kind] == 1, kind
    receipt, = (e for e in events if e.type == "ship.completed")
    settled, = (e for e in events if e.type == "run.delivery.settled")
    assert receipt.causation_id == settled.causation_id
    assert receipt.payload["reconciliation"]["evidence"] == data["evidence"]
    assert settled.payload["ship_event_id"] == receipt.id
    assert _git(tmp_path, "rev-parse", "main") == data["delivered_commit"]
    assert _git(tmp_path, "rev-parse", "refs/tags/" + receipt.payload["final_tag"]) == data["delivered_commit"]
    assert client.get(URL, params={"run_id": RUN}).json() == {}


@pytest.mark.parametrize("fault", ["target", "source", "dirty", "tag", "late_effect", "wrong_tree", "final_gate"])
def test_reconcile_rejects_drift_and_missing_proof(tmp_path, monkeypatch, fault):
    runtime, client, data = _interrupt(tmp_path, monkeypatch)
    if fault == "target":
        _git(tmp_path, "commit", "--allow-empty", "-m", "later")
    elif fault == "source":
        _git(tmp_path, "branch", "-f", "candidate/recover", data["original_head"])
    elif fault == "dirty":
        (tmp_path / "result.txt").write_text("uncommitted edit")
    elif fault == "tag":
        _git(tmp_path, "tag", data["final_tag"], data["original_head"])
    elif fault == "late_effect":
        runtime.event_writer.append(ZfEvent(type="run.manager.action.effect.pending", correlation_id=RUN,
            payload={"run_id": RUN, "workflow_run_id": RUN, "effect_id": "new-effect"}))
    elif fault == "wrong_tree":
        (tmp_path / "result.txt").write_text("other result")
        _git(tmp_path, "commit", "-am", "wrong tree", "--amend")
        data["delivered_commit"] = _git(tmp_path, "rev-parse", "main")
    else:
        runtime.config.runtime.git.ship_final_command = "false"
    assert client.post(URL, json=data, headers=HEADERS).status_code == 409
    assert not any(e.type in ("run.delivery.settled", "ship.completed", "run.goal.completed")
                   for e in runtime.event_log.read_all())


def test_second_interruption_after_recovered_ship_receipt_is_idempotent(tmp_path, monkeypatch):
    from zf.core.events import EventWriter

    runtime, client, data = _interrupt(tmp_path, monkeypatch)
    append = EventWriter.append

    def interrupt(writer, event, **kwargs):
        if event.type == "run.delivery.settled":
            raise OSError("interrupted while settling")
        return append(writer, event, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(EventWriter, "append", interrupt)
        assert client.post(URL, json=data, headers=HEADERS).status_code == 409
    refreshed = client.get(URL, params={"run_id": RUN}).json()
    assert refreshed["action"] == "reconcile_delivery" and refreshed["tag_exists"]
    assert client.post(URL, json={**data, **refreshed}, headers=HEADERS).status_code == 200
    reconcile_run_goal_completion(runtime)
    counts = Counter(e.type for e in runtime.event_log.read_all())
    assert counts["ship.completed"] == counts["run.delivery.settled"] == counts["run.goal.completed"] == 1


def test_late_blocker_before_settlement_prevents_false_confirmation(tmp_path, monkeypatch):
    from zf.core.events import EventWriter

    runtime, client, data = _interrupt(tmp_path, monkeypatch)
    append = EventWriter.append

    def race(writer, event, **kwargs):
        if event.type == "run.delivery.settled":
            append(runtime.event_writer, ZfEvent(type="run.manager.action.effect.pending", correlation_id=RUN,
                payload={"run_id": RUN, "workflow_run_id": RUN, "effect_id": "intervening-effect"}))
        return append(writer, event, **kwargs)

    monkeypatch.setattr(EventWriter, "append", race)
    assert client.post(URL, json=data, headers=HEADERS).status_code == 409
    assert all(e.type != "run.delivery.settled" for e in runtime.event_log.read_all())
