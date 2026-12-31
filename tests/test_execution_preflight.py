"""Exercise configured environment selection through delivery entry points."""

from types import SimpleNamespace

import pytest
import yaml

from zf.core.config.loader import ConfigError, load_config
from zf.runtime import execution_preflight as checks
from zf.runtime.workflow_preflight import build_flow_preflight_report

IMAGE = "sha256:" + "a" * 64
HTTP = "python3 -m unittest test_history"


def project(tmp_path, **policy):
    path = tmp_path / "zf.yaml"
    path.write_text(yaml.safe_dump_all([
        {"apiVersion": "zaofu.dev/v1", "kind": "IssueFlow", "metadata": {"name": "probe"},
         "spec": {"lanes": 1, "backend": "mock", "issueRef": "issue.md"}},
        {"apiVersion": "zaofu.dev/v1", "kind": "ZfConfig", "metadata": {"name": "probe"},
         "spec": {"version": "1.0", "project": {"name": "probe"}, "runtime": {
             "execution_preflight": policy,
             "host_verification": {"enabled": True, "image": IMAGE, "approval_ref": "test",
                                   "max_executions_per_run": 3, "commands": [HTTP]}}}},
    ]))
    return path


def test_missing_dependency_blocks_before_dispatch(tmp_path):
    path = project(tmp_path, development=["git"], integration=["node-missing-for-qa"])
    report = build_flow_preflight_report(path, flow_kind="issue", allow_missing_env=True)
    assert report["status"] == "STOP"
    assert any(b["kind"] == "execution_environment_integration"
               and "node-missing-for-qa" in b["message"] for b in report["blockers"])
    path = project(tmp_path, development=["git"], integration=["git"])
    assert not checks.environment_blockers(load_config(path))


@pytest.mark.parametrize("invalid", [{"development": ["node -v"]}, {"unknown": []},
    {"verification": ["$(id)"]}, {"container_commands": [HTTP + " && another-check"]}])
def test_executable_names_and_exact_allowlist(tmp_path, invalid):
    with pytest.raises(ConfigError, match="execution_preflight"):
        load_config(project(tmp_path, **invalid))


def test_preview_never_launches_image_and_pre_submit_never_runs_project_code(tmp_path, monkeypatch):
    calls = []
    config = load_config(project(tmp_path, verification=["node"], container_commands=[HTTP]))

    def inspect(argv, **kw):
        assert 0 < kw["timeout"] <= 15
        calls.append(argv)
        return SimpleNamespace(returncode=int("run" in argv))

    monkeypatch.setattr(checks.subprocess, "run", inspect)
    assert not checks.environment_blockers(config)
    assert calls[0][:3] == ["docker", "image", "inspect"]
    assert checks.environment_blockers(config, check_tools=True)[0]["kind"] == "execution_environment_verification"
    probe = calls[-1]
    assert probe[-1] == "node" and IMAGE in probe and "--network=none" in probe
    assert HTTP not in probe and "--mount" not in probe and "--pull=never" in probe


@pytest.mark.parametrize("candidate", [True, False])
def test_route_requires_owned_commands_and_preserves_adjudication(tmp_path, candidate):
    config = load_config(project(tmp_path, container_commands=[HTTP]))
    command = {"command_id": "http", "command": HTTP, "owner": "task_verify"}
    contract = {"verification_commands": [command]}
    payload = {"task_id": "T1"}
    route = checks.reader_execution_route(config, contract, payload, candidate=candidate)
    assert "Container-only checks: http" in " ".join(route)
    assert "verdict=abstained" in " ".join(route)
    assert "Independently evaluate" in " ".join(route)
    command["owner"] = "human"
    assert not checks.reader_execution_route(config, contract, payload, candidate=candidate)
    command.update(owner="task_verify", command=HTTP + " --changed")
    assert not checks.reader_execution_route(config, contract, payload, candidate=candidate)
