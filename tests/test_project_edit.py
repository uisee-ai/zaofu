"""Exercise the live approval broker and disk boundary from provider tool calls."""

from hashlib import sha256
import os
import subprocess

import pytest

from tests.test_main_agent_project_isolation import PROVIDERS, decide, invoke, start
from zf.web.chat_checkout import checkout_catalog
from zf.web.project_command_tools import ProjectCommandTools

BEFORE = b"// Start\r\n  const name = 'Pulse'\r\n// End"
EDIT = {"path": "app/page.mjs", "old_text": "'Pulse'", "new_text": "'Pulse Console'"}


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def setup_tools(root, backend="codex-headless"):
    target = root / EDIT["path"]
    target.parent.mkdir()
    target.write_bytes(BEFORE)
    git(root, "init", "-q", "-b", "test")
    git(root, "add", "--", EDIT["path"])
    git(root, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-qm", "test: seed source", "--", EDIT["path"])
    store, approval, _ = start(root, backend, "project_writer")
    approval.checkout_id = checkout_catalog(root)["default_id"]
    tools = ProjectCommandTools(root, approval.state_dir, approval, "t",
                                project_root=root, project_id="p", reviewed_edits=True)
    approval.project_tools = tools
    return store, tools, target


@pytest.mark.parametrize("backend", PROVIDERS)
def test_single_review_saved_bytes_and_next_change_declined(tmp_path, monkeypatch, backend):
    store, tools, target = setup_tools(tmp_path, backend)
    call = invoke(tools, backend)
    cards = decide(monkeypatch, store, ["allow_once", "decline"])
    ok, receipt = call("project_edit", EDIT)
    saved = BEFORE.replace(b"Pulse", b"Pulse Console")
    assert ok and target.read_bytes() == saved and sha256(saved).hexdigest() in receipt
    assert not tools.writable and not cards[0]["session_allowed"]
    assert cards[0]["input"] == {
        "path": EDIT["path"], "before_sha256": sha256(BEFORE).hexdigest(), "sha256": sha256(saved).hexdigest(),
        "start_line": 2, "before": "  const name = 'Pulse'\r\n", "after": "  const name = 'Pulse Console'\r\n",
    }
    assert [opt["id"] for opt in cards[0]["options"]] == ["allow_once", "deny"]
    revert = {**EDIT, "old_text": EDIT["new_text"], "new_text": EDIT["old_text"]}
    ok, reason = call("project_edit", revert)
    assert not ok and "Operator declined" in reason and "expired" not in reason
    assert not call("project_edit", revert)[0]
    assert len(cards) == 2 and cards[1]["input"]["before_sha256"] == cards[0]["input"]["sha256"]
    assert target.read_bytes() == saved


@pytest.mark.parametrize("decision", ["decline", "allow_once"])
def test_ideographic_space_preserves_review_and_exact_bytes(tmp_path, monkeypatch, decision):
    store, tools, target = setup_tools(tmp_path)
    source = BEFORE.replace(b"// End", "// Status\u3000pending".encode())
    target.write_bytes(source)
    cards = decide(monkeypatch, store, [decision])
    ok, _ = tools.execute("project_edit", dict(EDIT, new_text="'Pulse\u3000Console'"))

    assert len(cards) == 1
    preview = cards[0]["input"]
    assert preview["start_line"] == 2
    assert preview["after"] == "  const name = 'Pulse\u3000Console'\r\n"
    saved = source.replace(b"Pulse", "Pulse\u3000Console".encode())
    assert preview["sha256"] == sha256(saved).hexdigest()
    assert ok == (decision == "allow_once")
    assert target.read_bytes() == (saved if ok else source)


def test_replayed_call_and_session_answer_cannot_write(tmp_path, monkeypatch):
    store, tools, target = setup_tools(tmp_path)
    cards = decide(monkeypatch, store, ["allow_session", "allow_once"])
    request = dict(threadId="chat", turnId="turn", callId="first", tool="project_edit", arguments=EDIT)
    for thread in ["other", "chat", "chat"]:
        assert not tools.codex_call(request, thread, "turn")["success"]
    assert len(cards) == 1 and target.read_bytes() == BEFORE


@pytest.mark.parametrize("case", ["changed", "same_bytes", "link", "folder", "branch", "root"])
def test_stale_approval_never_replaces_target(tmp_path, monkeypatch, case):
    store, tools, target = setup_tools(tmp_path)
    def concurrent():
        if case == "changed":
            target.write_bytes(b"concurrent")
        elif case == "same_bytes":
            target.unlink()
            target.write_bytes(BEFORE)
        elif case == "link":
            target.symlink_to(target.rename(tmp_path / "original"))
        elif case == "folder":
            other = target.parent.rename(tmp_path / "old")
            target.parent.mkdir()
            (other / target.name).rename(target)
        elif case == "branch":
            git(tmp_path, "switch", "-c", "other")
        else:
            tmp_path.rename(tmp_path.with_name(tmp_path.name + "-old"))
            target.parent.mkdir(parents=True)
            target.write_bytes(BEFORE)

    cards = decide(monkeypatch, store, ["allow_once"], concurrent)
    assert not tools.execute("project_edit", EDIT)[0] and len(cards) == 1
    assert target.read_bytes() == (b"concurrent" if case == "changed" else BEFORE)


@pytest.mark.parametrize("case", ["timeout", "inactive", "cloud", "wrong_checkout", "unbound"])
def test_require_active_project_attempt(tmp_path, monkeypatch, case):
    _, tools, target = setup_tools(tmp_path)
    tools.approve.timeout_s = 0.05
    if case == "inactive":
        tools.approve.attempt_id = "stale"
    elif case == "cloud":
        monkeypatch.setenv("ZF_PROJECT_SANDBOX", "1")
    elif case == "wrong_checkout":
        tools.approve.checkout_id = "changed"
    elif case == "unbound":
        tools.approve.project_tools = None
    ok, reason = tools.execute("project_edit", EDIT)
    assert not ok and target.read_bytes() == BEFORE
    if case == "timeout":
        assert "timed out" in reason and "declined" not in reason


def test_reject_unsafe_or_ambiguous_before_request(tmp_path, monkeypatch):
    store, tools, target = setup_tools(tmp_path)
    cards = decide(monkeypatch, store, [])
    for path in ("../app/page.mjs", "/app/page.mjs", "app//page.mjs", ".private/app.js",
                 "app/secret.py", "app/vite.config.js", "app/unknown.py", "runtime/out.js", "zf.yaml"):
        assert not tools.execute("project_edit", dict(EDIT, path=path))[0]
    for item in (dict(EDIT, grant=True), dict(EDIT, old_text=""), dict(EDIT, old_text="//"),
                 dict(EDIT, new_text="'Pulse'"), dict(EDIT, new_text="\u202e"),
                 dict(EDIT, new_text="\0"), dict(EDIT, new_text="API_KEY='unsafe'"),
                 dict(EDIT, new_text="€" * 3000), dict(EDIT, new_text="\n" * 81)):
        assert not tools.execute("project_edit", item)[0]
    for data in (b"aaaa", BEFORE + b"\xff", BEFORE + b"\0", BEFORE + b"x" * 32768,
                 BEFORE + "\u202e".encode(), BEFORE + "\u200b".encode(), BEFORE + "\u2028".encode()):
        target.write_bytes(data)
        patch = dict(EDIT, old_text="aaa") if data == b"aaaa" else EDIT
        assert not tools.execute("project_edit", patch)[0] and target.read_bytes() == data
    target.write_bytes(BEFORE)
    other = tmp_path / "other"
    os.link(target, other)
    assert not tools.execute("project_edit", EDIT)[0]
    other.unlink()
    target.symlink_to(target.rename(other))
    assert not tools.execute("project_edit", EDIT)[0]
    assert other.read_bytes() == BEFORE and not cards
