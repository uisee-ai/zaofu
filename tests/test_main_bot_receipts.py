"""Restart-safe, read-only reconciliation for Main Agent operations."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from tests.test_main_bot_service import _act, _body, _branch, _state, order_project  # noqa: F401
from tests.test_main_bot_worker_followup import AUTH, lab  # noqa: F401
from tests.test_webchat_steering import REQUEST, running  # noqa: F401
from zf.web.agent_session_runtime import agent_session_process
from zf.web.server import create_app


def tracking(thread, handle="b"):
    return {"x-zf-receipt-thread": quote(thread), "x-zf-receipt-id": handle * 32, "x-zf-client-id": "a" * 32}


def lookup(api, thread, handle="b"):
    return f"{api}/threads/{thread}/receipts/{handle * 32}"


def test_lost_worker_response_reopen_web_and_read_same_dispatch_only_once(lab, monkeypatch):
    client, api, report, body, cwd, _, calls, _, _ = lab
    thread = body["thread_id"]
    target = f"{api}/worker-reports/{report.id}/follow-ups"
    headers = {**AUTH, **tracking(thread)}
    # Deliberately discard the result. The new app has only its durable stores.
    assert client.post(target, json=body, headers=headers).status_code in {200, 202}
    assert len(calls) == 1
    state = cwd.parent.parent
    with TestClient(create_app(state, project_root=state.parent)) as reopened:
        journal = state / "web-actions" / "idempotency.jsonl"
        before = (journal.read_bytes(), (state / "events.jsonl").read_bytes())
        path = lookup(api, thread)
        for _ in range(2):
            reply = reopened.get(path, headers=headers)
            assert reply.status_code == 200, reply.text
            data = reply.json()
            assert data["kind"] == "dispatch" and data["status"] == "accepted"
            assert data["state"] == "completed"
            assert set(data) == {"status", "kind", "state", "turn_id"}
            assert body["question"] not in reply.text and "Actual -7" not in reply.text
        assert before == (journal.read_bytes(), (state / "events.jsonl").read_bytes())
        assert reopened.get(path).status_code in {401, 403}
        assert reopened.get(path, headers={**headers, "x-zf-client-id": "f" * 32}).json() == {"status": "unknown"}
        assert reopened.get(lookup(api, "other"), headers=headers).json() == {"status": "unknown"}
        assert reopened.get(lookup(api, thread, "c"), headers=headers).json() == {"status": "unknown"}
        assert reopened.get(lookup("/api/projects/default/main-bot", thread), headers=headers).json() == {"status": "unknown"}
        conflict = reopened.post(target, headers=headers, json={**body, "question": "changed"})
        assert conflict.status_code == 409
        assert reopened.get(path, headers=headers).json() == data
        monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "other")
        assert reopened.get(path, headers={**headers, "x-zf-web-token": "other"}).json() == {"status": "unknown"}
    assert len(calls) == 1


def test_control_and_queue_only_read_original_rows(running):
    client, url, key, _ = running
    api = "/api/projects/default/main-bot"
    headers = tracking("A")
    entered, release = Event(), Event()
    calls = []

    class Process:
        pid = 123

        def steer(self, message):
            calls.append(message)
            entered.set()
            assert release.wait(10)
            return "delivered"

    with agent_session_process(key, provider="codex-headless", process=Process()), ThreadPoolExecutor(1) as pool:
        future = pool.submit(client.post, url, json=REQUEST, headers=headers)
        try:
            assert entered.wait(5)
            assert client.get(lookup(api, "A"), headers=headers).json()["status"] == "pending"
        finally:
            release.set()
        assert future.result().status_code == 200
    receipt = client.get(lookup(api, "A"), headers=headers).json()
    assert receipt["status"] == "provider_received" and receipt["state"] == "running"
    assert calls == [REQUEST["message"]]
    assert client.post(url, headers=headers, json={**REQUEST, "message": "different"}).status_code == 409
    data = {"thread_id": "A", "conversation_id": "cart", "source_turn_id": url.split("/")[-2],
            "message": "private queue text", "idempotency_key": "queue"}
    endpoint = "/api/projects/default/webchat/queue"
    result = client.post(endpoint, json=data, headers=tracking("A", "c"))
    result.raise_for_status()
    check = client.get(lookup(api, "A", "c"), headers=headers)
    assert check.json()["queue_id"] == result.json()["item"]["queue_id"]
    assert "private queue text" not in check.text
    rejected = client.post(endpoint, json={**data, "message": "", "idempotency_key": "no-message"},
                           headers=tracking("A", "d"))
    assert rejected.status_code == 400
    assert client.get(lookup(api, "A", "d"), headers=headers).json()["status"] == "rejected"


def test_project_action_send_and_start_scope(lab):
    client, api, _, body, _, _, calls, _, _ = lab
    thread = body["thread_id"]
    project = api.split("/")[3]
    headers = {**AUTH, **tracking(thread)}
    payload = {"thread_key": thread, "backend": "codex-headless", "message": "test-only",
               "checkout_id": body["checkout_id"], "permission_profile": "read_only", "sync": True}
    envelope = {"project_id": project, "idempotency_key": "test-send", "payload": payload}
    path = f"/api/projects/{project}/actions/chat-orchestrator"
    sent = client.post(path, headers=headers, json=envelope)
    assert sent.status_code == 200, sent.text
    receipt = client.get(lookup(api, thread), headers=headers).json()
    assert receipt["kind"] == "send" and receipt["turn_id"] == sent.json()["turn_id"]
    assert len(calls) == 1
    task = client.post(f"/api/projects/{project}/actions/create-task",
                       headers={**AUTH, **tracking(thread, "e")}, json={
                           "project_id": project, "idempotency_key": "create",
                           "payload": {"title": "Fix negative quantities", "thread_id": thread},
                       })
    assert task.status_code == 201, task.text
    result = client.get(lookup(api, thread, "e"), headers=headers).json()
    assert result["kind"] == "dispatch" and result["status"] == "accepted"
    assert result["task_id"] == task.json()["task_id"]
    startup = client.post(f"/api/projects/{project}/actions/workflow-submit",
                          headers={**AUTH, **tracking(thread, "f")}, json={
                              "project_id": project, "idempotency_key": "missing-request",
                              "payload": {"request_id": "missing"},
                          })
    assert not startup.json()["ok"]
    result = client.get(lookup(api, thread, "f"), headers=headers).json()
    assert result["kind"] == "start" and result["status"] in {"rejected", "unknown"}


def test_service_receipt_does_not_restart_after_stop(order_project):
    from tests.test_main_bot_service import _AUTH
    _, client = order_project
    endpoint = _branch(client, "service-receipt")
    headers = {**_AUTH, **tracking("A")}
    result = client.post(endpoint, json=_body(_state(client, endpoint), "start"), headers=headers)
    result.raise_for_status()
    state = result.json()
    _act(client, endpoint, _body(state, "stop"))
    record = client.get(lookup("/api/projects/default/main-bot", "A"), headers=headers).json()
    assert record == {"status": "accepted", "kind": "service", "service_id": state["service_id"]}
    assert not _state(client, endpoint)["running"]


def test_approved_workflow_submission_checked_without_second_invocation(tmp_path, monkeypatch):
    from tests.test_web_workflow_proposals import _client, _action_body
    from zf.core.events.log import EventLog

    client, state = _client(tmp_path, monkeypatch)
    api = "/api/projects/default/main-bot"
    thread = "orders-chat"
    headers = {"x-zf-web-token": "test-token", **tracking(thread)}
    proposed = client.post("/api/projects/default/actions/workflow-request", headers=headers, json=_action_body(
        "propose", {
            "request_id": "REQ-ORDER", "conversation_id": "kanban-agent:default", "thread_key": thread,
            "kind": "issue", "objective": "Fix order totals and add a regression test",
            "acceptance": ["Three items at 7 cost 21."], "backend": "mock", "allow_missing_env": True,
        },
    ))
    assert proposed.status_code == 202, proposed.text
    draft = proposed.json()
    expected = {k: draft[k] for k in ("request_id", "proposal_ref", "proposal_digest", "intake_ref")}
    submit = _action_body("submit", {**expected, "kind": "issue", "allow_missing_env": True})
    wrong_scope = client.post("/api/projects/default/actions/workflow-submit", json=submit,
                              headers={**headers, **tracking("other", "a")})
    assert wrong_scope.status_code == 409
    accepted = client.post("/api/projects/default/actions/workflow-submit", json=submit,
                           headers={**headers, **tracking(thread, "d")})
    assert accepted.status_code == 202, accepted.text
    for handle, kind in (("b", "dispatch"), ("d", "start")):
        for _ in range(2):
            result = client.get(lookup(api, thread, handle), headers=headers).json()
            assert result["status"] == "accepted" and result["kind"] == kind
            assert result.get("request_id") == draft["request_id"], (result, accepted.text)
    assert sum(event.type == "workflow.invoke.requested" for event in EventLog(state / "events.jsonl").read_all()) == 1


def test_read_only_lookup_rejects_missing_unbound_mismatched_and_interrupted_journals(tmp_path):
    from fastapi import HTTPException, Request

    from zf.web.agent_runtime_db import database_path
    from zf.web.main_bot_receipts import bind_receipt, lookup_receipt, _owner
    from zf.web.projections.common import _payload_hash
    from zf.web.projections.request_util import (
        _complete_idempotency_key, _reserve_idempotency_key, reconcile_pending_idempotency_keys,
    )

    def request(handle):
        return Request({"type": "http", "headers": [
            (k.encode(), v.encode()) for k, v in tracking("orders", handle).items()
        ]})

    state = tmp_path / "isolated-state"
    owner = _owner(request("f"))

    def read(handle):
        return lookup_receipt(state, "demo", "orders", handle * 32, owner)["status"]

    assert read("b") == "unknown"
    assert not database_path(state).exists()
    fields = {"thread_key": "orders", "message": "Private test input"}
    operation = "chat-orchestrator"
    identity = dict(key="first", action=operation, payload_hash=_payload_hash(fields))
    bind_receipt(request("b"), state, "demo", operation, "first", fields, thread="orders")
    assert read("b") == "unknown"
    _reserve_idempotency_key(state, **identity)
    assert read("b") == "pending"
    assert reconcile_pending_idempotency_keys(state) == 1
    assert read("b") == "unknown"

    # A completed action without a browser binding cannot be adopted after the fact.
    _complete_idempotency_key(state, **{**identity, "key": "legacy"}, response={"ok": True})
    with pytest.raises(HTTPException) as denied:
        bind_receipt(request("c"), state, "demo", operation, "legacy", fields, thread="orders")
    assert denied.value.status_code == 409 and read("c") == "unknown"
    # A legacy writer racing our request can win the journal key with different input.
    bind_receipt(request("d"), state, "demo", operation, "other", fields, thread="orders")
    _complete_idempotency_key(state, key="other", action=operation, payload_hash=_payload_hash({"message": "different"}),
                              response={"ok": True, "turn_id": "not-ours"})
    assert read("d") == "unknown"


@pytest.mark.parametrize("fault", ["", "origin", "request", "task", "run", "cause", "duplicate", "order", "missing"])
def test_delayed_workflow_start_requires_the_exact_admission(fault):
    from zf.core.events import ZfEvent
    from zf.web.main_bot_receipts import _admitted_submission

    payload = {"request_id": "request", "task_id": "T", "workflow_run_id": "run"}
    invoke = ZfEvent(type="workflow.invoke.requested", actor="web", payload=payload)
    admitted = ZfEvent(type="run.admission.admitted", origin="kernel", causation_id=invoke.id,
                       payload={**payload, "source_event_id": invoke.id})
    events = [invoke, admitted]
    if fault == "origin":
        admitted.origin = "worker"
    if fault in {"request", "task", "run"}:
        admitted.payload[{"request": "request_id", "task": "task_id", "run": "workflow_run_id"}[fault]] = "wrong"
    if fault == "cause":
        admitted.causation_id = "different"
    if fault == "duplicate":
        events.append(admitted)
    if fault == "order":
        events.reverse()
    if fault == "missing":
        events.pop()
    assert _admitted_submission(events, invoke.id, "request") == ("" if fault else "run")
