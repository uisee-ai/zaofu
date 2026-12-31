"""Focused tests for ZF-SPEC-007 workflow tmux adapters, liveness, preflight, skills, and hooks."""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
from types import SimpleNamespace
import pytest

from zf.cli import hook_recv
from zf.core.config.schema import RoleConfig
from zf.core.skills.materialize import _target_root_for_role
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.backend import get_adapter
from zf.runtime.channel_provider_preflight import channel_provider_preflight
from zf.runtime.preflight import _probe_provider_auth
from zf.runtime.provider_adapters_extra import (
    AntigravityAdapter,
    DshAdapter,
    QoderAdapter,
    extract_agent_markers_from_probe,
    prepare_provider_launch_argv,
    probe_has_known_agent,
    tui_spec_for_backend,
)
from zf.runtime.provider_interactive_prompt import provider_interactive_prompt_marker
from zf.runtime.transport import DispatchContext, TmuxTransport


def test_workflow_adapters_resolve_all_five_providers_and_aliases() -> None:
    assert isinstance(get_adapter("dsh"), DshAdapter)
    assert isinstance(get_adapter("deepseek"), DshAdapter)
    assert isinstance(get_adapter("qoder"), QoderAdapter)
    assert isinstance(get_adapter("qodercli"), QoderAdapter)
    assert isinstance(get_adapter("antigravity"), AntigravityAdapter)
    assert isinstance(get_adapter("agy"), AntigravityAdapter)
    assert get_adapter("claude").__class__.__name__ == "ClaudeCodeAdapter"

    dsh_role = RoleConfig(name="dev", backend="dsh", model="deepseek-reasoner")
    cmd = get_adapter("dsh").build_command(dsh_role, session_id="dsh-sess-1", is_resume=True)
    assert "tui" in cmd
    assert "--model" in cmd and "deepseek-reasoner" in cmd
    assert "--resume" in cmd and "dsh-sess-1" in cmd
    assert "--dangerously-skip-permissions" not in cmd

    qoder_role = RoleConfig(name="dev", backend="qoder")
    qcmd = get_adapter("qoder").build_command(qoder_role, session_id="q-1", is_resume=True)
    assert "--resume" in qcmd and "q-1" in qcmd

    agy_role = RoleConfig(name="dev", backend="antigravity", model="gemini-4-neon-high", agent="reviewer")
    acmd = get_adapter("antigravity").build_command(agy_role, session_id="conv-agy-1", is_resume=True)
    assert "--dangerously-skip-permissions" in acmd
    assert "--model" in acmd and "gemini-4-neon-high" in acmd
    assert "--resume" in acmd and "conv-agy-1" in acmd
    assert "--agent" in acmd and "reviewer" in acmd

    # Antigravity ready_pattern must match standalone '>' prompt and NOT trust dialog options.
    import re

    pat = re.compile(get_adapter("antigravity").ready_pattern)
    assert pat.search("────────────\n>\n────────────") is not None
    assert pat.search("> Yes, I trust this folder\n  No, exit") is None

    launch_argv = prepare_provider_launch_argv("antigravity", acmd, Path("/tmp/demo-work"))
    assert "--settings" in launch_argv
    settings_payload = json.loads(launch_argv[launch_argv.index("--settings") + 1])
    assert settings_payload == {"trustedWorkspaces": [str(Path("/tmp/demo-work").resolve())]}


def test_tmux_transport_liveness_recognizes_node_and_shell_hosted_new_providers() -> None:
    probe = {
        "available": True,
        "processes": [{"pid": 123, "command": "node /usr/local/bin/qodercli --model fast"}],
    }
    assert "qodercli" in extract_agent_markers_from_probe(probe)
    assert probe_has_known_agent(probe, "qoder") is True
    assert probe_has_known_agent(probe, "dsh") is False

    class _StubTmux:
        dry_run = False
        session_name = "zf-test"

        def __init__(self, current_cmd: str, fg_cmd: str, probe_data: dict) -> None:
            self._current = current_cmd
            self._fg = fg_cmd
            self._probe = probe_data
            self.pasted: list[str] = []

        def pane_alive(self, _role: str) -> bool:
            return True

        def pane_current_command(self, _role: str) -> str:
            return self._current

        def pane_foreground_command(self, _role: str) -> str:
            return self._fg

        def pane_process_probe(self, _role: str) -> dict:
            return dict(self._probe)

        def capture_pane(self, _role: str, lines: int = 40) -> str:
            return "› ready"

        def pane_current_path(self, _role: str) -> str:
            return "/tmp"

        def clear_input(self, _role: str) -> None:
            pass

        def send_paste(self, _role: str, prompt: str, **_kwargs) -> None:
            self.pasted.append(prompt)

        def send_keys(self, _role: str, _prompt: str, **_kwargs) -> None:
            raise AssertionError("expected bracketed paste for dsh/qoder/antigravity")

    # Node-wrapped Qoder CLI is alive (NOT falsely killed as node_without_agent_wrapper).
    tmux_qoder = _StubTmux("node", "node", probe)
    transport_qoder = TmuxTransport(tmux_qoder)
    transport_qoder._launch_records["dev"] = {"backend": "qoder"}
    alive, reason = transport_qoder._agent_process_liveness("dev")
    assert alive is True and reason == ""

    # Shell-hosted Antigravity (`agy`) foreground is alive and uses bracketed paste.
    tmux_agy = _StubTmux("bash", "agy", {"available": True, "processes": []})
    transport_agy = TmuxTransport(tmux_agy)
    transport_agy._launch_records["dev"] = {"backend": "antigravity"}
    assert transport_agy._agent_process_liveness("dev") == (True, "")
    transport_agy.send_task(
        "dev",
        Path("/tmp/briefing.md"),
        "Active task: T1",
        context=DispatchContext(backend="antigravity", task_id="T1"),
    )
    assert tmux_agy.pasted == ["Active task: T1"]
    assert tui_spec_for_backend("dsh").submit_mode == "paste"


def test_provider_interactive_prompt_detects_new_provider_blockers() -> None:
    assert provider_interactive_prompt_marker("Please run dsh login to continue", backend="dsh") == "login_required"
    assert provider_interactive_prompt_marker("Waiting for approval to run shell", backend="qoder") == "permission_confirmation"
    assert provider_interactive_prompt_marker("Please sign in to Antigravity", backend="antigravity") == "login_required"
    assert (
        provider_interactive_prompt_marker(
            "Do you trust the contents of this project?\n> Yes, I trust this folder",
            backend="antigravity",
        )
        == "trust_prompt"
    )


def test_preflight_and_channel_preflight_support_new_providers_without_claude_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_dsh = tmp_path / "dsh"
    fake_dsh.write_text("#!/bin/sh\necho 'dsh 0.4.0'\n", encoding="utf-8")
    fake_dsh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")

    ok, detail = _probe_provider_auth("dsh")
    assert ok is True
    assert "DEEPSEEK_API_KEY" in detail

    probed_backends: list[str] = []
    report = channel_provider_preflight(
        [{"backend": "dsh-headless"}, {"backend": "agy"}],
        auth_probe=lambda b: (probed_backends.append(b) or (True, "ok")),
        command_lookup=lambda cmd: f"/usr/bin/{cmd}",
    )
    assert report["status"] == "passed"
    assert probed_backends == ["antigravity", "dsh"]  # Never falls back to claude-code!


def test_skills_materialize_uses_provider_discovery_roots(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    work = tmp_path / "worktree"
    assert _target_root_for_role(state_dir, RoleConfig(name="d", backend="dsh"), execution_project_root=work) == work / ".dsh" / "skills"
    assert _target_root_for_role(state_dir, RoleConfig(name="q", backend="qoder"), execution_project_root=work) == work / ".qoder" / "skills"
    assert _target_root_for_role(state_dir, RoleConfig(name="a", backend="antigravity"), execution_project_root=work) == work / ".agy" / "skills"


def test_hook_recv_accepts_new_backends_and_binds_opaque_session_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    (state_dir / "events.jsonl").write_text("", encoding="utf-8")
    monkeypatch.setenv("ZF_ACTOR", "dev-dsh")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "sys.stdin",
        io.StringIO(json.dumps({
            "session_id": "dsh_opaque_sess_42",
            "hook_event_name": "Stop",
            "turn_id": "turn-7",
        })),
    )
    args = argparse.Namespace(
        event="provider.hook.stop",
        state_dir=str(state_dir),
        backend="dsh",
    )
    rc = hook_recv.run(args)
    assert rc == 0
    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", tmp_path)
    assert reg.get_native_session_id("dev-dsh") == "dsh_opaque_sess_42"
