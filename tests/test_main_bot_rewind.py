"""Authenticated rewind against real linked Git checkouts and durable chat, with an isolated provider."""

from __future__ import annotations

import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from zf.runtime.environment_usage import environment_in_use
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.chat_checkout import checkout_catalog, resolve_checkout, select_branch
from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.main_bot_checkpoints import capture_turn_checkpoint, rewind_to_checkpoint
from zf.web.server import create_app
from zf.web.terminal_registry import TerminalRegistry


def git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(cwd), *args], text=True).strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "project"
    state = root / "runtime-state"
    state.mkdir(parents=True)
    (state / "events.jsonl").touch()
    (state / "kanban.json").write_text('{"tasks":[]}')
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "workspace-home"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "rewind-test")
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "test@example.org")
    git(root, "config", "user.name", "Test")
    (root / "total.cjs").write_text("price + quantity")
    (root / "total.test.cjs").write_text("7 x 3 = 21")
    (root / "copy").write_text("old")
    git(root, "add", "--", "total.cjs", "total.test.cjs", "copy")
    git(root, "commit", "-qm", "base", "--", "total.cjs", "total.test.cjs", "copy")
    source = checkout_catalog(root)["default_id"]
    a, b = [select_branch(root, state, source=source, branch=name, create=True) for name in ("amount", "copy")]
    return root, state, a, b


def test_preview_then_rewind_second_turn_while_other_checkout_writes(repo, monkeypatch):
    root, state, a, b = repo
    first, other = resolve_checkout(root, a), resolve_checkout(root, b)
    ready, release = threading.Event(), threading.Event()

    class Provider:
        def available(self):
            return True

        def run_turn(self, *, cwd, thread_id, on_session_id, **kwargs):
            on_session_id(thread_id)
            if cwd == first:
                if (cwd / "total.cjs").read_text() == "price + quantity":
                    (cwd / "total.cjs").write_text("price * quantity")
                else:
                    (cwd / "total.test.cjs").write_text("7 x 3 = 21\n7 x 0 = 0")
            else:
                assert cwd == other
                (cwd / "copy").write_text("running copy")
                ready.set()
                assert release.wait(30)
            return HeadlessTurnResult(
                ok=True, status="completed", backend="codex-headless", thread_id=thread_id,
                provider_session_id=thread_id, reply="done", messages=[], usage={},
            )

    monkeypatch.setattr(
        "zf.web.observability.create_observed_headless_agent",
        lambda **kwargs: KanbanHeadlessAgent(
            state_dir=state, project_root=root, backends={"codex-headless": Provider()},
        ),
    )
    headers = {"x-zf-web-token": "rewind-test"}
    with TestClient(create_app(state, project_root=root)) as client, ThreadPoolExecutor(1) as pool:
        pid = client.get("/api/workspace/projects").json()["active_project_id"]
        api = f"/api/projects/{pid}"
        base = f"{api}/main-bot/threads/amount"

        def chat(thread, checkout_id, prompt):
            result = client.post(f"{api}/actions/chat-orchestrator", headers=headers, json={
                "project_id": pid, "idempotency_key": prompt, "payload": {
                    "backend": "codex-headless", "permission_profile": "workspace_writer",
                    "thread_key": thread, "checkout_id": checkout_id, "sync": True, "message": prompt,
                },
            })
            assert result.status_code == 200, result.text

        def runtime():
            return client.get(f"{api}/webchat/runtime", params={
                "thread_id": "amount", "conversation_id": f"kanban-agent:{pid}", "checkout_id": a,
            }).json()

        chat("amount", a, "multiply")
        chat("amount", a, "zero")
        (first / "user notes.md").write_text("mine")
        (root / "copy").write_text("local edits")
        git(first, "add", "--", "total.cjs")
        index_path = Path(git(first, "rev-parse", "--path-format=absolute", "--git-path", "index"))
        future = pool.submit(chat, "copy", b, "edit")
        try:
            assert ready.wait(10)
            latest, earlier = client.get(f"{base}/checkpoints").json()["checkpoints"]
            assert latest["prompt_preview"] == "zero" and latest["checkout_id"] == a
            assert earlier["prompt_preview"] == "multiply"
            data = {"checkout_id": a, "checkpoint_id": latest["checkpoint_id"], "restore_files": True}
            before = runtime()
            refs = git(first, "show-ref")
            objects = git(first, "count-objects", "-v")
            index = index_path.read_bytes()
            events = (state / "events.jsonl").read_bytes()
            url = f"{base}/rewind"
            assert client.post(url + "/preview", json=data).status_code == 403
            result = client.post(url + "/preview", headers=headers, json=data)
            assert result.status_code == 200, result.text
            preview = result.json()
            assert preview["overwrite"] == ["total.test.cjs"]
            assert preview["preserve"] == ["total.cjs", "user notes.md"]
            assert preview["staged"] == ["total.cjs"] and preview["branch"] == "amount"
            assert preview["messages"] == 2
            assert (first / "total.test.cjs").read_text().endswith("7 x 0 = 0")
            assert git(first, "count-objects", "-v") == objects
            assert git(first, "show-ref") == refs and index_path.read_bytes() == index
            assert (state / "events.jsonl").read_bytes() == events
            assert runtime()["messages"] == before["messages"]
            assert client.post(url, headers=headers, json=data).status_code == 409
            data["preview_version"] = preview["preview_version"]
            assert client.post(url, headers=headers, json={**data, "checkout_id": b}).status_code == 409
            assert client.post(url, headers=headers, json={**data, "checkpoint_id": earlier["checkpoint_id"]}).status_code == 409
            result = client.post(url, headers=headers, json=data)
            assert result.status_code == 200 and result.json()["files_restored"] is True
            assert (first / "total.test.cjs").read_text() == "7 x 3 = 21"
            assert (first / "total.cjs").read_text() == "price * quantity"
            assert (first / "user notes.md").read_text() == "mine"
            assert (other / "copy").read_text() == "running copy"
            assert (root / "copy").read_text() == "local edits"
            assert (root / "total.cjs").read_text() == (other / "total.cjs").read_text() == "price + quantity"
            assert git(first, "show-ref") == refs and index_path.read_bytes() == index
            assert [row["content"] for row in runtime()["messages"]] == ["multiply", "done"]
            assert [row["turn_id"] for row in runtime()["turns"]] == [earlier["turn_id"]]
            assert len(AgentTurnStore(state).list_turns(thread_id="amount")) == 2
            assert client.post(url, headers=headers, json=data).status_code == 409
        finally:
            release.set()
        future.result(timeout=10)


def _manual(state, root, workdir, checkout_id=""):
    args = {"project_id": "default", "thread_id": "t"}
    saved = capture_turn_checkpoint(state, workdir, turn_id="manual", checkout_id=checkout_id, **args)
    assert saved
    args.update(checkpoint_id=saved["checkpoint_id"], checkout_id=checkout_id)
    (workdir / "copy").write_text("post snapshot")
    preview = rewind_to_checkpoint(state, root, preview_only=True, **args)
    assert preview["overwrite"] == ["copy"]
    return saved, dict(args, restore_files=True, preview_version=preview["preview_version"])


@pytest.mark.parametrize("case", ["unknown", "unregistered", "same", "own", "terminal", "terminal_unknown", "other", "main"])
def test_recheck_writers_at_confirmation(repo, case):
    root, state, a, b = repo
    first = resolve_checkout(root, a)
    _, args = _manual(state, root, first, a)
    if case.startswith("terminal"):
        registry = TerminalRegistry(state, project_id="default", project_root=root)
        registry.mutate(lambda data: data["sessions"].append({
            "state": "active", "project_root": str(first) if case == "terminal" else "",
        }))
    else:
        request = {"payload": {"checkout_id": {
            "unknown": "", "unregistered": "stale", "same": a, "own": a, "other": b,
            "main": checkout_catalog(root)["default_id"],
        }[case]}}
        turns = AgentTurnStore(state)
        turn, _ = turns.submit(
            project_id="default", conversation_id="chat", thread_id="t" if case == "own" else "another",
            backend="codex-headless", permission_profile="workspace_writer", idempotency_key="busy", request=request,
        )
        turns.claim(turn["turn_id"], owner="writer")
    if case in ("other", "main"):
        assert rewind_to_checkpoint(state, root, **args)["files_restored"] is True
        assert (first / "copy").read_text() == "old"
    else:
        with pytest.raises(RuntimeError):
            rewind_to_checkpoint(state, root, **args)
        assert (first / "copy").read_text() == "post snapshot"


@pytest.mark.parametrize("change", ["content", "new_file", "index", "branch", "head", "ref"])
def test_stale_file_preview_rejects_changes_even_for_default_checkout(repo, change):
    root, state, _, _ = repo
    saved, args = _manual(state, root, root)
    assert "runtime-state" not in git(root, "ls-tree", "-r", "--name-only", saved["tree_sha"])
    if change == "branch":
        git(root, "switch", "-q", "-c", "unrelated")
    elif change == "head":
        git(root, "commit", "--allow-empty", "-qm", "advanced")
    elif change == "ref":
        git(root, "update-ref", saved["git_ref"], "HEAD")
    elif change == "index":
        git(root, "add", "--", "copy")
    else:
        (root / ("copy" if change == "content" else "new.txt")).write_text("changed")
    with pytest.raises(RuntimeError):
        rewind_to_checkpoint(state, root, **args)
    assert (root / "copy").read_text() == ("changed" if change == "content" else "post snapshot")
    # Chat-only never asks Git to change a file.
    assert not rewind_to_checkpoint(state, root, **{**args, "restore_files": False})["files_restored"]
    assert (root / "copy").read_text() != "old"


def test_rewind_scoped_to_project_subdirectory_and_deleted_files(repo):
    root, state, _, _ = repo
    sub = root / "app"
    sub.mkdir()
    filename = "含 空格\n-qty.cjs"
    (sub / filename).write_text("previous")
    git(root, "add", "--", "app")
    git(root, "commit", "-qm", "app", "--", "app")
    snapshot = capture_turn_checkpoint(state, sub, project_id="default", thread_id="t", turn_id="app")
    assert snapshot
    (sub / filename).unlink()
    (root / "total.cjs").write_text("outside")
    (sub / "notes.md").write_text("preserve")
    args = dict(project_id="default", thread_id="t", checkpoint_id=snapshot["checkpoint_id"])
    plan = rewind_to_checkpoint(state, sub, preview_only=True, **args)
    assert plan["overwrite"] == [filename]
    assert plan["preserve"] == ["notes.md"]
    rewind_to_checkpoint(state, sub, restore_files=True, preview_version=plan["preview_version"], **args)
    assert (sub / filename).read_text() == "previous"
    assert (root / "total.cjs").read_text() == "outside"


def test_cannot_restore_through_symlink_or_over_unversioned_ignored_file(repo):
    root, state, _, _ = repo
    directory = root / "app"
    directory.mkdir()
    (directory / "copy").write_text("before")
    snapshot = capture_turn_checkpoint(state, root, project_id="default", thread_id="t", turn_id="app")
    assert snapshot
    args = dict(project_id="default", thread_id="t", checkpoint_id=snapshot["checkpoint_id"])
    directory.rename(root / "other")
    directory.symlink_to(root / "other")
    with pytest.raises(RuntimeError):
        rewind_to_checkpoint(state, root, preview_only=True, **args)
    directory.unlink()
    (root / "other").rename(directory)
    (directory / "copy").write_text("ignored edit")
    (root / ".git" / "info" / "exclude").write_text("app/\n")
    with pytest.raises(RuntimeError):
        rewind_to_checkpoint(state, root, preview_only=True, **args)
    assert (directory / "copy").read_text() == "ignored edit"


def test_active_workspace_lease_is_rechecked_only_for_selected_tree(repo):
    root, state, a, b = repo
    first, other = resolve_checkout(root, a), resolve_checkout(root, b)
    _, args = _manual(state, root, first, a)
    with environment_in_use(first), pytest.raises(RuntimeError, match="worktree is in use"):
        rewind_to_checkpoint(state, root, **args)
    assert (first / "copy").read_text() == "post snapshot"
    with environment_in_use(other):
        rewind_to_checkpoint(state, root, **args)
    assert (first / "copy").read_text() == "old"


def test_confirmation_fences_terminal_launch_until_files_are_restored(repo, monkeypatch):
    from zf.web import main_bot_checkpoints

    root, state, a, _ = repo
    first = resolve_checkout(root, a)
    _, args = _manual(state, root, first, a)
    registry = TerminalRegistry(state, project_id="default", project_root=root)
    saving, release = threading.Event(), threading.Event()
    restore = main_bot_checkpoints.restore_paths

    def paused_restore(*args):
        saving.set()
        assert release.wait(10)
        restore(*args)

    monkeypatch.setattr(main_bot_checkpoints, "restore_paths", paused_restore)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(rewind_to_checkpoint, state, root, **args)
        try:
            assert saving.wait(10)
            with pytest.raises(TimeoutError), registry.locked_snapshot(timeout_seconds=0):
                pass
        finally:
            release.set()
        assert future.result(timeout=10)["files_restored"]
    assert registry.read()["sessions"] == []
