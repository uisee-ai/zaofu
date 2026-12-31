"""Tests for fast deterministic incident triage in autoresearch loop."""

from __future__ import annotations

import json
from pathlib import Path

from zf.autoresearch.incident_triage import (
    TRIAGE_SCHEMA_VERSION,
    run_fast_incident_triage,
)
from zf.autoresearch.loop_types import LoopConfig
from zf.autoresearch.resident_commands import _command_for_request
from zf.autoresearch.scenarios import resolve_scenario
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.runtime.sidecar_refs import write_sidecar_json


def _seed_incident_state(
    tmp_path: Path,
    *,
    failure_class: str = "worktree_bootstrap_failed",
    archive_event: bool = False,
) -> tuple[Path, dict]:
    state = tmp_path / "source-state"
    state.mkdir()
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(
        id="evt-incident-1",
        type="runtime.worktree.bootstrap_failed",
        actor="zf-cli",
        origin="kernel",
        task_id="TASK-1",
        payload={"failure_class": failure_class, "reason": "uv.lock dirty after sync"},
    ))
    log.close()
    if archive_event:
        (state / "events").mkdir()
        (state / "events.jsonl").rename(state / "events" / "2026-12-19.jsonl")
        fresh = EventLog(state / "events.jsonl")
        fresh.append(ZfEvent(id="evt-heartbeat", type="worker.heartbeat"))
        fresh.close()

    context = write_sidecar_json(
        state,
        "diagnostics/run-manager/req-1/context.json",
        {"failure_class": failure_class, "summary": "worktree bootstrap failed"},
        kind="diagnostic_trace",
        schema_version="context.v1",
        created_by="test",
        required=True,
    )
    read_set = write_sidecar_json(
        state,
        "diagnostics/run-manager/req-1/read_set.json",
        {"refs": ["evt-incident-1"]},
        kind="diagnostic_trace",
        schema_version="read-set.v1",
        created_by="test",
        required=True,
    )
    seed = {
        "diagnostic_request_id": "req-1",
        "source_state_dir": str(state.resolve()),
        "workflow_run_id": "run-1",
        "task_id": "TASK-1",
        "failure_class": failure_class,
        "fingerprint": "fp-bootstrap",
        "source_event_ids": ["evt-incident-1"],
        "context_ref": context,
        "read_set_ref": read_set,
    }
    return state, seed


def test_fast_triage_hydrates_archived_event_and_classifies_structured_fault(tmp_path: Path) -> None:
    state, seed = _seed_incident_state(
        tmp_path,
        failure_class="worktree_bootstrap_failed",
        archive_event=True,
    )
    out = tmp_path / "out"
    before_active = (state / "events.jsonl").read_bytes()

    result = run_fast_incident_triage(
        scenario="incident-reproduction",
        run_id="triage-001",
        cfg=LoopConfig(
            scenarios=["incident-reproduction"],
            parent_state_dir=state,
            output_dir=out,
            seed_text=json.dumps(seed),
            fast_incident_triage=True,
        ),
    )

    assert result["status"] == "passed"
    assert result["tasks_done"] == 1
    assert (state / "events.jsonl").read_bytes() == before_active
    triage = json.loads(Path(result["triage_path"]).read_text(encoding="utf-8"))
    assert triage["schema_version"] == TRIAGE_SCHEMA_VERSION
    assert triage["status"] == "triaged"
    assert triage["classification"] == "structured_runtime_fault"
    assert triage["diagnosis_owner"] == "self_repair_candidate"
    assert "src/zf/runtime/worktree_env.py" in triage["recommended_scope"]
    assert [e["id"] for e in triage["matched_events"]] == ["evt-incident-1"]
    assert Path(result["report_path"]).is_file()


def test_fast_triage_preserves_unknown_failure_class_with_explicit_owner(tmp_path: Path) -> None:
    state, seed = _seed_incident_state(tmp_path, failure_class="novel_mystery_fault")
    result = run_fast_incident_triage(
        scenario="incident-reproduction",
        run_id="triage-unknown",
        cfg=LoopConfig(
            scenarios=["incident-reproduction"],
            parent_state_dir=state,
            output_dir=tmp_path / "out",
            seed_text=json.dumps(seed),
            fast_incident_triage=True,
        ),
    )

    assert result["status"] == "passed"
    triage = json.loads(Path(result["triage_path"]).read_text(encoding="utf-8"))
    assert triage["status"] == "unknown"
    assert triage["classification"] == "unknown"
    assert triage["diagnosis_owner"] == "run_manager_agent"
    assert triage["recommended_scope"] == []


def test_fast_triage_fails_closed_on_tampered_sidecar_digest(tmp_path: Path) -> None:
    state, seed = _seed_incident_state(tmp_path)
    seed["context_ref"] = {**seed["context_ref"], "sha256": "0" * 64}

    result = run_fast_incident_triage(
        scenario="incident-reproduction",
        run_id="triage-tampered",
        cfg=LoopConfig(
            scenarios=["incident-reproduction"],
            parent_state_dir=state,
            output_dir=tmp_path / "out",
            seed_text=json.dumps(seed),
            fast_incident_triage=True,
        ),
    )

    assert result["status"] == "failed"
    assert result["tasks_done"] == 0
    triage = json.loads(Path(result["triage_path"]).read_text(encoding="utf-8"))
    assert triage["status"] == "incomplete"
    assert triage["classification"] == "missing_evidence"
    assert any("hash mismatch" in msg for msg in triage["missing_evidence"])


def test_resident_command_enables_fast_triage_when_structured_context_present(tmp_path: Path) -> None:
    state, seed = _seed_incident_state(tmp_path)
    fast_cmd = _command_for_request(
        {
            "loop_request_id": "req-fast",
            "mode": "debug",
            "context_ref": seed["context_ref"],
        },
        worktree=tmp_path / "wt",
        state_dir=state,
        output_root=tmp_path / "out",
    )
    assert "--fast-incident-triage" in fast_cmd

    full_e2e_cmd = _command_for_request(
        {
            "loop_request_id": "req-e2e",
            "mode": "debug",
            "context_ref": seed["context_ref"],
            "triage_mode": "full_e2e",
        },
        worktree=tmp_path / "wt",
        state_dir=state,
        output_root=tmp_path / "out",
    )
    assert "--fast-incident-triage" not in full_e2e_cmd
    assert resolve_scenario("incident-reproduction").timeout_seconds == 1800


def test_cli_autoresearch_loop_fast_incident_triage_end_to_end(tmp_path: Path) -> None:
    from zf.cli.main import main

    state, seed = _seed_incident_state(tmp_path, failure_class="writer_continuation_blocked")
    out_dir = tmp_path / "cli-out"
    rc = main([
        "autoresearch",
        "loop",
        "--scenarios",
        "incident-reproduction",
        "--worktree",
        str(tmp_path / "wt"),
        "--parent-state-dir",
        str(state),
        "--max-iterations",
        "1",
        "--fix-wait-strategy",
        "none",
        "--no-backlog-on-failure",
        "--output-dir",
        str(out_dir),
        "--seed-text",
        json.dumps(seed),
        "--fast-incident-triage",
    ])
    assert rc == 0
    triage_files = list(out_dir.rglob("triage.json"))
    assert len(triage_files) == 1
    triage = json.loads(triage_files[0].read_text(encoding="utf-8"))
    assert triage["classification"] == "structured_runtime_fault"
    assert triage["diagnosis_owner"] == "self_repair_candidate"
    assert (out_dir / "report.md").is_file()
    assert (out_dir / "journal.jsonl").is_file()

