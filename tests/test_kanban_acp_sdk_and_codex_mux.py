"""Focused tests for ZF-SPEC-007 Kanban Agent ACP, Claude SDK, and Codex mux drivers."""

from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient

from zf import __version__
from zf.web.acp_headless import AcpHeadlessBackend, acp_client_capabilities_for_profile
from zf.web.claude_sdk_headless import ClaudeSdkHeadlessBackend
from zf.web.codex_rpc_mux import CodexMultiplexedRouter, CodexSharedServerKey
from zf.web.headless_agent import (
    HeadlessMessage,
    KanbanHeadlessAgent,
    _ClaudeStreamAccumulator,
)
from zf.web.headless_control_stream import HeadlessControlStreamFilter
from zf.web.server import create_app


_FAKE_ACP_SCRIPT = r'''
import json, os, sys

mode = os.environ.get("FAKE_ACP_MODE", "normal")
if os.environ.get("CHECK_AGY_ASK"):
    from pathlib import Path
    name = sys.argv[sys.argv.index("--cli_dir_name") + 1]
    assert name.startswith("zf-ask-")
    settings = Path.home() / ".gemini" / "antigravity-cli" / name / "settings.json"
    assert settings.stat().st_mode & 0o077 == 0
    rules = json.loads(settings.read_text())["permissions"]
    assert rules["deny"] == ["write_file(/protected)"]
    assert rules["ask"] == ["read_url(*)", "write_file(*)", "command(*)"]
loaded = False
req_seq = 100

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

def call_client(method, params):
    global req_seq
    req_seq += 1
    rid = req_seq
    send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    while True:
        line = sys.stdin.readline()
        if not line:
            return None
        msg = json.loads(line)
        if msg.get("id") == rid:
            return msg

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    frame = json.loads(raw)
    method = frame.get("method")
    rid = frame.get("id")
    params = frame.get("params") or {}
    if method == "initialize":
        if os.environ.get("EXPECTED_ZF_VERSION"):
            assert params["clientInfo"] == {"name": "zaofu", "version": os.environ["EXPECTED_ZF_VERSION"]}
        send({
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "fake-acp", "version": "1.0.0"},
                "agentCapabilities": {"loadSession": True},
            },
        })
    elif method == "session/new" and mode == "settings":
        send({"jsonrpc": "2.0", "id": rid, "result": {
            "sessionId": "acp-settings", "configOptions": [{"id": "thought_level"}],
        }})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": "acp-sess-opaque-1"}})
    elif method == "session/load":
        loaded = True
        sid = params.get("sessionId")
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "replayed prior reply"},
                },
            },
        })
        send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid}})
    elif method == "session/set_model" and mode == "reject_model":
        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "unsupported model"}})
    elif method == "session/set_config_option":
        received_effort = params.get("value")
        send({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
    elif method == "session/set_model":
        received_model = params.get("modelId")
        send({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
    elif method == "session/prompt":
        sid = params.get("sessionId")
        if mode == "settings":
            assert received_model == "chosen" and received_effort == "medium"
            assert params["prompt"][0]["text"] == "policy\n\nhello"
        if mode == "dsh_submit_error":
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": "transport glitch after submit"}})
            continue
        if mode in {"permission_and_write", "denied_empty"}:
            perm = call_client("session/request_permission", {
                "sessionId": sid,
                "toolCall": {"toolCallId": "tc-1", "title": "edit file", "rawInput": {"path": "inside.txt"}},
                "options": [
                    {"optionId": "persist-allow", "kind": "allow_always"},
                    {"optionId": "persist-deny", "kind": "reject_always"},
                    {"optionId": "opt-allow", "kind": "allow_once"},
                    {"optionId": "opt-deny", "kind": "reject_once"},
                ],
            })
            outcome = ((perm or {}).get("result") or {}).get("outcome") or {}
            if mode == "denied_empty":
                assert outcome["optionId"] == "opt-deny"
                send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
                continue
            # Try writing inside workspace AND test traversal rejection.
            traversal = call_client("fs/write_text_file", {"path": "../escaped.txt", "content": "nope"})
            write_res = call_client("fs/write_text_file", {"path": "inside.txt", "content": "ok"})
            reply_txt = f"perm={outcome.get('optionId')}|trav_err={'error' in (traversal or {})}|write_err={'error' in (write_res or {})}"
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": reply_txt}},
                },
            })
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
            continue
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "secret thought"}},
            },
        })
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"hello from acp (loaded={loaded})"}},
            },
        })
        send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn", "usage": {"input_tokens": 50, "output_tokens": 12}}})
'''


def _write_fake_acp(tmp_path: Path) -> str:
    script = tmp_path / "fake_acp.py"
    script.write_text(_FAKE_ACP_SCRIPT, encoding="utf-8")
    return f"{sys.executable} {script}"


def test_empty_acp_turn_after_permission_denial_is_not_success(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_ACP_MODE", "denied_empty")
    result = AcpHeadlessBackend("dsh", command=_write_fake_acp(tmp_path)).run_turn(
        prompt="edit", cwd=tmp_path, system_prompt="", thread_id="t1",
        provider_session_id="", on_session_id=lambda _: None, on_message=None,
        timeout_s=10, permission_profile="read_only",
    )
    assert not result.ok and result.status == "failed"
    assert "permission" in result.error.lower()
    assert not (tmp_path / "inside.txt").exists()


def test_acp_headless_workspace_writer_auto_approves_and_jails_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    cmd = _write_fake_acp(tmp_path)
    monkeypatch.setenv("FAKE_ACP_MODE", "permission_and_write")
    monkeypatch.setenv("EXPECTED_ZF_VERSION", __version__)
    workspace = tmp_path / "ws"
    workspace.mkdir()

    # workspace_writer: full access auto-approves permission & allows in-workspace write, blocks traversal.
    backend = AcpHeadlessBackend("dsh", command=cmd)
    res = backend.run_turn(
        prompt="write file",
        cwd=workspace,
        system_prompt="",
        thread_id="t1",
        provider_session_id="",
        on_session_id=lambda _sid: None,
        on_message=None,
        timeout_s=10.0,
        permission_profile="workspace_writer",
    )
    assert res.ok is True
    assert res.provider_session_id == "acp-sess-opaque-1"
    assert res.reply == "perm=opt-allow|trav_err=True|write_err=False"
    assert (workspace / "inside.txt").read_text(encoding="utf-8") == "ok"
    assert not (tmp_path / "escaped.txt").exists()

    # read_only: fails closed on permission without callback and denies fs/write_text_file.
    res_ro = backend.run_turn(
        prompt="write file",
        cwd=workspace,
        system_prompt="",
        thread_id="t2",
        provider_session_id="",
        on_session_id=lambda _sid: None,
        on_message=None,
        timeout_s=10.0,
        permission_profile="read_only",
    )
    assert res_ro.ok is True
    assert res_ro.reply == "perm=opt-deny|trav_err=True|write_err=True"
    assert acp_client_capabilities_for_profile("read_only")["fs"]["writeTextFile"] is False
    assert acp_client_capabilities_for_profile("workspace_writer")["fs"]["writeTextFile"] is True


def test_acp_headless_marks_session_load_replay_and_blocks_dsh_unknown_auto_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    cmd = _write_fake_acp(tmp_path)
    monkeypatch.setenv("FAKE_ACP_MODE", "normal")
    seen: list[HeadlessMessage] = []
    backend = AcpHeadlessBackend("antigravity", command=cmd)

    res = backend.run_turn(
        prompt="continue",
        cwd=tmp_path,
        system_prompt="",
        thread_id="t1",
        provider_session_id="acp-sess-opaque-1",
        on_session_id=lambda _sid: None,
        on_message=seen.append,
        timeout_s=10.0,
        permission_profile="workspace_writer",
    )
    assert res.ok is True
    assert res.resumed is True
    assert "replayed prior reply" not in res.reply
    assert res.reply == "hello from acp (loaded=True)"
    replayed = [m for m in seen if m.raw.get("origin_kind") == "replay"]
    assert len(replayed) == 1 and replayed[0].content == "replayed prior reply"

    # DSH post-submit error produces input_delivery=unknown and KanbanHeadlessAgent does NOT auto-retry fresh.
    monkeypatch.setenv("FAKE_ACP_MODE", "dsh_submit_error")
    calls = {"count": 0}
    real_dsh = AcpHeadlessBackend("dsh", command=cmd)

    class _CountingDsh:
        backend_id = "dsh-headless"

        def available(self) -> bool:
            return True

        def run_turn(self, **kwargs):
            calls["count"] += 1
            return real_dsh.run_turn(**kwargs)

    agent = KanbanHeadlessAgent(
        project_root=tmp_path,
        state_dir=tmp_path / ".zf",
        backends={"dsh-headless": _CountingDsh()},
    )
    # Seed a prior session so the retry branch would normally fire if delivery weren't unknown.
    thread = agent.store.load(scope="project", task_id="", thread_key="main")
    thread.setdefault("providers", {})["dsh-headless"] = {"provider_session_id": "acp-sess-opaque-1"}
    agent.store.save(thread)

    dsh_res = agent.run_turn(
        backend="dsh-headless",
        message="do work",
        thread_key="main",
        context={"project_id": "proj-1"},
    )
    assert dsh_res.ok is False
    assert dsh_res.telemetry.get("input_delivery") == "unknown"
    assert calls["count"] == 1  # Strictly no automatic fresh resend!


def test_claude_sdk_adapter_respects_permission_tiers_and_can_use_tool(tmp_path: Path) -> None:
    captured_decisions: list[dict] = []

    class _FakeSdk:
        class ClaudeAgentOptions:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        @staticmethod
        async def query(*, prompt: str, options):
            can_use = options.kwargs["can_use_tool"]
            captured_decisions.append(await can_use("Edit", {"file_path": "a.py"}))
            captured_decisions.append(await can_use("Read", {"file_path": "a.py"}))
            yield SimpleNamespace(
                session_id="claude-sdk-sess-1",
                content=[SimpleNamespace(type="text", text=f"sdk-ok:{prompt}")],
                usage={"input_tokens": 10, "output_tokens": 5},
            )

    sdk_backend = ClaudeSdkHeadlessBackend(sdk_module=_FakeSdk())
    assert sdk_backend.available() is True

    # workspace_writer: full access auto-allows Edit and Read.
    res_ww = sdk_backend.run_turn(
        prompt="hi",
        cwd=tmp_path,
        system_prompt="sys",
        thread_id="t1",
        provider_session_id="",
        on_session_id=lambda _s: None,
        on_message=None,
        timeout_s=10.0,
        permission_profile="workspace_writer",
    )
    assert res_ww.ok is True
    assert res_ww.provider_session_id == "claude-sdk-sess-1"
    assert res_ww.reply == "sdk-ok:hi"
    assert [d["behavior"] for d in captured_decisions] == ["allow", "allow"]

    # read_only: denies Edit without callback, allows Read.
    captured_decisions.clear()
    res_ro = sdk_backend.run_turn(
        prompt="hi-ro",
        cwd=tmp_path,
        system_prompt="sys",
        thread_id="t2",
        provider_session_id="",
        on_session_id=lambda _s: None,
        on_message=None,
        timeout_s=10.0,
        permission_profile="read_only",
    )
    assert res_ro.ok is True
    assert [d["behavior"] for d in captured_decisions] == ["deny", "allow"]


def test_claude_stream_accumulator_resets_across_multistep_tool_turns_and_control_filter_flushes() -> None:
    emitted: list[HeadlessMessage] = []
    acc = _ClaudeStreamAccumulator(on_session_id=lambda _s: None, on_message=emitted.append)
    acc.observe_message({"type": "stream_event", "event": {"type": "message_start"}})
    acc.observe_message({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "step1"}}})
    acc.observe_message({"type": "assistant", "message": {"content": [{"type": "text", "text": "step1"}]}})
    # Turn 2 after tool call starts with message_start and reuses index 0.
    acc.observe_message({"type": "stream_event", "event": {"type": "message_start"}})
    acc.observe_message({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "step2"}}})
    acc.observe_message({"type": "assistant", "message": {"content": [{"type": "text", "text": "step2"}]}})
    text_chunks = [m.content for m in emitted if m.type == "text"]
    assert text_chunks == ["step1", "step2"]

    filt = HeadlessControlStreamFilter()
    b1 = filt.feed("hello `code`")
    b2 = filt.flush()
    assert "".join(b1.visible_text) + "".join(b2.visible_text) == "hello `code`"


def test_codex_multiplexed_router_isolates_parallel_threads_and_shared_server_keys(tmp_path: Path) -> None:
    key_a = CodexSharedServerKey.build(
        binary_path="/usr/bin/codex",
        binary_version="0.140.0",
        launch_args=("app-server",),
        account_env={"OPENAI_API_KEY": "k1", "CODEX_HOME": "/home/a"},
        skill_root=tmp_path,
        permission_boundary="workspace_writer",
    )
    key_same = CodexSharedServerKey.build(
        binary_path="/usr/bin/codex",
        binary_version="0.140.0",
        launch_args=("app-server",),
        account_env={"OPENAI_API_KEY": "k1", "CODEX_HOME": "/home/a"},
        skill_root=tmp_path,
        permission_boundary="workspace_writer",
    )
    key_diff_perm = CodexSharedServerKey.build(
        binary_path="/usr/bin/codex",
        binary_version="0.140.0",
        launch_args=("app-server",),
        account_env={"OPENAI_API_KEY": "k1", "CODEX_HOME": "/home/a"},
        skill_root=tmp_path,
        permission_boundary="read_only",
    )
    assert key_a.compatible_with(key_same) is True
    assert key_a.compatible_with(key_diff_perm) is False

    router = CodexMultiplexedRouter()
    events_a: list[str] = []
    events_b: list[str] = []
    router.register(
        "thread-A",
        turn_id="turn-1",
        on_notification=lambda m, p: events_a.append(f"{m}:{p.get('delta')}"),
        on_approval=lambda m, p, rid: {"decision": "allow-A", "rid": rid},
    )
    router.register(
        "thread-B",
        turn_id="turn-2",
        on_notification=lambda m, p: events_b.append(f"{m}:{p.get('delta')}"),
        on_approval=lambda m, p, rid: {"decision": "deny-B", "rid": rid},
    )
    assert router.dispatch_notification("item/delta", {"threadId": "thread-A", "turnId": "turn-1", "delta": "A1"}) is True
    assert router.dispatch_notification("item/delta", {"threadId": "thread-B", "turnId": "turn-2", "delta": "B1"}) is True
    assert router.dispatch_notification("item/delta", {"threadId": "thread-A", "turnId": "wrong-turn", "delta": "X"}) is False
    assert events_a == ["item/delta:A1"]
    assert events_b == ["item/delta:B1"]
    assert router.dispatch_server_request("execCommandApproval", {"threadId": "thread-A", "turnId": "turn-1"}, 11) == {"decision": "allow-A", "rid": 11}
    assert router.dispatch_server_request("execCommandApproval", {"threadId": "thread-B", "turnId": "turn-2"}, 12) == {"decision": "deny-B", "rid": 12}


def test_web_kanban_accepts_acp_providers_and_model_catalog_supports_backend_param(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = tmp_path / ".zf"
    state.mkdir()
    (state / "kanban.json").write_text('{"schema_version":"kanban.v1","tasks":[]}\n', encoding="utf-8")
    (state / "events.jsonl").write_text("", encoding="utf-8")
    cmd = _write_fake_acp(tmp_path)
    monkeypatch.setenv("FAKE_ACP_MODE", "normal")
    monkeypatch.setenv("ZF_KANBAN_AGENT_QODER_HEADLESS_CMD", cmd)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "acp-web-token")
    headers = {"x-zf-web-token": "acp-web-token"}

    with TestClient(create_app(state, project_root=tmp_path)) as client:
        catalog = client.get(
            "/api/projects/default/webchat/model-catalog?backend=qoder-headless",
            headers=headers,
        )
        assert catalog.status_code == 200, catalog.text
        assert catalog.json()["backend"] == "qoder-headless"
        assert catalog.json()["supported"] is True
        assert len(catalog.json()["models"]) >= 1

        resp = client.post(
            "/api/actions/chat-orchestrator",
            headers=headers,
            json={
                "backend": "qoder-headless",
                "sync": True,
                "thread_key": "kanban:qoder",
                "message": "ping qoder",
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["ok"] is True
        assert body["reply"]["backend"] == "qoder-headless"
        assert body["reply"]["answer"] == "hello from acp (loaded=False)"


def test_acp_headless_normalizes_camel_case_usage_and_sets_plan_mode_for_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from zf.web.acp_headless import _merge_acp_usage

    merged: dict = {}
    _merge_acp_usage(
        merged,
        {
            "inputTokens": 2339,
            "outputTokens": 74,
            "cachedReadTokens": 7134,
            "cachedWriteTokens": 12,
            "thoughtTokens": 64,
            "totalTokens": 9547,
            "used": 1024,
            "size": 1048576,
        },
    )
    assert merged == {
        "input_tokens": 2339,
        "output_tokens": 74,
        "cached_input_tokens": 7134,
        "cache_creation_input_tokens": 12,
        "reasoning_tokens": 64,
        "total_tokens": 9547,
        "context_used_tokens": 1024,
        "context_window_tokens": 1048576,
    }

    fake_agy = tmp_path / "agy"
    fake_agy.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_agy.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.delenv("ZF_KANBAN_AGENT_ANTIGRAVITY_HEADLESS_CMD", raising=False)
    agy_backend = AcpHeadlessBackend("antigravity")
    assert "--dangerously-skip-permissions" in agy_backend._build_argv(permission_profile="workspace_writer")
    assert "--dangerously-skip-permissions" not in agy_backend._build_argv(permission_profile="read_only")

    # Verify session/set_mode(plan) is sent for read_only when session/new advertises plan mode.
    script = tmp_path / "fake_agy_modes.py"
    script.write_text(
        """
import json, sys
mode_set = ""
for raw in sys.stdin:
    req = json.loads(raw)
    rid = req.get("id")
    m = req.get("method")
    if m == "initialize":
        sys.stdout.write(json.dumps({"jsonrpc":"2.0","id":rid,"result":{"protocolVersion":1,"agentCapabilities":{"loadSession":True}}}) + "\\n")
    elif m == "session/new":
        sys.stdout.write(json.dumps({"jsonrpc":"2.0","id":rid,"result":{"sessionId":"s1","modes":{"currentModeId":"default","availableModes":[{"id":"default"},{"id":"plan"}]}}}) + "\\n")
    elif m == "session/set_mode":
        mode_set = req.get("params", {}).get("modeId", "")
        sys.stdout.write(json.dumps({"jsonrpc":"2.0","id":rid,"result":{}}) + "\\n")
    elif m == "session/prompt":
        sys.stdout.write(json.dumps({"jsonrpc":"2.0","method":"session/update","params":{"sessionId":"s1","update":{"sessionUpdate":"agent_message_chunk","content":{"type":"text","text":f"mode={mode_set}"}}}}) + "\\n")
        sys.stdout.write(json.dumps({"jsonrpc":"2.0","id":rid,"result":{"stopReason":"end_turn","usage":{"inputTokens":10,"outputTokens":5,"cachedReadTokens":20,"totalTokens":35}}}) + "\\n")
    sys.stdout.flush()
""".strip()
        + "\n",
        encoding="utf-8",
    )
    b = AcpHeadlessBackend("antigravity", command=f"{sys.executable} {script}")
    res = b.run_turn(
        prompt="check mode",
        cwd=tmp_path,
        system_prompt="",
        thread_id="t-ro",
        provider_session_id="",
        on_session_id=lambda _s: None,
        on_message=None,
        timeout_s=10.0,
        permission_profile="read_only",
    )
    assert res.ok is True
    assert res.reply == "mode=plan"
    assert res.usage["input_tokens"] == 10
    assert res.usage["cached_input_tokens"] == 20
    assert res.usage["total_tokens"] == 35

@pytest.mark.parametrize("strict", [False, True])
def test_claude_sdk_preserves_real_options(tmp_path, monkeypatch, strict):
    import claude_agent_sdk as sdk

    seen = []

    async def capture(*, prompt, options):
        seen.append(options)
        assert isinstance(await options.can_use_tool("Read", {}, None), sdk.PermissionResultAllow)
        assert isinstance(await options.can_use_tool("Edit", {}, None), sdk.PermissionResultDeny)
        yield {"session_id": "test", "content": [{"type": "text", "text": "ok"}]}

    monkeypatch.setattr(sdk, "query", capture)
    monkeypatch.delenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD", raising=False)
    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_DRIVER", "sdk")
    backend = ClaudeSdkHeadlessBackend(sdk_module=sdk)
    result = backend.run_turn(
        prompt="explain", cwd=tmp_path, system_prompt="policy", thread_id="t1", provider_session_id="prev",
        on_session_id=lambda _: None, on_message=None, timeout_s=10, model="model-a", thinking_level="medium",
        permission_profile="read_only", strict_read_only=strict,
    )
    assert result.ok, result.error
    options, = seen
    assert options.cli_path is None and "ZF_CPA_RESERVATION_ID" not in options.env
    assert (options.model, options.effort, options.resume) == ("model-a", "medium", "prev")
    assert options.system_prompt == {"type": "preset", "preset": "claude_code", "append": "policy"}
    if strict:
        assert options.permission_mode == "plan" and options.tools == ["Read", "Glob", "Grep"]


def test_claude_cli_fallback_keeps_model_and_effort(tmp_path, monkeypatch):
    from zf.web.headless_agent import ClaudeHeadlessBackend, HeadlessTurnResult

    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_DRIVER", "cli")
    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_MODEL", "default-model")
    cli = ClaudeHeadlessBackend()
    args = []

    def capture(**kwargs):
        args.extend(cli.build_args(**{key: kwargs[key] for key in (
            "thread_id", "system_prompt", "model", "thinking_level", "strict_read_only",
        )}))
        return HeadlessTurnResult(ok=True, status="completed", backend="claude-headless", thread_id="t",
                                  provider_session_id="sid", reply="ok", messages=[], usage={})

    monkeypatch.setattr(cli, "run_turn", capture)
    backend = ClaudeSdkHeadlessBackend(cli_fallback=cli)
    backend.run_turn(prompt="hi", cwd=tmp_path, system_prompt="policy", thread_id="t", provider_session_id="",
                     on_session_id=lambda _: None, on_message=None, timeout_s=10, model="chosen",
                     thinking_level="high", strict_read_only=True)
    for key, value in {"--model": "chosen", "--effort": "high", "--append-system-prompt": "policy",
                       "--tools": "Read,Glob,Grep"}.items():
        assert args[args.index(key) + 1] == value
    assert "default-model" in cli.build_args(thread_id="t")


@pytest.mark.parametrize(("mode", "error"), [("reject_model", "unsupported model"), ("normal", "thought_level")])
def test_acp_rejected_settings_fail_before_prompt(tmp_path, monkeypatch, mode, error):
    monkeypatch.setenv("FAKE_ACP_MODE", mode)
    result = AcpHeadlessBackend("dsh", command=_write_fake_acp(tmp_path)).run_turn(
        prompt="hello", cwd=tmp_path, system_prompt="policy", thread_id="t", provider_session_id="prev",
        on_session_id=lambda _: None, on_message=None, timeout_s=10, model="chosen", thinking_level="high",
    )
    assert not result.ok and error in result.error
    assert result.telemetry["input_delivery"] == "not_sent"

def test_acp_applies_advertised_effort_and_antigravity_embedded_level(tmp_path, monkeypatch):
    for provider, model, mode in [("dsh", "chosen", "settings"), ("antigravity", "test-medium", "normal")]:
        monkeypatch.setenv("FAKE_ACP_MODE", mode)
        result = AcpHeadlessBackend(provider, command=_write_fake_acp(tmp_path)).run_turn(
            prompt="hello", cwd=tmp_path, system_prompt="policy", thread_id="t", provider_session_id="",
            on_session_id=lambda _: None, on_message=None, timeout_s=10, model=model, thinking_level="medium",
        )
        assert result.ok and "hello from acp" in result.reply, result.error


def test_unsupported_sdk_settings_are_not_silently_filtered(tmp_path, monkeypatch):
    monkeypatch.delenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD", raising=False)
    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_DRIVER", "sdk")
    sdk = SimpleNamespace(ClaudeAgentOptions=lambda cwd, permission_mode, can_use_tool: None)
    result = ClaudeSdkHeadlessBackend(sdk_module=sdk).run_turn(
        prompt="hello", cwd=tmp_path, system_prompt="policy", thread_id="t", provider_session_id="",
        on_session_id=lambda _: None, on_message=None, timeout_s=10, model="chosen", thinking_level="high",
    )
    assert not result.ok and "system_prompt" in result.error
    assert result.telemetry["input_delivery"] == "not_sent"


@pytest.mark.parametrize("decision,native", [
    ("allow_once", "opt-allow"), ("allow_session", "opt-allow"), ("decline", "opt-deny"),
])
def test_antigravity_stdio_receives_one_shot_decision(tmp_path, monkeypatch, decision, native):
    """Send through the Main Agent, durable broker and simulated ACP subprocess."""
    from zf.web.agent_turn_store import AgentTurnStore
    from zf.web.main_bot_runtime import TOOL_APPROVAL_BROKER

    monkeypatch.setenv("FAKE_ACP_MODE", "permission_and_write")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CHECK_AGY_ASK", "1")
    settings = tmp_path / ".gemini" / "antigravity-cli" / "settings.json"
    settings.parent.mkdir(parents=True)
    original = '{"permissions":{"deny":["write_file(/protected)"],"ask":["read_url(*)","write_file(*)"]}}'
    settings.write_text(original)
    backend = AcpHeadlessBackend("antigravity", command=_write_fake_acp(tmp_path))
    root = tmp_path / "ws"
    root.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    store = AgentTurnStore(state)
    turn, _ = store.submit(
        project_id="p", conversation_id="chat", thread_id="t", backend=backend.backend_id,
        permission_profile="project_writer", idempotency_key="request",
    )
    claim = store.claim(turn["turn_id"], owner="test")
    store.mark_running(claim)
    wait = TOOL_APPROVAL_BROKER.request_and_wait

    def answer(item):
        iid = item["interaction_id"]
        response = {"decision": decision}
        store.answer_interaction(iid, revision=1, response=response)
        TOOL_APPROVAL_BROKER.resolve(iid, response)

    monkeypatch.setattr(TOOL_APPROVAL_BROKER, "request_and_wait", lambda **kw: wait(on_created=answer, **kw))
    agent = KanbanHeadlessAgent(
        project_root=root, state_dir=state, backends={backend.backend_id: backend}, timeout_s=5,
    )
    result = agent.run_turn(
        backend=backend.backend_id, thread_key="t", message="Check approval",
        context={"turn_id": claim.turn_id, "process_run_id": claim.attempt_id, "project_id": "p"},
        permission_profile="project_writer",
    )
    assert result.ok, result.error
    assert f"perm={native}|" in result.reply
    assert settings.read_text() == original
    assert list(settings.parent.iterdir()) == [settings]
    assert not (root / "inside.txt").exists()  # ACP client file writes stay disabled in this profile.
    [item] = store.list_interactions(turn_id=claim.turn_id)
    assert item["request"]["session_allowed"] is True
    assert item["status"] == "answered" and item["response"] == {"decision": decision}
