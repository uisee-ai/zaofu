"""Exercise release diagnostics through the operator CLI."""
import json
import subprocess

import pytest

from tests.test_browser_checker_preflight import CHECK, project
from zf.cli import doctor
from zf.cli.main import main
from zf.runtime import browser_container
from zf.web import project_sandbox


@pytest.fixture
def probes(monkeypatch):
    def provider():
        return {"ok": True, "issues": [], "sandbox": {"status": "ok"}}

    monkeypatch.setattr(doctor, "_codex_provider_preflight", provider)
    monkeypatch.setattr(project_sandbox, "probe_project_sandbox", lambda: (True, ""))

    def reject_launch(*args, **kwargs):
        pytest.fail("The doctor must not run project commands")

    monkeypatch.setattr(subprocess, "run", reject_launch)


def check(path, capsys, *options, code):
    assert main(["doctor", "execution", "--path", str(path), "--json", *options]) == code
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is (code == 0)
    return result


def test_failures_are_reported_independently(tmp_path, probes, capsys, monkeypatch):
    path = project(tmp_path, browser=False)
    monkeypatch.setattr(doctor, "_codex_provider_preflight", lambda: {
        "ok": False, "issues": ["Codex sandbox failed"], "sandbox": {"diagnostic": "RTM_NEWADDR"},
    })
    monkeypatch.setattr(project_sandbox, "probe_project_sandbox", lambda: (False, "Missing /usr/bin/bwrap"))
    result = check(path, capsys, "--require-browser", code=1)
    assert "bwrap" in result["project_shell"]["diagnostic"]
    assert "RTM_NEWADDR" in result["provider"]["sandbox"]["diagnostic"]
    assert result["browser"]["status"] == "missing"
    assert any("browser_commands" in message for message in result["issues"])


def test_unconfigured_browser_is_optional_for_backend_projects(tmp_path, probes, capsys):
    result = check(project(tmp_path, browser=False), capsys, code=0)
    assert result["browser"]["status"] == "not_configured"


def test_pinned_browser_probes_only_fixed_code_and_validates_digest(tmp_path, probes, capsys, monkeypatch):
    path = project(tmp_path)
    invoked = []
    monkeypatch.setattr(browser_container, "probe_browser_container",
                        lambda policy: invoked.append(policy.browser_commands))
    result = check(path, capsys, "--require-browser", code=0)
    assert result["browser"]["status"] == "ready"
    assert invoked == [[CHECK]]
    (tmp_path / "qa/screen.cjs").write_text("throw Error()")
    assert check(path, capsys, "--require-browser", code=1)["browser"]["status"] == "blocked"
    assert invoked == [[CHECK]]


def test_missing_config_is_a_structured_failure(tmp_path, probes, capsys):
    assert check(tmp_path / "missing.yaml", capsys, "--require-browser", code=1)["issues"]


def test_project_probe_identifies_missing_executable(monkeypatch):
    import sys
    from pathlib import Path

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "is_file", lambda self: False)
    ok, diagnostic = project_sandbox.probe_project_sandbox()
    assert not ok and "/usr/bin/bwrap" in diagnostic
