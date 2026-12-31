"""A Reader's very first attempt must use the same verified browser as its peers."""
import os
from types import SimpleNamespace

import pytest

from zf.core.config.loader import ConfigError, _build_runtime
from zf.runtime import browser_runner as runner
from zf.runtime.recovery_authorization import run_grant_fields


def config(**changes):
    policy = dict(enabled=True, approval_ref="qa-approved", runner_sha256="a" * 64)
    policy.update(changes)
    return SimpleNamespace(runtime=_build_runtime({"reader_browser": policy}))


@pytest.mark.parametrize("bad", [
    {"enabled": 1}, {"approval_ref": " "}, {"runner_sha256": "test"},
    {"path": "/unreviewed/agent-browser"}, {"commands": ["anything"]},
])
def test_reader_policy_requires_a_separate_explicit_pin(bad):
    with pytest.raises(ConfigError, match="reader_browser"):
        config(**bad)


def test_disabled_policy_retains_existing_recovery_scope(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "runner_path", lambda: tmp_path / "agent-browser")
    assert not runner.reader_browser_environment("verify", tmp_path, None)
    with runner.browser_dispatch("verify", "incident"):
        assert runner.reader_browser_environment("verify", tmp_path, config(enabled=False)) == runner.browser_environment("verify")
        assert not runner.reader_browser_environment("other", tmp_path, config(enabled=False))


def test_reader_pin_is_bound_to_unattended_recovery():
    from zf.core.config.schema import RuntimeRecoveryAuthorization, ZfConfig
    zf = ZfConfig()
    zf.runtime.run_manager.recovery_authorization = RuntimeRecoveryAuthorization(approval_ref='test')
    grant = run_grant_fields(zf)
    zf.runtime.reader_browser = config().runtime.reader_browser
    assert run_grant_fields(zf) != grant
    zf.runtime.reader_browser.enabled = False
    assert run_grant_fields(zf) == grant


@pytest.mark.parametrize("sandbox", [b"", b"PID namespaces Yes", b"Seccomp-BPF sandbox Yes", b"PID namespaces No\nSeccomp-BPF sandbox Yes"])
def test_failed_sandbox_is_blocking_and_closes_probes(tmp_path, monkeypatch, sandbox):
    calls = browser_probe(tmp_path, monkeypatch, sandbox)
    with pytest.raises(ValueError, match="sandbox"):
        runner.reader_browser_environment("verify", tmp_path / "e", config())
    assert sum(c[3] == "close" for c in calls) == 2


def browser_probe(tmp_path, monkeypatch, sandbox):
    root = tmp_path / "recovery"
    root.mkdir(mode=0o700)
    monkeypatch.setattr(runner, "runner_path", lambda: root / "agent-browser")
    monkeypatch.setattr(runner, "runner_matches", lambda digest: digest == "a" * 64)
    calls = []

    def execute(args, **kwargs):
        assert "ZF_EVIDENCE_DIR" not in kwargs["env"]
        calls.append(args)
        value = sandbox if args[3:5] == ["get", "text"] else b"about:blank"
        return SimpleNamespace(returncode=0, stdout=value)

    monkeypatch.setattr(runner.subprocess, "run", execute)
    return calls


def test_probe_precedes_first_dispatch_and_rechecks_identity(tmp_path, monkeypatch):
    calls = browser_probe(tmp_path, monkeypatch, b"PID namespaces\tYes\nSeccomp-BPF sandbox Yes")
    outputs = set()
    for attempt, role in enumerate(("verify-lane-0", "product-acceptance", "verify-lane-0")):
        env = dict(pair.split("=", 1) for pair in runner.reader_browser_environment(role, tmp_path / str(attempt), config()))
        assert env["AGENT_BROWSER_BIN"] == str(runner.runner_path())
        outputs.add(env["AGENT_BROWSER_OUT_DIR"])
        assert os.stat(env["AGENT_BROWSER_OUT_DIR"]).st_mode & 0o777 == 0o700
    assert len(outputs) == 3
    assert sum(c[3:] == ["open", "chrome://sandbox/"] for c in calls) >= 3
    monkeypatch.setattr(runner, "runner_matches", lambda digest: False)
    with pytest.raises(ValueError, match="sandbox"):
        runner.reader_browser_environment("verify", tmp_path / "bad", config())


def test_impl_preflight_requires_an_enabled_policy_and_changes_the_grant():
    from zf.core.config.schema import RuntimeRecoveryAuthorization, ZfConfig

    for invalid in ({"enabled": False, "impl_preflight": True}, {"impl_preflight": 1}):
        with pytest.raises(ConfigError, match="reader_browser"):
            config(**invalid)
    zf = ZfConfig()
    zf.runtime.run_manager.recovery_authorization = RuntimeRecoveryAuthorization(approval_ref="test")
    zf.runtime.reader_browser = config().runtime.reader_browser
    assert not zf.runtime.reader_browser.impl_preflight
    prior = run_grant_fields(zf)
    zf.runtime.reader_browser = config(impl_preflight=True).runtime.reader_browser
    assert run_grant_fields(zf) != prior


def test_browser_plan_and_retry_use_the_actual_isolated_cli_dialect():
    from zf.runtime.writer_fanout_data import WriterFanoutDataMixin

    def plan(cfg):
        runtime = WriterFanoutDataMixin()
        runtime.config = cfg
        return " ".join(runtime._plan_port_contract_lines(flow_kind="prd"))

    assert "AGENT_BROWSER_BIN" not in plan(config(enabled=False))
    assert "AGENT_BROWSER_BIN" in plan(config())
    assert "impl_self_check" not in plan(config())
    pinned = plan(config(impl_preflight=True))
    assert "exact start and health commands" in pinned
    assert "impl_self_check" in pinned
    assert "--init-script" in pinned and "--no-auto-connect" in pinned
