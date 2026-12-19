"""Focused and caller-level verification for P1 guards (AC-06, CD-03, CD-04, CD-10)."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from zf.core.config.browser import BrowserConfig
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.hook_loop_detector import (
    WORKER_LOOP_READONLY_STREAK,
    WORKER_LOOP_REPEATED_TOOL,
    canonical_tool_signature,
    is_readonly_tool_call,
    observe_hook_tool_call,
)
from zf.runtime.live_preflight import DualResourceGate, run_live_preflight
from zf.runtime.recovery_signal_gate import (
    RECOVERY_SIGNAL_RECORDED,
    outer_recovery_mutation_blocked,
    record_recovery_signal,
)
from zf.runtime.tick_services import (
    TickServiceIntervals,
    TickServiceState,
    run_standard_tick_services,
)
from zf.web.browser_runner import IMAGE, run_ui_layout_probe, ui_quality_summary


# --- AC-06: Recovery signal unification gate --------------------------------


def test_recovery_signal_gate_blocks_outer_mutation_on_active_case_and_pause(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")

    # Active RecoveryCase in diagnosing state blocks outer redrive.
    writer.emit(
        "run.manager.autoresearch.requested",
        actor="run-manager",
        payload={"recovery_case_id": "rc-1", "workflow_run_id": "run-1"},
    )
    blocked, reason, detail = outer_recovery_mutation_blocked(
        state_dir, log.read_all(), source="stillness_auditor",
    )
    assert blocked is True
    assert reason == "active_recovery_case"
    assert detail["recovery_case_ids"] == ["rc-1"]

    assert record_recovery_signal(
        writer,
        source="stillness_auditor",
        reason="pending_without_driver",
        blocked_by=reason,
        detail=detail,
        events=log.read_all(),
    ) is True
    # Deduplicated on repeat within same loop session.
    assert record_recovery_signal(
        writer,
        source="stillness_auditor",
        reason="pending_without_driver",
        blocked_by=reason,
        detail=detail,
        events=log.read_all(),
    ) is False
    assert sum(e.type == RECOVERY_SIGNAL_RECORDED for e in log.read_all()) == 1


def test_tick_services_degrades_stillness_auditor_to_signal_when_recovery_case_active(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")
    now = datetime.now(timezone.utc)
    writer.append(ZfEvent(
        id="tm-old",
        type="task_map.ready",
        actor="orchestrator",
        origin="kernel",
        ts=(now - timedelta(minutes=25)).isoformat(),
        payload={"workflow_run_id": "run-race"},
    ))
    writer.append(ZfEvent(
        id="boot-1",
        type="loop.started",
        actor="zf-cli",
        origin="kernel",
        ts=(now - timedelta(minutes=15)).isoformat(),
        payload={},
    ))
    writer.append(ZfEvent(
        id="rc-plan",
        type="run.manager.action.planned",
        actor="run-manager",
        origin="kernel",
        ts=(now - timedelta(minutes=2)).isoformat(),
        payload={"recovery_case_id": "rc-active-1", "workflow_run_id": "run-race"},
    ))
    orch = SimpleNamespace(
        event_log=log,
        event_writer=writer,
        state_dir=state_dir,
        project_root=tmp_path,
        config=SimpleNamespace(project=SimpleNamespace(name="sig-gate")),
    )
    state = TickServiceState(
        last_heartbeat_sweep_at=now.timestamp(),
        last_bug_scan_at=now.timestamp(),
        last_supervisor_inspection_at=now.timestamp(),
        last_spine_projection_at=now.timestamp(),
        last_blackout_check_at=now.timestamp(),
        last_stillness_audit_at=0.0,
    )
    res = run_standard_tick_services(
        orch,
        state=state,
        now=now.timestamp(),
        intervals=TickServiceIntervals(stillness_audit_s=1.0),
    )
    events = log.read_all()
    assert res.stillness_redriven == 0
    assert not any(e.type == "run.stalled" for e in events)
    assert any(
        e.type == RECOVERY_SIGNAL_RECORDED
        and (e.payload or {}).get("source") == "stillness_auditor"
        and (e.payload or {}).get("blocked_by") == "active_recovery_case"
        for e in events
    )


# --- CD-03: Hook repeated tool-call & readonly-streak detector --------------


def test_hook_loop_detector_normalizes_args_and_emits_repeated_and_readonly_signals(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log, default_origin="kernel")

    # Different key order and call_id MUST hash identically.
    _, sig1 = canonical_tool_signature("Read", {"path": "a.py", "offset": 1, "call_id": "c1"})
    _, sig2 = canonical_tool_signature("read", {"offset": 1, "call_id": "c2", "path": "a.py"})
    assert sig1 == sig2
    assert is_readonly_tool_call("Bash", {"command": "git status && ls -la"}) is True
    assert is_readonly_tool_call("Bash", {"command": "echo hi > out.txt"}) is False
    assert is_readonly_tool_call("Edit", {"file_path": "a.py"}) is False

    for idx in range(3):
        result = observe_hook_tool_call(
            state_dir=state_dir,
            event_writer=writer,
            event_type="claude.hook.pre_tool_use",
            actor="dev-1",
            event_payload={
                "tool_name": "Read",
                "tool_input": {"path": "foo.py", "call_id": f"call-{idx}"},
            },
            repeat_threshold=3,
            readonly_threshold=4,
        )
    assert WORKER_LOOP_REPEATED_TOOL in result["signals"]

    # One more different read-only call hits readonly_threshold=4.
    ro_res = observe_hook_tool_call(
        state_dir=state_dir,
        event_writer=writer,
        event_type="claude.hook.pre_tool_use",
        actor="dev-1",
        event_payload={"tool_name": "Grep", "tool_input": {"pattern": "bar"}},
        repeat_threshold=3,
        readonly_threshold=4,
    )
    assert WORKER_LOOP_READONLY_STREAK in ro_res["signals"]

    # Mutating tool resets readonly_streak to 0.
    edit_res = observe_hook_tool_call(
        state_dir=state_dir,
        event_writer=writer,
        event_type="claude.hook.pre_tool_use",
        actor="dev-1",
        event_payload={"tool_name": "Edit", "tool_input": {"file_path": "foo.py"}},
        repeat_threshold=3,
        readonly_threshold=4,
    )
    assert edit_res["readonly_streak"] == 0
    events = log.read_all()
    assert any(e.type == WORKER_LOOP_REPEATED_TOOL for e in events)
    assert any(e.type == WORKER_LOOP_READONLY_STREAK for e in events)
    assert (state_dir / "projections" / "hook_loops.json").is_file()

    # Read-only verifier role suppresses readonly_streak alerts while keeping repeated_tool active.
    for idx in range(4):
        verify_res = observe_hook_tool_call(
            state_dir=state_dir,
            event_writer=writer,
            event_type="claude.hook.pre_tool_use",
            actor="verify-lane-0",
            event_payload={"tool_name": "Read", "tool_input": {"path": f"file-{idx}.py"}},
            repeat_threshold=3,
            readonly_threshold=4,
        )
    assert WORKER_LOOP_READONLY_STREAK not in verify_res["signals"]


# --- CD-04: Deterministic browser UI layout & PAINTED probe -----------------


def test_ui_quality_summary_preserves_unknown_and_flags_deterministic_issues() -> None:
    unknown_summary = ui_quality_summary([
        {
            "uiMetrics": {
                "status": "unknown",
                "failure_stage": "browser_probe",
                "exception_type": "TimeoutError",
                "error": "navigation timeout",
            }
        }
    ])
    assert unknown_summary["status"] == "unknown"
    assert unknown_summary["exception_type"] == "TimeoutError"

    failed_summary = ui_quality_summary([
        {
            "uiMetrics": {
                "status": "ok",
                "painted_ratio": 0.5,
                "issues": ["occluded_text", "broken_images"],
                "metrics": {"occluded_text": 1, "broken_images": 1},
            }
        }
    ])
    assert failed_summary["status"] == "failed"
    assert failed_summary["issues"] == ["broken_images", "occluded_text"]
    assert failed_summary["min_painted_ratio"] == 0.5


def test_browser_ui_layout_probe_real_container_detects_clean_and_occluded_pages() -> None:
    docker = shutil.which("docker")
    if not docker:
        pytest.skip("docker unavailable")
    inspected = subprocess.run(
        [docker, "image", "inspect", IMAGE, "--format", "{{.Id}}"],
        capture_output=True, text=True, check=False, timeout=10,
    )
    if inspected.returncode != 0:
        pytest.skip(f"local browser image {IMAGE} unavailable")

    policy = BrowserConfig(enabled=True, engine="playwright", runtime="container", container_engine="docker")

    clean_html = (
        "<!doctype html><html><body style='margin:16px;font-family:sans-serif'>"
        "<h1>ZaoFu Clean Report</h1><p style='font-size:16px'>All metrics visible.</p>"
        "</body></html>"
    )
    clean_res = run_ui_layout_probe(
        policy,
        {"index.html": base64.b64encode(clean_html.encode()).decode()},
    )
    assert clean_res["summary"]["status"] == "passed", clean_res
    assert clean_res["summary"]["min_painted_ratio"] == 1.0

    # Intentional overlay covering text + broken image must be caught deterministically!
    broken_html = (
        "<!doctype html><html><body style='margin:0'>"
        "<div id='target' style='position:fixed;top:20px;left:20px;width:200px;height:40px;font-size:16px'>Hidden Behind Overlay</div>"
        "<div id='blocker' style='position:fixed;top:0;left:0;width:400px;height:200px;background:#000;z-index:99'>Overlay</div>"
        "<img src='missing.png' width='40' height='40' />"
        "</body></html>"
    )
    broken_res = run_ui_layout_probe(
        policy,
        {"index.html": base64.b64encode(broken_html.encode()).decode()},
    )
    assert broken_res["summary"]["status"] == "failed", broken_res
    assert "occluded_text" in broken_res["summary"]["issues"]
    assert "broken_images" in broken_res["summary"]["issues"]


# --- CD-10: Live preflight & dual-semaphore resource guard ------------------


def test_live_preflight_runs_real_probes_and_dual_resource_gate_isolates_pools(tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parent.parent
    report = run_live_preflight(project_root=repo, check_browser=False)
    assert report["ok"] is True
    assert report["status"] == "passed"
    names = {c["name"] for c in report["checks"]}
    assert {"python_runtime", "git_worktree", "pytest_runner"}.issubset(names)

    gate = DualResourceGate(model_concurrency=3, verify_concurrency=1)
    model_entered = threading.Event()
    release_verify = threading.Event()
    verify_order: list[str] = []

    def _heavy_verify(label: str) -> None:
        with gate.acquire_verify(timeout=5.0):
            verify_order.append(f"start:{label}")
            if label == "v1":
                release_verify.wait(timeout=2.0)
            verify_order.append(f"end:{label}")

    t1 = threading.Thread(target=_heavy_verify, args=("v1",))
    t1.start()
    time.sleep(0.05)
    t2 = threading.Thread(target=_heavy_verify, args=("v2",))
    t2.start()

    # While verify pool is saturated (limit=1), model pool remains immediately acquirable!
    with gate.acquire_model(timeout=1.0):
        model_entered.set()
    assert model_entered.is_set()
    release_verify.set()
    t1.join(timeout=3.0)
    t2.join(timeout=3.0)
    assert verify_order == ["start:v1", "end:v1", "start:v2", "end:v2"]
    snap = gate.snapshot()
    assert snap["peak_verify_limit"] if "peak_verify_limit" in snap else snap["peak_verifies"] == 1
    assert snap["peak_models"] == 1
