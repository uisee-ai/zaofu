"""Managed Ask is a distinct, per-operation project boundary."""

import asyncio
from types import SimpleNamespace

import pytest

from zf.web import cloud_preflight
from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.managed_project_tools import MODE, ProjectTools, eligible


def allow(_args):
    return {"behavior": "allow"}


def write(tools, path="source.py", content="x = 1"):
    return tools.execute("project_write", {"path": path, "content": content})[0]


@pytest.mark.parametrize("path", [
    "../outside.py", "/tmp/unsafe.py", "nested//file.py", ".git/hooks/f.py", "zf.yaml",
    "AGENTS.md", "key.pem", "secret.json", "session.yaml", "nested/zf.yaml", "private/data.py",
    "a\n.py", ".env", "config/../out.py", "linked.py", "alias.py", "linked/out.py", "repo/a.py",
])
def test_unsafe_targets_rejected_before_approval(tmp_path, path):
    for d in ("private", "nested", "repo"):
        (tmp_path / d).mkdir()
    (tmp_path / "repo/.git").mkdir()
    (tmp_path / "linked").symlink_to(tmp_path / "nested")
    (tmp_path / "source.py").write_text("old")
    (tmp_path / "linked.py").symlink_to(tmp_path / "source.py")
    (tmp_path / "alias.py").hardlink_to(tmp_path / "source.py")
    tools = ProjectTools(tmp_path, tmp_path / "private", lambda _: pytest.fail("unexpected approval"))
    assert not write(tools, path)
    assert not tools.execute("project_read", {"path": path})[0]
    assert not write(tools, "big.py", "x" * 32_769)


@pytest.mark.parametrize("change", ["content", "parent", "new", "deny"])
def test_stale_target_and_decline(tmp_path, change):
    directory = tmp_path / "src"
    directory.mkdir()
    path = directory / "app.py"
    if change != "new":
        path.write_text("original")

    def decide(request):
        assert request["input"]["content"] == "proposed"
        if change == "deny":
            return {"behavior": "deny"}
        if change == "parent":
            directory.rename(tmp_path / "moved")
            directory.symlink_to(tmp_path / "moved")
        else:
            path.write_text("concurrent")
        return allow(request)

    tools = ProjectTools(tmp_path, tmp_path / "state", decide)
    assert not write(tools, "src/app.py", "proposed")
    assert path.read_text() == ("original" if change in {"parent", "deny"} else "concurrent")


def test_codex_binds_exact_operation_and_rejects_replay(tmp_path):
    tools = ProjectTools(tmp_path, tmp_path / "state", allow)
    call = dict(callId="c", threadId="t", turnId="u", tool="project_write",
                arguments={"path": "app.py", "content": "x = 1"})
    for bad in [{"threadId": "other"}, {"turnId": "other"}, {"namespace": "other"}, {"callId": ""}]:
        assert not tools.codex_call({**call, **bad}, "t", "u")["success"]
    assert tools.codex_call(call, "t", "u")["success"]
    assert not tools.codex_call(call, "t", "u")["success"]
    assert tools.execute("project_read", {"path": "app.py"}) == (True, "x = 1")
    assert tools.execute("project_list", {"path": "."}) == (True, "app.py")
    assert not tools.execute("exec_command", {})[0]


def test_claude_uses_in_process_reviewed_tools(tmp_path, monkeypatch):
    import claude_agent_sdk as sdk

    captured = []
    monkeypatch.setattr(sdk, "create_sdk_mcp_server", lambda **kw: captured.extend(kw["tools"]))
    tools = ProjectTools(tmp_path, tmp_path / "state", allow)
    options = tools.claude_options(sdk)
    assert options["tools"] == [] and options["strict_mcp_config"]
    assert all(name.startswith("mcp__project__") for name in options["allowed_tools"])
    tool = next(t for t in captured if t.name == "project_write")
    assert not asyncio.run(tool.handler({"path": "source.py", "content": "ok"}))["is_error"]
    assert (tmp_path / "source.py").read_text() == "ok"


@pytest.mark.parametrize("provider", ["claude-headless", "codex-headless"])
def test_only_cloud_main_agent_ask_uses_reviewed_files(tmp_path, provider, monkeypatch):
    from zf.integrations.controller import binding, model_catalog
    from zf.web.main_bot_runtime import TOOL_APPROVAL_BROKER

    root = tmp_path / "project"
    root.mkdir()
    turns = []
    approvals = []

    def run(**kw):
        turns.append(kw)
        kw["on_session_id"]("id")
        return HeadlessTurnResult(ok=True, status="completed", backend=provider, thread_id=kw["thread_id"],
                                  provider_session_id="id", reply="ok", messages=[], usage={}, resumed=False)

    def decide(**kw):
        approvals.append(kw)
        return {"decision": "allow"}

    monkeypatch.setattr(TOOL_APPROVAL_BROKER, "request_and_wait", decide)
    cloud = SimpleNamespace(hosting="cloud", project_root=tmp_path,
                            cpa_model_policy=SimpleNamespace(defaults={"codex", "claude-code"}))
    monkeypatch.setattr(model_catalog, "project_binding", lambda path: (cloud, None, None))
    monkeypatch.setattr(binding, "managed_config", lambda: cloud)
    agent = KanbanHeadlessAgent(state_dir=root / "state", project_root=root,
                                backends={provider: SimpleNamespace(available=lambda: True, run_turn=run)})
    context = dict(main_agent=True, turn_id="turn", process_run_id="attempt")
    args = dict(backend=provider, message="write", permission_profile="project_writer", context=context)
    monkeypatch.delenv("ZF_MANAGED_MAIN_AGENT_TOOLS", raising=False)
    assert agent.run_turn(**args).ok
    assert "only the project documentation" in turns[-1]["prompt"]
    monkeypatch.setenv("ZF_MANAGED_MAIN_AGENT_TOOLS", MODE)
    assert not eligible({}, root, root)
    assert not eligible(context, tmp_path, root)
    cloud.hosting = "external"
    assert not eligible(context, root, root)
    cloud.hosting = "cloud"
    result = agent.run_turn(**args)
    assert result.ok and result.permission_snapshot["main_agent_tools"] == MODE
    assert not turns[-1]["provider_session_id"]
    assert all("project_write" in turns[-1][key] for key in ("prompt", "system_prompt"))
    callback = turns[-1]["on_permission_request"]
    callback.session_id = "id"
    assert write(callback.project_tools)
    assert write(callback.project_tools, content="x = 2")
    assert len(approvals) == 2 and all(not a["session_scope"] for a in approvals)
    assert agent.run_turn(**{**args, "permission_profile": "read_only"}).ok
    assert "project_write" not in turns[-1]["system_prompt"]


def test_onboarding_distinguishes_shell_from_isolated_pytest(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(cloud_preflight, "_cache", None)
    monkeypatch.setenv("ZF_MANAGED_MAIN_AGENT_TOOLS", MODE)
    assert cloud_preflight.cloud_preflight(None) == []
    assert cloud_preflight.pytest_ready(tmp_path)

    def probe(root, **kw):
        calls.append(kw)
        return {"returncode": 1, "stderr": "private detail"}

    monkeypatch.setattr(cloud_preflight, "probe_codex_sandbox", probe)
    monkeypatch.setattr(cloud_preflight, "pytest_ready", lambda root: False)
    managed = SimpleNamespace(hosting="cloud")
    checks = cloud_preflight.cloud_preflight(managed)
    assert checks == cloud_preflight.cloud_preflight(managed)
    assert len(calls) == 1 and calls[0]["permission_profile"] == ":read-only"
    assert not any(c["ok"] for c in checks)
    assert checks[0]["optional"] and not checks[1].get("optional")
    monkeypatch.delenv("ZF_MANAGED_MAIN_AGENT_TOOLS")
    native = cloud_preflight.cloud_preflight(managed)
    assert not any(c.get("optional") or c["ok"] for c in native)
    assert "private detail" not in str(checks) and "reviewed project files" in checks[0]["detail"]


@pytest.mark.parametrize("payload, main", [
    ({"source": "main-bot", "actor": "web"}, True),
    ({"actor": "web"}, False),
    ({"source": "main-bot-team"}, False),
    ({"source": "main-bot", "channel_id": "team"}, False),
    ({"source": "main-bot", "text_only": True}, False),
    ({"source": "main-bot", "actor": "worker"}, False),
])
def test_direct_web_main_agent_source(payload, main):
    from zf.web.kanban_turn_context import kanban_turn_context

    writer = SimpleNamespace(event_log=SimpleNamespace(read_all=lambda: []))
    message = SimpleNamespace(id="msg", correlation_id="trace")
    context = kanban_turn_context(
        writer, message, payload, requested_action="chat-orchestrator", thread_key="main",
        turn_id="turn", run_thread_id="main", project_id="project", conversation_id="chat",
        runtime_snapshot_ref="snapshot",
    )
    assert context["main_agent"] is main
