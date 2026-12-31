"""Protected browser probes cannot inherit another environment's execution authority."""
from dataclasses import asdict, replace

import pytest

from tests.test_run_admission import _config
from zf.core.config import host_verification as host
from zf.core.config.loader import _build_runtime
from zf.core.config.schema import RuntimeRecoveryAuthorization
from zf.core.events import ZfEvent
from zf.runtime.host_verification_policy import policy_receipt_matches
from zf.runtime.recovery_authorization import current_run_grant, run_grant_fields
from zf.runtime.task_host_manifest import digest

SCRIPT = "qa/check-ui.cjs"
COMMAND = "node " + SCRIPT


def _policy(**changes):
    return dict({
        "enabled": True, "approval_ref": "owner:qa", "image": "sha256:" + "a" * 64,
        "protected_files": {SCRIPT: "b" * 64}, "commands": [COMMAND, "python3 probe.py"],
        "max_executions_per_run": 2,
    }, **changes)


@pytest.mark.parametrize("path", [SCRIPT, "test.mjs", ".qa_1/d-e/f.g.js"])
def test_browser_probe_is_explicit_and_exact(path):
    command = "node " + path
    raw = _policy(commands=[command], browser_commands=[command], protected_files={path: "b" * 64})
    parsed = _build_runtime({"host_verification": raw}).host_verification
    assert parsed.browser_commands == [command]
    assert host.browser_script_path(command) == path
    assert host.host_policy_snapshot(parsed)["browser_commands"] == [command]


@pytest.mark.parametrize("changes", [
    {"browser_commands": None}, {"browser_commands": COMMAND}, {"browser_commands": [None]},
    {"browser_commands": [COMMAND, COMMAND]}, {"browser_commands": ["node qa/other.cjs"]},
    {"enabled": False}, {"network": "host"}, {"protected_files": {}}, {"commands": [COMMAND + " "]},
])
def test_browser_policy_rejects_unbound_commands(changes):
    raw = _policy(browser_commands=[COMMAND])
    with pytest.raises(ValueError, match="browser_commands"):
        host.parse_host_verification({**raw, **changes})


@pytest.mark.parametrize("command", [
    None, "", "node", "node  qa/check.js", "node /qa/check.js", "node ./qa/check.js", "node qa/./probe.js",
    "node qa/../probe.js", "node qa//probe.js", "node qa/probe.js\n", "node qa/probe.ts", "node --eval.js",
    "node -efoo.js", "node qa/probe.js arg", "node a;echo.js", "node qa/$HOME.js", "bash qa/check.js",
])
def test_browser_script_path_rejects_options_shell_and_ambiguous_inputs(command):
    with pytest.raises(ValueError):
        host.browser_script_path(command)


def test_empty_browser_policy_preserves_prior_shape_and_run_authority():
    prior = host.parse_host_verification(_policy())
    legacy = asdict(prior)
    legacy.pop("browser_commands")
    assert prior.browser_commands == []
    assert host.host_policy_snapshot(prior) == legacy
    config = _config()
    config.runtime.run_manager.recovery_authorization = RuntimeRecoveryAuthorization("owner:recovery")
    config.runtime.host_verification = prior
    grant = run_grant_fields(config)
    admitted = ZfEvent(type="run.admission.admitted", origin="kernel", actor="orchestrator",
                       payload={"workflow_run_id": "r", **grant})
    assert current_run_grant(config, [admitted], "r") == (grant["recovery_authorization"], "")
    config.runtime.host_verification = replace(prior, browser_commands=[COMMAND])
    assert current_run_grant(config, [admitted], "r") == (None, "run_recovery_authorization_changed")


@pytest.mark.parametrize("snapshot", [False, True])
def test_browser_policy_does_not_cross_receipt_boundaries(tmp_path, snapshot):
    plain = host.parse_host_verification(_policy())
    browser = host.parse_host_verification(_policy(browser_commands=[COMMAND]))
    for previous, changed in ((plain, browser), (browser, plain)):
        body = host.host_policy_snapshot(previous)
        receipt = {"policy_digest": digest(body)}
        if snapshot:
            receipt["policy_snapshot"] = body
        assert policy_receipt_matches(tmp_path, previous, receipt)
        assert not policy_receipt_matches(tmp_path, changed, receipt)
        assert not policy_receipt_matches(tmp_path, replace(changed, max_executions_per_run=4), receipt)
        if snapshot:
            assert policy_receipt_matches(tmp_path, replace(previous, max_executions_per_run=4), receipt)
            receipt["policy_snapshot"] = host.host_policy_snapshot(changed)
            assert not policy_receipt_matches(tmp_path, changed, receipt)


@pytest.mark.parametrize(("limit", "snapshot", "allowed"), [(100, False, True), (101, False, False), (101, True, True)])
def test_legacy_budget_window_does_not_grant_browser_execution(tmp_path, limit, snapshot, allowed):
    current = host.parse_host_verification(_policy(max_executions_per_run=140))
    old = asdict(replace(current, max_executions_per_run=limit))
    old.pop("browser_commands")
    old.pop("recollect_commands")
    receipt = {"policy_digest": digest(old)}
    if snapshot:
        receipt["policy_snapshot"] = old
    assert policy_receipt_matches(tmp_path, current, receipt) is allowed
    assert not policy_receipt_matches(tmp_path, replace(current, browser_commands=[COMMAND]), receipt)


def test_run_program_freezes_browser_policy_and_rechecks_it_before_execution(monkeypatch):
    from types import SimpleNamespace

    from zf.core.workflow.run_program_schema import RunProgramError, digest as program_digest
    from zf.runtime.workflow_program_host import _authorize
    from zf.runtime.workflow_program_proposal import program_policy

    monkeypatch.setattr("zf.runtime.workflow_program_dispatch.require_approved_program", lambda *args: None)
    catalog = {"operations": {}, "reader_roles": [], "effective_policy_digest": "catalog"}
    config = _config()
    runtime = SimpleNamespace(config=config)
    target = "b" * 40
    spec = {"command": COMMAND, "version": target}
    plain = host.parse_host_verification(_policy())
    browser = replace(plain, browser_commands=[COMMAND])
    for approved, changed in ((plain, browser), (browser, plain)):
        config.runtime.host_verification = approved
        frozen = program_policy(catalog, config)["host_verification"]
        assert frozen == host.host_policy_snapshot(approved)
        step = {"request": {"target_commit": target}, "host_policy_digest": program_digest(frozen)}
        _authorize(runtime, {}, step, spec, approved, "r", [])
        config.runtime.host_verification = changed
        with pytest.raises(RunProgramError, match="frozen policy is not authorized"):
            _authorize(runtime, {}, step, spec, changed, "r", [])
