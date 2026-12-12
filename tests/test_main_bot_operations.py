"""Two independent browser profiles, a temporary Git project, and real application routes."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.test_main_bot_service import _API, _AUTH, _branch, _git, _state, order_project  # noqa: F401
from zf.core.events.factory import event_log_from_project
from zf.web import main_bot_analysis, main_bot_ci, main_bot_handoff, main_bot_operations  # noqa: F401
from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.server import create_app

_BASE = "/api/projects/default/main-bot"
_OP = _BASE + "/threads/orders/operations/"
_HANDOFF = _OP + "handoff"


def start(client):
    res = client.post(_OP + "register", headers=_AUTH)
    assert res.status_code == 200, res.text
    return res.json()["browser"]


def transfer(client, checkout, action="view", previous=None, status=200, **kwargs):
    data = {"action": action, "checkout_id": checkout}
    if previous:
        data.update(version=previous["version"], revision=previous["handoff"].get("revision", ""))
    res = client.post(_HANDOFF, headers=_AUTH, json={**data, **kwargs})
    assert res.status_code == status, res.text
    return res.json()


def test_transfer_fences_old_operator_and_preserves_other_worktrees(order_project):
    ctx, alice = order_project
    root = ctx.project_root
    endpoint = _branch(alice, "amount")
    tree = _state(alice, endpoint)
    checkout = tree["checkout_id"]
    cwd = Path(tree["cwd"])
    (cwd / "order").write_text("21")
    (cwd / "unrun.test.cjs").write_text("require('node:test')('order',()=>{});")
    assert alice.post(_OP + "register").status_code in (401, 403)
    first = start(alice)
    with TestClient(alice.app) as bob:
        second = start(bob)
        assert first != second and start(alice) == first
        view = transfer(alice, checkout)
        assert view["branch"] == "amount" and view["untested"] == ["unrun.test.cjs"]
        assert {f["path"] for f in view["files"]} == {"order", "unrun.test.cjs"}
        claimed = transfer(alice, checkout, "claim", view)
        transfer(bob, checkout, "release", claimed, status=409)
        offer = transfer(alice, checkout, "offer", claimed, recipient=second, next_step="test negative quantities")
        transfer(alice, checkout, "accept", offer, status=409)
        (cwd / "order").write_text("22")
        transfer(bob, checkout, "accept", transfer(bob, checkout), status=409)
        updated = transfer(alice, checkout, "offer", transfer(alice, checkout), recipient=second, next_step="check price")
        accepted = transfer(bob, checkout, "accept", updated)
        assert accepted["handoff"]["owner"] == second
        assert accepted["handoff"]["next_step"] == "check price"
        assert accepted["history"][0]["previous"] == first
        transfer(bob, checkout, "accept", updated, status=409)
        payload = {"project_id": "default", "checkout_id": checkout, "thread_key": "orders", "message": "test"}
        assert alice.post("/api/actions/chat-orchestrator", headers=_AUTH, json=payload).status_code == 403
        assert alice.post("/api/projects/default/actions/chat-orchestrator", headers=_AUTH, json={
            "project_id": "default", "payload": {**payload, "thread_key": "another"},
        }).status_code == 403
        queue = "/api/projects/default/webchat/queue"
        body = {**payload, "thread_id": "orders", "conversation_id": "kanban-agent:default", "idempotency_key": "q1"}
        assert alice.post(queue, headers=_AUTH, json=body).status_code == 403
        assert alice.post("/api/projects/default/terminal-sessions", headers=_AUTH,
                          json={"checkout_id": checkout}).status_code == 403
        assert alice.post(endpoint, headers=_AUTH, json={}).status_code == 403
        assert bob.post(endpoint, headers=_AUTH, json={}).status_code == 422
        assert bob.post(queue, json=body).status_code in (401, 403)
        assert bob.post(queue, headers=_AUTH, json=body).status_code == 201
        transfer(bob, checkout, "release", accepted, status=409)
        assert (root / "order").read_text() == "10" and (cwd / "order").read_text() == "22"
        primary = alice.get(_API).json()["default_id"]
        assert alice.post(_API + "/" + primary + "/service", headers=_AUTH, json={}).status_code == 422
        with TestClient(create_app(ctx.state_dir, project_root=root, config=ctx.config)) as after:
            assert after.post(queue, headers=_AUTH, json=body).status_code == 403
            after.cookies.update(bob.cookies)
            assert transfer(after, checkout)["handoff"]["owner"] == second


def test_only_owner_can_release_after_external_branch_change(order_project):
    ctx, owner = order_project
    checkout = owner.get(_API).json()["default_id"]
    start(owner)
    transfer(owner, checkout, "claim", transfer(owner, checkout))
    _git(ctx.project_root, "switch", "-qc", "renamed")
    changed = owner.get(_API).json()["default_id"]
    assert changed != checkout
    with TestClient(owner.app) as other:
        start(other)
        assert other.post("/api/projects/default/terminal-sessions", headers=_AUTH, json={}).status_code == 403
        transfer(other, changed, "release", transfer(other, changed), status=409)
    assert not transfer(owner, changed, "release", transfer(owner, changed))["handoff"]


def wait_ci(client, head, run):
    checkout = client.get(_API).json()["default_id"]
    binding = dict(repository="shop/orders", run_id=run, step="verify", check="node", head=head)
    response = client.post(_OP + "ci-wait", headers=_AUTH, json={**binding, "checkout_id": checkout})
    assert response.status_code == 200, response.text
    data = response.json()
    return (_BASE + "/ci/" + data["id"] + "/result", {"x-zf-ci-token": data["callback_token"]}, binding)


def test_ci_deduplication_provenance_and_late_versions(order_project):
    ctx, client = order_project
    root = ctx.project_root
    old, old_key, previous = wait_ci(client, _git(root, "rev-parse", "HEAD"), "one")
    (root / "order").write_text("21")
    _git(root, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm",
         "test: change order", "--", "order")
    path, key, fields = wait_ci(client, _git(root, "rev-parse", "HEAD"), "two")
    evidence = {**fields, "result": "failed", "summary": "negative quantity", "failed_tests": ["order.test.cjs"],
                "source_ref": "build/2/test.log"}
    assert client.post(path, headers=_AUTH, json=evidence).status_code == 403
    assert client.post(path, headers=old_key, json=evidence).status_code == 403
    for k in fields:
        assert client.post(path, headers=key, json={**evidence, k: "other"}).status_code == 409
    assert client.post(path, headers=key, json={**evidence, "source_ref": ""}).status_code == 422
    assert main_bot_ci.ci_summary(ctx.state_dir, "default", "orders")[0]["status"] == "needs_evidence"
    assert client.post(path, headers=key, json={**evidence, "summary": "TOKEN=do-not-store"}).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: client.post(path, headers=key, json=evidence).json(), range(2)))
    assert sorted(r["duplicate"] for r in results) == [False, True]
    assert client.post(path, headers=key, json={**evidence, "summary": "changed"}).status_code == 409
    assert client.post(old, headers=old_key, json={
        **previous, "result": "passed", "summary": "suite passed", "source_ref": "build/1/log",
    }).status_code == 200
    current, prior = main_bot_ci.ci_summary(ctx.state_dir, "default", "orders")
    assert (current["status"], prior["status"]) == ("failed", "passed")
    assert current["head"] != prior["head"] and current["failed_tests"] == ["order.test.cjs"]
    assert main_bot_ci.ci_summary(ctx.state_dir, "default", "another") == []
    log = event_log_from_project(ctx.state_dir, config=ctx.config)
    events = [e for e in log.read_all() if e.payload.get("action") == "main-agent-ci-result"]
    assert len(events) == 2 and key["x-zf-ci-token"] not in (ctx.state_dir / "events.jsonl").read_text()
    (ctx.state_dir / current["evidence_ref"]).write_text("corrupted")
    assert main_bot_ci.ci_summary(ctx.state_dir, "default", "orders")[0]["status"] == "needs_evidence"


@pytest.mark.parametrize("kind,mode", [
    ("mode", "worker"), ("impact", "workflow"), ("ci", "direct"), ("bug", "direct"),
])
def test_agent_analysis_checked_without_dispatch(order_project, monkeypatch, kind, mode):
    ctx, client = order_project
    root = ctx.project_root
    checkout = client.get(_API).json()["default_id"]
    calls = []
    advice = dict(mode=mode, reason="Scope", tasks=[], files=["order"], tests=["order.test.cjs"],
                  risks=["unknown negative input"], questions=[], steps=["test with quantity -1"])
    class Backend:
        def available(self):
            return True

        def run_turn(self, *, prompt, cwd, thread_id, **kwargs):
            calls.append((prompt, cwd, thread_id, kwargs))
            return HeadlessTurnResult(ok=True, status="completed", backend="codex-headless", thread_id=thread_id,
                                      provider_session_id="s", reply=json.dumps(advice), messages=[], usage={})
    def provider(**kwargs):
        return KanbanHeadlessAgent(state_dir=ctx.state_dir, project_root=root, backends={"codex-headless": Backend()})
    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent", provider)
    payload = {"checkout_id": checkout, "kind": kind, "backend": "codex-headless", "objective": "Reject negatives"}
    if kind == "ci":
        path, key, fields = wait_ci(client, _git(root, "rev-parse", "HEAD"), "run")
        outcome = client.post(path, headers=key, json={**fields, "result": "failed", "source_ref": "logs/test",
                                                        "summary": "negative quantity failed"})
        payload["check_id"] = outcome.json()["id"]
    url = _OP + "analyze"
    assert client.post(url, headers=_AUTH, json=payload).status_code == 409
    payload["confirmed"] = True
    if kind == "bug":
        payload["image_data_url"] = "data:image/png;base64,ZmFrZQ=="
        assert client.post(url, headers=_AUTH, json=payload).status_code == 409
        payload["image_data_url"] = (
            "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
            "+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
    result = client.post(url, headers=_AUTH, json=payload)
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["advice"] == advice and len(calls) == 1 and calls[0][1] == root
    assert "Reject negatives" in calls[0][0]
    assert calls[0][3]["strict_read_only"] is True
    if kind == "ci":
        assert "negative quantity failed" in calls[0][0] and data["ci"]["evidence_ref"]
    assert (ctx.state_dir / data["artifact_ref"]["ref"]).is_file()
    verify = {**payload, "verify_version": data["version"], "verify_ref": data["artifact_ref"]["ref"]}
    if kind == "bug":
        encoded = payload["image_data_url"].split(",")[1]
        assert calls[0][3]["image_inputs"][0]["data"] == encoded
        assert encoded not in calls[0][0]
        assert encoded not in (ctx.state_dir / data["artifact_ref"]["ref"]).read_text()
        assert encoded not in (ctx.state_dir / "events.jsonl").read_text()
        assert client.post(url, headers=_AUTH, json={**verify, "image_data_url": ""}).status_code == 409
    assert client.post(url, headers=_AUTH, json=verify).status_code == 200
    assert client.post(url, headers=_AUTH, json={**verify, "verify_ref": "../other"}).status_code == 409
    artifact = ctx.state_dir / data["artifact_ref"]["ref"]
    artifact.write_text("{}")
    assert client.post(url, headers=_AUTH, json=verify).status_code == 409
    assert len(calls) == 1
    (root / "order").write_text("changed")
    assert client.post(url, headers=_AUTH, json=verify).status_code == 409
    advice["tasks"] = ["other-thread"]
    assert client.post(url, headers=_AUTH, json=payload).status_code == 409
    assert not any(e.type == "workflow.invoke.accepted" for e in event_log_from_project(ctx.state_dir).read_all())
