"""Tests for PreCompact / SessionStart(compact) continuity hook integration."""

from __future__ import annotations

import io
import json
from pathlib import Path

from zf.cli.hook_recv import run as hook_recv_run
from zf.cli.main import build_parser
from zf.cli.start import _write_claude_hook_settings
from zf.core.events.known_types import KNOWN_EVENT_TYPES
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.task.schema import Task, TaskContract
from zf.core.task.store import TaskStore
from zf.runtime.compaction_continuity import (
    build_postcompact_resume_output,
    build_precompact_hook_output,
    emit_compaction_continuity_output,
)


def _setup_active_task(tmp_path: Path) -> Path:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    store = TaskStore(state_dir / "kanban.json")
    store.add(Task(
        id="T-COMPACT-42",
        title="Refactor config migration CLI",
        assigned_to="dev-1",
        status="in_progress",
        active_dispatch_id="disp-42",
        contract=TaskContract(
            scope=["cfgtool/*.py"],
            verification_tiers=["test", "review"],
        ),
    ))
    proj = state_dir / "projections"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "state-packet.json").write_text(json.dumps({"task_id": "T-COMPACT-42"}), encoding="utf-8")
    (proj / "plan.md").write_text("# Plan\n", encoding="utf-8")
    log = EventLog(state_dir / "events.jsonl")
    EventWriter(log).append(ZfEvent(
        type="task.dispatched",
        actor="orchestrator",
        task_id="T-COMPACT-42",
        payload={"task_id": "T-COMPACT-42", "assignee": "dev-1", "role": "dev-1"},
    ))
    return state_dir


def test_claude_settings_registers_postcompact_session_start(tmp_path: Path) -> None:
    assert "worker.context.postcompact" in KNOWN_EVENT_TYPES
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    _write_claude_hook_settings(state_dir)
    data = json.loads((state_dir / "hooks" / "settings.json").read_text(encoding="utf-8"))
    assert "PreCompact" in data["hooks"]
    assert "SessionStart" in data["hooks"]
    entry = data["hooks"]["SessionStart"][0]
    assert entry["matcher"] == "compact"
    cmd = entry["hooks"][0]["command"]
    assert "--event worker.context.postcompact" in cmd


def test_precompact_and_postcompact_roundtrip_emits_anchors(tmp_path: Path) -> None:
    state_dir = _setup_active_task(tmp_path)

    pre = build_precompact_hook_output(state_dir, actor="dev-1", task_id="T-COMPACT-42")
    assert "T-COMPACT-42" in pre["systemMessage"]
    assert "cfgtool/*.py" in pre["systemMessage"]
    assert Path(pre["checkpoint"]["checkpoint_path"]).is_file()

    post = build_postcompact_resume_output(state_dir, actor="dev-1")
    assert post is not None
    ctx = post["hookSpecificOutput"]["additionalContext"]
    assert ctx.startswith("Active task: T-COMPACT-42\n")
    assert "cfgtool/*.py" in ctx
    assert "test, review" in ctx
    assert "state-packet.json" in ctx

    # Non-compact SessionStart stays silent (does not spam normal startup).
    buf_normal = io.StringIO()
    res_normal = emit_compaction_continuity_output(
        state_dir=state_dir,
        event_type="codex.hook.session_start",
        actor="dev-1",
        raw_payload={"source": "startup"},
        stream=buf_normal,
    )
    assert res_normal is None
    assert buf_normal.getvalue() == ""

    # Compact SessionStart emits valid JSON additionalContext.
    buf_compact = io.StringIO()
    res_compact = emit_compaction_continuity_output(
        state_dir=state_dir,
        event_type="codex.hook.session_start",
        actor="dev-1",
        raw_payload={"source": "compact"},
        stream=buf_compact,
    )
    assert res_compact is not None
    emitted = json.loads(buf_compact.getvalue())
    assert "Active task: T-COMPACT-42" in emitted["hookSpecificOutput"]["additionalContext"]


def test_hook_recv_caller_wires_precompact_and_codex_compact_session_start(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    state_dir = _setup_active_task(tmp_path)
    monkeypatch.setenv("ZF_ROLE_INSTANCE", "dev-1")
    parser = build_parser()

    # 1. PreCompact via hook-recv CLI
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": "s1", "hook_event_name": "PreCompact"})))
    args_pre = parser.parse_args(["hook-recv", "--event", "worker.context.precompact", "--state-dir", str(state_dir)])
    assert hook_recv_run(args_pre) == 0
    pre_out = json.loads(capsys.readouterr().out)
    assert "T-COMPACT-42" in pre_out["systemMessage"]

    # 2. Codex SessionStart(source="compact") via hook-recv CLI
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({
        "session_id": "s1",
        "hook_event_name": "SessionStart",
        "source": "compact",
    })))
    args_post = parser.parse_args([
        "hook-recv", "--event", "codex.hook.session_start", "--backend", "codex", "--state-dir", str(state_dir)
    ])
    assert hook_recv_run(args_post) == 0
    post_out = json.loads(capsys.readouterr().out)
    assert "Active task: T-COMPACT-42" in post_out["hookSpecificOutput"]["additionalContext"]
