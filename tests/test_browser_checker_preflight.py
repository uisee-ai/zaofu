"""Validate protected Playwright entry points before dispatch, without requiring Docker."""
import hashlib
import json
import subprocess

import pytest
import yaml

from zf.cli.main import main
from zf.core.config.loader import load_config
from zf.core.events import ZfEvent
from zf.core.events.log import EventLog
from zf.runtime.browser_checker import validate_browser_checker
from zf.runtime.execution_preflight import environment_blockers
from zf.runtime.workflow_preflight import build_flow_preflight_report

SCRIPT = "qa/screen.cjs"
CHECK = f"node {SCRIPT}"
SAFE = b"""const {chromium} = require('playwright');
chromium.launch({headless:true, "chromiumSandbox": /* required */ true});"""


def project(root, source=SAFE, *, browser=True):
    path = root / "zf.yaml"
    (root / "qa").mkdir()
    (root / SCRIPT).write_bytes(source)
    host = {"enabled": True, "image": "sha256:" + "a" * 64, "approval_ref": "owner",
            "max_executions_per_run": 2, "commands": [CHECK]}
    if browser:
        host.update(browser_commands=[CHECK], protected_files={SCRIPT: hashlib.sha256(source).hexdigest()})
    path.write_text(yaml.safe_dump_all([
        {"apiVersion": "zaofu.dev/v1", "kind": "IssueFlow", "metadata": {"name": "demo"},
         "spec": {"lanes": 1, "backend": "mock", "issueRef": "docs/intake/bug.md"}},
        {"apiVersion": "zaofu.dev/v1", "kind": "ZfConfig", "metadata": {"name": "demo"},
         "spec": {"version": "1.0", "project": {"name": "demo", "state_dir": ".runtime"},
                  "runtime": {"host_verification": host}}},
    ]))
    return path


@pytest.fixture
def no_launch(monkeypatch):
    run = subprocess.run

    def guard(argv, **kwargs):
        assert argv[0] not in ("docker", "node")
        return run(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", guard)


@pytest.mark.parametrize("source,reason", [
    (SAFE + b"const args=['--no-sandbox'];", "--no-sandbox"),
    (SAFE + b'const args=["--disable-setuid-sandbox"];', "--disable-setuid-sandbox"),
    (SAFE + b"chromium.launch({chromiumSandbox:false});", "chromiumSandbox: true"),
    (SAFE + b"chromium.launch({['chromiumSandbox']:false});", "chromiumSandbox: true"),
    (SAFE + b"opts['chromiumSandbox'] = false;", "chromiumSandbox: true"),
    (b"chromium.launch({chromiumSandbox: true && false});", "chromiumSandbox: true"),
    (b"chromium.launch({}); // chromiumSandbox:true", "chromiumSandbox: true"),
    (b"console.log('chromiumSandbox: true');", "chromiumSandbox: true"),
    (b"chromium.launch({chromiumSandbox:'true'});", "chromiumSandbox: true"),
    (b"\xff", "UTF-8"),
])
def test_static_preview_stops_unsafe_checkers_without_execution_preflight(tmp_path, no_launch, source, reason):
    path = project(tmp_path, source)
    result = build_flow_preflight_report(path, flow_kind="issue", allow_missing_env=True)
    assert result["status"] == "STOP"
    assert any(item["kind"] == "execution_environment_browser" and reason in item["message"]
               and not item["safe_auto_fix"] for item in result["blockers"])


@pytest.mark.parametrize("invalid", ["missing", "changed", "directory", "symlink", "parent_symlink", "escaped"])
def test_protected_entry_must_be_a_regular_pinned_file_in_this_checkout(tmp_path, invalid):
    policy = load_config(project(tmp_path)).runtime.host_verification
    command = CHECK
    script = tmp_path / SCRIPT
    if invalid == "changed":
        script.write_bytes(SAFE + b"\n")
    elif invalid == "escaped":
        command = "node ../qa/screen.cjs"
        policy.commands = policy.browser_commands = [command]
        policy.protected_files = {"../qa/screen.cjs": hashlib.sha256(SAFE).hexdigest()}
    elif "symlink" in invalid:
        target = script if invalid == "symlink" else script.parent
        target.symlink_to(target.rename(tmp_path / "other"))
    else:
        script.unlink()
        if invalid == "directory":
            script.mkdir()
    with pytest.raises(ValueError, match="Browser checker|relative-script"):
        validate_browser_checker(policy, tmp_path, command)


def test_browser_check_never_uses_ambient_directory(tmp_path, monkeypatch, no_launch):
    config = load_config(project(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert environment_blockers(config, check_tools=True)[0]["kind"] == "execution_environment_browser"
    assert not environment_blockers(config, project_root=tmp_path)


def test_all_checkers_must_validate_before_the_shared_image_probe(tmp_path, monkeypatch, no_launch):
    config = load_config(project(tmp_path))
    policy = config.runtime.host_verification
    other = "qa/second.js"
    policy.commands.append(f"node {other}")
    policy.browser_commands.append(f"node {other}")
    policy.protected_files[other] = hashlib.sha256(SAFE).hexdigest()
    calls = []
    monkeypatch.setattr("zf.runtime.browser_container.probe_browser_container", calls.append)
    errors = environment_blockers(config, project_root=tmp_path, check_tools=True)
    assert other in errors[0]["message"] and not calls
    (tmp_path / other).write_bytes(SAFE)
    assert not environment_blockers(config, project_root=tmp_path, check_tools=True)
    assert calls == [policy]


def test_cli_submission_rechecks_protected_file_before_probing(tmp_path, capsys, no_launch, monkeypatch):
    config = project(tmp_path)
    source = tmp_path / "bug.md"
    source.write_text("Fix checkout regression\n")
    intake = tmp_path / "docs" / "intake" / "bug.md"
    assert main(["flow", "intake", "--kind", "issue", "--from", str(source),
                 "--request-id", "wf-browser", "--output", str(intake)]) == 0
    capsys.readouterr()
    args = ["flow", "submit", "--config", str(config), "--intake", str(intake),
            "--task-id", "TASK-WF", "--pattern-id", "issue-triage", "--json"]
    monkeypatch.setattr("zf.runtime.browser_container.probe_browser_container", lambda _: pytest.fail("unexpected probe"))
    assert main([*args, "--dry-run"]) == 0
    capsys.readouterr()
    (tmp_path / SCRIPT).write_bytes(SAFE + b"\n")
    assert main([*args, "--apply"]) != 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "STOP"
    assert any("protected_files" in item["message"] for item in result["blockers"])


@pytest.mark.parametrize("browser,ready", [(True, False), (True, True), (False, False)])
def test_web_preview_does_not_probe_and_submit_requires_browser_readiness(
    tmp_path, monkeypatch, no_launch, browser, ready
):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from zf.web.server import create_app

    calls = []

    def probe(policy):
        calls.append(policy.browser_commands)
        if not ready:
            raise ValueError("Chromium sandbox unavailable")

    monkeypatch.setattr("zf.runtime.browser_container.probe_browser_container", probe)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")
    path = project(tmp_path, browser=browser)
    if not browser:
        (tmp_path / SCRIPT).unlink()
    state = tmp_path / ".runtime"
    state.mkdir()
    (state / "kanban.json").write_text("[]\n")
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(type="loop.started", actor="test"))
    app = create_app(state, config=load_config(path), project_root=tmp_path)
    client = TestClient(app, headers={"x-zf-web-token": "test-token"})
    intake = client.post("/api/projects/default/workflow-intake", json={
        "kind": "issue", "request_id": "wf-web", "objective": "fix checkout regression", "backend": "mock",
    }).json()["result"]
    url = "/api/projects/default/workflow-submit"
    body = {"intake_ref": intake["intake_ref"], "task_id": "TASK-WEB", "pattern_id": "issue-triage",
            "allow_missing_env": True}
    preview = client.post(url, json={**body, "apply": False}).json()["result"]
    assert not calls and preview["status"] != "STOP"
    result = client.post(url, json={**body, "apply": True, "request_id": preview["payload"]["request_id"],
                                    "proposal_ref": preview["proposal_ref"],
                                    "proposal_digest": preview["proposal"]["proposal_digest"]})
    assert calls == ([[CHECK]] if browser else [])
    events = {event.type for event in log.read_all()}
    if browser and not ready:
        assert result.status_code == 409
        assert "Chromium sandbox unavailable" in result.text
        assert not events.intersection({"workflow.submit.accepted", "workflow.invoke.requested"})
    else:
        assert result.status_code == 202
        assert {"workflow.submit.accepted", "workflow.invoke.requested"} <= events
