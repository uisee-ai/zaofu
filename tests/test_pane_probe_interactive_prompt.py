"""交互确认假死态探测(avbs-r5 撞限死态,r6 硬前置)。"""

from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path

import yaml

from zf.core.config.schema import RoleConfig, SessionConfig, ZfConfig
from zf.runtime.pane_probe import (
    build_runtime_pane_probe,
    pane_probe_attention_items,
)

# avbs-r5 真实 pane 文本(2026-07-04 capture-pane 实录,9/15 pane 同款)
_R5_USAGE_LIMIT_PANE = (
    "⚠ `--dangerously-bypass-hook-trust` is enabled.\n"
    "  Enabled hooks may run without review for this\n"
    "  invocation.\n"
    "• You have 4 usage limit resets available. Run /\n"
    "usage to use one.\n"
    "› Find and fix a bug in @filename\n"
)
_WORKING_PANE = "Codex is still applying the implementation\n"
_CLAUDE_PERMISSION_PROMPT = (
    "Contains shell syntax ($) that cannot be statically analyzed\n\n"
    "Do you want to proceed?\n"
    "> 1. Yes\n"
    "  2. No\n"
)


def _completed(args, stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess(args, returncode, stdout=stdout, stderr=stderr)


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _state_dir(tmp_path: Path, instances: list[str]) -> Path:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    (state_dir / "role_sessions.yaml").write_text(
        yaml.safe_dump({
            "instance_meta": {
                name: {
                    "backend": "codex",
                    "last_heartbeat_at": "2026-06-01T00:00:00+00:00",
                    "last_heartbeat_payload": {"state": "idle", "current_task_id": ""},
                }
                for name in instances
            },
        }),
        encoding="utf-8",
    )
    return state_dir


def _config(instances: list[str]) -> ZfConfig:
    return ZfConfig(
        session=SessionConfig(tmux_session="zf-test", tmux_layout="window_per_role"),
        roles=[
            RoleConfig(name=name, backend="codex", instance_id=name)
            for name in instances
        ],
    )


def _probe(tmp_path: Path, pane_texts: dict[str, str]):
    instances = list(pane_texts)

    def fake_tmux(args, **kwargs):
        if args[:3] == ["tmux", "display-message", "-p"]:
            return _completed(args, "%9\tcodex\t/tmp/project\t0\n")
        if args[:2] == ["tmux", "capture-pane"]:
            target = args[args.index("-t") + 1]
            name = target.split(":", 1)[1]
            return _completed(args, pane_texts[name])
        return _completed(args, "", returncode=1, stderr="unexpected")

    return build_runtime_pane_probe(
        _state_dir(tmp_path, instances),
        config=_config(instances),
        project_root=tmp_path,
        now=_dt("2026-06-01T00:05:00+00:00"),
        runner=fake_tmux,
    )


def test_usage_reset_banner_is_not_an_interactive_prompt(tmp_path: Path) -> None:
    probe = _probe(tmp_path, {
        "dev-1": _R5_USAGE_LIMIT_PANE,
        "dev-2": _WORKING_PANE,
    })
    by_id = {p["instance_id"]: p for p in probe["panes"]}
    assert by_id["dev-1"]["activity_status"] != "interactive_prompt"
    assert by_id["dev-1"]["interactive_prompt_marker"] == ""
    assert by_id["dev-2"]["activity_status"] != "interactive_prompt"
    assert probe["summary"]["interactive_prompt"] == 0
    assert probe["summary"]["correlated_interactive_prompts"] == {}

    items = pane_probe_attention_items(probe)
    prompt_items = [i for i in items if "interactive" in i["fingerprint"]]
    assert prompt_items == []


def test_fleet_usage_reset_banners_do_not_emit_attention(tmp_path: Path) -> None:
    probe = _probe(tmp_path, {
        f"dev-{i}": _R5_USAGE_LIMIT_PANE for i in range(1, 4)
    })
    assert probe["summary"]["interactive_prompt"] == 0
    assert probe["summary"]["correlated_interactive_prompts"] == {}
    items = pane_probe_attention_items(probe)
    fleet = [i for i in items if i["fingerprint"].startswith("pane_probe_fleet:")]
    assert fleet == []
    single = [i for i in items if i["fingerprint"].startswith("pane_probe_interactive:")]
    assert single == []


def test_permission_confirmation_is_reported_as_interactive_prompt(
    tmp_path: Path,
) -> None:
    probe = _probe(tmp_path, {"plan-critic": _CLAUDE_PERMISSION_PROMPT})

    pane = probe["panes"][0]
    assert pane["activity_status"] == "interactive_prompt"
    assert pane["interactive_prompt_marker"] == "permission_confirmation"
    assert probe["summary"]["interactive_prompt"] == 1

    items = pane_probe_attention_items(probe)
    assert len(items) == 1
    assert items[0]["suggested_action"]["marker"] == "permission_confirmation"
    assert items[0]["human_action_required"] is True


def test_private_probe_checks_live_screen_on_bound_socket(tmp_path):
    from zf.runtime.tmux_socket import write_tmux_socket_metadata

    state = _state_dir(tmp_path, ["oa"])
    socket = tmp_path / "test.sock"
    write_tmux_socket_metadata(state, socket_path=socket, session_name="zf-test", mode="private")
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        if args[:3] != ["tmux", "-S", str(socket)]:
            return _completed(args, returncode=1)
        if args[3] == "display-message":
            return _completed(args, "%1\tcodex\t/tmp/project\t0\n")
        scrollback = "-S" in args[4:] and args[args.index("-S", 4) + 1] != "0"
        return _completed(args, ("› 1. Trust and continue\n" if scrollback else "") + "› Ask Codex to do anything")

    probe = build_runtime_pane_probe(state, config=_config(["oa"]), project_root=tmp_path, runner=runner)
    assert probe["summary"]["observed"] == 1
    assert probe["summary"]["interactive_prompt"] == 0
    assert all(args[:3] == ["tmux", "-S", str(socket)] for args in calls)


def test_dispatch_and_readiness_ignore_only_scrollback_prompts():
    from types import SimpleNamespace

    from zf.runtime.provider_interactive_prompt import live_provider_interactive_prompt_marker
    from zf.runtime.transport import TmuxTransport

    visible = "› Ask Codex to do anything"
    trust = "› 1. Trust and continue"
    tmux = SimpleNamespace(pane_alive=lambda _: True,
                           capture_pane=lambda name, lines: (trust + "\n" if lines else "") + visible)
    transport = TmuxTransport(tmux)
    transport.is_alive = lambda name: True
    assert not transport._interactive_prompt_blocker("oa")
    assert not live_provider_interactive_prompt_marker(transport, "oa")
    visible = trust
    assert transport._interactive_prompt_blocker("oa") == "trust_prompt"
    assert live_provider_interactive_prompt_marker(transport, "oa") == "trust_prompt"
