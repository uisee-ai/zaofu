"""Focused tests for ZF-SPEC-007 Web Terminal 5-provider Herdr support and managed-pane fallback."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import pytest

from zf.core.config.schema import RuntimeWebTerminalConfig
from zf.web.terminal_backend import HerdrProjectRuntime, TerminalRuntimeError
from zf.web.terminal_backend_herdr import HerdrTerminalBackend, _version_tuple
from zf.web.terminal_routes import terminal_project_providers
from zf.web.terminal_service import TerminalService


class _FakeRunner:
    def __init__(self, responses: list[subprocess.CompletedProcess[str]]) -> None:
        self.responses = list(responses)
        self.calls: list[list[str]] = []

    def run(self, argv, *, timeout: float) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        if not self.responses:
            raise AssertionError(f"unexpected command: {argv}")
        return self.responses.pop(0)

    def spawn_detached(self, argv):
        self.calls.append(list(argv))
        return SimpleNamespace(pid=4242)


def _ok(payload: dict) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], 0, json.dumps(payload), "")


def _err(payload: dict, *, stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], 1, json.dumps(payload), stderr)


def test_terminal_project_providers_honors_explicit_project_list_decoupled_from_roles() -> None:
    cfg = SimpleNamespace(
        project=SimpleNamespace(terminal_providers=["dsh", "qodercli", "agy"]),
        orchestrator=SimpleNamespace(backend="codex"),
        roles=[SimpleNamespace(backend="claude-code", backends=[])],
    )
    assert terminal_project_providers(cfg) == ("dsh", "qoder", "antigravity")

    # Fallback derives from roles when project.terminal_providers is empty.
    cfg_fallback = SimpleNamespace(
        project=SimpleNamespace(terminal_providers=[]),
        orchestrator=SimpleNamespace(backend="codex"),
        roles=[SimpleNamespace(backend="agy", backends=[])],
    )
    assert terminal_project_providers(cfg_fallback) == ("codex", "antigravity")


def test_herdr_backend_version_prerelease_stderr_json_stop_tolerance_and_opaque_native_id() -> None:
    assert _version_tuple("herdr 0.9.5-rc1") == (0, 9, 5)
    assert _version_tuple("v0.10.0+dsh") == (0, 10, 0)

    # Non-Codex opaque native session ID + provenance extraction
    agy_agent = HerdrTerminalBackend._agent_metadata({
        "terminal_id": "t-agy-1",
        "name": "zf1",
        "agent": "agy",
        "agent_status": "working",
        "agent_session": {
            "source": "herdr:agy",
            "agent": "agy",
            "kind": "conversation_id",
            "value": "conv_opaque_9981",
        },
    })
    assert agy_agent is not None
    assert agy_agent.native_id == "conv_opaque_9981"
    assert agy_agent.native_session_source == "herdr:agy"

    # Codex still enforces strict UUID check.
    bad_codex = HerdrTerminalBackend._agent_metadata({
        "terminal_id": "t-cdx-1",
        "name": "zf2",
        "agent": "codex",
        "agent_session": {
            "source": "herdr:codex",
            "agent": "codex",
            "kind": "id",
            "value": "not-a-uuid",
        },
    })
    assert bad_codex is not None and bad_codex.native_id == ""

    # stop_terminal tolerates tab_not_found and server_not_running cleanly.
    runner = _FakeRunner([
        _err({"error": {"code": "tab_not_found"}}, stderr="warning: tab gone"),
        _err({"error": {"code": "server_not_running"}}),
    ])
    backend = HerdrTerminalBackend("herdr", runner=runner)
    backend.stop_terminal(runtime=HerdrProjectRuntime("zf-s"), tab_id="tab-1")
    backend.stop_terminal(runtime=HerdrProjectRuntime("zf-s"), tab_id="tab-2")


def test_herdr_dsh_managed_pane_fallback_verifies_foreground_or_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_dsh = tmp_path / "dsh"
    fake_dsh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_dsh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{Path('/usr/bin')}")

    # Happy path: agent start returns unsupported_agent_kind -> exec dsh tui -> process-info confirms dsh.
    runner_ok = _FakeRunner([
        _ok({"result": {"workspace": {"workspace_id": "ws-1"}, "tab": {"tab_id": "tab-1"}, "root_pane": {"pane_id": "pane-1"}}}),
        _err({"error": {"code": "unsupported_agent_kind"}}, stderr="notice: unknown kind"),
        subprocess.CompletedProcess([], 0, "", ""),
        _ok({"result": {"foreground_processes": [{"comm": "dsh", "argv": ["dsh", "tui"]}]}}),
    ])
    backend_ok = HerdrTerminalBackend("herdr", runner=runner_ok)
    res = backend_ok.create_terminal(
        runtime=HerdrProjectRuntime("zf-s"),
        workspace_id="",
        project_root=tmp_path,
        label="DSH",
        agent_name="zfdsh1",
        provider_kind="dsh",
        provider_args=(),
        start_timeout_seconds=10,
    )
    assert res.launch_mode == "managed_pane_exec"
    assert res.pane_id == "pane-1"
    assert any("send-text" in call and "exec " in call[-1] and "tui" in call[-1] for call in runner_ok.calls)

    # Failure path: foreground is still bare bash -> refuses empty shell and closes tab!
    runner_shell = _FakeRunner([
        _ok({"result": {"workspace": {"workspace_id": "ws-1"}, "tab": {"tab_id": "tab-2"}, "root_pane": {"pane_id": "pane-2"}}}),
        _err({"error": {"code": "unsupported_agent_kind"}}),
        subprocess.CompletedProcess([], 0, "", ""),
        _ok({"result": {"foreground_processes": [{"comm": "bash"}]}}),
        subprocess.CompletedProcess([], 0, "", ""),  # rollback tab close
    ])
    backend_shell = HerdrTerminalBackend("herdr", runner=runner_shell)
    with pytest.raises(TerminalRuntimeError, match="refusing empty shell"):
        backend_shell.create_terminal(
            runtime=HerdrProjectRuntime("zf-s"),
            workspace_id="",
            project_root=tmp_path,
            label="DSH",
            agent_name="zfdsh2",
            provider_kind="dsh",
            provider_args=(),
            start_timeout_seconds=10,
        )
    assert any("tab" in call and "close" in call and "tab-2" in call for call in runner_shell.calls)


def test_terminal_service_projects_structured_providers_and_recovers_stale_workspace(
    tmp_path: Path,
) -> None:
    attempts: list[str] = []

    class _StubBackend:
        def probe(self):
            from zf.web.terminal_backend import TerminalCapability
            return TerminalCapability(
                available=True, binary="/usr/bin/herdr", version="0.9.5",
                schema_available=True, observe_bridge=True, control_bridge=True, tab_rename=True,
            )

        def ensure_project_runtime(self, session_name: str):
            return HerdrProjectRuntime(session_name)

        def create_terminal(self, *, workspace_id: str, **kwargs):
            attempts.append(workspace_id)
            if workspace_id == "ws-stale":
                raise TerminalRuntimeError("herdr_command_failed", "workspace not found", status_code=503)
            from zf.web.terminal_backend import HerdrTerminalResource
            return HerdrTerminalResource(
                workspace_id="ws-fresh",
                tab_id="tab-1",
                pane_id="pane-1",
                terminal_id="term-1",
                agent_name=kwargs["agent_name"],
                native_id="conv-agy-1",
                native_session_source="herdr:agy",
            )

        def list_agents(self, runtime):
            return []

    svc = TerminalService(
        project_id="proj-1",
        project_root=tmp_path,
        state_dir=tmp_path / ".zf",
        config=RuntimeWebTerminalConfig(enabled=True),
        allowed_providers=("claude-code", "codex", "dsh", "qoder", "antigravity"),
        backend=_StubBackend(),
    )
    listed = svc.list_sessions()
    assert [p["id"] for p in listed["providers"]] == [
        "claude-code", "codex", "dsh", "qoder", "antigravity",
    ]
    # Seed stale workspace_id and verify automatic recovery on create_session.
    def _seed(data):
        data["runtime"]["workspace_id"] = "ws-stale"
    svc.registry.mutate(_seed)
    rec = svc.create_session(provider="antigravity", slot="agy-1", title="Antigravity")
    assert attempts == ["ws-stale", ""]
    assert rec.workspace_id == "ws-fresh"
    assert rec.herdr_native_id == "conv-agy-1"
    assert rec.native_session_source == "herdr:agy"
