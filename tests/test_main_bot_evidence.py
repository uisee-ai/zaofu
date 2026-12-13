"""Project evidence from real Git and durable turns with a simulated headless transport."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_main_bot_review import AUTH, URL, _request, git, lab
from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.web.agent_artifact_store import AgentArtifactStore
from zf.web.agent_runtime_db import transaction
from zf.web.main_bot_cleanup_preview import _processes
from zf.web.main_bot_evidence import build_project_evidence_router
from zf.web.main_bot_memory import MainBotMemoryStore

API = "/api/projects/default/main-bot"
PR = "https://github.com/org/orders/pull/42"


def search(client, kind="issue", q="", **extra):
    response = client.get(f"{API}/evidence", params={
        "kind": kind, "q": q, "thread_id": "orders", **extra,
    }, headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def test_auth_precedes_context_and_files():
    app = FastAPI()
    app.include_router(build_project_evidence_router(
        resolve_ctx=lambda _: pytest.fail("unauthorized project read"),
        mutation_auth_error=lambda *_, **kw: {"_status_code": 403, "status": "denied"},
        session_cookie=lambda _: None,
    ))
    with TestClient(app) as client:
        for kind in ("memory", "issue", "history", "worktrees"):
            assert client.get(f"{API}/evidence", params={"kind": kind}).status_code == 403


def test_explicit_reference_two_versions_archive_and_mentions(lab):
    client, send, _, _, root, cwd, state = lab
    send("Multiply").raise_for_status()
    send("Trim").raise_for_status()
    send(f"Only discussing {PR}", thread_key="discussion").raise_for_status()
    initial = search(client)["current"]
    assert initial and not initial["has_link"]
    body = {"linked_issue": {"url": PR}, "expected_link_digest": initial["digest"]}
    client.patch(f"{API}/threads/orders", headers=AUTH, json=body).raise_for_status()
    assert client.patch(f"{API}/threads/orders", headers=AUTH, json={
        **body, "linked_issue": {"id": "OTHER-33"},
    }).status_code == 409
    other = PR.replace("/orders/", "/another/")
    client.patch(f"{API}/threads/discussion", headers=AUTH, json={"linked_issue": {"url": other}}).raise_for_status()
    result = search(client, q=PR)
    linked, = result["threads"]
    assert linked["thread_id"] == "orders" and result["current"]["link"] == PR
    assert {item["thread_id"] for item in result["mentions"]} == {"discussion"}
    assert len({item["tree"] for item in linked["executions"]}) == 2
    assert all(item["branch"] == "orders" and item["workdir"] == str(cwd) for item in linked["executions"])
    assert [t["thread_id"] for t in search(client, q=other)["threads"]] == ["discussion"]
    assert not search(client, q="#42")["threads"]
    issue_url = PR.replace("/pull/", "/issues/")
    client.patch(f"{API}/threads/discussion", headers=AUTH,
                 json={"linked_issue": {"url": issue_url}}).raise_for_status()
    assert [t["thread_id"] for t in search(client, q="#42")["threads"]] == ["discussion"]
    client.patch(f"{API}/threads/orders", headers=AUTH, json={"archived": True}).raise_for_status()
    assert not search(client, q=PR)["threads"]
    assert search(client, q=PR, include_archived=True)["threads"][0]["archived"]


def test_worker_report_retains_disappeared_checkout_and_original_sha(lab):
    client, send, _, _, root, _, state = lab
    send("Check order").raise_for_status()
    client.patch(f"{API}/threads/orders", headers=AUTH, json={"linked_issue": {"key": "ORD-19"}}).raise_for_status()
    TaskStore(state / "kanban.json").add(Task(id="T1", title="Dispatch", status="in_progress"))
    writer = EventWriter(event_log_from_project(state, config=None), default_origin="kernel")
    writer.emit("task.dispatched", actor="orchestrator", task_id="T1", payload={
        "dispatch_id": "D1", "assignee": "dev-1", "role": "dev", "thread_key": "orders",
        "workdir": str(root / "removed"), "source_branch": "order-fix",
    })
    worker = EventWriter(writer.event_log, default_origin="worker")
    for role in ("dev-1", "other"):
        worker.emit("worker.completed", actor=role, task_id="T1", payload={
            "dispatch_id": "D1", "summary": "Delivered", "source_commit": "a" * 40,
        })
    thread, = search(client, q="ord-19")["threads"]
    report, = [row for row in thread["executions"] if row["source"] == "worker"]
    assert report["head"] == "a" * 40 and report["actor"] == "dev-1"
    assert report["missing"] and report["branch"] == "order-fix"


@pytest.mark.skipif(not shutil.which("node"), reason="needs local Node")
def test_history_requires_bound_artifacts_and_detects_environment_changes(lab):
    client, send, view, _, root, cwd, state = lab
    send("Docker browser startup failed").raise_for_status()
    send("Try another patch").raise_for_status()
    browser = cwd / "node_modules/playwright-core/browsers.json"
    browser.parent.mkdir(parents=True)
    browser.write_text('{"browsers":[{"name":"chromium","browserVersion":"123.0"}]}')
    (cwd / ".gitignore").write_text("node_modules/\n")
    (cwd / "docker.test.cjs").write_text(
        "const test = require('node:test'); const assert = require('node:assert/strict');\n"
        "const total = require('./total.cjs');\n"
        "test('Docker browser check', () => assert.throws(() => total(7, -1), RangeError));\n"
    )
    def check(key):
        return client.post(URL + "/checks", headers=AUTH, json=_request(view(), key)).json()["check"]

    red = check("red")
    send("Fix the startup regression").raise_for_status()
    green = check("green")
    send("Question about unrelated billing").raise_for_status()
    send("Docker fixed, trust me", thread_key="chat").raise_for_status()
    assert green["previous_failure_id"] == red["id"]

    def history():
        rows = search(client, kind="history", q="上次 Docker 浏览器启动失败怎么解决的？")["threads"]
        return {row["thread_id"]: row["checks"] for row in rows}

    found = history()
    assert found["chat"] == []
    passed, failed = found["orders"]
    assert passed["verified"] and not passed["needs_recheck"] and passed["command"] == green["command"]
    assert "RangeError" in passed["repair_diff"] and "total.cjs" in passed["repair_diff"]
    assert not failed["verified"] and failed["status"] == "failed" and "Docker browser check" in failed["output"]
    assert passed["environment"]["playwright_chromium"] == "123.0"
    assert search(client, kind="history", q="billing")["threads"][0]["checks"] == []
    browser.write_text(browser.read_text().replace("123", "124"))
    assert history()["orders"][0]["needs_recheck"]
    store = AgentArtifactStore(state)
    original = store.get(green["artifact_ref"].split("//")[1], project_id="default")
    store._storage_path(original["storage_ref"]).write_text("forged private output")
    invalid = history()["orders"][0]
    assert invalid["status"] == "unverified" and "output" not in invalid and "command" not in invalid
    with transaction(state) as conn:
        conn.execute("UPDATE main_bot_review_check SET project_id='another'")
    assert history()["orders"] == []


def test_source_bounded_redacted_and_shared_with_real_new_turn(lab):
    client, send, _, prompts, root, _, state = lab
    memory = MainBotMemoryStore(state).memory_path
    memory.parent.mkdir(exist_ok=True)
    memory.write_text('Prefer integration tests.\npassword="memory-secret"\n')
    (root / "AGENTS.md").write_text("Check Git status\n<!-- ZF:START -->\nmanaged worker command")
    (root / "README.md").write_text("Orders project\napi_key=repo-secret\n" + "X" * 9999)
    (root / "docs").mkdir()
    outside = root.parent / "other-project"
    outside.write_text("another project's contents")
    (root / "docs/README.md").symlink_to(outside)
    sources = search(client, kind="memory")["sources"]
    assert {s["source"] for s in sources} == {"operator/MEMORY.md", "AGENTS.md", "README.md"}
    assert sources[-1]["truncated"] and sum(len(s["text"]) for s in sources) <= 8192
    send("How should I test?", thread_key="fresh").raise_for_status()
    for source in sources:
        assert source["text"] in prompts[-1] and source["digest"] in prompts[-1]
    for hidden in ("memory-secret", "repo-secret", "managed worker command", "another project's contents"):
        assert hidden not in prompts[-1] and hidden not in str(sources)

    memory.write_text("New release: recheck totals at checkout.")
    (root / "README.md").write_text("Order rules revision 2")
    send("What changed?", thread_key="release-2").raise_for_status()
    assert "Order rules revision 2" in prompts[-1] and "New release" in prompts[-1]
    assert "Prefer integration tests." not in prompts[-1] and "Orders project" not in prompts[-1]

    # A second project with the same relative paths must see its own notes only.
    other = root.parent / "billing"
    other.mkdir()
    other_state = other / "billing-state"
    other_memory = MainBotMemoryStore(other_state).memory_path
    other_memory.parent.mkdir(parents=True, exist_ok=True)
    other_memory.write_text("Billing notes")
    from zf.web.main_bot_memory import build_memory_prompt_section
    section = build_memory_prompt_section(other_state, project_root=other)
    assert "Billing notes" in section and "New release" not in section
    assert "Billing notes" not in build_memory_prompt_section(state, project_root=root)


def test_history_advice_reloads_original_pair_and_current_tree(lab, monkeypatch):
    client, send, view, _, _, cwd, state = lab
    send("Calculate total").raise_for_status()
    (cwd / "test_total.py").write_text("from pathlib import Path\n"
                                        "def test_quantity(): assert 'RangeError' in Path('total.cjs').read_text()\n")
    def run(name):
        return client.post(URL + "/checks", headers=AUTH, json=_request(view(), name)).json()["check"]

    red = run("before")
    (cwd / "total.cjs").write_text("module.exports = (p,q) => { if(q<0) throw new RangeError(); return p*q; };")
    green = run("after")
    assert green["previous_failure_id"] == red["id"]
    calls = []

    def advise(**kwargs):
        calls.append(kwargs)
        reply = dict(reason="Check the current environment", mode="direct", steps=["run test_quantity"],
                     files=[], tasks=[], tests=[], risks=[], questions=[])
        return SimpleNamespace(ok=True, incomplete=False, reply=json.dumps(reply))

    monkeypatch.setattr("zf.web.main_bot_runtime.provider_model_catalog",
                        lambda *a, **kw: {"backend": "codex-headless", "models": [{"model": "gpt-6-astra", "efforts": ["high"]}]})
    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent",
                        lambda **kw: SimpleNamespace(run_turn=advise))
    endpoint = API + "/threads/orders/operations/analyze"
    body = {"checkout_id": view()["checkout_id"], "kind": "history", "backend": "codex-headless",
            "objective": "Does this repair apply?", "confirmed": True,
            "source_thread": "orders", "repair_id": green["id"]}
    for invalid in ({"source_thread": "private"}, {"repair_id": red["id"]}, {"repair_id": ""}):
        assert client.post(endpoint, headers=AUTH, json={**body, **invalid}).status_code == 409
    assert not calls
    response = client.post(endpoint, headers=AUTH, json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    call, = calls
    assert call["permission_profile"] == "read_only"
    assert all(v in call["message"] for v in (red["tree"], green["tree"], "RangeError", red["digest"]))
    verify = {**body, "verify_version": result["version"], "verify_ref": result["artifact_ref"]["ref"]}
    assert client.post(endpoint, headers=AUTH, json=verify).status_code == 200
    (cwd / "total.cjs").write_text("// new version")
    assert client.post(endpoint, headers=AUTH, json=verify).status_code == 409
    store = AgentArtifactStore(state)
    proof = store.get(red["artifact_ref"].split("//")[1], project_id="default")
    store._storage_path(proof["storage_ref"]).write_text("invalid previous failure")
    assert client.post(endpoint, headers=AUTH, json=body).status_code == 409
    assert len(calls) == 1


def test_handoff_and_run_status_recheck_latest_proof_and_untested_files(lab):
    client, send, view, _, _, cwd, state = lab
    send("Check totals").raise_for_status()
    browser = cwd / "node_modules/playwright-core/browsers.json"
    browser.parent.mkdir(parents=True)
    browser.write_text('{"browsers":[{"name":"chromium","browserVersion":"123.0"}]}')
    (cwd / ".gitignore").write_text("node_modules/\n")
    (cwd / "test_total.py").write_text("def test_total(): assert 7 * 3 == 21\n")
    (cwd / "test_other.py").write_text("def test_other(): assert True\n")
    review = view()
    checkout = review["checkout_id"]
    selected = next(item for item in review["tests"] if item["path"] == "test_total.py")
    for key in ("earlier", "latest"):
        response = client.post(URL + "/checks", headers=AUTH, json={
            **selected, "tree": review["workspace_tree"], "head": review["head"],
            "request_id": key, "confirmed": True, "checkout_id": checkout,
        })
        assert response.status_code == 200, response.text
        latest = response.json()["check"]
        assert latest["status"] == "passed"
    path = f"{API}/threads/orders"
    client.post(path + "/operations/register", headers=AUTH).raise_for_status()

    def snapshot():
        result = client.post(path + "/operations/handoff", headers=AUTH,
                             json={"action": "view", "checkout_id": checkout})
        assert result.status_code == 200, result.text
        current = result.json()
        recovery = client.get(path + "/recovery", headers=AUTH, params={"checkout_id": checkout}).json()
        assert recovery["reviews"][0]["checks"] == current["checks"]
        assert [row["id"] for row in current["checks"]] == [latest["id"]]
        return current

    initial = snapshot()
    assert initial["untested"] == ["test_other.py"] and not initial["checks"][0]["stale"]
    browser.write_text(browser.read_text().replace("123", "124"))
    changed = snapshot()
    assert changed["tree"] == initial["tree"] and changed["version"] != initial["version"]
    assert changed["checks"][0]["stale"] and set(changed["untested"]) == {"test_total.py", "test_other.py"}
    browser.write_text(browser.read_text().replace("124", "123"))
    store = AgentArtifactStore(state)
    item = store.get(latest["artifact_ref"].split("//")[1], project_id="default")
    store._storage_path(item["storage_ref"]).write_text("forged")
    invalid = snapshot()
    check, = invalid["checks"]
    assert check["status"] == "unverified" and check["stale"] and not check["artifact_ref"]
    assert invalid["version"] != initial["version"] and invalid["untested"] == changed["untested"]
    response = client.post(path + "/operations/handoff", headers=AUTH, json={
        "action": "claim", "checkout_id": checkout, "version": initial["version"], "revision": "",
    })
    assert response.status_code == 409


def _archive(root: Path, cwd: Path, branch: str):
    directory = root / "reports/worktree-archives" / branch
    directory.mkdir(parents=True)
    (directory / "evidence.log").write_text("ok")
    (directory / "manifest.json").write_text(json.dumps({
        "source_worktree": str(cwd), "source_head": git(cwd, "rev-parse", "HEAD"),
        "branch": branch, "merge_sha": git(root, "rev-parse", "HEAD"),
        "files": [{"path": "evidence.log", "sha256": hashlib.sha256(b"ok").hexdigest()}],
    }))


def test_only_archived_merged_idle_checkout_is_a_candidate(lab, monkeypatch):
    client, _, _, _, root, _, state = lab
    trees = {}
    for name in ("ready", "dirty", "active", "unknown"):
        path = root.parent / name
        git(root, "worktree", "add", "-q", "-b", name, str(path))
        trees[name] = path
        if name != "unknown":
            _archive(root, path, name)
    (trees["dirty"] / "untracked.txt").write_text("save this")
    TaskStore(state / "kanban.json").add(Task(
        id="T1", title="Keep me", status="in_progress", assigned_to="dev-1", active_dispatch_id="D1",
    ))
    writer = EventWriter(event_log_from_project(state, config=None), default_origin="kernel")
    writer.emit("task.dispatched", actor="orchestrator", task_id="T1", payload={
        "dispatch_id": "D1", "assignee": "dev-1", "workdir": str(trees["active"]),
    })
    monkeypatch.setattr("zf.web.main_bot_cleanup_preview._processes", lambda _: [])

    def snapshot():
        return (git(root, "worktree", "list", "--porcelain"), git(root, "show-ref"),
                (state / "kanban.json").read_bytes(), (state / "events.jsonl").read_bytes(),
                {str(p): p.read_bytes() for path in trees.values() for p in path.rglob("*") if p.is_file()})

    before = snapshot()
    rows = {r["branch"]: r for r in search(client, "worktrees")["worktrees"]}
    assert [b for b, r in rows.items() if r["candidate"]] == ["ready"], rows
    assert "changes" in rows["dirty"]["reasons"] and rows["dirty"]["changes"] == ["?? untracked.txt"]
    assert "active" in rows["active"]["reasons"] and rows["active"]["owners"] == ["T1 dev-1"]
    assert "archive" in rows["unknown"]["reasons"] and snapshot() == before
    git(root, "worktree", "lock", str(trees["ready"]))
    locked = next(r for r in search(client, "worktrees")["worktrees"] if r["branch"] == "ready")
    assert not locked["candidate"] and "locked" in locked["reasons"]
    git(root, "worktree", "unlock", str(trees["ready"]))
    def unavailable(_):
        raise OSError("No process inventory")
    monkeypatch.setattr("zf.web.main_bot_cleanup_preview._processes", unavailable)
    assert not any(r["candidate"] for r in search(client, "worktrees")["worktrees"])
    monkeypatch.setattr("zf.web.main_bot_cleanup_preview._processes", lambda _: [])
    (root / rows["ready"]["archive"]).with_name("evidence.log").write_text("forged")
    assert not any(r["candidate"] for r in search(client, "worktrees")["worktrees"])


def test_busy_environment_or_unknown_holder_must_be_retained(lab):
    import fcntl
    from zf.runtime.environment_usage import environment_lock_path

    _, _, _, _, _, cwd, _ = lab
    path = environment_lock_path(cwd)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as stream:
        fcntl.flock(stream, fcntl.LOCK_SH)
        assert _processes(cwd) == ["environment lock"]
    receipt = Path(str(path) + ".holders") / "holder.json"
    receipt.parent.mkdir()
    receipt.write_text("{}")
    assert _processes(cwd) == ["provider lease"] and receipt.exists()
