"""Checkout selectors and chat dispatch share the same real Git worktree."""
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from zf.web.chat_checkout import CheckoutError, checkout_catalog, resolve_checkout, select_branch
from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.server import create_app


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "tracked").write_text("base")
    git(root, "add", "tracked")
    git(root, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "base")
    git(root, "branch", "feature/topic")
    state = root / ".zf"
    state.mkdir()
    (state / "events.jsonl").touch()
    (state / "kanban.json").write_text('{"tasks":[]}')
    (root / ".git" / "info" / "exclude").write_text(".zf/\n")
    return root, state


def test_legacy_porcelain_preserves_checkout_identity_and_checks_branch(repo, monkeypatch):
    from zf.web import chat_checkout

    root, _ = repo
    linked = root.parent / "linked project 交付"
    git(root, "worktree", "add", str(linked), "feature/topic")
    original = chat_checkout._git

    def old_git(cwd, *args):
        if args == ("worktree", "list", "--porcelain", "-z"):
            return subprocess.CompletedProcess(args, 129, "", "error: unknown switch `z'\nusage: git worktree list")
        return original(cwd, *args)

    monkeypatch.setattr(chat_checkout, "_git", old_git)
    catalog = checkout_catalog(root)
    assert len(catalog["worktrees"]) == 2
    assert resolve_checkout(root, catalog["default_id"]) == root
    key = next(row["id"] for row in catalog["worktrees"] if row["linked"])
    assert resolve_checkout(root, key) == linked
    git(linked, "switch", "--detach")
    with pytest.raises(CheckoutError):
        resolve_checkout(root, key)


def test_worktree_failure_is_not_treated_as_an_older_git(repo, monkeypatch):
    from zf.web import chat_checkout

    original = chat_checkout._git

    def failed(cwd, *args):
        if args[-1:] == ("-z",):
            return subprocess.CompletedProcess(args, 128, "", "cannot read registered worktrees")
        return original(cwd, *args)

    monkeypatch.setattr(chat_checkout, "_git", failed)
    with pytest.raises(CheckoutError, match="cannot read"):
        checkout_catalog(repo[0])


def test_concurrent_branch_selection_reuses_worktree_and_preserves_edits(repo):
    root, state = repo
    source = checkout_catalog(root)["default_id"]
    (root / "tracked").write_text("unsaved edits")
    def select(_):
        return select_branch(root, state, source=source, branch="feature/topic", create=False)
    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(select, range(2))
    assert first == second
    selected = resolve_checkout(root, first)
    assert git(selected, "branch", "--show-current") == "feature/topic"
    assert (selected / "tracked").read_text() == "base"
    assert (root / "tracked").read_text() == "unsaved edits"
    assert len(checkout_catalog(root)["worktrees"]) == 2
    with pytest.raises(CheckoutError):
        resolve_checkout(root, str(selected))
    git(selected, "switch", "--detach", "-q")
    with pytest.raises(CheckoutError):
        resolve_checkout(root, first)


def test_chat_route_selected_worktree_drives_provider_files_and_checkpoints(repo, monkeypatch):
    root, state = repo
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(root.parent / "workspace-home"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "local-test")
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")
    calls = []

    class Backend:
        backend_id = "codex-headless"

        def available(self):
            return True

        def run_turn(self, *, cwd, thread_id, provider_session_id, on_session_id, **kwargs):
            calls.append((cwd, git(cwd, "branch", "--show-current"), provider_session_id))
            sid = provider_session_id or f"session-{len(calls)}"
            on_session_id(sid)
            return HeadlessTurnResult(ok=True, status="completed", backend=self.backend_id, thread_id=thread_id,
                                      provider_session_id=sid, reply="verified checkout", messages=[], usage={})

    def agent(**kwargs):
        return KanbanHeadlessAgent(state_dir=state, project_root=kwargs["project_root"], backends={"codex-headless": Backend()})
    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent", agent)
    headers = {"x-zf-web-token": "local-test"}
    with TestClient(create_app(state, project_root=root)) as client:
        pid = client.get("/api/workspace/projects").json()["active_project_id"]
        api = f"/api/projects/{pid}/main-bot"
        catalog = client.get(f"{api}/checkouts").json()
        assert "default_id" in catalog, catalog
        source = catalog["default_id"]
        request = {"source": source, "branch": "test/new", "create": True}
        assert client.post(f"{api}/checkouts", json=request).status_code in (401, 403)
        new = client.post(f"{api}/checkouts", headers=headers, json=request)
        assert new.status_code == 200, new.text
        target = new.json()["selected_id"]
        wd = resolve_checkout(root, target)
        (wd / "tracked").write_text("feature change")
        assert client.get(f"{api}/file", params={"path": "tracked", "checkout_id": target}).json()["content"] == "feature change"
        assert client.get(f"{api}/file", params={"path": "tracked", "checkout_id": source}).json()["content"] == "base"
        assert "feature change" in client.get(f"{api}/diff", params={"checkout_id": target}).json()["diff"]
        for n, cid in enumerate((source, target, target, source)):
            answer = client.post(f"/api/projects/{pid}/actions/chat-orchestrator", headers=headers, json={"project_id": pid, "idempotency_key": f"checkout-{n}", "payload": {
                "backend": "codex-headless", "thread_key": "demo", "message": "check current branch",
                "permission_profile": "workspace_writer", "sync": True, "checkout_id": cid,
            }})
            assert answer.status_code == 200, answer.text
        assert calls == [(root, "main", ""), (wd, "test/new", ""), (wd, "test/new", "session-2"), (root, "main", "")]
        checkpoints = client.get(f"{api}/threads/demo/checkpoints").json()["checkpoints"]
        assert {row["workdir"] for row in checkpoints} == {str(wd), str(root)}
        checkpoint = next(row["checkpoint_id"] for row in checkpoints if row["workdir"] == str(wd))
        wrong = client.post(f"{api}/threads/demo/rewind", headers=headers, json={
            "checkpoint_id": checkpoint, "restore_files": True, "checkout_id": source,
        })
        assert wrong.status_code == 409
        runtime_url = f"/api/projects/{pid}/webchat/runtime"
        params = {"thread_id": "demo", "conversation_id": f"kanban-agent:{pid}"}
        assert client.get(runtime_url, params={**params, "checkout_id": source}).json()["provider_sessions"]["codex-headless"]
        assert client.get(runtime_url, params={**params, "checkout_id": target}).json()["provider_sessions"] == {}
        assert client.post(f"{api}/checkouts", headers=headers, json=request).status_code == 409
        assert client.get(f"{api}/files", params={"checkout_id": "unknown"}).status_code == 409
        git(wd, "switch", "--detach", "-q")
        stale = client.post(f"/api/projects/{pid}/actions/chat-orchestrator", headers=headers, json={"project_id": pid, "idempotency_key": "stale", "payload": {
            "backend": "codex-headless", "thread_key": "demo", "message": "check", "sync": True, "checkout_id": target,
        }})
        assert stale.status_code == 409, stale.text
        assert len(calls) == 4
