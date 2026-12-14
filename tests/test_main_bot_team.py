"""Exercise parent dispatch through the registered WebChat action and frozen Git review."""

from pathlib import Path
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from zf.web.chat_checkout import checkout_catalog
from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.server import create_app

API = "/api/projects/default/main-bot"
TEAM = API + "/threads/orders/team"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr("zf.web.main_bot_providers._operator_backend_command_status", lambda key: (True, ""))
    monkeypatch.setattr("zf.web.main_bot_providers._login", lambda key: "unknown")
    root = tmp_path / "repo"
    state = tmp_path / "state"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    (state / "events.jsonl").touch()
    root.mkdir()
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "team-test")
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")

    def git(*args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=tests@example.invalid",
                        *args], cwd=root, check=True)

    git("init", "-q", "-b", "main")
    git("commit", "--allow-empty", "-qm", "fixture")
    git("worktree", "add", "-q", "-b", "isolated", str(tmp_path / "linked"))
    tree = next(t for t in checkout_catalog(root)["worktrees"] if t["linked"])
    prompts = []

    class Backend:
        backend_id = "codex-headless"

        def available(self):
            return True

        def run_turn(self, *, prompt: str, cwd: Path, thread_id: str, **kwargs):
            prompts.append(prompt)
            if "render preview" in prompt:
                (cwd / "index.html").write_text(
                    '<button onclick="bad()">Review</button><script>bad()</script>'
                    '<img src="https://example.invalid"><meta http-equiv="refresh" content="0">'
                )
            elif "diagnose" not in prompt:
                (cwd / "note.txt").write_text(f"v{len(prompts)}\n")
            return HeadlessTurnResult(ok=True, status="completed", backend=self.backend_id, thread_id=thread_id,
                                      provider_session_id="test-session", reply="Recorded", messages=[], usage={})

    def agent(**kwargs):
        return KanbanHeadlessAgent(state_dir=state, project_root=root, backends={"codex-headless": Backend()})

    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent", agent)
    client = TestClient(create_app(state, project_root=root))
    assert client.post(TEAM, content=b"invalid").status_code in {401, 403}
    client.headers.update({"x-zf-web-token": "team-test"})
    created = client.post(API + "/threads", json={"thread_id": "orders"})
    assert created.is_success, created.text
    body = dict(action="dispatch", role="develop", name="Lin", backend="codex-headless", message="first",
                checkout_id=tree["id"], head=tree["head"], request_id="initial")
    yield client, body, prompts, Path(tree["path"])
    client.close()


def complete(client, body):
    result = client.post(TEAM, json=body)
    assert result.is_success, result.text
    for _ in range(150):
        members = client.get(TEAM).json()["members"]
        if members and members[-1]["turns"][-1]["state"] == "completed":
            break
        time.sleep(0.05)
    assert members, result.text
    turn = members[-1]["turns"][-1]
    assert turn["state"] == "completed", turn
    view = client.get(TEAM, params={"turn_id": turn["turn_id"]})
    assert view.is_success, view.text
    return members[-1], turn, view.json()


def test_team_round_trip(lab):
    client, body, prompts, root = lab
    member, first, view = complete(client, body)
    assert first["answer"] == "Recorded" and view["can_accept"] and view["files"][0]["path"] == "note.txt"
    assert client.post(TEAM, json=body).json()["replayed"] and len(prompts) == 1
    assert client.post(TEAM, json={**body, "message": "reuse"}).status_code == 409
    assert client.get(TEAM.replace("orders", "other"), params={"turn_id": first["turn_id"]}).status_code == 404
    assert not any(t["thread_id"] == member["id"] for t in client.get(API + "/overview").json()["threads"])
    action = dict(action="accept", member=member["id"], previous=first["turn_id"],
                  version=view["version"], request_id="accept")
    assert client.post(TEAM, json={**action, "version": "bad"}).status_code == 409
    _, second, newer = complete(client, {**action, "request_id": "next", "action": "revise",
                                        "area": "diff", "message": "second"})
    assert "second" in prompts[-1] and second["previous"] == first["turn_id"]
    assert client.post(TEAM, json=action).status_code == 409
    history = client.get(TEAM, params={"turn_id": first["turn_id"]}).json()
    assert not history["can_review"] and history["rows"] == view["rows"]
    action.update(previous=second["turn_id"], version=newer["version"])
    (root / "note.txt").write_text("changed")
    assert client.post(TEAM, json=action).status_code == 409
    (root / "note.txt").write_text("v2\n")
    result = client.post(TEAM, json=action)
    assert result.is_success, result.text
    assert client.post(TEAM, json=action).json()["replayed"]
    assert client.post(TEAM, json={**action, "request_id": "again"}).status_code == 409
    assert client.get(TEAM).json()["members"][0]["turns"][-1]["acceptance"]["id"] == result.json()["action_id"]


def test_team_rejects_unbound_actions(lab):
    client, body, prompts, _ = lab
    for change in ({"role": "root"}, {"backend": "unavailable"}, {"message": ""}, {"head": "bad"}):
        assert client.post(TEAM, json={**body, **change}).status_code in (400, 409)
    assert client.post(TEAM.replace("orders", "unknown"), json=body).status_code == 409
    assert not prompts
    member, turn, view = complete(client, {**body, "role": "review", "message": "diagnose"})
    assert not view["files"] and view["can_accept"]
    assert client.post(TEAM, json={"action": "message", "previous": turn["turn_id"], "member": "unknown",
                                   "request_id": "follow", "message": "bad"}).status_code == 404
    assert member["role"] == "review"


def test_team_static_preview_and_primary_checkout(lab):
    client, body, _, linked = lab
    primary = next(t for t in checkout_catalog(linked)["worktrees"] if not t["linked"])
    refused = client.post(TEAM, json={**body, "checkout_id": primary["id"], "head": primary["head"]})
    assert refused.status_code == 409
    _, _, view = complete(client, {**body, "message": "render preview"})
    assert view["preview"]["before"] == ""
    page = view["preview"]["after"]
    assert "<button>Review</button>" in page and "default-src 'none'" in page
    assert all(token not in page for token in ("onclick", "script>", "bad()", "https:", "refresh"))


def test_team_no_change_does_not_create_a_delivery(lab):
    client, body, _, _ = lab
    member, turn, view = complete(client, {**body, "message": "diagnose"})
    assert not view["can_accept"]
    assert client.post(TEAM, json={
        "action": "accept", "member": member["id"], "previous": turn["turn_id"],
        "request_id": "noop", "version": view["version"],
    }).status_code == 409


def test_team_occupied_worktree_and_parent_approval(lab):
    from zf.web.agent_turn_store import AgentTurnStore

    client, body, _, linked = lab
    member, _, _ = complete(client, body)
    state = linked.parent / "state"
    store = AgentTurnStore(state)
    request = {**body, "name": "Test", "request_id": "parallel"}
    # Hold the dispatch at the real broker until the parent responds.
    from unittest.mock import patch
    from zf.web.main_bot_runtime import TOOL_APPROVAL_BROKER

    def waiting(self, **kwargs):
        tid = kwargs["context"]["turn_id"]
        answer = TOOL_APPROVAL_BROKER.request_and_wait(
            state_dir=state, turn_id=tid, attempt_id=store.get(tid)["current_attempt_id"],
            tool_name="Edit", tool_input={"path": "note.txt"}, session_scope="", timeout_s=5,
        )
        return HeadlessTurnResult(ok=True, status="completed", backend="codex-headless", thread_id=member["id"],
                                  provider_session_id="pending", reply=answer["decision"], messages=[], usage={})

    with patch.object(KanbanHeadlessAgent, "run_turn", waiting):
        response = client.post(TEAM, json=request)
        assert response.is_success, response.text
        tid = response.json()["turn_id"]
        for _ in range(100):
            pending = store.list_interactions(turn_id=tid, status="pending")
            if pending:
                break
            time.sleep(.025)
        item, = pending
        overview = client.get(API + "/overview").json()
        parent = next(t for t in overview["threads"] if t["thread_id"] == "orders")
        assert parent["pending_count"] == 1 and parent["bucket"] == "needs_you" and parent["has_team"]
        assert client.post(TEAM, json={**body, "name": "Other", "request_id": "another"}).status_code == 409
        decision = client.post("/api/projects/default/webchat/interactions/" + item["interaction_id"] + "/answer",
                               json={**{k: item[k] for k in ("currentness", "revision", "request_digest")},
                                     "response": {"decision": "decline", "approved": False}})
        assert decision.is_success and decision.json()["consumed"]
        for _ in range(100):
            if store.get(tid)["state"] == "completed":
                break
            time.sleep(.025)
        assert store.get(tid)["state"] == "completed"

@pytest.fixture
def comparison(lab, tmp_path):
    from zf.web.agent_conversation_store import AgentConversationStore

    client, dispatch, prompts, linked = lab
    root = tmp_path / "repo"
    (root / "demo.test.mjs").write_text('import test from "node:test"; test("demo", () => {});')
    (root / "baseline.txt").write_text("historical")
    checkout = checkout_catalog(root)["default_id"]
    response = client.post("/api/actions/chat-orchestrator", json={
        "project_id": "default", "thread_key": "orders", "turn_id": "anchor",
        "conversation_id": "kanban-agent:default", "message": "anchor",
        "checkout_id": checkout, "backend": "codex-headless", "sync": True,
    })
    assert response.is_success, response.text
    store = AgentConversationStore(tmp_path / "state")
    messages = store.list_messages(project_id="default", conversation_id="kanban-agent:default",
                                   thread_id="orders")["items"]
    msg = next(m for m in messages if m["role"] == "assistant")
    (root / "baseline.txt").write_text("newer")
    (root / "demo.test.mjs").unlink()
    preview = dict(action="compare_preview", checkout_id=checkout, message_id=msg["message_id"])
    result = client.post(TEAM, json=preview)
    assert result.is_success, result.text
    data = result.json()
    assert len(data["tests"]) == 1
    body = {**preview, "source": data["source"], "action": "compare_start", "test": data["tests"][0],
            "A": dispatch["backend"], "B": dispatch["backend"], "message": "same assignment", "request_id": "g1"}
    return client, root, prompts, body, store


def comparison_result(client, group, count):
    for _ in range(60):
        result = client.get(TEAM, params={"group_id": group})
        assert result.is_success, result.text
        candidates = result.json()["candidates"]
        if sum(bool(c.get("delivery")) for c in candidates) == count:
            return candidates
        time.sleep(.05)
    pytest.fail(str(candidates)[:1500])


def test_compare_frozen_forks_and_retry(comparison, monkeypatch):
    from zf.web import main_bot_compare as compare

    client, root, prompts, body, store = comparison
    start = compare.select_branch
    calls = []

    def fail_second(*args, **kwargs):
        calls.append(kwargs["branch"])
        if len(calls) == 2:
            raise ValueError("Fixture checkout failed")
        return start(*args, **kwargs)

    monkeypatch.setattr(compare, "select_branch", fail_second)
    result = client.post(TEAM, json=body)
    assert result.is_success, result.text
    group = result.json()["group_id"]
    assert client.post(TEAM, json=body).json()["replayed"]
    assert client.post(TEAM, json={**body, "message": "different"}).status_code == 409
    assert client.get(TEAM.replace("orders", "other"), params={"group_id": group}).status_code == 404
    a, b = comparison_result(client, group, 1)
    assert a["delivery"]["aligned"] and b["state"] == "start_failed"
    retry = dict(action="compare_retry", group_id=group, slot="B", attempt=b["attempt"], request_id="next")
    assert client.post(TEAM, json={**retry, "slot": "A", "attempt": a["attempt"]}).status_code == 409
    assert client.post(TEAM, json=retry).is_success
    assert client.post(TEAM, json=retry).status_code == 409
    first, second = comparison_result(client, group, 2)
    # A late report for the initial attempt cannot change the new slot's result.
    with compare.transaction(root.parent / "state") as conn:
        conn.execute("UPDATE main_bot_candidate SET state='unknown' WHERE attempt=?", (b["attempt"],))
    _, current = comparison_result(client, group, 2)
    assert current["attempt"] == second["attempt"] and current["state"] == "completed"
    assert first["turn_id"] == a["turn_id"] and first["checkout_id"] == a["checkout_id"]
    assert first["cost_usd"] == a["cost_usd"] and first["delivery"]["version"] == a["delivery"]["version"]
    assert second["attempt"] != b["attempt"] and len(second["history"]) == 2
    assert first["member"] != second["member"] and first["checkout_id"] != second["checkout_id"]
    assert len(prompts) == 3 and len(calls) == 3
    assert all("Recorded" in prompt and "same assignment" in prompt for prompt in prompts[1:])
    for candidate in (first, second):
        cwd = compare.resolve_checkout(root, candidate["checkout_id"])
        assert (cwd / "baseline.txt").read_text() == "historical"
        view = candidate["delivery"]
        assert view["aligned"] and view["base_tree"] == body["source"]["tree"]
        assert view["selectable"] and view["check"] == "uncovered"
        history = store.list_messages(project_id="default", thread_id=candidate["member"],
                                      conversation_id="kanban-agent:default")["items"]
        assert any(m["message_id"] == body["message_id"] and m["inherited"] for m in history)
    choose = dict(action="compare_select", group_id=group, slot="B", attempt=second["attempt"],
                  request_id="select", version=second["delivery"]["version"])
    assert client.post(TEAM, json={**choose, "attempt": b["attempt"]}).status_code == 409
    assert client.post(TEAM, json={**choose, "version": "wrong"}).status_code == 409
    (cwd / "demo.test.mjs").write_text("different test")
    _, changed = comparison_result(client, group, 2)
    assert changed["delivery"]["check"] == "test_changed" and not changed["delivery"]["selectable"]
    (cwd / "demo.test.mjs").write_text('import test from "node:test"; test("demo", () => {});')
    (cwd / "later").write_text("unrelated")
    assert client.post(TEAM, json=choose).status_code == 409
    (cwd / "later").unlink()
    assert client.post(TEAM, json=choose).is_success
    assert client.get(TEAM).json()["groups"][0]["winner"] == "B"
    assert client.post(TEAM, json=choose).status_code == 409
    assert (root / "baseline.txt").read_text() == "newer"
    assert len(compare.team_view(root.parent / "state", "default", "orders")["members"]) == 2


def test_compare_rejects_mismatches_and_unconfirmed_handoff(comparison, monkeypatch):
    from zf.web import main_bot_compare as compare

    client, root, prompts, body, _ = comparison
    for delta in ({"message_id": "wrong"}, {"source": {}}, {"test": {**body["test"], "command": "false"}},
                  {"B": "claude-headless"}):
        assert client.post(TEAM, json={**body, **delta}).status_code == 409
    assert len(prompts) == 1

    def unavailable(*args, **kwargs):
        raise TimeoutError("unknown")

    original = compare._launch
    monkeypatch.setattr(compare, "_launch", lambda ctx, group, slot, dispatch:
                        original(ctx, group, slot, unavailable))
    group = client.post(TEAM, json=body).json()["group_id"]
    a, b = comparison_result(client, group, 0)
    assert a["state"] == b["state"] == "unknown"
    assert client.post(TEAM, json=dict(action="compare_retry", group_id=group, slot="B", attempt=b["attempt"],
                                       request_id="next")).status_code == 409
    assert len(prompts) == 1


def test_provider_surface_rechecks(lab, monkeypatch):
    client, dispatch, prompts, _ = lab
    monkeypatch.setattr("zf.web.main_bot_providers._login", lambda key: "login_required")
    providers = client.get(API + "/providers").json()["providers"]
    codex = next(p for p in providers if p["id"] == dispatch["backend"])
    assert not codex["available"] and codex["reasons"]["team"] == "login_required"
    assert client.post(TEAM, json=dispatch).status_code == 409
    response = client.post("/api/actions/chat-orchestrator", json={
        "source": "main-bot", "project_id": "default", "thread_key": "orders",
        "message": "blocked", "backend": dispatch["backend"], "sync": True,
    })
    assert response.status_code == 409 and not prompts
    assert client.get(TEAM).is_success
