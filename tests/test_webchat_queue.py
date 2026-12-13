"""Durable Main Agent queue handoff across edit, native steer and dispatch."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from zf.core.events import EventLog, ZfEvent
from zf.web import main_bot_runtime, server
from zf.web.agent_runtime_db import database_path
from zf.web.agent_session_runtime import agent_session_process, run_key
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.main_bot_runtime import QUEUE_EDIT_LEASES

ROOT = "/api/projects/default"
QUEUE = ROOT + "/webchat/queue"
EDIT = ROOT + "/main-bot/queue"
RUNTIME = ROOT + "/webchat/runtime?conversation_id=chat&thread_id=main"
SCOPE = dict(project_id="default", conversation_id="chat", thread_id="main")


@pytest.fixture
def running(tmp_path, monkeypatch):
    state = tmp_path / "runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    (state / "feature_list.json").write_text("[]")
    EventLog(state / "events.jsonl").append(ZfEvent(type="loop.started", actor="test"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "token")
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")
    handler = Mock(return_value={"ok": True})
    monkeypatch.setattr(server, "_handle_chat_orchestrator", handler)
    store = AgentTurnStore(state)
    turn, _ = store.submit(
        **SCOPE, backend="codex-headless", permission_profile="workspace_writer",
        idempotency_key="start", request={"payload": {"checkout_id": "root"}},
    )
    claim = store.claim(turn["turn_id"], owner="test")
    store.mark_running(claim)
    key = run_key(**SCOPE, run_id=claim.attempt_id)
    with TestClient(server.create_app(state, project_root=tmp_path), headers={"x-zf-web-token": "token"}) as web:
        def enqueue(message="first", **fields):
            response = web.post(QUEUE, json={
                **SCOPE, "message": message, "idempotency_key": "queue-" + message,
                "source_turn_id": claim.turn_id, "checkout_id": "root", **fields,
            })
            assert response.status_code == 201
            return response.json()["item"]["queue_id"]

        def promote(item, **fields):
            return web.post(f"{ROOT}/webchat/turns/{claim.turn_id}/control", json={
                "operation": "steer", "native_steer": True, "message": "first",
                "queue_id": item, "idempotency_key": "steer", "expected_attempt_id": key.run_id, **fields,
            })

        yield SimpleNamespace(
            web=web, store=store, key=key, claim=claim, handler=handler, enqueue=enqueue, promote=promote,
        )


@pytest.mark.parametrize("outcome", ["delivered", "rejected", "unknown"])
def test_promote_serializes_provider_with_edit_cancel_replay_and_auto_dispatch(running, outcome):
    r = running
    item = r.enqueue()
    entered, release = Event(), Event()
    calls = []

    def steer(message):
        calls.append(message)
        entered.set()
        assert release.wait(10)
        if outcome == "unknown":
            raise TimeoutError()
        return outcome

    process = SimpleNamespace(pid=123, steer=steer)
    with agent_session_process(r.key, provider="codex", process=process), ThreadPoolExecutor(1) as pool:
        future = pool.submit(r.promote, item)
        try:
            assert entered.wait(5)
            assert r.web.get(RUNTIME).json()["queue"][0]["steer_status"] == "pending"
            replay = r.promote(item).json()
            assert not replay["created"] and replay["receipt"]["status"] == "pending"
            assert r.promote(item, idempotency_key="race").status_code == 409
            assert r.web.delete(f"{QUEUE}/{item}").status_code == 409
            assert r.web.patch(f"{EDIT}/{item}", json={"message": "changed"}).status_code == 409
            assert r.web.post(f"{EDIT}/{item}/edit-lease", json={}).status_code == 409
            r.store.settle(r.claim, state="completed")
            assert not r.store.claim_next_queue(**SCOPE, claimed_turn_id="late")
        finally:
            release.set()
        receipt = future.result().json()["receipt"]
    assert receipt["status"] == outcome and receipt["payload"]["queue_id"] == item
    assert calls == ["first"]
    assert r.promote(item).json()["receipt"] == receipt
    assert r.promote("another").status_code == 409
    items = r.web.get(RUNTIME).json()["queue"]
    if outcome == "rejected":
        # The source finished during the failed RPC. Drain the original exactly once.
        assert r.handler.call_count == 1
        assert r.handler.call_args.kwargs["payload"]["source_queue_id"] == item
        assert items == []
    elif outcome == "unknown":
        assert items[0]["state"] == "claimed" and items[0]["steer_status"] == "unknown"
        assert not r.store.claim_next_queue(**SCOPE, claimed_turn_id="late")
        dismissed = r.web.delete(f"{QUEUE}/{item}").json()["item"]
        assert dismissed["state"] == "dismissed" and dismissed["source_turn_id"] == r.claim.turn_id
        assert r.web.get(RUNTIME).json()["queue"] == []
        assert r.promote(item).json()["receipt"] == receipt
        r.handler.assert_not_called()
    else:
        assert items == []
        assert r.web.delete(f"{QUEUE}/{item}").status_code == 409
        r.handler.assert_not_called()


def test_queue_scope_payload_and_lease_guard(running):
    r = running
    item = r.enqueue()
    for fields in ({"native_steer": False}, {"expected_attempt_id": ""}, {"expected_attempt_id": "old"},
                   {"message": "new"}, {"idempotency_key": ""}):
        assert r.promote(item, **fields).status_code == 409
    for i, fields in enumerate((
        {"thread_id": "other"}, {"conversation_id": "other"}, {"checkout_id": "other"},
        {"attachments": [{}]}, {"image_inputs": ["ref"]}, {"permission_profile": "read_only"},
        {"backend": "other"},
    )):
        other = r.enqueue(idempotency_key=f"other-{i}", **fields)
        assert r.promote(other).status_code == 409
    assert r.web.post(f"{EDIT}/{item}/edit-lease", json={}).status_code == 200
    assert r.promote(item).status_code == 409
    assert r.web.delete(f"{QUEUE}/{item}").status_code == 409
    assert r.web.patch(f"{EDIT}/{item}", json={"message": "edited"}).status_code == 200
    assert r.promote(item).status_code == 409
    assert r.promote(item, message="edited").json()["receipt"]["status"] == "unavailable"
    assert r.store.list_queue(**SCOPE)[0]["state"] == "queued"
    process = SimpleNamespace(pid=123, steer=Mock(return_value="delivered"))
    with agent_session_process(r.key, provider="codex", process=process):
        assert r.promote(item, message="edited", idempotency_key="again").json()["receipt"]["status"] == "delivered"
    process.steer.assert_called_once_with("edited")


def test_crashed_steer_is_never_auto_dispatched(running):
    r = running
    item = r.enqueue()
    r.store.apply_control(
        operation="steer", queue_id=item, turn_id=r.claim.turn_id, expected_attempt_id=r.key.run_id,
        idempotency_key="steer", message="first", native_steer=True,
    )
    r.store.settle(r.claim, state="completed")
    recovered = AgentTurnStore(r.store.state_dir)
    recovered.reconcile_queue_claims()
    assert recovered.list_queue(**SCOPE)[0]["steer_status"] == "unknown"
    assert r.promote(item).json()["receipt"]["status"] == "unknown"
    assert not recovered.claim_next_queue(**SCOPE, claimed_turn_id="never")


@pytest.mark.parametrize("save", [False, True])
def test_order_is_durable_and_releasing_the_head_drains_an_idle_thread(running, save):
    r = running
    first, second = r.enqueue(), r.enqueue("second")
    created = {item["queue_id"]: item["created_at"] for item in r.store.list_queue(**SCOPE)}

    def reorder(*ids):
        return r.web.post(f"{EDIT}/reorder", json={**SCOPE, "queue_ids": ids})

    assert reorder(second, second).status_code == 409
    assert reorder(second, first).status_code == 200
    assert {item["queue_id"]: item["created_at"] for item in r.store.list_queue(**SCOPE)} == created
    third = r.enqueue("third")
    assert reorder(second, first).status_code == 409
    assert [i["queue_id"] for i in AgentTurnStore(r.store.state_dir).list_queue(**SCOPE)] == [second, first, third]
    lease = f"{EDIT}/{second}/edit-lease"
    assert r.web.post(lease, json={}).status_code == 200
    assert reorder(first, second, third).status_code == 409
    r.store.settle(r.claim, state="completed")
    assert not r.store.claim_next_queue(**SCOPE, claimed_turn_id="early", is_leased=QUEUE_EDIT_LEASES.is_leased)
    if save:
        assert r.web.patch(f"{EDIT}/{second}", json={"message": "edited"}).status_code == 200
    else:
        assert r.web.post(lease, json={"release": True}).status_code == 200
    assert r.handler.call_count == 1
    payload = r.handler.call_args.kwargs["payload"]
    assert payload["source_queue_id"] == second
    assert payload["message"] == ("edited" if save else "second")
    assert [i["queue_id"] for i in r.store.list_queue(**SCOPE)] == [first, third]
    assert r.store.claim_next_queue(**SCOPE, claimed_turn_id="one")["queue_id"] == first
    assert not r.store.claim_next_queue(**SCOPE, claimed_turn_id="two")


def test_disappearing_editor_wakes_saved_queue_once_after_expiry(running, monkeypatch):
    r = running
    item = r.enqueue()
    r.enqueue("next")
    clock = Mock(return_value=1.0)
    monkeypatch.setattr(main_bot_runtime, "time", SimpleNamespace(monotonic=clock))
    timer = Mock()
    timer.run_in_executor.side_effect = lambda _, function, *args: function(*args)
    monkeypatch.setattr("zf.web.main_bot_routes.get_running_loop", lambda: timer)
    lease = r.web.post(f"{EDIT}/{item}/edit-lease", json={"owner": "closed"}).json()
    delay, fire, *args = timer.call_later.call_args.args
    assert delay >= lease["ttl_seconds"]
    r.store.settle(r.claim, state="completed")
    fire(*args)
    r.handler.assert_not_called()
    clock.return_value = 1.0 + delay
    fire(*args)
    fire(*args)
    r.handler.assert_called_once()
    assert r.handler.call_args.kwargs["payload"]["source_queue_id"] == item
    assert [entry["message"] for entry in r.store.list_queue(**SCOPE)] == ["next"]


def test_stale_editor_cannot_save_or_release_another_lease(running, monkeypatch):
    r = running
    item = r.enqueue()
    lease = f"{EDIT}/{item}/edit-lease"
    clock = Mock(return_value=1.0)
    monkeypatch.setattr(main_bot_runtime, "time", SimpleNamespace(monotonic=clock))
    assert r.web.post(lease, json={"owner": "first"}).status_code == 200
    clock.return_value = 130.0
    stale = {"owner": "first", "message": "stale"}
    assert r.web.patch(f"{EDIT}/{item}", json=stale).status_code == 409
    assert r.web.post(lease, json={"owner": "second"}).status_code == 200
    assert r.web.patch(f"{EDIT}/{item}", json=stale).status_code == 409
    assert r.web.post(lease, json={"owner": "first", "release": True}).status_code == 409
    assert QUEUE_EDIT_LEASES.is_leased(item)
    assert r.store.list_queue(**SCOPE)[0]["message"] == "first"
    assert r.web.patch(f"{EDIT}/{item}", json={"owner": "second", "message": "final"}).status_code == 200
    assert not QUEUE_EDIT_LEASES.is_leased(item)
    assert r.store.list_queue(**SCOPE)[0]["message"] == "final"


def test_existing_v1_reorders_migrate_once_and_do_not_starve_new_enqueues(tmp_path):
    store = AgentTurnStore(tmp_path)
    for message in ("first", "second"):
        store.enqueue(**SCOPE, message=message, idempotency_key=message)
    with sqlite3.connect(database_path(tmp_path)) as db:
        db.execute("ALTER TABLE webchat_queue DROP COLUMN queue_position")
        db.execute("UPDATE webchat_queue SET created_at='2099-01-01T00:00:01.123456Z' WHERE message='first'")
        db.execute("UPDATE webchat_queue SET created_at='2099-01-01T00:00:00.123456Z' WHERE message='second'")
    with ThreadPoolExecutor(2) as pool:
        stores = list(pool.map(AgentTurnStore, [tmp_path, tmp_path]))
    stores[0].enqueue(**SCOPE, message="third", idempotency_key="third")
    rows = stores[1].list_queue(**SCOPE)
    assert [item["message"] for item in rows] == ["second", "first", "third"]
    assert rows[0]["created_at"] == "2099-01-01T00:00:00.123456Z"
    assert stores[1].claim_next_queue(**SCOPE, claimed_turn_id="next")["message"] == "second"


def test_queued_images_wait_for_a_new_turn_and_reach_the_provider_input_resolver(running):
    r = running
    r.store.settle(r.claim, state="completed")
    file = {"kind": "file", "path": "README.md"}
    image = {"name": "shot.png", "data_url": "data:image/png;base64,iVBORw=="}
    item = r.enqueue(attachments=[file, {"kind": "image", "name": "shot.png"}], image_inputs=[image])
    payload = r.handler.call_args.kwargs["payload"]
    assert payload["source_queue_id"] == item and file in payload["attachment_refs"]
    images = main_bot_runtime.resolve_image_inputs_for_attachments(
        r.store.state_dir, r.store.state_dir.parent, payload["attachment_refs"], project_id="default",
    )
    assert [(entry["name"], entry["data"]) for entry in images] == [("shot.png", "iVBORw==")]
