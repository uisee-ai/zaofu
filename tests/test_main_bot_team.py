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
def lab(tmp_path, monkeypatch, request):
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
    config = None
    if getattr(request, "param", "") == "board":
        from zf.core.config.loader import load_config
        from zf.web.browser_runner import FILES

        for name in FILES:
            (Path(tree["path"]) / name).write_text("before\n")
        cfg = root / "zf.yaml"
        cfg.write_text(f"project:\n  name: board\n  state_dir: {state}\nbrowser:\n  enabled: true\n")
        config = load_config(cfg)
        from zf.web import main_bot_providers
        monkeypatch.setitem(main_bot_providers._BOARD, "codex-headless", "git")
    account = None
    if getattr(request, "param", "") == "local":
        from zf.core.workspace.web_account import LocalAccount
        monkeypatch.delenv("ZF_WEB_ACTION_TOKEN")
        account = LocalAccount()
        account.initialize()
    client = TestClient(create_app(state, project_root=root, config=config, local_account=account))
    assert client.post(TEAM, content=b"invalid").status_code in {401, 403}
    if account:
        client.headers.update({"origin": "http://testserver"})
        login = client.post("/auth/local/login", json={"username": "zaofu", "password": "zaofu"})
        assert login.is_success, login.text
    else:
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
    assert first["changed_files"] == 1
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
    assert not view["can_accept"] and turn["changed_files"] == 0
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

def test_accepted_handoff_and_explicit_learning(lab):
    from zf.web.main_bot_memory import MainBotMemoryStore

    client, body, prompts, root = lab
    member, turn, view = complete(client, body)
    target = dict(member=member["id"], previous=turn["turn_id"], version=view["version"])
    learn = dict(action="learn", **target, note="Verify clear and reload together.", confirmed=True)
    assert client.post(TEAM, json=learn).status_code == 409
    result = client.post(TEAM, json={**target, "action": "accept", "request_id": "approve"})
    assert result.is_success
    receipt = client.get(TEAM).json()["accepted"]
    quote = client.get(TEAM, params={"accepted": receipt["version"]}).json()["accepted"]
    assert quote["summary"] == turn["answer"] and "message" not in quote
    learn["acceptance"] = result.json()["action_id"]
    store = MainBotMemoryStore(root.parent / "state")
    assert not store.read()["content"]
    assert client.post(TEAM, json={**learn, "confirmed": False}).status_code == 409
    assert client.post(TEAM, json={**learn, "version": "other"}).status_code == 409
    saved = client.post(TEAM, json=learn).json()
    assert client.post(TEAM, json=learn).json()["replayed"]
    assert store.read()["content"] == "- " + learn["note"] + "\n"
    assert store.read()["history"][0]["reason"] == "delivery:" + learn["acceptance"]
    store.undo(saved["entry_id"])
    assert client.post(TEAM, json=learn).status_code == 409
    assert not store.read()["content"]
    after = dict(body, action="dispatch", relation="after", name="QA", role="review", message="diagnose",
                 related=member["id"], related_turn=turn["turn_id"], request_id="after", acceptance=learn["acceptance"])
    assert client.post(TEAM, json={**after, "acceptance": "old"}).status_code == 409
    (root / "note.txt").write_text("drift")
    assert client.post(TEAM, json=after).status_code == 409
    (root / "note.txt").write_text("v1\n")
    _, handoff, _ = complete(client, after)
    assert handoff["previous"] == turn["turn_id"] and handoff["area"] == "after:" + learn["acceptance"]
    assert "Recorded" in prompts[-1]


def test_team_helper_stop_is_scoped_to_the_bound_attempt(lab, monkeypatch):
    from threading import Event
    from zf.web.main_bot_helpers import native_children

    client, body, _, root = lab
    release = Event()

    def waiting(self, **kwargs):
        release.wait(15)
        return HeadlessTurnResult(ok=True, status="completed", backend="codex-headless", thread_id="wait",
                                  provider_session_id="pending", reply="reviewed", messages=[], usage={})

    monkeypatch.setattr(KanbanHeadlessAgent, "run_turn", waiting)
    worker = dict(body, role="review", message="diagnose")
    try:
        assert client.post(TEAM, json=worker).is_success
        first = client.get(TEAM).json()["members"][0]
        parent = first["turns"][0]
        related = dict(worker, relation="helper", related=first["id"], related_turn=parent["turn_id"],
                       related_attempt=parent["current_attempt_id"], name="helper", request_id="support")
        assert client.post(TEAM, json={**related, "related_attempt": "expired"}).status_code == 409
        assert client.post(TEAM, json=related).is_success
        assert client.post(TEAM, json=dict(worker, name="independent", request_id="other")).is_success
        url = "/api/projects/default/webchat/turns/" + parent["turn_id"] + "/control"
        payload = {"operation": "cancel", "idempotency_key": "cancel-parent",
                   "expected_attempt_id": parent["current_attempt_id"]}
        response = client.post(url, json=payload)
        assert response.is_success, response.text
        child, = response.json()["helpers"]
        assert child["state"] == "cancelled" and child["receipt_id"]
        assert not client.post(url, json=payload).json()["created"]
        assert client.post(TEAM, json=dict(related, name="late", request_id="late")).status_code == 409
        top, child, other = [m["turns"][0] for m in client.get(TEAM).json()["members"]]
        assert top["helpers"][0]["id"] == child["turn_id"] and top["helpers"][0]["state"] == "cancelled"
        assert other["active"] and not child["active"]
        members = client.get(TEAM).json()["members"]
        binding = dict(action="swarm_bind", label="Stopped", topic="main", create=True, request_id="after-stop")
        assert client.post(TEAM, json={**binding, "roster": [members[1]["id"]]}).status_code == 400
        saved = client.post(TEAM, json={**binding, "roster": [first["id"]]}).json()
        refused = client.post(TEAM, json=dict(action="swarm_message", member=first["id"], swarm=saved["swarm"],
                                               mode="ask", previous=top["turn_id"], message="resume", topic="main",
                                               channel=saved["channel"], checkout_id=first["checkout_id"], request_id="wake"))
        assert refused.status_code == 409 and "previous turn" in refused.json()["detail"]
    finally:
        release.set()
    from zf.web.headless_agent import _codex_item_message
    event = {"params":{"item":{"type":"collabAgentToolCall","receiverThreadIds":["child"]}}}
    observed = _codex_item_message(event, message_type="tool_result")
    assert observed.raw["native_children"] == [{"id":"child","state":"unknown"}]
    native = native_children({"type":"collabAgentToolCall", "receiverThreadIds":["child","invalid/path","lost"],
                              "agentsStates":{"child":{"status":"completed"}}})
    assert native == [{"id":"child","state":"completed"},{"id":"lost","state":"unknown"}]


def test_antigravity_cli_tab_catalogue(monkeypatch):
    from types import SimpleNamespace
    from zf.web import main_bot_runtime as runtime

    monkeypatch.setattr(runtime, "resolve_cli_binary", lambda key: "agy")
    monkeypatch.setattr(runtime.subprocess, "run", lambda *a, **kw: SimpleNamespace(
        returncode=0, stdout="gemini-4-neon-high\tGemini 4 Neon (High)\ncarbon  Carbon\n"))
    rows = runtime._probe_antigravity_models()
    assert [r["model"] for r in rows] == ["gemini-4-neon-high", "carbon"]
    assert rows[0]["label"] == "Gemini 4 Neon (High)"


@pytest.mark.parametrize("lab", ["board"], indirect=True)
@pytest.mark.parametrize("ending", ["accept", "stop", "expire", "retry"])
def test_board_repair_requires_current_authorized_replay_and_report(lab, monkeypatch, ending):
    from zf.web import main_bot_browser as board
    from zf.web.agent_artifact_store import AgentArtifactStore
    from zf.web.agent_turn_store import AgentTurnStore
    from zf.web.browser_runner import Blocked, STEPS
    from zf.web.main_bot_runtime import TOOL_APPROVAL_BROKER

    client, body, prompts, linked = lab
    state = linked.parent / "state"
    store = AgentTurnStore(state)
    path = TEAM.removesuffix("/team") + "/browser"
    modes = []

    def run(policy, engine, files, deadline, cancelled, attempt, provider, progress):
        modes.append(attempt["mode"])
        attempt["steps"] = []
        for op in STEPS:
            ok = len(modes) > (2 if ending == "retry" else 1) or op != "clear"
            attempt["steps"].append(dict(op=op, ok=ok, items=1 if op == "filter" else 2,
                                         owner="", status="", dataHash="data", png="image"))
            if not ok:
                raise Blocked("Board assertion failed")
        attempt["status"] = "passed"

    def repair(self, **kwargs):
        tid = kwargs["context"]["turn_id"]
        prompts.append(tid)
        answer = TOOL_APPROVAL_BROKER.request_and_wait(
            state_dir=state, turn_id=tid, attempt_id=store.get(tid)["current_attempt_id"],
            tool_name="apply_patch", tool_input={"changes": [{"path": str(linked / "board.mjs")}]}, timeout_s=10,
        )
        if answer["decision"] == "allow":
            (linked / "board.mjs").write_text("after\n")
        return HeadlessTurnResult(ok=True, status="completed", backend="codex-headless", thread_id=tid,
                                  provider_session_id="test", reply="Review <script>alert(1)</script>", messages=[], usage={})

    monkeypatch.setattr(board, "run_check", run)
    monkeypatch.setattr(KanbanHeadlessAgent, "run_turn", repair)
    request = dict(checkout_id=body["checkout_id"], backend=body["backend"])
    binding = client.post(path, json=dict(request, action="preview")).json()
    first = client.post(path, json=dict(request, action="start", request_id="first-run",
                                        binding=binding, confirmed=True))
    assert first.is_success, first.text
    ident = first.json()["id"]
    for _ in range(100):
        failure = client.post(path, json={"action":"read","id":ident}).json()
        if failure["status"] == "failed":
            break
        time.sleep(.05)
    assert failure["status"] == "failed", failure
    start = dict(action="delivery_start", checkout_id=body["checkout_id"], source=ident, digest=failure["digest"],
                 brief="Reset both fields", confirmed=True, rounds=2 if ending == "retry" else 1)
    for bad in (dict(rounds=4), dict(rounds=True), dict(confirmed=False), dict(digest="invalid"), dict(checkout_id="other")):
        assert client.post(TEAM, json={**start, **bad}).status_code == 409
    response = client.post(TEAM, json=start)
    assert response.is_success, response.text
    goal = response.json()["goal"]
    assert client.post(TEAM, json=start).json()["goal"] == goal
    tid = goal["turn"]
    for _ in range(120):
        pending = store.list_interactions(turn_id=tid, status="pending")
        if pending:
            break
        time.sleep(.05)
    interaction, = pending
    assert client.post(TEAM, json=dict(
        action="swarm_bind", request_id="goal-link", label="Repair", topic="main",
        create=True, roster=[goal["member"]],
    )).status_code == 400

    def post(command):
        reply = client.post(TEAM, json=dict(action="delivery_" + command, id=goal["id"], checkout_id=goal["checkout_id"]))
        assert reply.is_success, reply.text
        return reply.json()

    assert post("tick")["goal"]["phase"] == "repair"
    assert post("pause")["goal"]["paused"]
    if ending == "expire":
        from types import SimpleNamespace
        monkeypatch.setattr("zf.web.main_bot_delivery.time", SimpleNamespace(time=lambda: goal["expires"]+1))
    if ending not in ("accept", "retry"):
        stopped = post("stop" if ending == "stop" else "tick")["goal"]
        assert stopped["phase"] == ("stopped" if ending == "stop" else "expired")
        assert stopped["stop_receipt"]["state"] == "cancelled"
        assert post("resume")["goal"] == stopped
        assert not store.list_interactions(turn_id=tid, status="pending")
        assert modes == ["model"] and (linked / "board.mjs").read_text() == "before\n"
        return
    approved = client.post("/api/projects/default/webchat/interactions/" + interaction["interaction_id"] + "/answer",
                           json={**{k: interaction[k] for k in ("currentness", "revision", "request_digest")},
                                 "response": {"decision": "allow_once", "approved": True}})
    assert approved.is_success and approved.json()["consumed"]
    for _ in range(140):
        if store.get(tid)["state"] == "completed":
            break
        time.sleep(.05)
    assert store.get(tid)["state"] == "completed"
    assert post("tick")["goal"]["paused"] and modes == ["model"]
    view = client.get(TEAM, params={"turn_id":tid}).json()
    accept = dict(action="accept", member=goal["member"], previous=tid, version=view["version"], request_id="accept")
    assert not view["can_accept"] and client.post(TEAM, json=accept).status_code == 409
    assert not post("resume")["goal"]["paused"]
    replay = post("tick")["goal"]
    assert replay["phase"] == "regression", replay
    for _ in range(100):
        result = post("tick")["goal"]
        if result["phase"] != "regression":
            break
        time.sleep(.05)
    if ending == "retry":
        assert result["phase"] == "repair" and result["expires"] == goal["expires"]
        assert result["turn"] != tid and result["history"][0]["turn"] == tid
        assert client.post(TEAM, json=start).json()["goal"] == result
        assert not client.get(TEAM, params={"turn_id":tid}).json()["can_accept"]
        for _ in range(120):
            if store.list_interactions(turn_id=result["turn"], status="pending"):
                break
            time.sleep(.05)
        assert store.list_interactions(turn_id=result["turn"], status="pending")
        assert post("stop")["goal"]["phase"] == "stopped"
        assert modes == ["model", "model"] and len(prompts) == 2
        return
    assert result["phase"] == "ready", result
    assert post("tick")["goal"] == result and prompts == [tid] and modes == ["model","model","independent"]
    report = post("report")["html"]
    assert "复现" in report and "回归" in report and "<script>" not in report
    assert client.get(TEAM, params={"turn_id":tid}).json()["can_accept"]
    with monkeypatch.context() as patch:
        patch.setattr("zf.web.main_bot_team.browser_scope", lambda *_: "another-subject")
        assert not client.get(TEAM).json()["goals"]
        assert client.post(TEAM, json=accept).status_code == 409
    (linked / "change.txt").write_text("drift")
    changed = client.get(TEAM, params={"turn_id": tid}).json()
    assert changed["drift"] == {"paths": ["change.txt"], "total": 1, "head_changed": False}
    assert changed["stale"] and not changed["delivery"]["verified"] and not changed["can_accept"]
    assert client.get(TEAM).json()["members"][0]["turns"][-1]["changed_files"] == 1
    assert client.post(TEAM, json=accept).status_code == 409
    (linked / "change.txt").unlink()
    artifact = AgentArtifactStore(state).get(result["report"], project_id="default")
    data = state / artifact["storage_ref"]
    original = data.read_bytes()
    data.write_bytes(b"broken")
    assert client.post(TEAM, json=accept).status_code == 409
    data.write_bytes(original)
    assert client.post(TEAM, json=accept).is_success


def test_delivery_approval_cannot_cover_other_files_or_attempts(tmp_path):
    from zf.web.main_bot_delivery import _approvals

    approved = {"attempt_id":"a", "status":"answered", "response":{"decision":"allow_once"},
                "request":{"tool":"File board.mjs","input":{"kind":"edit","locations":[{"path":"board.mjs"}]}}}
    turn = {"current_attempt_id":"a", "interactions":[approved]}
    files = [{"path":"board.mjs"}]
    assert _approvals(turn, tmp_path, files) == [approved]
    assert not _approvals(turn, tmp_path, files + [{"path":"index.html"}])
    assert not _approvals({**turn,"current_attempt_id":"b"}, tmp_path, files)
    approved["request"]["input"]["kind"] = "execute"
    assert not _approvals(turn, tmp_path, files)


def test_team_schedule_is_scoped_idempotent_and_read_only(lab, monkeypatch):
    from types import SimpleNamespace
    from zf.web import main_bot_agenda

    client, body, prompts, root = lab
    now = [time.time()]
    monkeypatch.setattr(main_bot_agenda, "time", SimpleNamespace(time=lambda: now[0]))
    message = dict(body, action="agenda_create", confirmed=True, kind="timer", delay=5,
                   message="diagnose", count=2, role="develop")
    with client:
        for invalid in ({"confirmed": False}, {"delay": 0}, {"count": 9}, {"count": True}, {"head": "bad"}):
            assert client.post(TEAM, json={**message, **invalid}).status_code == 409
        job = client.post(TEAM, json=message).json()["job"]
        assert client.post(TEAM, json=message).json()["replayed"]
        assert client.post(TEAM, json=dict(message, count=1)).status_code == 409
        ref = dict(id=job["id"], checkout_id=body["checkout_id"])
        assert client.post(TEAM, json=dict(ref, action="agenda_tick")).status_code == 409
        with monkeypatch.context() as patch:
            patch.setattr("zf.web.main_bot_team.browser_scope", lambda *_: "other")
            assert client.get(TEAM).json()["agenda"] == []
            assert client.post(TEAM, json=dict(ref, action="agenda_cancel")).status_code == 409
        assert client.get(TEAM).json()["agenda"][0]["armed"] and not prompts
        now[0] += 6
        for _ in range(100):
            feed = client.get(TEAM).json()
            if feed["members"] and not feed["members"][0]["turns"][0]["active"]:
                break
            time.sleep(.05)
        member, = feed["members"]
        assert member["role"] == "review" and "Read only" in prompts[0]
        assert feed["agenda"][0]["runs"][0]["turn"] == member["turns"][0]["turn_id"]
        cancelled = client.post(TEAM, json=dict(ref, action="agenda_cancel")).json()["job"]
        assert cancelled["phase"] == "cancelled" and len(cancelled["runs"]) == 1
        now[0] += 60
        assert client.post(TEAM, json=message).json()["job"] == cancelled
        assert len(prompts) == 1 and not (root / "note.txt").exists()


def test_team_agenda_restart_and_revoked_authority(lab, monkeypatch):
    client, body, prompts, _ = lab
    message = dict(body, action="agenda_create", confirmed=True, kind="timer", delay=60, message="diagnose")
    with client:
        job = client.post(TEAM, json=message).json()["job"]
        assert "team-test" not in str(job)
    with client:
        assert not client.get(TEAM).json()["agenda"][0]["armed"]
        resume = dict(action="agenda_resume", confirmed=True, id=job["id"], checkout_id=job["checkout_id"])
        assert client.post(TEAM, json=resume).is_success
        assert client.get(TEAM).json()["agenda"][0]["armed"]
        monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "replacement")
        assert client.get(TEAM).status_code in (401, 403)
        client.headers["x-zf-web-token"] = "replacement"
        for _ in range(80):
            if not client.get(TEAM).json()["agenda"][0]["armed"]:
                break
            time.sleep(.05)
        assert not client.get(TEAM).json()["agenda"][0]["armed"] and not prompts


def test_interview_and_automated_handoff_require_bound_acceptance(lab):
    client, body, prompts, root = lab
    with client:
        member, turn, view = complete(client, dict(body, action="interview", message="diagnose"))
        assert turn["purpose"] == "interview" and "recommended answer" in prompts[0] and member["role"] == "review"
        after = dict(body, action="agenda_create", kind="after", message="diagnose", confirmed=True,
                     related=member["id"], related_turn=turn["turn_id"], related_attempt=turn["current_attempt_id"])
        assert client.post(TEAM, json=dict(after, related_attempt="old")).status_code == 409
        assert client.post(TEAM, json=after).is_success
        target = dict(member=member["id"], previous=turn["turn_id"], version=view["version"])
        assert client.post(TEAM, json=dict(target, action="lesson", request_id="no")).status_code == 409
        assert not client.get(TEAM).json()["agenda"][0]["runs"]
        accepted = client.post(TEAM, json=dict(target, action="accept", request_id="accept")).json()
        for _ in range(140):
            feed = client.get(TEAM).json()
            if len(feed["members"]) == 2 and not feed["members"][-1]["turns"][0]["active"]:
                break
            time.sleep(.05)
        job, = feed["agenda"]
        assert job["phase"] == "dispatched" and len(job["runs"]) == 1
        reviewer = feed["members"][1]
        assert reviewer["role"] == "review"
        assert reviewer["turns"][0]["area"] == "after:" + accepted["action_id"]
        replayed = client.post(TEAM, json=after).json()
        assert replayed["replayed"] and replayed["job"]["runs"] == job["runs"] and len(prompts) == 2
        assert not (root / "note.txt").exists()


def test_swarm_topic_continuity_and_archive(lab):
    from zf.web.main_bot_swarm import channel_teams, turn_topics
    from zf.web.agent_turn_store import AgentTurnStore

    client, body, prompts, linked = lab
    member, first, _ = complete(client, {**body, "role": "review", "message": "diagnose private brief"})
    bind = dict(action="swarm_bind", request_id="link", label="Quality", create=True, topic="main",
                roster=[member["id"]])
    result = client.post(TEAM, json=bind)
    assert result.is_success, result.text
    link = result.json()
    assert client.post(TEAM, json=bind).json()["replayed"]
    assert client.post(TEAM, json={**bind, "label": "Other"}).status_code == 409
    assert client.post(TEAM, json={**bind, "request_id": "dupe"}).status_code == 409
    endpoint = API + "/channel-teams"
    params = {"channel": link["channel"], "topic": "main"}
    assert client.get(endpoint, params={**params, "topic": "other"}).json()["swarms"] == []
    assert client.get(endpoint, params=params, headers={"x-zf-web-token": "wrong"}).status_code in (401, 403)
    assert not channel_teams(linked.parent / "state", "default", "other", **params)["swarms"]
    assert len(prompts) == 1
    view = client.get(endpoint, params=params)
    assert "private brief" not in view.text and "Recorded" not in view.text
    follow = dict(action="swarm_message", swarm=link["swarm"], member=member["id"], checkout_id=body["checkout_id"], previous=first["turn_id"],
                  request_id="again", mode="ask", message="diagnose again", **params)
    for bad in ({"topic": "other"}, {"member": "bad"}, {"channel": "ch-bad"}, {"checkout_id": "other"}, {"mode": "execute"}):
        assert client.post(TEAM, json={**follow, **bad}).status_code in (400, 404, 409)
    _, second, _ = complete(client, follow)
    assert client.post(TEAM, json=follow).json()["replayed"] and len(prompts) == 2
    state = linked.parent / "state"
    assert turn_topics(state, "default", str(state))[second["turn_id"]] == {
        "fromChannel": link["channel"], "fromTopic": "main",
        "fromSwarm": link["swarm"], "fromMember": member["id"],
    }
    assert not turn_topics(state, "default", "other")
    assert "Recorded" in prompts[-1]
    assert client.post(TEAM, json={**follow, "request_id": "stale"}).status_code == 409
    assert client.post(TEAM, json={**follow, "message": "changed"}).status_code == 409
    store = AgentTurnStore(linked.parent / "state")
    assert store.get(second["turn_id"])["request"]["payload"]["permission_profile"] == "read_only"
    assert client.post(TEAM, json=dict(action="swarm_archive", swarm=link["swarm"], request_id="end")).is_success
    assert client.post(TEAM, json={**follow, "request_id": "after", "previous": second["turn_id"]}).status_code == 409
    archived = client.get(endpoint, params=params).json()["swarms"][0]
    assert not turn_topics(state, "default", str(state))
    assert archived["archived"] and archived["members"][0]["history"][-1]["message"] == "diagnose again"
    assert len(prompts) == 2


def test_swarm_existing_channel_and_writer_role(lab):
    from zf.web.agent_turn_store import AgentTurnStore

    client, body, prompts, linked = lab
    member, first, _ = complete(client, body)
    result = client.post("/api/actions/channel.create", json={"name": "Delivery"})
    assert result.is_success
    bind = dict(action="swarm_bind", channel=result.json()["channel_id"], request_id="join",
                label="Search", topic="main", roster=[member["id"]])
    for bad in ({"topic": "invalid"}, {"roster": ["foreign"]}, {"channel": "ch-bad"}):
        assert client.post(TEAM, json={**bind, **bad}).status_code in (400, 409)
    link = client.post(TEAM, json=bind).json()
    message = dict(action="swarm_message", swarm=link["swarm"], member=member["id"], checkout_id=body["checkout_id"], channel=link["channel"],
                   topic="main", previous=first["turn_id"], request_id="ask", mode="ask", message="diagnose")
    _, second, _ = complete(client, message)
    store = AgentTurnStore(linked.parent / "state")
    assert store.get(second["turn_id"])["request"]["payload"]["permission_profile"] == "read_only"
    run = {**message, "mode": "execute", "previous": second["turn_id"], "request_id": "run", "message": "write"}
    _, third, _ = complete(client, run)
    assert store.get(third["turn_id"])["request"]["payload"]["permission_profile"] == "isolated_writer"
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=tests@example.invalid",
                    "commit", "--allow-empty", "-qm", "advance"], cwd=linked, check=True)
    assert client.post(TEAM, json={**run, "request_id": "drift", "previous": third["turn_id"]}).status_code == 409
    assert len(prompts) == 3


def test_delivery_assignment_requires_review_role_clean_version_and_confirmation(lab, tmp_path):
    from tests.test_main_bot_deliveries import URL, seed_delivery

    client, body, prompts, root = lab
    seed_delivery(tmp_path / "state", body["head"])
    item, = client.get(URL).json()["items"]
    binding = {key: item[key] for key in ("id", "run_id", "commit")}
    body.update(delivery=binding, mode="review", confirmed=True, role="review", message="diagnose checkout")
    for change in (dict(role="develop"), dict(confirmed=False), dict(mode="write"),
                   dict(delivery={**binding, "id": "other"})):
        assert client.post(TEAM, json={**body, **change}).status_code in (400, 409)
    assert not prompts
    member, first, _ = complete(client, body)
    assert first["area"] == "delivery/review/" + item["id"]
    assert binding["commit"] in prompts[0] and binding["run_id"] in prompts[0]
    assert client.post(TEAM, json=body).json()["replayed"] and len(prompts) == 1
    follow = dict(action="message", member=member["id"], previous=first["turn_id"], request_id="follow",
                  mode="question", delivery=binding, confirmed=True, message="diagnose totals")
    (root / "draft").write_text("not reviewed")
    assert client.post(TEAM, json=follow).status_code in (400, 409)
    (root / "draft").unlink()
    _, reply, _ = complete(client, follow)
    assert reply["previous"] == first["turn_id"] and reply["area"] == "delivery/question/" + item["id"]
    assert len(prompts) == 2
