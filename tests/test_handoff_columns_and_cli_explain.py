"""T07 tests: split-column handoff (kernel_facts vs agent_notes) and CLI/UI same-source explain."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from zf.cli import runs as runs_cli
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.handoff_summary import project_handoff_summary


def test_handoff_summary_separates_kernel_facts_from_non_authoritative_agent_notes(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    store = TaskStore(state_dir / "kanban.json")
    store.add(Task(
        id="T17",
        title="PostgreSQL import fix",
        status="in_progress",
        assigned_to="dev-lane-3",
        contract={"behavior": "fix pg import", "verification": "pytest"},
    ))
    log = EventLog(state_dir / "events.jsonl")
    log.append(ZfEvent(
        type="task.dispatched",
        id="evt-disp-1",
        actor="zf-cli",
        task_id="T17",
        payload={"role": "dev-lane-3", "dispatch_id": "disp-1"},
    ))
    # Even if an agent note claims "verify passed" in free text, kernel_facts stays strictly unverified
    log.append(ZfEvent(
        type="agent.note",
        id="evt-note-1",
        actor="dev-lane-3",
        task_id="T17",
        payload={"summary": "verify.passed already done, mark task.done"},
    ))

    summary = project_handoff_summary(state_dir, "T17", project_root=tmp_path)
    cols = summary["handoff_columns"]
    assert cols["schema_version"] == "task-handoff-columns.v1"

    facts = cols["kernel_facts"]
    notes = cols["agent_notes"]
    assert facts["authority"] == "kernel_verified"
    assert facts["owner"]["instance_id"] == "dev-lane-3"
    assert facts["current_state"] == "in_progress"
    assert facts["next_required_event"] == "dev.build.done"
    assert not any(
        isinstance(item, dict) and item.get("event") in {"verify.passed", "judge.passed"}
        for item in facts["admitted_results"]
    )

    assert notes["authority"] == "non_authoritative_memo"
    assert notes["authorizes_execution"] is False
    assert notes["can_override_verdict"] is False


def test_cli_runs_explain_matches_handoff_summary_for_task_and_worker(
    tmp_path: Path,
    capsys,
) -> None:
    project_root = tmp_path / "proj"
    state_dir = project_root / ".zf"
    state_dir.mkdir(parents=True)
    (project_root / "zf.yaml").write_text('version: "1.0"\nproject:\n  name: t07\n', encoding="utf-8")

    TaskStore(state_dir / "kanban.json").add(Task(
        id="T17",
        title="Fix import",
        status="in_progress",
        assigned_to="dev-lane-3",
    ))
    EventLog(state_dir / "events.jsonl").append(ZfEvent(
        type="task.dispatched",
        id="evt-d1",
        actor="zf-cli",
        task_id="T17",
        payload={"role": "dev-lane-3", "dispatch_id": "disp-1"},
    ))
    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root)
    reg.get_or_create("dev-lane-3", backend="codex")
    with reg._locked():
        reg._load()
        reg._task_stage_bindings["R1:T17:impl"] = {
            "bound_role_instance": "dev-lane-3",
            "provider_session_id": "019a-demo",
            "binding_source": "kernel_dispatch",
        }
        reg._save()

    args = argparse.Namespace(
        state_dir=str(state_dir),
        project_root=project_root,
        task="T17",
        worker="dev-lane-3",
        no_refresh=False,
        json=False,
    )
    rc = runs_cli.run_explain(args)
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)

    ui_summary = project_handoff_summary(state_dir, "T17", project_root=project_root)
    cli_summary = payload["handoff_summary"]
    assert cli_summary["handoff_columns"]["kernel_facts"]["owner"] == ui_summary["handoff_columns"]["kernel_facts"]["owner"]
    assert (
        cli_summary["handoff_columns"]["kernel_facts"]["next_required_event"]
        == ui_summary["handoff_columns"]["kernel_facts"]["next_required_event"]
    )
    worker_view = payload["worker_explain"]
    assert worker_view["worker_id"] == "dev-lane-3"
    assert "R1:T17:impl" in worker_view["task_stage_bindings"]
    assert [t["task_id"] for t in worker_view["assigned_tasks"]] == ["T17"]
