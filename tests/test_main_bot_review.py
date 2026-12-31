"""Main Agent 06: real Git snapshots and independent processes, simulated provider transport."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from zf.web.agent_artifact_store import AgentArtifactStore
from zf.web.chat_checkout import checkout_catalog, resolve_checkout, select_branch
from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.main_bot_review import review_rows
from zf.web.main_bot_review_routes import build_main_bot_review_router
from zf.web.server import create_app

AUTH = {"x-zf-web-token": "review-test"}
URL = "/api/projects/default/main-bot/threads/orders/review"


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_review_auth_precedes_project_lookup_and_body_parsing(method):
    calls = []

    def deny(action, **kwargs):
        calls.append((action, kwargs))
        return {"_status_code": 403, "ok": False, "status": "disabled"}

    app = FastAPI()
    app.include_router(build_main_bot_review_router(
        resolve_ctx=lambda _: pytest.fail("unauthorized project lookup"),
        mutation_auth_error=deny, session_cookie=lambda request: request.cookies.get("test"),
    ))
    with TestClient(app, cookies={"test": "session"}) as client:
        response = (client.get(URL, params={"checkout_id": "untrusted"}) if method == "GET"
                    else client.post(URL + "/checks", content="invalid body"))
    assert response.status_code == 403 and response.json()["status"] == "disabled"
    assert calls == [("chat-orchestrator", {
        "authorization": None, "x_zf_web_token": None, "web_session_token": "session",
    })]


def git(root: Path, *args: str) -> str:
    return subprocess.check_output([
        "git", "-C", str(root), "-c", "user.name=Test", "-c", "user.email=tests@example.invalid", *args,
    ], text=True).strip()


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", AUTH["x-zf-web-token"])
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "user-home"))
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "cart notes.ts").write_text("\n".join(map(str, range(1, 10))) + "\nold ten\nold eleven\nafter\ntail\n")
    (root / "total.cjs").write_text("module.exports = (p, q) => p + q;\n")
    git(root, "add", "--", "cart notes.ts", "total.cjs")
    git(root, "commit", "-qm", "fixture")
    state = root / "custom-state"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    (state / "events.jsonl").touch()
    source = checkout_catalog(root)["default_id"]
    checkout = select_branch(root, state, source=source, branch="orders", create=True)
    cwd = resolve_checkout(root, checkout)
    prompts: list[str] = []

    class Backend:
        backend_id = "codex-headless"

        def available(self) -> bool:
            return True

        def run_turn(self, *, prompt: str, cwd: Path, thread_id: str, **kwargs: Any) -> HeadlessTurnResult:
            prompts.append(prompt)
            if "Create bundled game" in prompt:
                (cwd / ".gitignore").write_text("/dist/\n")
                (cwd / "dist").mkdir()
                (cwd / "dist/game.html").write_text("<script>\nfirst()</script>")
                (cwd / "index.html").write_text('<script src="play.js"></script>')
                (cwd / "play.js").write_text("first()")
                (cwd / "guide.pdf").write_bytes(b"%PDF-1.7\n\0old")
            elif "Create tracked output" in prompt:
                (cwd / "build").mkdir()
                (cwd / "build/play.html").write_text("<canvas></canvas>")
                (cwd / "index.html").write_text('<script src="play.js"></script>')
            elif "Create game" in prompt:
                (cwd / "index.html").write_text("<style>canvas{height:100vh}</style><canvas></canvas>")
            elif "Write guide" in prompt:
                (cwd / "guide.markdown").write_text("# 荷塘跃跃\n")
                if "two guides" in prompt:
                    (cwd / "other.MD").write_text("# Other\n")
                if "with game" in prompt:
                    (cwd / "index.htm").write_text("<canvas></canvas>")
            elif len(prompts) == 1:
                (cwd / "total.cjs").write_text("module.exports = (p, q) => p * q;\n")
            elif len(prompts) == 2:
                path = cwd / "cart notes.ts"
                path.write_text(path.read_text().replace("old ten\nold eleven\n", ""))
                (cwd / "new.ts").write_text("new file\n")
            else:
                (cwd / "total.cjs").write_text(
                    "module.exports = (p, q) => { if (q < 0) throw new RangeError(); return p * q };\n"
                )
            return HeadlessTurnResult(
                ok=True, status="completed", backend=self.backend_id, thread_id=thread_id,
                provider_session_id="test-session", reply="Fixed", messages=[], usage={},
            )

    def agent(**kwargs):
        return KanbanHeadlessAgent(state_dir=state, project_root=root, backends={"codex-headless": Backend()})

    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent", agent)
    with TestClient(create_app(state, project_root=root)) as client:
        def send(message, **extra):
            return client.post("/api/actions/chat-orchestrator", headers=AUTH, json={
                "project_id": "default", "thread_key": "orders", "checkout_id": checkout,
                "backend": "codex-headless", "permission_profile": "workspace_writer",
                "message": message, "sync": True, **extra,
            })

        def view(**params):
            res = client.get(URL, headers=AUTH, params={"checkout_id": checkout, **params})
            assert res.status_code == 200, res.text
            return res.json()

        yield client, send, view, prompts, root, cwd, state


def test_file_explorer_preserves_unicode_and_excludes_project_state(lab):
    client, _, _, _, root, _, state = lab
    url = URL.split("/threads/")[0]
    params = {"checkout_id": checkout_catalog(root)["default_id"]}
    (root / "文档 [1].md").write_text("测试")
    (root / "alias.txt").symlink_to(state / "events.jsonl")
    (root / "large.ts").write_bytes(b"x" * 300_000)
    listing = client.get(url + "/files", headers=AUTH, params=params).json()["items"]
    assert any(f["path"] == "文档 [1].md" for f in listing)
    assert not any(f["path"].startswith("custom-state/") for f in listing)
    for path in ("custom-state/events.jsonl", "alias.txt", ".git/config", "../other"):
        assert client.get(url + "/file", headers=AUTH, params={**params, "path": path}).status_code == 404
    file = client.get(url + "/file", headers=AUTH, params={**params, "path": "large.ts"}).json()
    assert file["truncated"] and file["size_bytes"] == 300_000 and len(file["content"]) == 200_000


def test_file_versions_follow_review_scope_and_keep_exact_text(lab):
    client, send, view, _, _, cwd, _ = lab
    assert send("Fix price").status_code == 200
    current = view()
    assert "file_versions" not in current
    params = {"checkpoint_id": current["turns"][0]["checkpoint_id"], "file_path": "total.cjs"}
    (cwd / "total.cjs").write_text("newer")
    frozen = view(**params)
    assert frozen["stale"]
    versions = frozen["file_versions"]
    assert versions["before"]["content"] == "module.exports = (p, q) => p + q;\n"
    assert versions["after"]["content"] == "module.exports = (p, q) => p * q;\n"
    assert versions["after"]["blob"] == git(cwd, "rev-parse", frozen["target_tree"] + ":total.cjs")
    assert view(file_path="total.cjs")["file_versions"]["after"]["content"] == "newer"
    denied = client.get(URL.replace("/orders/", "/elsewhere/"), headers=AUTH,
                        params={"checkout_id": current["checkout_id"], **params})
    assert denied.status_code == 409
    for path in ("cart notes.ts", "../total.cjs", "*", ":(glob)*", "/etc/passwd"):
        assert "file_versions" not in view(file_path=path)


def test_file_versions_bound_partial_missing_and_unsafe_inputs(lab):
    _, _, view, _, _, cwd, _ = lab
    (cwd / "total.cjs").unlink()
    deleted = view(file_path="total.cjs")["file_versions"]
    assert deleted["after"] is None and deleted["before"]["content"].endswith(";\n")
    (cwd / "new[1].md").write_text("## 价格\n\n")
    added = view(file_path="new[1].md")["file_versions"]
    assert added["before"] is None and added["after"]["content"] == "## 价格\n\n"
    (cwd / "link.ts").symlink_to("cart notes.ts")
    (cwd / "data.ts").write_bytes(b"a\x00b")
    (cwd / "big.md").write_text("z" * 200_001)
    (cwd / "sensitive.ts").write_text('password = "fake"')
    (cwd / ".hidden").write_text("hidden")
    for path in ("link.ts", "data.ts", "big.md", "sensitive.ts", ".hidden"):
        assert not view(file_path=path).get("file_versions", {}).get("after")


def test_deleted_anchors_with_hunk_metadata_and_no_final_newline():
    rows = review_rows({
        "files": [{"path": "cart.ts"}],
        "diff": "diff --git a/cart.ts b/cart.ts\n--- a/cart.ts\n+++ b/cart.ts\n"
                "@@ -8,6 +8,4 @@\n before\n keep\n-old ten\n-old eleven\n after\n tail\n"
                "@@ -29 +27 @@\n--- content\n\\ No newline at end of file\n+++ content\n",
    })
    assert [(r["side"], r["lineNumber"]) for r in rows if r.get("side")] == [
        ("new", 8), ("new", 9), ("old", 10), ("old", 11), ("new", 10), ("new", 11),
        ("old", 29), ("new", 27),
    ]


@pytest.mark.parametrize(("suffix", "hint"), [("", "guide.markdown"), ("two guides", None), ("with game", "index.htm")])
def test_document_preview_hint_and_immutable_snapshot(lab, suffix, hint):
    _, send, view, _, _, cwd, _ = lab
    send("Write guide " + suffix).raise_for_status()
    turn = view()["turns"][0]
    assert turn["changes"].get("preview_path") == hint
    path = "guide.markdown"
    blob = git(cwd, "hash-object", path)
    (cwd / path).write_text("# Updated\n")
    saved = view(checkpoint_id=turn["checkpoint_id"], file_path=path)
    assert saved["stale"]
    assert next(f for f in saved["files"] if f["path"] == path)["preview_blob"] == blob
    assert saved["file_versions"]["after"] == {"blob": blob, "content": "# 荷塘跃跃\n"}


def test_ignored_outputs_and_dependency_versions_never_mix(lab):
    client, send, view, _, _, cwd, _ = lab
    send("Create bundled game").raise_for_status()
    turn = view()["turns"][0]
    assert turn["changes"]["preview_path"] == "index.html"
    params = {"checkpoint_id": turn["checkpoint_id"]}
    url = URL.split("/threads/")[0] + "/file"
    selected = view(**params, file_path="dist/game.html")
    assert selected["current_output"] == "dist/game.html" and "file_versions" not in selected
    live = {"path": "index.html", "checkout_id": selected["checkout_id"]}
    initial = client.get(url, headers=AUTH, params=live).json()
    assert initial["preview"]["entry"] == "dist/game.html"
    (cwd / "play.js").write_text("second()")
    (cwd / "guide.pdf").write_bytes(b"%PDF-1.7\n\0new")
    current = client.get(url, headers=AUTH, params=live).json()
    assert current["preview"] == {"html": "<script>\nsecond()</script>"}
    saved = view(**params, file_path="index.html")
    assert saved["stale"] and saved["file_preview"]["html"] == "<script>\nfirst()</script>"
    assert saved["file_preview"]["blob"] == saved["file_versions"]["after"]["blob"]
    pdf = view(**params, file_path="guide.pdf")["file_preview"]
    assert pdf["media"] == "data:application/pdf;base64,JVBERi0xLjcKAG9sZA=="
    assert pdf["blob"] != git(cwd, "hash-object", "guide.pdf")


def test_tracked_build_wins_and_missing_history_does_not_read_a_new_dependency(lab):
    _, send, view, _, _, cwd, _ = lab
    send("Create tracked output").raise_for_status()
    turn = view()["turns"][0]
    assert turn["changes"]["preview_path"] == "build/play.html"
    (cwd / "play.js").write_text("newDependency()")
    saved = view(checkpoint_id=turn["checkpoint_id"], file_path="index.html")
    assert saved["file_preview"]["error"] == "assets"
    assert "html" not in saved["file_preview"]


def test_fixed_preview_preserves_sandbox_and_turn_file_binding(lab):
    client, send, view, _, _, cwd, _ = lab
    send("Create game").raise_for_status()
    turn = view()["turns"][0]
    assert turn["changes"]["preview_path"] == "index.html"
    page = view(checkpoint_id=turn["checkpoint_id"])["files"][0]
    assert page["preview_blob"] == git(cwd, "hash-object", "index.html")
    html = (cwd / "index.html").read_text()
    read = client.get("/api/projects/default/main-bot/file", headers=AUTH,
                      params={"path": "index.html", "checkout_id": view()["checkout_id"]}).json()
    assert page["preview_blob"] in read["preview_blobs"] and read["content"] == html
    endpoint = "/api/projects/default/main-bot/html-preview"
    for context in ({}, {"viewport": "auto"}):
        assert client.post(endpoint, headers=AUTH, json={"html": html, **context}).status_code == 400
    fixed = client.post(endpoint, headers=AUTH, json={"html": html, "viewport": "fixed"}).json()
    assert fixed["html"].endswith(html) and fixed["sandbox"] == "allow-scripts"
    assert "default-src 'none'" in fixed["csp"]
    (cwd / "index.html").write_text("replaced")
    assert view(checkpoint_id=turn["checkpoint_id"])["stale"]


def test_real_turn_boundaries_scope_repair_and_stale_refusal(lab):
    client, send, view, prompts, root, cwd, state = lab
    index = git(cwd, "write-tree")
    send("Multiply").raise_for_status()
    (cwd / "between.txt").write_text("operator edit")
    send("Trim two lines").raise_for_status()
    all_changes = view()
    assert {f["path"] for f in all_changes["files"]} == {"total.cjs", "between.txt", "cart notes.ts", "new.ts"}
    second, first = all_changes["turns"]
    assert first["changes"] == {"files": 1, "additions": 1, "deletions": 1}
    assert second["changes"] == {"files": 2, "additions": 1, "deletions": 2}
    assert [f["path"] for f in view(checkpoint_id=first["checkpoint_id"])["files"]] == ["total.cjs"]
    scope = {"checkout_id": all_changes["checkout_id"], "checkpoint_id": second["checkpoint_id"]}
    changes = view(**scope)
    assert {f["path"] for f in changes["files"]} == {"cart notes.ts", "new.ts"}
    notes = [
        {"projectId": "default", "threadId": "orders", "checkoutId": changes["checkout_id"],
         "checkpointId": changes["checkpoint_id"], "baseTree": changes["base_tree"],
         "targetTree": changes["target_tree"], "head": changes["head"], "file": row["file"],
         "side": row["side"], "lineNumber": row["lineNumber"], "lineText": row["text"],
         "note": "Repair negative quantities"}
        for row in changes["rows"] if row["kind"] == "del"
    ]
    assert [n["lineNumber"] for n in notes] == [10, 11]
    denied = client.get(URL, params=scope)
    assert denied.status_code in {401, 403} and "new.ts" not in denied.text
    assert client.get(URL.replace("orders", "other"), headers=AUTH, params=scope).status_code == 409
    primary = checkout_catalog(root)["default_id"]
    assert client.get(URL, headers=AUTH, params={**scope, "checkout_id": primary}).status_code == 409
    assert view(checkout_id=primary)["files"] == []
    for bad in ({"lineNumber": 9}, {"side": "new"}, {"lineText": "unrelated"}, {"threadId": "elsewhere"}):
        assert send("Bad anchor", review_notes=[{**notes[0], **bad}]).status_code == 409
    assert len(prompts) == 2
    assert send("Altered message", review_notes=notes).status_code == 409
    repair = "\n".join(
        f"- cart notes.ts (old:{n['lineNumber']}) {changes['base_tree']} → {changes['target_tree']}\n"
        f"  Selected diff line: {json.dumps(n['lineText'])}\n  Request: {n['note']}" for n in notes
    )
    send(repair, review_notes=notes).raise_for_status()
    assert all(text in prompts[-1] for text in ("old:10", "old:11", "Repair negative quantities"))
    assert view(**scope)["stale"]
    stale = send("Attempt stale repair", review_notes=notes)
    assert stale.status_code == 409 and "reselect" in stale.text and len(prompts) == 3
    assert git(cwd, "write-tree") == index
    assert "p + q" in (root / "total.cjs").read_text()


def _request(view, key):
    test, = view["tests"]
    return {
        **test, "request_id": key, "confirmed": True, "checkout_id": view["checkout_id"],
        "tree": view["workspace_tree"], "head": view["head"],
    }


@pytest.mark.skipif(not shutil.which("node"), reason="requires a local Node test runner")
def test_real_red_green_independent_node_checks_and_replay(lab):
    client, send, view, prompts, root, cwd, state = lab
    send("Multiply").raise_for_status()
    send("Trim").raise_for_status()
    (cwd / "total.test.cjs").write_text(
        "const test = require('node:test'); const assert = require('node:assert/strict');\n"
        "const total = require('./total.cjs');\n"
        "test('negative quantity', () => assert.throws(() => total(7, -1), RangeError));\n"
    )
    request = _request(view(), "red")
    url = URL + "/checks"
    assert client.post(url, json=request).status_code in {401, 403}
    for bad in ({"confirmed": False}, {"path": "../../total.test.cjs"}, {"command": "node anything"},
                {"tree": "wrong"}, {"blob": "wrong"}, {"status": "passed"}):
        assert client.post(url, headers=AUTH, json={**request, **bad}).status_code == 409
    red = client.post(url, headers=AUTH, json=request).json()["check"]
    assert red["status"] == "failed" and "negative quantity" in red["summary"], red
    assert client.post(url, headers=AUTH, json=request).json()["replayed"]
    assert len(view()["checks"]) == 1
    denied = client.get(URL, params={"checkout_id": request["checkout_id"]}, headers={"x-zf-web-token": "wrong"})
    assert denied.status_code in {401, 403} and "negative quantity" not in denied.text
    assert client.get(URL.replace("orders", "other"), headers=AUTH, params={
        "checkout_id": request["checkout_id"],
    }).json()["checks"] == []
    send("Fix the regression").raise_for_status()
    assert client.post(url, headers=AUTH, json={**request, "request_id": "old"}).status_code == 409
    updated = _request(view(), "green")
    green = client.post(url, headers=AUTH, json=updated).json()["check"]
    assert green["status"] == "passed" and green["previous_failure_id"] == red["id"], green
    assert green["tree"] != red["tree"] and green["blob"] == red["blob"]
    paired = view(check_id=green["id"])
    assert [f["path"] for f in paired["files"]] == ["total.cjs"]
    assert [c["stale"] for c in paired["checks"]] == [False, True]
    assert client.post(url, headers=AUTH, json={**updated, "request_id": "red"}).status_code == 409
    assert client.post(url.replace("orders", "other"), headers=AUTH, json=updated).status_code == 409
    assert client.get(URL.replace("orders", "other"), headers=AUTH, params={
        "checkout_id": updated["checkout_id"], "check_id": green["id"],
    }).status_code == 409
    (cwd / "untracked").write_text("later")
    assert all(row["stale"] for row in view()["checks"])
    assert client.post(url, headers=AUTH, json=updated).json()["check"]["stale"]
    artifact = AgentArtifactStore(state).get(green["artifact_ref"].split("//")[1], project_id="default")
    assert artifact["digest"] == green["digest"]
    events = [json.loads(line) for line in (state / "events.jsonl").read_text().splitlines()]
    assert len([e for e in events if e["type"] == "agent.review.checked"]) == 2


def test_modified_test_or_changed_worktree_cannot_claim_regression(lab):
    client, _, view, _, root, cwd, state = lab
    path = cwd / "test_total.py"
    path.write_text("def test_total(): assert 1 == 2\n")
    (cwd / "test_link.py").symlink_to(path)
    url = URL + "/checks"

    def run(key):
        response = client.post(url, headers=AUTH, json=_request(view(), key))
        assert response.status_code == 200, response.text
        return response.json()["check"]

    assert run("failure")["status"] == "failed"
    path.write_text("def test_total(): assert 1 == 1\n")
    different = run("different")
    assert different["status"] == "passed" and not different["previous_failure_id"]
    path.write_text("def test_total(): open('changed-during-run', 'w').close()\n")
    changed = run("drift")
    assert changed["status"] == "changed" and changed["stale"]


def test_runner_uses_only_the_confirmed_file_and_does_not_inherit_credentials(lab):
    client, _, view, _, root, cwd, state = lab
    (cwd / "pytest.py").write_text("raise RuntimeError('local runner replaced pytest')\n")
    (cwd / "test_*.py").write_text("raise RuntimeError('must not run via wildcard')\n")
    (cwd / "test_scope.py").write_text(
        "import os\n"
        "def test_scope():\n"
        "    assert 'ZF_WEB_ACTION_TOKEN' not in os.environ\n"
        "    print('Authorization: Bearer private-value')\n"
        "    assert False\n"
    )
    (cwd / "secrets.txt").write_text("Authorization: Bearer private-value\nkeep\n")
    preview = view()
    assert "private-value" not in json.dumps(preview["rows"])
    assert next(row for row in preview["rows"] if row["text"] == "+keep")["lineNumber"] == 2
    request = _request(preview, "safety")
    assert request["path"] == "test_scope.py"
    result = client.post(URL + "/checks", headers=AUTH, json=request).json()["check"]
    assert result["status"] == "failed" and "assert False" in result["summary"]
    assert "private-value" not in result["summary"]
