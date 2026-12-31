"""Batch 6 tests: universal dynamic workflow auto-launch & idle auto-exit."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from zf.cli.main import main
from zf.core.config.loader import load_config
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.state.session import SessionStore
from zf.core.task.schema import Task, TaskContract
from zf.core.task.store import TaskStore
from zf.runtime import workflow_runtime_start as runtime
from zf.runtime.runtime_idle_exit import (
    IdleExitController,
    assess_runtime_idle,
    finalize_idle_exit,
    resolve_idle_exit_config,
)
from zf.runtime.workflow_runtime_start import (
    ensure_minimal_runtime_state,
    ensure_project_runtime,
)


def _write_multi_kind_config(root: Path, *, state_dir: str = ".zf") -> Path:
    cfg = root / "zf.yaml"
    cfg.write_text(
        f"""version: "2.0"
project:
  name: batch6-multi-kind
  state_dir: {state_dir}
session:
  tmux_session: zf-b6-test
roles:
  - name: planner
    backend: mock
    role_kind: reader
    transport: tmux
  - name: dev
    backend: mock
    role_kind: writer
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
    prd:
      default_tier: standard
      pattern_id: prd-plan
    refactor:
      default_tier: standard
      pattern_id: refactor-plan
  stages:
    - id: issue-plan
      flow_kind: issue
      topology: fanout_reader
      trigger: workflow.invoke.requested
      roles: [planner]
    - id: prd-plan
      flow_kind: prd
      topology: fanout_reader
      trigger: workflow.invoke.requested
      roles: [planner]
    - id: refactor-plan
      flow_kind: refactor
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


def test_ensure_minimal_runtime_state_bootstraps_and_is_idempotent(tmp_path: Path):
    project = tmp_path / "repo"
    project.mkdir()
    state = project / ".custom-zf"

    first = ensure_minimal_runtime_state(project, state)
    assert (state / "events.jsonl").exists()
    assert (state / "session.yaml").exists()
    assert (state / "kanban.json").exists()
    assert (state / "processes").is_dir()
    assert (state / "logs").is_dir()
    assert "session.yaml" in first["created"]
    assert "kanban.json" in first["created"]

    TaskStore(state / "kanban.json").add(Task(id="KEEP-1", title="Existing", status="done"))
    second = ensure_minimal_runtime_state(project, state)
    assert second["created"] == []
    assert TaskStore(state / "kanban.json").get("KEEP-1") is not None


@pytest.mark.parametrize("propose", [False, True])
def test_auto_issue_never_falls_through_to_prd(tmp_path: Path, monkeypatch, capsys, propose):
    _write_multi_kind_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("zf.cli.workflow_run.workflow_route_catalog", lambda config: {"routes": [
        {"route_id": "delivery:issue:standard", "kind": "issue", "available": False},
        {"route_id": "delivery:prd:standard", "kind": "prd"},
    ]})
    (tmp_path / "bug.md").write_text(
        "---\nschema: issue-candidate.v1\nbug_id: BUG-42\ntitle: Filter regression\n"
        "dedupe_key: filter-42\nrepro_command: pytest\nallowed_paths: [app.py]\n---\nReproduce."
    )
    args = ["workflow", "run", "--from", "bug.md", "--format", "json"]
    assert main(args + (["--propose"] if propose else [])) != 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "workflow_route_unavailable"
    assert result["route_id"] == "delivery:issue:standard"
    assert "prd_ref" not in result
    assert not (tmp_path / ".zf" / "kanban.json").exists()


def test_workflow_run_preview_selects_routes_across_all_demand_kinds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    _write_multi_kind_config(tmp_path)
    monkeypatch.chdir(tmp_path)

    # 1. Plain objective (no PRD file, no prior zf init!) -> auto selects issue route
    rc = main(["workflow", "run", "Fix crash on empty CSV upload", "--format", "json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["status"] == "preview"
    assert out["route_id"] == "delivery:issue:standard"
    assert out["kind"] == "issue"
    assert out["will_initialize_state_dir"] is True
    assert out["will_create_anchor_task"] is True

    # 2. issue-candidate.v1 markdown -> extracts bug_id + issue route
    bug_md = tmp_path / "bug-42.md"
    bug_md.write_text(
        """---
schema: issue-candidate.v1
bug_id: BUG-42
dedupe_key: csv-empty-42
title: Empty CSV upload raises ZeroDivisionError
repro_command: pytest tests/test_csv.py -k empty
allowed_paths:
  - src/csv_loader.py
expected: Returns empty list without raising
---
Details here.
""",
        encoding="utf-8",
    )
    rc = main(["workflow", "run", "--from", str(bug_md), "--format", "json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["task_id"] == "BUG-42"
    assert out["route_id"] == "delivery:issue:standard"
    assert out["kind"] == "issue"

    # 3. Refactor demand via --source-root -> auto selects refactor route
    rc = main([
        "workflow", "run", "Migrate legacy auth module to OAuth2",
        "--source-root", "legacy/auth", "--target-root", "src/auth",
        "--format", "json",
    ])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["route_id"] == "delivery:refactor:standard"
    assert out["kind"] == "refactor"
    assert out["parameters"]["source_root"] == "legacy/auth"
    assert out["parameters"]["target_root"] == "src/auth"

    # 4. General / custom workflow stage via --kind workflow or explicit --route
    rc = main([
        "workflow", "run", "Run security dependency audit",
        "--kind", "workflow", "--format", "json",
    ])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["route_id"] == "general:custom-audit"
    assert out["kind"] == "workflow"

    # 5. PRD markdown file -> selects PRD route
    prd_md = tmp_path / "docs" / "billing-prd.md"
    prd_md.parent.mkdir(parents=True)
    prd_md.write_text("# Billing Export\n- AC-1: export CSV\n", encoding="utf-8")
    rc = main(["workflow", "run", "--from", "docs/billing-prd.md", "--format", "json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["route_id"] == "delivery:prd:standard"
    assert out["kind"] == "prd"
    assert out["acceptance_ids"] == ["AC-1"]


def test_workflow_run_apply_auto_bootstraps_state_and_launches_runtime_for_non_prd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, workflow_runtime_launcher,
):
    from tests.e2e.test_light_dual_entry_mock_e2e import _setup

    # Build a valid light-delivery repo, then DELETE .zf to prove zero-init launch!
    service, _task, _ = _setup(tmp_path, "kanban")
    import shutil
    shutil.rmtree(service.state_dir)
    assert not service.state_dir.exists()

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZF_WORKFLOW_ACTION_TOKEN", "b6-cli-token")

    rc = main([
        "workflow", "run", "Fix null pointer in invoice export",
        "--kind", "auto",
        "--apply",
        "--authorization-token", "b6-cli-token",
        "--format", "json",
    ])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0, out
    assert out["ok"] is True
    assert (service.state_dir / "session.yaml").exists()
    assert (service.state_dir / "kanban.json").exists()
    assert out["runtime_start"]["status"] == "running"
    workflow_runtime_launcher.assert_called_once()


def test_ensure_project_runtime_sets_exit_on_idle_env_and_respects_keep_alive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    root = tmp_path / "proj"
    root.mkdir()
    state = root / ".zf"
    state.mkdir()
    writer = EventWriter(EventLog(state / "events.jsonl"))

    monkeypatch.setattr(runtime, "_ready_owner", Mock(side_effect=[0, 901, 0, 902]))
    monkeypatch.setattr(runtime, "_runtime_owner", lambda _: {})
    monkeypatch.setattr(runtime, "_process_identity", lambda _: "birth-id")
    child = Mock(pid=901, poll=Mock(return_value=None))
    spawn = Mock(return_value=child)
    monkeypatch.setattr(runtime, "subprocess", SimpleNamespace(
        Popen=spawn, DEVNULL=subprocess.DEVNULL, STDOUT=subprocess.STDOUT,
    ))

    res_auto = ensure_project_runtime(project_root=root, state_dir=state, writer=writer)
    assert res_auto["ok"] is True
    assert spawn.call_args.args[0][-1] == "start"
    assert spawn.call_args.kwargs["env"]["ZF_RUNTIME_EXIT_ON_IDLE"] == "1"

    # Reset record so second spawn runs with exit_on_idle=False
    (state / "processes" / "workflow-runtime-start.json").unlink()
    res_keep = ensure_project_runtime(
        project_root=root, state_dir=state, writer=writer, exit_on_idle=False,
    )
    assert res_keep["ok"] is True
    assert spawn.call_args.kwargs["env"]["ZF_RUNTIME_EXIT_ON_IDLE"] == "0"


def test_idle_exit_controller_waits_for_active_runs_then_triggers_after_grace(tmp_path: Path):
    state = tmp_path / ".zf"
    state.mkdir()
    SessionStore(state / "session.yaml").create(project_root=str(tmp_path))
    log = EventLog(state / "events.jsonl")
    writer = EventWriter(log)

    # Active workflow run -> NOT idle
    writer.append(ZfEvent(
        type="workflow.invoke.requested",
        actor="operator:cli",
        task_id="ISSUE-1",
        correlation_id="run-1",
        payload={"workflow_run_id": "run-1"},
    ))
    idle, reason = assess_runtime_idle(state, log.read_all())
    assert idle is False
    assert "active_workflow_runs" in reason

    controller = IdleExitController(
        state_dir=state,
        event_log=log,
        idle_seconds=10.0,
        enabled=True,
        initial_event_count=len(log.read_all()),
    )
    assert controller.check_tick(100.0) is False
    assert controller.check_tick(120.0) is False

    # Terminal event completes the run -> becomes idle after 10s grace
    writer.append(ZfEvent(
        type="run.goal.completed",
        actor="kernel",
        correlation_id="run-1",
        payload={"workflow_run_id": "run-1", "run_id": "run-1"},
    ))
    assert controller.check_tick(125.0) is False  # starts idle timer at 125.0
    assert controller.check_tick(134.9) is False  # 9.9s < 10.0s
    assert controller.check_tick(135.1) is True   # >= 10.0s -> triggers
    assert controller.triggered is True

    # Finalize emits loop.stopped, shuts down transport, updates session state
    transport = Mock()
    ready_file = state / "processes" / "runtime-ready.json"
    ready_file.parent.mkdir(parents=True, exist_ok=True)
    ready_file.write_text("{}\n")
    finalize_idle_exit(
        state_dir=state,
        project_root=tmp_path,
        event_log=log,
        transport=transport,
        idle_seconds=10.0,
    )
    transport.shutdown.assert_called_once()
    assert not ready_file.exists()
    stopped_events = [e for e in log.read_all() if e.type == "loop.stopped"]
    assert stopped_events and stopped_events[-1].payload["reason"] == "idle_exit"
    assert SessionStore(state / "session.yaml").load().runtime_state == "stopped"


def test_resolve_idle_exit_config_precedence(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("ZF_RUNTIME_EXIT_ON_IDLE", raising=False)
    monkeypatch.delenv("ZF_RUNTIME_IDLE_EXIT_SECONDS", raising=False)

    # Manual zf start -> resident by default
    assert resolve_idle_exit_config(SimpleNamespace()) == (False, 30.0)

    # Auto-launched env -> enabled
    monkeypatch.setenv("ZF_RUNTIME_EXIT_ON_IDLE", "1")
    monkeypatch.setenv("ZF_RUNTIME_IDLE_EXIT_SECONDS", "12.5")
    assert resolve_idle_exit_config(SimpleNamespace()) == (True, 12.5)

    # Explicit --no-exit-on-idle wins over env
    assert resolve_idle_exit_config(SimpleNamespace(no_exit_on_idle=True)) == (False, 12.5)


def test_candidate_continuation_action_auto_launches_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workflow_runtime_launcher,
):
    from zf.runtime import candidate_continuation_action as cca

    cfg = _write_multi_kind_config(tmp_path)
    state = tmp_path / ".zf"
    state.mkdir()
    log = EventLog(state / "events.jsonl")
    writer = EventWriter(log)
    source_evt = writer.append(ZfEvent(
        type="workflow.invoke.requested",
        actor="operator",
        correlation_id="run-src",
        payload={"flow_kind": "issue", "kind": "issue"},
    ))
    requested = writer.append(ZfEvent(type="control.action.requested", actor="operator"))
    manifest = {
        "manifest_digest": "a" * 64,
        "source_invoke_event_id": source_evt.id,
        "candidate_reader_stage_ids": ["issue-plan"],
    }
    monkeypatch.setattr(cca, "preview", lambda _svc, **_kw: manifest)
    service = SimpleNamespace(
        state_dir=state,
        project_root=tmp_path,
        config=load_config(cfg),
        writer=writer,
        actor="operator:cli",
    )

    out = cca._execute(
        service,
        requested,
        {"reviewed_digest": "a" * 64, "approval_ref": "approval:cont-1"},
    )
    assert out["status"] == "requested"
    assert out["runtime_start"]["status"] == "running"
    workflow_runtime_launcher.assert_called_once()



@pytest.mark.parametrize("action", [[], ["--propose"], ["--apply"]])
@pytest.mark.parametrize("missing", ["repro_command", "allowed_paths"])
def test_typed_issue_requires_reproduction_and_scope_before_writes(
    tmp_path: Path, monkeypatch, capsys, action, missing,
):
    config = _write_multi_kind_config(tmp_path, state_dir="intake-state")
    state = tmp_path / load_config(config).project.state_dir
    monkeypatch.chdir(tmp_path)
    fields = {"repro_command": "pytest tests/test_filter.py", "allowed_paths": "[src/filter.py]"}
    del fields[missing]
    (tmp_path / "bug.md").write_text(
        "---\nschema: issue-candidate.v1\nbug_id: BUG-7\ntitle: Wrong owner\ndedupe_key: owner-7\n"
        + "".join(f"{key}: {value}\n" for key, value in fields.items()) + "---\nReproduce."
    )
    args = ["workflow", "run", "--from", "bug.md", "--format", "json"]
    assert main(args + action) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "invalid_payload"
    assert missing in result["reason"]
    assert result["route_id"] == "delivery:issue:standard"
    assert not (state / "kanban.json").exists()
    assert not (state / "events.jsonl").exists()
    override = ["--verification", "pytest tests/test_filter.py"] if missing == "repro_command" else ["--scope", "src/filter.py"]
    assert main(args + override) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "preview"
