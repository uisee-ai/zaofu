"""Exercise live service capture, the production chat route and independently repeated checks."""
from pathlib import Path
import shutil

import pytest

from tests.test_main_bot_service import _AUTH, _SERVER, _act, _body, _branch, _reachable, _state, order_project  # noqa: F401
from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.main_bot_page_capture import capture_page
from zf.web.main_bot_page_review import page_action

_PAGE = "/api/projects/default/main-bot/threads/orders/page-review"
_HTML = """<html><body><h1>Cart</h1><output id="total">Total 10</output>
<form><input value="secret"><p>Hidden password</p></form><p>token=my-secret</p>
<script>document.title="no actions";</script></body></html>"""


@pytest.fixture
def running(order_project, monkeypatch):
    ctx, client = order_project
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")
    endpoint = _branch(client, "page")
    directory = Path(_state(client, endpoint)["cwd"])
    (directory / "order").write_text(_HTML)
    (directory / "server.py").write_text(_SERVER.replace(
        "self.end_headers()", "self.send_header('Content-Type', 'text/html'); self.end_headers()"))
    (directory / "order.test.cjs").write_text(
        "require('node:test')('order', () => require('node:assert').match("
        "require('node:fs').readFileSync('order','utf8'), /Total 21/));")
    for operation in ["prepare", "start"]:
        _act(client, endpoint, _body(_state(client, endpoint), operation))
    live = _reachable(client, endpoint)
    scope = {key: live[key] for key in ("checkout_id", "service_id")}
    yield ctx, client, endpoint, directory, scope


def prepare(client, scope, visual=False):
    response = client.post(_PAGE, json={**scope, "action": "capture", "visual": visual}, headers=_AUTH)
    assert response.status_code == 200, response.text
    page = response.json()
    if visual:
        assert page["blocked"] >= 1
    assert "my-secret" not in response.text and "Hidden password" not in response.text
    total, = [entry for entry in page["entries"] if entry["text"] == "Total 10"]
    return {**scope, "action": "prepare", "visual": visual, "head": page["head"], "tree": page["tree"],
            "target": total["target"], "target_id": total["target_id"], "fingerprint": total["fingerprint"],
            "include_url": False, "include_target": True, "include_image": visual,
            "expected": "Total 21", "steps": "Use quantity 3 and unit price 7"}


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_live_evidence_original_thread_and_recheck(running, monkeypatch):
    ctx, client, _, directory, scope = running
    b = _branch(client, "copy")
    other = Path(_state(client, b)["cwd"])
    (other / "order").write_text("copy")
    captured = []
    review = _PAGE.replace("page-review", "review")

    def check(name):
        view = client.get(review, headers=_AUTH, params={"checkout_id": scope["checkout_id"]}).json()
        test, = view["tests"]
        res = client.post(review + "/checks", headers=_AUTH, json={
            **test, "tree": view["workspace_tree"], "head": view["head"], "checkout_id": scope["checkout_id"],
            "request_id": name, "confirmed": True,
        })
        assert res.status_code == 200, res.text

    check("before")
    evidence = prepare(client, scope)
    recorded = client.post(_PAGE, json=evidence, headers=_AUTH)
    assert recorded.status_code == 200, recorded.text
    note = recorded.json()
    assert "127.0.0.1" not in note["message"]
    assert "Total 10" in note["message"] and "Total 21" in note["message"]
    evidence_file = ctx.state_dir / "artifacts/main-agent/page-observations" / (note["key"] + ".json")
    original = evidence_file.read_bytes()

    class Backend:
        def available(self):
            return True

        def run_turn(self, *, prompt, cwd, thread_id, **kwargs):
            captured.append((cwd, prompt))
            (cwd / "order").write_text(_HTML.replace("Total 10", "Total 21"))
            return HeadlessTurnResult(ok=True, status="completed", backend="codex-headless", thread_id=thread_id,
                                      provider_session_id="sid", reply="Updated", messages=[], usage={})

    def agent(**kwargs):
        return KanbanHeadlessAgent(state_dir=ctx.state_dir, project_root=ctx.project_root,
                                   backends={"codex-headless": Backend()})

    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent", agent)

    def send(thread):
        return client.post("/api/actions/chat-orchestrator", headers=_AUTH, json={
            "project_id": "default", "thread_key": thread, "checkout_id": scope["checkout_id"],
            "backend": "codex-headless", "permission_profile": "workspace_writer",
            "message": note["message"], "page_annotation": {"service_id": scope["service_id"], "key": note["key"]},
            "sync": True,
        })

    assert send("other").status_code == 409
    sent = send("orders")
    assert sent.status_code == 200, sent.text
    assert len(captured) == 1 and captured[0][0] == directory and "Total 10" in captured[0][1]
    assert send("orders").status_code == 409 and len(captured) == 1

    # The live service permits chat writes, automatic snapshots, and previews.
    # Only file restoration needs the exclusive worktree lease.
    thread = _PAGE.removesuffix("/page-review")
    checkpoint, = client.get(thread + "/checkpoints").json()["checkpoints"]
    rewind = {"checkout_id": scope["checkout_id"], "checkpoint_id": checkpoint["checkpoint_id"]}
    preview = client.post(thread + "/rewind/preview", headers=_AUTH, json=rewind)
    assert preview.status_code == 200 and preview.json()["overwrite"] == ["order"]
    blocked = client.post(thread + "/rewind", headers=_AUTH, json={
        **rewind, "restore_files": True, "preview_version": preview.json()["preview_version"],
    })
    assert blocked.status_code == 409 and "worktree is in use" in blocked.json()["detail"]
    assert "Total 21" in (directory / "order").read_text()
    check("after")
    replay = {**scope, "action": "recheck", "key": note["key"]}
    result = client.post(_PAGE, json=replay, headers=_AUTH)
    assert result.status_code == 200, result.text
    proof = result.json()
    assert (proof["before"], proof["actual"]) == ("Total 10", "Total 21")
    assert "order" in proof["diff"]["diff"] and proof["diff"]["base_tree"] != proof["tree"]
    passed, failed = proof["checks"]
    assert (passed["status"], failed["status"]) == ("passed", "failed")
    assert passed["previous_failure_id"] == failed["id"] and not passed["stale"] and failed["stale"]
    assert (other / "order").read_text() == "copy" and (ctx.project_root / "order").read_text() == "10"
    (directory / "order").write_text(_HTML.replace("Cart", "Another order"))
    assert client.post(_PAGE, json=replay, headers=_AUTH).status_code == 409
    (directory / "order").write_text(_HTML.replace('id="total"', 'id="subtotal"'))
    assert client.post(_PAGE, json=replay, headers=_AUTH).status_code == 409
    assert evidence_file.read_bytes() == original


def test_binding_changes_and_access(running):
    ctx, client, endpoint, directory, scope = running
    assert client.post(_PAGE, json={**scope, "action": "capture"}).status_code in (401, 403)
    evidence = prepare(client, scope)
    assert client.post(_PAGE, json={**evidence, "expected": "token=xyz"}, headers=_AUTH).status_code == 409
    assert client.post(_PAGE, json={**evidence, "fingerprint": "wrong"}, headers=_AUTH).status_code == 409
    (directory / "order").write_text("unrelated")
    assert client.post(_PAGE, json=evidence, headers=_AUTH).status_code == 409
    _act(client, endpoint, _body(_state(client, endpoint), "stop"))
    assert client.post(_PAGE, json=evidence, headers=_AUTH).status_code == 409
    with pytest.raises(ValueError):
        page_action(ctx, "default", "orders", {})


@pytest.mark.parametrize("url", ["http://external.invalid/", "http://127.0.0.1:9000/?token=abc",
                                 "http://user:pwd@127.0.0.1:9000/", "http://127.0.0.1:80/pay"])
def test_capture_never_accepts_external_or_mutating_routes(url):
    with pytest.raises(ValueError):
        capture_page(url, visual=False)


@pytest.mark.host
def test_isolated_visual_selection_and_cropped_evidence(running):
    _, client, _, directory, scope = running
    (directory / "order").write_text(_HTML.replace("Total 10", "loading").replace("document.title=\"no actions\";", """
        fetch('/pay', {method:'POST'}); document.querySelector('#total').innerText='Total 10';
    """))
    req = prepare(client, scope, visual=True)
    saved = client.post(_PAGE, json=req, headers=_AUTH)
    assert saved.status_code == 200, saved.text
    assert saved.json()["image"].startswith("iVBOR")
    (directory / "order").write_text(_HTML.replace("Total 10", "Total 21"))
    proof = client.post(_PAGE, headers=_AUTH, json={**scope, "action": "recheck", "key": saved.json()["key"]})
    assert proof.status_code == 200, proof.text
    assert proof.json()["before_image"] == saved.json()["image"]
    assert proof.json()["actual"] == "Total 21" and proof.json()["image"] != saved.json()["image"]
