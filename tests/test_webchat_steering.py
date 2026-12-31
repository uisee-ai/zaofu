"""Main Agent delivery receipts are bound to one live provider attempt."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from zf.core.events import EventLog, ZfEvent
from zf.web.agent_session_runtime import agent_session_process, run_key
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.server import create_app

HEADERS = {"x-zf-web-token": "test-token"}
REQUEST = {"operation": "steer", "native_steer": True, "message": "7 x 4", "idempotency_key": "once"}


@pytest.fixture
def running(tmp_path, monkeypatch):
    state = tmp_path / ".zf"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    (state / "feature_list.json").write_text("[]")
    EventLog(state / "events.jsonl").append(ZfEvent(type="loop.started", actor="test"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")
    store = AgentTurnStore(state)
    turn, _ = store.submit(
        project_id="default", conversation_id="cart", thread_id="A",
        backend="codex-headless", permission_profile="workspace_writer", idempotency_key="start",
    )
    claim = store.claim(turn["turn_id"], owner="test")
    store.mark_running(claim)
    key = run_key(project_id="default", conversation_id="cart", thread_id="A", run_id=claim.attempt_id)
    url = f"/api/projects/default/webchat/turns/{claim.turn_id}/control"
    with TestClient(create_app(state, project_root=tmp_path), headers=HEADERS) as web:
        yield web, url, key, store


def test_queue_replays_only_the_original_turn_and_input(running):
    web, url, _, store = running
    payload = {
        "conversation_id": "cart", "thread_id": "A", "checkout_id": "primary",
        "source_turn_id": url.split("/")[-2], "idempotency_key": "queue-once",
        "message": "Which file?", "permission_profile": "read_only",
    }
    queue = "/api/projects/default/webchat/queue"
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: web.post(queue, json=payload), range(2)))
    assert sorted(r.status_code for r in results) == [200, 201]
    assert len({r.json()["item"]["queue_id"] for r in results}) == 1
    for change in ({"checkout_id": "elsewhere"}, {"source_turn_id": "elsewhere"},
                   {"permission_profile": "workspace_writer"}):
        assert web.post(queue, json={**payload, **change}).status_code == 400
    assert len(store.list_queue(project_id="default")) == 1


def test_runtime_advertises_only_a_live_matching_steer_target(running):
    web, _, key, _ = running
    path = "/api/projects/default/webchat/runtime?conversation_id=cart&thread_id="

    def ready(thread="A"):
        return web.get(path + thread).json()["capabilities"]["native_steer"]

    class Process:
        pid = 123
        steer_ready = False

        def steer(self, message):
            pytest.fail("reading capabilities should never send input")

    process = Process()
    assert not ready()
    with agent_session_process(key, provider="codex", process=process):
        assert not ready()
        process.steer_ready = True
        assert ready()
        assert not ready("other")
    assert not ready()


def test_no_live_turn_is_not_sent_or_implicitly_queued(running):
    web, url, key, store = running
    assert web.post(url, json={**REQUEST, "message": ""}).status_code == 409
    assert web.post(url, json={**REQUEST, "expected_attempt_id": "stale"}).status_code == 409
    first = web.post(url, json=REQUEST).json()
    assert first["receipt"]["status"] == "unavailable"
    assert first["receipt"]["attempt_id"] == key.run_id
    assert not store.list_queue(project_id="default")
    assert web.post(url, json=REQUEST).json()["created"] is False
    for change in ({"message": "other"}, {"native_steer": False}):
        assert web.post(url, json={**REQUEST, **change}).status_code == 409
    assert "7 x 4" not in str(store.list_control_receipts(project_id="default"))


@pytest.mark.parametrize("outcome", ["delivered", "rejected", "unknown"])
def test_attempt_scoped_ack_is_durable_and_exactly_one_rpc(running, outcome):
    web, url, key, store = running
    entered = threading.Event()
    release = threading.Event()
    calls = []

    class Process:
        pid = 123

        def steer(self, message):
            calls.append(message)
            entered.set()
            assert release.wait(5)
            if outcome == "unknown":
                raise TimeoutError()
            return outcome

    with agent_session_process(key, provider="codex-headless", process=Process()), ThreadPoolExecutor(2) as pool:
        request = pool.submit(web.post, url, json=REQUEST)
        try:
            assert entered.wait(3)
            pending = web.post(url, json=REQUEST).json()
            assert not pending["created"] and pending["receipt"]["status"] == "pending"
        finally:
            release.set()
        first = request.result().json()
    assert first["receipt"]["status"] == outcome
    assert calls == ["7 x 4"]
    assert web.post(url, json=REQUEST).json()["receipt"] == first["receipt"]
    assert not store.list_queue(project_id="default")
    assert store.list_control_receipts(project_id="default") == [first["receipt"]]


def test_real_route_to_pooled_codex_uses_the_native_turn_precondition(running, tmp_path: Path, monkeypatch):
    from zf.web.codex_app_server_pool import CodexAppServerPool
    from zf.web.headless_agent import CodexHeadlessBackend

    web, url, key, store = running
    script = tmp_path / "fake_codex.py"
    script.write_text("""
import json, sys
from pathlib import Path
def emit(**frame):
    print(json.dumps(dict(jsonrpc="2.0", **frame)), flush=True)
for line in sys.stdin:
    req = json.loads(line)
    if 'id' not in req: continue
    method = req['method']
    if method == 'turn/steer':
        p = req['params']
        if p['threadId'] != 'native' or p.get('expectedTurnId') != 'current':
            emit(id=req['id'], error={'code':-32602,'message':'wrong turn'})
            continue
        if p['input'][0]['text'] == 'deny':
            emit(id=req['id'], error={'code':-32602,'message':'refused'})
            continue
        if p['input'][0]['text'] == 'uncertain':
            emit(id=req['id'], result={'turnId':'other'})
            continue
        emit(id=req['id'], result={'turnId':'current'})
        emit(method='item/agentMessage/delta',params={'threadId':'native','turnId':'current','itemId':'i','delta':'28'})
        emit(method='turn/completed',params={'threadId':'native','turn':{'id':'current','status':'completed'}})
    elif method == 'turn/start':
        emit(id=req['id'], result={'turn':{'id':'current'}})
        Path('started').touch()
    elif method == 'thread/start':
        emit(id=req['id'], result={'thread':{'id':'native'}})
    else:
        emit(id=req['id'], result={})
""")
    pool = CodexAppServerPool()
    monkeypatch.setenv("ZF_CODEX_POOL_ENABLED", "1")
    monkeypatch.setattr("zf.web.codex_app_server_pool.CODEX_APP_SERVER_POOL", pool)
    backend = CodexHeadlessBackend(command=f"{sys.executable} {script}")
    with ThreadPoolExecutor(1) as threads:
        future = threads.submit(backend.run_turn, prompt="7 x 0", cwd=tmp_path, system_prompt="",
            thread_id="A", provider_session_id="", on_session_id=lambda sid: None, on_message=None,
            timeout_s=8, run_id=key.run_id, run_thread_id="A", project_id="default", conversation_id="cart",
            permission_profile="workspace_writer")
        try:
            for _ in range(150):
                if (tmp_path / "started").exists():
                    receipt = web.post(url, json={**REQUEST, "idempotency_key": f"deny-{_}", "message": "deny"}).json()["receipt"]
                    if receipt["status"] != "unavailable":
                        break
                threading.Event().wait(0.02)
            else:
                pytest.fail("provider turn never became available")
            assert receipt["status"] == "rejected"
            mismatch = web.post(url, json={**REQUEST, "idempotency_key": "other", "message": "uncertain"})
            assert mismatch.json()["receipt"]["status"] == "unknown"
            assert web.post(url, json=REQUEST).json()["receipt"]["status"] == "delivered"
            assert future.result(timeout=5).reply == "28"
        finally:
            pool.shutdown_all()
