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
