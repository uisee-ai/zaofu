"""Batch 7 (P0) tests: saved workflow packages (`workflow.json`) & adaptive `--wait`."""

from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path

import pytest

from zf.cli.main import main
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.workflow.workflow_package import (
    WorkflowPackageError,
    load_workflow_package,
)
from zf.runtime.workflow_run_wait import wait_for_workflow_run


def _write_basic_config(root: Path) -> Path:
    cfg = root / "zf.yaml"
    cfg.write_text(
        """version: "2.0"
project:
  name: batch7-pkg-test
  state_dir: .zf
session:
  tmux_session: zf-b7-pkg
roles:
  - name: planner
    backend: mock
    role_kind: reader
    transport: tmux
  - name: reviewer
    backend: mock
    role_kind: reader
    transport: tmux
workflow:
  dag:
    external_triggers:
      - workflow.invoke.requested
  kind_routes:
    issue:
      default_tier: standard
      pattern_id: issue-plan
  stages:
    - id: issue-plan
      flow_kind: issue
      topology: fanout_reader
      trigger: workflow.invoke.requested
      roles: [planner]
    - id: custom-audit
      topology: fanout_reader
      trigger: workflow.invoke.requested
      roles: [reviewer]
""",
        encoding="utf-8",
    )
    return cfg


def _create_saved_package(root: Path, *, with_program: bool = True) -> Path:
    pkg_dir = root / ".zf-workflows" / "security-audit"
    pkg_dir.mkdir(parents=True)
    manifest = {
        "schema_version": "workflow-package.v1",
        "name": "security-audit",
        "description": "Audit target module for security issues",
        "kind": "workflow",
        "objective": "Audit {target} (depth={depth})",
        "args_schema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "minLength": 1},
                "depth": {"type": "integer"},
                "mode": {"type": "string", "enum": ["fast", "deep"]},
            },
            "required": ["target"],
            "additionalProperties": False,
        },
        "defaults": {"depth": 2, "mode": "fast"},
        "verification": "pytest -q",
        "scope": ["src/**"],
    }
    if with_program:
        manifest["entry"] = "program.py"
        (pkg_dir / "program.py").write_text(
            """async def main(run, request):
    reviewer = run.session("agent.read", task="Security reviewer.")
    run.phase("Scan")
    findings = await reviewer(
        step="scan",
        task="Scan target module",
        inputs=[request["target"]],
        schema={
            "type": "object",
            "properties": {
                "issues": {
                    "type": "array",
                    "items": {"type": "object", "properties": {"id": {"type": "string"}}},
                    "maxItems": 8,
                }
            },
        },
    )
    run.phase("Recheck")
    recheck = await reviewer(
        step="recheck",
        task="Summarize confirmed findings",
        inputs=[findings],
        schema={"type": "object", "properties": {"summary": {"type": "string"}}},
    )
    run.phase("Verify")
    verdict = await run.agent(
        "agent.verify",
        step="verify",
        task="Independently verify security findings",
        inputs=[recheck],
        schema={"type": "object", "properties": {"verdict": {"type": "string"}}},
    )
    return {"report": recheck, "verdict": verdict}
""",
            encoding="utf-8",
        )
    (pkg_dir / "workflow.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return pkg_dir


def test_load_workflow_package_validates_args_and_compiles_program_without_exec(tmp_path: Path):
    _create_saved_package(tmp_path, with_program=True)

    loaded = load_workflow_package(
        "security-audit",
        project_root=tmp_path,
        raw_args={"target": "src/zf/runtime"},
    )
    assert loaded.name == "security-audit"
    assert loaded.objective == "Audit src/zf/runtime (depth=2)"
    assert loaded.args == {"target": "src/zf/runtime", "depth": 2, "mode": "fast"}
    assert loaded.compiled_program is not None
    assert loaded.compiled_program["phases"] == ["Scan", "Recheck", "Verify"]
    assert [s["step"] for s in loaded.compiled_program["steps"]] == ["scan", "recheck", "verify"]

    # Missing required arg -> rejected
    with pytest.raises(WorkflowPackageError, match="args.target: required"):
        load_workflow_package("security-audit", project_root=tmp_path, raw_args={})

    # Invalid enum -> rejected
    with pytest.raises(WorkflowPackageError, match="args.mode"):
        load_workflow_package(
            "security-audit",
            project_root=tmp_path,
            raw_args={"target": "src", "mode": "turbo"},
        )

    # Unexpected extra arg -> rejected
    with pytest.raises(WorkflowPackageError, match="args.bogus: unexpected"):
        load_workflow_package(
            "security-audit",
            project_root=tmp_path,
            raw_args={"target": "src", "bogus": True},
        )

    # Path traversal outside project root -> rejected
    outside = tmp_path.parent / "escaped-pkg"
    outside.mkdir(exist_ok=True)
    with pytest.raises(WorkflowPackageError, match="inside project root"):
        load_workflow_package(str(outside), project_root=tmp_path, raw_args={})

    # Malicious side-effect Python inside program.py is rejected statically (never exec'd)
    bad_dir = tmp_path / ".zf-workflows" / "bad-exec"
    bad_dir.mkdir(parents=True)
    marker = tmp_path / "should-not-exist"
    (bad_dir / "program.py").write_text(
        f"import os\nopen({str(marker)!r}, 'w').write('pwned')\n"
        "async def main(run, request):\n    return {}\n",
        encoding="utf-8",
    )
    (bad_dir / "workflow.json").write_text(
        json.dumps({"name": "bad-exec", "entry": "program.py"}),
        encoding="utf-8",
    )
    with pytest.raises(WorkflowPackageError, match="invalid workflow program"):
        load_workflow_package("bad-exec", project_root=tmp_path)
    assert not marker.exists()


def test_cli_workflow_run_preview_with_saved_package_and_at_args_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys,
):
    _write_basic_config(tmp_path)
    _create_saved_package(tmp_path, with_program=True)
    args_file = tmp_path / "inputs.json"
    args_file.write_text(json.dumps({"target": "src/zf/cli", "depth": 4}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    rc = main([
        "workflow", "run",
        "--workflow", "security-audit",
        "--args", f"@{args_file.name}",
        "--format", "json",
    ])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["status"] == "preview"
    assert out["objective"] == "Audit src/zf/cli (depth=4)"
    assert out["route_id"] == "general:custom-audit"
    assert out["workflow_package"]["name"] == "security-audit"
    assert out["workflow_package"]["compiled_program"]["phases"] == ["Scan", "Recheck", "Verify"]
    assert out["workflow_package"]["compiled_program"]["steps"] == ["scan", "recheck", "verify"]


def test_wait_for_workflow_run_sync_completion_phases_and_async_timeout(tmp_path: Path):
    state = tmp_path / ".zf"
    state.mkdir()
    log = EventLog(state / "events.jsonl")
    writer = EventWriter(log)

    # 1. Timeout case -> returns status="running", timed_out=True cleanly
    writer.append(ZfEvent(
        type="workflow.program.step.ready",
        actor="wrc",
        correlation_id="run-slow",
        payload={"workflow_run_id": "run-slow", "program_phase": "Scan"},
    ))
    timed_out = wait_for_workflow_run(
        state_dir=state,
        workflow_run_id="run-slow",
        timeout_seconds=0.1,
    )
    assert timed_out["status"] == "running"
    assert timed_out["timed_out"] is True
    assert timed_out["phases"] == ["Scan"]
    assert timed_out["latest_event_type"] == "workflow.program.step.ready"

    # 2. Async completion arriving within wait budget -> returns synchronously with phases & digest
    def _finish_soon() -> None:
        time.sleep(0.15)
        w = EventWriter(EventLog(state / "events.jsonl"))
        w.append(ZfEvent(
            type="workflow.program.step.ready",
            actor="wrc",
            correlation_id="run-fast",
            payload={"workflow_run_id": "run-fast", "program_phase": "Discover"},
        ))
        w.append(ZfEvent(
            type="workflow.program.step.ready",
            actor="wrc",
            correlation_id="run-fast",
            payload={"workflow_run_id": "run-fast", "program_phase": "Verify"},
        ))
        w.append(ZfEvent(
            type="workflow.program.returned",
            actor="wrc",
            correlation_id="run-fast",
            payload={"workflow_run_id": "run-fast", "return_digest": "deadbeef"},
        ))

    worker = threading.Thread(target=_finish_soon, daemon=True)
    worker.start()
    completed = wait_for_workflow_run(
        state_dir=state,
        workflow_run_id="run-fast",
        timeout_seconds=3.0,
    )
    worker.join(timeout=2.0)
    assert completed["status"] == "completed"
    assert completed["timed_out"] is False
    assert completed["terminal_event_type"] == "workflow.program.returned"
    assert completed["phases"] == ["Discover", "Verify"]
    assert completed["return_digest"] == "deadbeef"

    # 3. Blocked terminal event -> status="blocked"
    writer.append(ZfEvent(
        type="run.goal.blocked",
        actor="kernel",
        correlation_id="run-blocked",
        payload={"workflow_run_id": "run-blocked", "reason": "gate rejected"},
    ))
    blocked = wait_for_workflow_run(
        state_dir=state,
        workflow_run_id="run-blocked",
        timeout_seconds=1.0,
    )
    assert blocked["status"] == "blocked"
    assert blocked["reason"] == "gate rejected"


def test_cli_workflow_run_apply_with_package_and_wait_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, workflow_runtime_launcher,
):
    from tests.e2e.test_light_dual_entry_mock_e2e import _setup

    service, _task, _ = _setup(tmp_path, "kanban")
    shutil.rmtree(service.state_dir)

    pkg_dir = tmp_path / ".zf-workflows" / "quick-fix"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "workflow.json").write_text(
        json.dumps({
            "name": "quick-fix",
            "kind": "issue",
            "objective": "Fix {bug} in {module}",
            "args_schema": {
                "type": "object",
                "properties": {"bug": {"type": "string"}, "module": {"type": "string"}},
                "required": ["bug", "module"],
            },
            "verification": "python -m pytest -q",
            "scope": ["src/**", "tests/**"],
        }),
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZF_WORKFLOW_ACTION_TOKEN", "b7-tok")

    rc = main([
        "workflow", "run",
        "--workflow", "quick-fix",
        "--args", '{"bug": "empty row crash", "module": "invoice"}',
        "--apply",
        "--wait", "0",
        "--authorization-token", "b7-tok",
        "--format", "json",
    ])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0, out
    assert out["ok"] is True
    assert out["workflow_package"]["name"] == "quick-fix"
    assert out["wait_result"]["status"] == "running"
    assert out["wait_result"]["timed_out"] is True
    workflow_runtime_launcher.assert_called_once()
