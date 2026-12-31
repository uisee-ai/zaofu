"""Exercise PRD Reader activation with a real shell and isolated recording transports."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
from types import SimpleNamespace

import pytest

from tests.test_batch5_app_server_slimming_cli import _BridgeFakeClient
from tests.test_role_lifecycle_runtime import _runtime
from zf.core.config.loader import load_config
from zf.runtime import browser_runner, provider_home_shared
from zf.runtime.reader_workspace_sync import fanout_reader_workdir_briefing_lines
from zf.runtime.transport_codex_app_server import CodexAppServerTransport


@pytest.fixture
def launch(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(provider_home_shared, "_default_codex_bootstrap", lambda _: True)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    project = tmp_path / "project"
    project.mkdir()
    runtime, _, transport = _runtime(project)
    config = load_config(Path(__file__).resolve().parents[1] / "zf-prd-v5.2.yaml")
    runtime.config.roles = config.roles
    runner = home / "isolated browser" / "agent-browser"
    runner.parent.mkdir()
    runner.write_text('#!/bin/sh\nprintf "%s" "$AGENT_BROWSER_OUT_DIR"\n')
    runner.chmod(0o700)

    def browser_environment(instance, evidence_dir, config):
        assert not list(evidence_dir.iterdir())
        return [f"AGENT_BROWSER_BIN={runner}", f"AGENT_BROWSER_OUT_DIR={home / evidence_dir.name}"]

    monkeypatch.setattr(browser_runner, "reader_browser_environment", browser_environment)
    return runtime, transport, runner


def dispatch(runtime, role, dispatch_id):
    return runtime._ensure_fanout_role_dispatchable(
        role=role, fanout_id="candidate", stage_id="prd-lanes-verify",
        child_id=role.instance_id, run_id=dispatch_id, trace_id="workflow", task_id="PRD",
    )


@pytest.mark.parametrize("name", ["verify-lane-0", "product-acceptance"])
def test_codex_candidate_reader_starts_clean_and_never_reuses_prior_outputs(launch, name, monkeypatch):
    runtime, transport, runner = launch
    role = runtime._find_role_by_instance(name)
    monkeypatch.setenv("ZF_EVIDENCE_DIR", str(runtime.project_root))
    assert dispatch(runtime, role, "first")
    assert dispatch(runtime, role, "first")
    assert len(transport.spawned) == 1
    paths = []
    for run in ("first", "retry"):
        if run == "retry":
            assert dispatch(runtime, role, run)
            assert transport.terminated == [name]
            assert len(transport.spawned) == 2
        _, argv, cwd = transport.spawned[-1]
        cwd = cwd or runtime.project_root
        assert argv[0] == "env"
        options = tomllib.loads("\n".join(a for a in argv if a.startswith(("shell_environment_policy.", "allow_login_shell="))))
        assert not options["allow_login_shell"]
        shell = options["shell_environment_policy"]["set"]
        assert shell["AGENT_BROWSER_BIN"] == str(runner)
        assert all(f"{k}={v}" in argv for k, v in shell.items())
        output = Path(shell["ZF_EVIDENCE_DIR"])
        assert output.is_absolute() and not output.is_relative_to(runtime.project_root)
        assert not output.is_relative_to(cwd)
        assert output.stat().st_mode & 0o777 == 0o700
        assert not list(output.iterdir())
        subprocess.run(["/bin/sh", "-ec", 'agent-browser > "$ZF_EVIDENCE_DIR/report"'],
                       env=shell, cwd=cwd, check=True)
        assert (output / "report").read_text() == shell["AGENT_BROWSER_OUT_DIR"]
        paths.append(output)
    assert paths[0] != paths[1] and (paths[0] / "report").is_file()
    assert os.environ["ZF_EVIDENCE_DIR"] == str(runtime.project_root)


def test_rejected_browser_binding_defers_before_provider_launch(launch, monkeypatch):
    runtime, transport, _ = launch

    def reject(*args):
        raise ValueError("reader browser probe failed")

    monkeypatch.setattr(browser_runner, "reader_browser_environment", reject)
    assert not dispatch(runtime, runtime._find_role_by_instance("product-acceptance"), "first")
    assert not transport.spawned
    assert any("reader browser probe failed" in str(e.payload.get("reason"))
               for e in runtime.event_log.read_all() if e.type == "fanout.child.dispatch_deferred")
    assert not list(runtime.project_root.parent.glob("zf-reader-*"))


def test_only_review_roles_receive_output_directory_and_sandbox_guidance(launch, monkeypatch):
    runtime, transport, _ = launch
    monkeypatch.setattr(browser_runner, "reader_browser_environment", lambda *args: [])
    for name, active in (("verify-lane-0", True), ("product-acceptance", True), ("judge-prd", False)):
        role = runtime._find_role_by_instance(name)
        assert dispatch(runtime, role, "first-" + name)
        argv = transport.spawned[-1][1]
        assert any(a.startswith("ZF_EVIDENCE_DIR=") for a in argv) == active
        assert not any(a.startswith(("AGENT_BROWSER_", "PATH=", "allow_login_shell=")) for a in argv)
        for enabled in (False, True):
            policy = SimpleNamespace(runtime=SimpleNamespace(reader_browser=SimpleNamespace(enabled=enabled)))
            lines = fanout_reader_workdir_briefing_lines(
                state_dir=runtime.state_dir, project_root=runtime.project_root, config=policy, role=role,
            )
            text = " ".join(lines)
            assert ("ZF_EVIDENCE_DIR" in text) == active
            assert ("AGENT_BROWSER_BIN" in text) == (enabled and active)
            assert ("--no-sandbox" in text) == active


def test_codex_app_server_applies_browser_settings_only_to_the_selected_thread(launch):
    runtime, transport, runner = launch
    role = runtime._find_role_by_instance("product-acceptance")
    role.transport = "codex-app-server"
    assert dispatch(runtime, role, "first")
    argv = transport.spawned[-1][1]
    argv.insert(1, "UNRELATED=private")
    client = _BridgeFakeClient([], cwd=runtime.project_root, env={}, timeout_s=1)
    bridge = CodexAppServerTransport(
        runtime.state_dir, runtime._role_lifecycle_registry(), project_root=runtime.project_root,
        codex_home=runtime.project_root.parent / "home", client_factory=lambda *args, **kwargs: client,
    )
    bridge.spawn(role, argv, cwd=runtime.project_root)
    options = next(p["config"] for method, p in client.calls if method == "thread/start")
    shell = options["shell_environment_policy"]["set"]
    assert Path(shell["ZF_EVIDENCE_DIR"]).is_dir()
    assert shell["AGENT_BROWSER_BIN"] == str(runner)
    assert shell["AGENT_BROWSER_OUT_DIR"]
    assert shell["PATH"].split(os.pathsep)[0] == str(runner.parent)
    assert not options["allow_login_shell"]
    assert "UNRELATED" not in shell and "ZF_EVIDENCE_DIR" not in client.env


def test_no_reuse_when_a_prior_task_left_a_live_reader_without_a_session_id(launch):
    runtime, transport, _ = launch
    role = runtime._find_role_by_instance("verify-lane-0")
    transport.alive.add(role.instance_id)
    runtime._role_lifecycle_registry().update_instance_meta(role.instance_id, lifecycle_state="active")
    assert dispatch(runtime, role, "candidate")
    assert transport.terminated == [role.instance_id]
    assert len(transport.spawned) == 1
    assert any(a.startswith("ZF_EVIDENCE_DIR=") for a in transport.spawned[0][1])


def test_operator_tempdir_inside_source_cannot_pollute_the_frozen_checkout(launch, monkeypatch):
    runtime, transport, _ = launch
    monkeypatch.setattr(tempfile, "tempdir", str(runtime.project_root))
    assert not dispatch(runtime, runtime._find_role_by_instance("verify-lane-0"), "candidate")
    assert not transport.spawned
    assert not list(runtime.project_root.glob("zf-reader-*"))


def test_product_acceptance_briefing_uses_the_pinned_browser_on_the_first_attempt(launch):
    from zf.runtime.fanout import FanoutContext

    runtime, _, _ = launch
    role = runtime._find_role_by_instance("product-acceptance")
    config = load_config(Path(__file__).resolve().parents[1] / "zf-prd-v5.2.yaml")
    stage = next(stage for stage in config.workflow.stages if stage.id == "prd-post-verify-discovery")
    runtime.config.runtime.reader_browser.enabled = True
    runtime.config.workflow.stages = [stage]
    context = FanoutContext.create(
        stage_id=stage.id, topology="fanout_reader", trace_id="workflow", trigger_event_id="evt-discovery",
        target_ref="candidate/demo", role_instances=[role.instance_id],
    )
    assert dispatch(runtime, role, "discovery")
    text = runtime._write_fanout_briefing(
        role=role, context=context, child_id=role.instance_id, run_id="discovery", aggregate=stage.aggregate,
    ).read_text()
    assert "ZF_EVIDENCE_DIR" in text and "AGENT_BROWSER_BIN" in text
    assert "Never disable the sandbox" in text
    assert os.environ["PATH"] not in text


@pytest.mark.parametrize("name", ["dev-lane-0", "judge-prd", "research_root"])
def test_unbound_live_role_outside_reader_evidence_stays_alive(launch, name):
    runtime, transport, _ = launch
    role = runtime._find_role_by_instance(name)
    transport.alive.add(role.instance_id)
    runtime._role_lifecycle_registry().update_instance_meta(role.instance_id, lifecycle_state="active")
    for attempt in ("dispatch-1", "dispatch-2"):
        ready, rotation = runtime._prepare_reader_fanout_context(
            role=role, task_id="task", trace_id="trace", state="idle",
            provider_session_replaced=False, dispatch_id=attempt,
        )
        assert ready and not rotation
        assert transport.is_alive(role.instance_id) and not transport.terminated


@pytest.mark.parametrize("state", ["busy", "blocked_human", "pending_recycle", "recycling", "respawning"])
def test_unbound_nonidle_evidence_reader_stays_alive(launch, state):
    runtime, transport, _ = launch
    role = runtime._find_role_by_instance("verify-lane-0")
    transport.alive.add(role.instance_id)
    runtime._role_lifecycle_registry().update_instance_meta(role.instance_id, lifecycle_state="active")
    ready, reason = runtime._prepare_reader_fanout_context(
        role=role, task_id="task", trace_id="trace", state=state,
        provider_session_replaced=False, dispatch_id="dispatch-1",
    )
    assert not ready and "worker_state:" + state in reason["defer_reason"]
    assert transport.is_alive(role.instance_id) and not transport.terminated


@pytest.mark.parametrize("name, opted_in, expected", [
    ("dev-lane-0", True, True), ("dev-lane-0", False, False),
    ("research_root", True, False), ("judge-prd", True, False),
])
def test_impl_browser_preflight_is_opt_in_and_not_candidate_evidence(launch, name, opted_in, expected):
    from zf.core.config.browser_recovery import parse_reader_browser

    runtime, transport, runner = launch
    runtime.config.runtime.reader_browser = parse_reader_browser({
        "enabled": True, "approval_ref": "test", "runner_sha256": "1" * 64, "impl_preflight": opted_in,
    })
    role = runtime._find_role_by_instance(name)
    runtime._ensure_role_active(role, task_id="TASK-1", spawn_cwd=runtime.project_root)
    _, argv, _ = transport.spawned[-1]
    browser = [arg for arg in argv if arg.startswith("AGENT_BROWSER_BIN=")]
    assert browser == ([f"AGENT_BROWSER_BIN={runner}"] if expected else [])
    if expected:
        root = Path(next(arg.split("=", 1)[1] for arg in argv if arg.startswith("ZF_EVIDENCE_DIR=")))
        assert root.name.startswith("zf-impl-")
        assert not list(root.iterdir())
        assert not root.is_relative_to(runtime.project_root)
        assert dispatch(runtime, runtime._find_role_by_instance("verify-lane-0"), "candidate")
        other = dict(a.split("=", 1) for a in transport.spawned[-1][1] if "=" in a)
        assert other["AGENT_BROWSER_BIN"] == str(runner)
        assert Path(other["ZF_EVIDENCE_DIR"]) != root
        assert other["AGENT_BROWSER_OUT_DIR"] != str(runner.parent / root.name)
