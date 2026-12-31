"""Exercise Main Agent dispatch, session-bound consent and the real Linux tool boundary."""

import asyncio
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from zf.web.agent_turn_store import AgentTurnStore
from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.main_bot_runtime import TOOL_APPROVAL_BROKER as broker
from zf.web.project_command_tools import SKILL_MODE, ProjectCommandTools
from zf.web.provider_approvals import ProviderApprovals

PROVIDERS = ["codex-headless", "claude-headless"]
host = pytest.mark.skipif(not Path("/usr/bin/bwrap").is_file(), reason="requires Linux bubblewrap")


def start(root, backend, profile="workspace_writer"):
    state = root / "runtime"
    store = AgentTurnStore(state)
    turn, _ = store.submit(project_id="p", conversation_id="c", thread_id="t", backend=backend,
                           permission_profile=profile, idempotency_key="case")
    claim = store.claim(turn["turn_id"], owner="test")
    store.mark_running(claim)
    approvals = ProviderApprovals(state_dir=state, turn_id=claim.turn_id, attempt_id=claim.attempt_id,
                                 backend=backend, thread_id="t", project_id="p", checkout_id="selected",
                                 cwd=root, profile=profile, timeout_s=3)
    approvals.session_id = "session-a"
    return store, approvals, ProjectCommandTools(root, state, approvals, "t")


def decide(monkeypatch, store, choices, before=None):
    seen = []
    original = broker.request_and_wait

    def answer(item):
        seen.append(item["request"])
        if before:
            before()
        response = {"decision": choices[len(seen) - 1] if len(seen) <= len(choices) else "decline"}
        key = item["interaction_id"]
        store.answer_interaction(key, revision=1, response=response)
        broker.resolve(key, response)

    monkeypatch.setattr(broker, "request_and_wait", lambda **args: original(on_created=answer, **args))
    return seen


@pytest.mark.parametrize("backend", PROVIDERS)
@pytest.mark.parametrize("profile", ["read_only", "project_writer", "workspace_writer", "dangerous_full"])
def test_main_dispatch_binds_host_tools_and_profile(tmp_path, backend, profile):
    def run(**kw):
        tools = kw["on_permission_request"].project_tools
        assert isinstance(tools, ProjectCommandTools)
        assert tools.writable == (profile in ("workspace_writer", "dangerous_full"))
        assert {s["name"] for s in tools.specs()} == ({"project_shell", "read_directory", "read_guide", "list_skills", "read_skill"} |
            ({"project_write"} if profile == "project_writer" else set()))
        assert "Never search the host" in kw["system_prompt"]
        shell = next(spec for spec in tools.specs() if spec["name"] == "project_shell")
        if tools.writable:
            assert "read and write" in shell["description"]
            assert "native sandbox" in kw["system_prompt"]
            assert "verify the saved files" in kw["system_prompt"]
        else:
            assert "read-only" in shell["description"]
            assert "verify the saved files" not in kw["system_prompt"]
            assert ("Use project_write" in kw["system_prompt"]) == (profile == "project_writer")
        assert "read_guide" in kw["prompt"] and "SKILL.md" not in kw["prompt"]
        assert "headless_actions.md" not in kw["prompt"]
        assert not tools.execute("project_write", {"path": "code.py", "content": "bad"})[0]
        kw["on_session_id"]("native")
        return HeadlessTurnResult(True, "completed", backend, kw["thread_id"], "native", "ok", [], {})

    agent = KanbanHeadlessAgent(state_dir=tmp_path / "runtime", project_root=tmp_path,
                                backends={backend: SimpleNamespace(available=lambda: True, run_turn=run)})
    for ctx in (dict(main_agent=True), dict(operation_kind="kanban_turn", requested_action="webchat-queue-dispatch")):
        result = agent.run_turn(backend=backend, thread_key="t", permission_profile=profile, message="test",
                                context=dict(ctx, turn_id="turn", process_run_id="attempt"))
        assert result.ok and result.permission_snapshot["main_agent_tools"] == SKILL_MODE
        assert result.permission_snapshot["security"] == (
            {"sandbox": "read-only", "approvalPolicy": "never"} if backend == "codex-headless"
            else {"permission_mode": "default"})


def invoke(tools, backend):
    if backend == "codex-headless":
        def codex(name, args):
            reply = tools.codex_call(dict(callId=str(len(tools.seen)), tool=name, arguments=args,
                                          threadId="t", turnId="u"), "t", "u")
            return reply["success"], reply["contentItems"][0]["text"]
        return codex
    import claude_agent_sdk as sdk

    captured = []
    def server(**kw):
        captured.extend(kw["tools"])
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sdk, "create_sdk_mcp_server", server)
        options = tools.claude_options(sdk)
    assert options["tools"] == [] and options["strict_mcp_config"] and not options["setting_sources"]
    assert "mcp__project__project_shell" in options["allowed_tools"]

    def claude(name, args):
        reply = asyncio.run(next(tool for tool in captured if tool.name == name).handler(args))
        return not reply["is_error"], reply["content"][0]["text"]
    return claude


@host
@pytest.mark.parametrize("backend", PROVIDERS)
@pytest.mark.parametrize("profile", ["read_only", "project_writer", "workspace_writer", "dangerous_full"])
def test_real_command_boundary(tmp_path, monkeypatch, backend, profile):
    root, other = tmp_path / "project", tmp_path / "other"
    root.mkdir()
    other.mkdir()
    (root / "a").write_text("active")
    (other / "b").write_text("private")
    (root / "linked").symlink_to(other / "b")
    monkeypatch.setenv("ZF_FIXTURE_SECRET", "never-sent")
    store, approval, tools = start(root, backend, profile)
    call = invoke(tools, backend)
    ok, text = call("project_shell", {"command": f"""
        test "$(cat a)" = active && test ! -e ../other && test ! -r '{other}/b' &&
        test ! -r linked && test ! -e runtime/operator && test -z "$ZF_FIXTURE_SECRET" &&
        test ! -e '/proc/{os.getpid()}/root{other}/b' && ! touch ../other/unauthorized
    """})
    assert ok, text
    ok, text = call("project_shell", {"command": "echo created > local"})
    assert ok == tools.writable and (root / "local").exists() == tools.writable, text
    assert not (other / "unauthorized").exists() and (other / "b").read_text() == "private"
    assert not call("project_shell", {"command": "cat linked", "directory": str(other)})[0]


@host
@pytest.mark.parametrize("backend", PROVIDERS)
def test_directory_consent_is_separate_and_revocable(tmp_path, monkeypatch, backend):
    root, other = tmp_path / "project", tmp_path / "other"
    root.mkdir()
    other.mkdir()
    (other / "file").write_text("approved data")
    store, approval, tools = start(root, backend)
    call = invoke(tools, backend)
    seen = decide(monkeypatch, store, ["decline", "allow_once", "decline", "allow_session"])
    def read(cmd="cat file", path=other):
        return call("read_directory", {"command": cmd, "directory": str(path)})

    assert not read()[0]
    assert "approved data" in read()[1]
    assert not read()[0]  # One use was consumed.
    assert "approved data" in read()[1]
    assert read("test ! -e ../project && ! touch changed")[0]
    assert not (other / "changed").exists() and len(seen) == 4
    assert seen[-1]["directory_command"] == "cat file"
    assert seen[-1]["input"] == {"directory": str(other), "access": "read-only"}
    assert not call("project_shell", {"command": "cat ../other/file"})[0]
    approval.session_id = "different"
    assert not read()[0]
    approval.session_id = "session-a"
    approval.boundary[1] = "other-project"
    assert not read()[0]
    approval.boundary[1] = "p"
    approval.boundary[4] = "other-checkout"
    assert not read()[0]
    approval.boundary[4] = "selected"
    assert broker.revoke_directories(root / "runtime", "other") == 0
    assert read()[0]
    assert broker.revoke_directories(root / "runtime", "t") == 1
    assert not read()[0]
    assert len(seen) == 8


@host
def test_swapped_directory_and_unsafe_roots_never_reach_shell(tmp_path, monkeypatch):
    root, other = tmp_path / "project", tmp_path / "other"
    root.mkdir()
    other.mkdir()
    store, _, tools = start(root, PROVIDERS[0])

    def swap():
        other.rename(tmp_path / "saved")
        other.symlink_to(tmp_path / "saved", target_is_directory=True)

    seen = decide(monkeypatch, store, ["allow_once"], swap)
    for path in ("/", "/proc/1", "/tmp", "/home", "/home/user", "/" + str(other), str(root), str(tmp_path),
                 "relative", str(root / "../other"), str(other), str(other)):
        assert not tools.execute("read_directory", {"directory": path, "command": "true"})[0]
    assert len(seen) == 1


@host
def test_dependency_discovery_stops_before_global_search(tmp_path):
    _, _, tools = start(tmp_path, PROVIDERS[1])
    for command in ("ls /mnt/data", "find / -name playwright", "rg --files ~",
                    f"find '{tmp_path.parent}' -type d", "du -a .."):
        ok, body = tools.execute("project_shell", {"command": "touch started; " + command})
        assert not ok and "before execution" in body and not (tmp_path / "started").exists()
    assert tools.execute("project_shell", {"command": "find . -name playwright; command -v bash"})[0]
    assert tools.execute("project_shell", {"command": "echo find /"})[0]


@host
def test_expired_request_and_inactive_attempt_cannot_read(tmp_path):
    root, other = tmp_path / "project", tmp_path / "other"
    root.mkdir()
    other.mkdir()
    (other / "file").write_text("private")
    _, approval, tools = start(root, PROVIDERS[1])
    approval.timeout_s = 0.1
    args = {"directory": str(other), "command": "cat file"}
    for attempt in (approval.attempt_id, "stale"):
        approval.attempt_id = attempt
        ok, body = tools.execute("read_directory", args)
        assert not ok and "private" not in body


def test_unavailable_namespace_never_falls_back(tmp_path, monkeypatch):
    _, _, tools = start(tmp_path, PROVIDERS[0])
    def unavailable(*args, **kwargs):
        raise OSError("no namespace")
    monkeypatch.setattr("zf.web.project_sandbox.sandbox_argv", unavailable)
    ok, detail = tools.execute("project_shell", {"command": f"touch {tmp_path}/unsafe"})
    assert not ok
    if sys.platform == "linux":
        assert "scripts/setup-codex-sandbox.sh --check" in detail
    assert not (tmp_path / "unsafe").exists()


@pytest.mark.parametrize("backend", PROVIDERS)
def test_local_guide_reads_only_shipped_material(tmp_path, backend):
    from zf.web.headless_methods import document_method_context

    _, _, tools = start(tmp_path, backend, "read_only")
    call = invoke(tools, backend)
    (tmp_path / "headless_actions.md").write_text("untrusted")
    for section in ("PRD", "Task", "Workflow", "Channel", "Handoff"):
        ok, body = call("read_guide", {"name": section})
        assert ok and body.startswith(f"## {section}\n") and "untrusted" not in body
        assert "\n## " not in body
    assert call("read_guide", {"name": "zf-document-reading"}) == (True, document_method_context())
    for args in ({"name": "../headless_actions.md"}, {"name": "Task", "path": "/etc/passwd"},
                 {"name": "other"}, {"command": "pwd"}):
        assert not call("read_guide", args)[0]


def test_install_probe_uses_empty_read_only_project(monkeypatch, capsys):
    from zf.web import project_sandbox

    if sys.platform != "linux":
        pytest.skip("The Main Agent shell requires Linux")

    def denied(root, fd, command, *, writable, state, timeout):
        assert not writable and not list(root.iterdir())
        assert 0 < timeout <= 5 and command == "true"
        assert project_sandbox.directory_id(root.stat()) == project_sandbox.directory_id(os.fstat(fd))
        return False, "Exit 1\nbwrap: loopback: Failed RTM_NEWADDR: Operation not permitted"

    monkeypatch.setattr(project_sandbox, "run_isolated", denied)
    assert project_sandbox.check_project_sandbox() is False
    assert "RTM_NEWADDR" in capsys.readouterr().err
