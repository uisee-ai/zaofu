"""An isolated browser probe can restore a failed Reader, never its verdict."""
from pathlib import Path

import pytest

from tests.test_reader_settled_failure_rebuild import failed_reader
from zf.core.config.loader import _build_runtime
from zf.runtime.run_manager import run_manager_tick


def policy(**extra):
    return dict(enabled=True, approval_ref="owner/approved", commands=["pytest -q tests/test_pulse.py"],
                runner_sha256="a" * 64) | extra


def tick(runtime, **kwargs):
    return run_manager_tick(state_dir=runtime.state_dir, writer=runtime.event_writer,
                            config=runtime.config, project_root=runtime.project_root,
                            auto_execute=True, **kwargs)


def case(tmp_path, **kwargs):
    args = {"failure_class": "verifier_execution_failure",
            "summary": "agent-browser unavailable, missing libatk and exhausted PID limit"} | kwargs
    state, log, transport, runtime, payload, failed, old = failed_reader(tmp_path, **args)
    runtime.config.runtime = _build_runtime({"browser_recovery": policy()})
    return runtime, payload, failed, old


def test_config_and_tick_can_rebuild_only_this_reader(tmp_path, monkeypatch):
    runtime, payload, failed, old = case(tmp_path)
    assert runtime.config.runtime.browser_recovery.enabled
    original = Path(runtime.transport.sent[-1][1])
    original_contents = original.read_bytes()
    from zf.runtime import browser_recovery as recovery

    calls = []
    monkeypatch.setattr(recovery, "probe_browser", lambda *a: calls.append(a) or True)
    monkeypatch.setattr(recovery, "runner_matches", lambda digest: True)
    tick(runtime)
    intents = [e for e in runtime.event_log.read_all() if e.type == "repair.action.requested"]
    assert len(intents) == len(calls) == 1
    assert intents[0].payload["target_operation_id"] == payload["target_operation_id"]
    assert intents[0].payload["source_event_id"] == failed.id
    tick(runtime)
    runtime.run_once(events=intents)
    tick(runtime)
    events = runtime.event_log.read_all()
    sent = [e for e in events if e.type == "fanout.child.dispatched"]
    assert len(sent) == 2 and sent[-1].payload["operation_id"] != old["operation_id"]
    retry = sent[-1].payload
    dispatch = retry["dispatch_id"].removeprefix("run-")
    assert dispatch.endswith("-retry-1")
    assert Path(runtime.transport.sent[-1][1]) == original.with_name(f"{retry['role_instance']}-{dispatch}.md")
    assert original.read_bytes() == original_contents
    assert "AGENT_BROWSER_BIN=" in runtime.transport.sent[-1][2]
    assert len([e for e in events if e.type == "repair.action.requested"]) == 1
    assert not any(e.type == "test.passed" for e in events)
    assert len(calls) == 1


@pytest.mark.parametrize("bad", [
    {"runner_sha256": "bad"}, {"commands": []}, {"commands": [""]}, {"approval_ref": ""},
    {"enabled": "true"}, {"unknown": 1}, {"commands": "echo test"},
])
def test_invalid_browser_policy_is_rejected(bad):
    from zf.core.config.loader import ConfigError
    with pytest.raises(ConfigError):
        _build_runtime({"browser_recovery": policy(**bad)})


@pytest.mark.parametrize("fault", ["disabled", "another_command", "other_failure", "unrelated", "filter",
                                   "paused", "late_decision", "probe_failed", "runner_changed", "live_sibling"])
def test_observation_cannot_grant_a_retry(tmp_path, monkeypatch, fault):
    from zf.runtime import browser_recovery as recovery
    runtime, payload, _, _ = case(tmp_path, pending_sibling=fault == "live_sibling",
        failure_class="reader_execution_failure" if fault == "other_failure" else "verifier_execution_failure",
        summary="missing required input" if fault == "unrelated" else "agent-browser PIDs exhausted")
    cfg = runtime.config.runtime.browser_recovery
    if fault == "disabled":
        cfg.enabled = False
    if fault == "another_command":
        cfg.commands = ["pytest -q tests/test_another.py"]
    if fault == "paused":
        runtime.event_writer.emit("dispatch.paused", payload={"workflow_run_id": payload["workflow_run_id"]})
    calls = []

    def probe(*args):
        calls.append(args)
        if fault == "late_decision":
            runtime.event_writer.emit("human.escalate", actor="run-manager", payload={
                "decision_token": "test-gate", "workflow_run_id": payload["workflow_run_id"],
                "blocking_scope": "run", "question": "wait"})
        return fault != "probe_failed"

    monkeypatch.setattr(recovery, "probe_browser", probe)
    monkeypatch.setattr(recovery, "runner_matches", lambda digest: fault != "runner_changed")
    for _ in range(2):
        tick(runtime, action_filter={"wait"} if fault == "filter" else None)
    assert len(calls) == (1 if fault in {"probe_failed", "late_decision"} else 0)
    assert not [e for e in runtime.event_log.read_all() if e.type == "repair.action.requested"]


def test_approval_is_bound_to_the_pending_incident_and_requires_acknowledgment(tmp_path, monkeypatch):
    from zf.runtime import browser_recovery as recovery, browser_recovery_approval as owner
    from zf.runtime.control_actions import ControlledActionService
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    runtime, payload, failed, old = case(tmp_path)
    runtime.config.runtime.browser_recovery.enabled = False
    writer = runtime.event_writer
    reader = hydrate_sidecar_ref(runtime.state_dir, old["admitted_control_result_ref"]).payload
    escalation = writer.emit("human.escalate", actor="run-manager", payload={
        "decision_token": "local-token", "workflow_run_id": payload["workflow_run_id"],
        "fanout_id": payload["fanout_id"], "candidate_head_commit": reader["target_commit"],
        "failure_class": "verifier_execution_failure", "blocking_scope": "run",
        "mutating_resume_supported": False, "action": "agent-recommendation",
        "suggested_options": ["dismissed"], "question": "Review browser environment",
    })
    service = ControlledActionService(runtime.state_dir, writer, config=runtime.config,
                                      project_root=tmp_path, actor="operator:cli", surface="cli")
    monkeypatch.setattr(owner, "runner_digest", lambda: "a" * 64)
    monkeypatch.setattr(owner, "probe_browser", lambda *args: True)
    monkeypatch.setattr(recovery, "probe_browser", lambda *args: True)
    monkeypatch.setattr(recovery, "runner_matches", lambda digest: True)
    command = recovery.current_frozen_reader_inputs(runtime.state_dir, runtime.event_log.read_all(), reader)[2]
    options = dict(escalation_id=escalation.id, command_id=command["verification_commands"][0]["command_id"])
    result = owner.authorize(service, **options)
    assert list(result["targets"]) == [failed.id]
    for token, preview in (("", result["preview_digest"]), ("local-token", "outdated")):
        with pytest.raises(ValueError, match="approval does not match"):
            owner.authorize(service, token=token, preview_digest=preview, **options)
    owner.authorize(service, token="local-token", preview_digest=result["preview_digest"], **options)
    with pytest.raises(ValueError, match="already authorized"):
        owner.authorize(service, token="local-token", preview_digest=result["preview_digest"], **options)
    tick(runtime)
    assert not any(e.type == "repair.action.requested" for e in runtime.event_log.read_all())
    writer.emit("run.manager.human_decision.applied", actor="run-manager", payload={
        "decision_token": "local-token", "source_escalation_event_id": escalation.id, "decision": "dismissed",
    })
    tick(runtime)
    assert len([e for e in runtime.event_log.read_all() if e.type == "repair.action.requested"]) == 1


def test_rechecks_runner_before_provider_send(tmp_path, monkeypatch):
    from zf.runtime import browser_recovery as recovery

    runtime, *_ = case(tmp_path)
    monkeypatch.setattr(recovery, "probe_browser", lambda *args: True)
    monkeypatch.setattr(recovery, "runner_matches", lambda digest: True)
    tick(runtime)
    request = next(e for e in runtime.event_log.read_all() if e.type == "repair.action.requested")
    monkeypatch.setattr(recovery, "runner_matches", lambda digest: False)
    runtime.run_once(events=[request])
    assert any(e.type == "repair.action.rejected" and e.causation_id == request.id for e in runtime.event_log.read_all())
    assert len(runtime.transport.sent) == 1


def test_dual_session_probe_is_scoped_and_closes_both_on_failure(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from zf.runtime import browser_runner as runner
    calls = []
    monkeypatch.setattr(runner, "runner_matches", lambda digest: True)
    monkeypatch.setattr(runner, "runner_path", lambda: tmp_path / "bin" / "agent-browser")

    def execute(argv, **kwargs):
        assert "SECRET" not in kwargs["env"]
        calls.append(argv)
        return SimpleNamespace(returncode=int(len(calls) == 2), stdout=b"about:blank")

    monkeypatch.setattr(runner.subprocess, "run", execute)
    monkeypatch.setenv("SECRET", "private")
    assert not runner.probe_browser("a" * 64)
    assert [c[3] for c in calls] == ["open", "open", "close", "close"]
    assert calls[0][2] == calls[2][2] != calls[1][2] == calls[3][2]
    with runner.browser_dispatch("reader", "request"):
        assert runner.browser_environment("reader")[0].startswith("AGENT_BROWSER_BIN=")
        assert not runner.browser_environment("other")
    assert not runner.browser_environment("reader")


def test_bundle_digest_covers_every_input_and_rejects_links(tmp_path, monkeypatch):
    import os
    from zf.runtime import browser_runner as runner
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    entry = private / "agent-browser"
    monkeypatch.setattr(runner, "runner_path", lambda: entry)
    for name in ("agent-browser", "agent-browser.native", "image", "chromium-path", "chrome", "seccomp.json"):
        (private / name).write_text("test")
        os.chmod(private / name, 0o700)
    digest = runner.runner_digest()
    assert runner.runner_matches(digest)
    (private / "image").write_text("changed")
    assert not runner.runner_matches(digest)
    (private / "untrusted").symlink_to(entry)
    with pytest.raises(ValueError):
        runner.runner_digest()


def test_only_the_queued_readers_own_proposal_waits_for_a_sibling(tmp_path, monkeypatch):
    from zf.runtime import browser_recovery as recovery

    runtime, payload, _, op = case(tmp_path, pending_sibling=True)
    events = runtime.event_log.read_all()
    result = recovery.hydrate_sidecar_ref(runtime.state_dir, op["admitted_control_result_ref"]).payload
    proposal = {**payload, "proposal_only": True, "candidate_head_commit": result["target_commit"],
                "failure_class": "verifier_execution_failure"}
    monkeypatch.setattr(recovery, "runner_matches", lambda digest: True)
    check = recovery.browser_retry_queued
    assert check(runtime.state_dir, runtime.config, events, proposal)
    for key in ["target_operation_id", "workflow_run_id", "candidate_head_commit", "failure_class", "proposal_only"]:
        assert not check(runtime.state_dir, runtime.config, events, {**proposal, key: "other"})
    runtime.config.runtime.browser_recovery.enabled = False
    assert not check(runtime.state_dir, runtime.config, events, proposal)


def test_interrupted_control_replays_one_existing_probe(tmp_path, monkeypatch):
    from zf.runtime import browser_recovery as recovery
    from zf.runtime.control_actions import ControlledActionService

    runtime, *_ = case(tmp_path)
    calls = []
    monkeypatch.setattr(recovery, "probe_browser", lambda *a: calls.append(a) or True)
    monkeypatch.setattr(recovery, "runner_matches", lambda digest: True)
    with monkeypatch.context() as crash:
        def fail(*args, **kwargs):
            raise RuntimeError("interrupted before control effect")

        crash.setattr(ControlledActionService, "execute", fail)
        with pytest.raises(RuntimeError, match="interrupted before control effect"):
            tick(runtime)
    tick(runtime)
    tick(runtime)
    events = runtime.event_log.read_all()
    assert len(calls) == 1
    assert len([e for e in events if e.type == "repair.action.requested"]) == 1
    assert len([e for e in events if e.type == "control.action.requested" and e.payload.get("browser_probe_id")]) == 1
