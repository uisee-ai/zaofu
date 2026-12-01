"""Regression tests for T01 verified audit fixes."""

from __future__ import annotations

import subprocess
import sys
import typing
from pathlib import Path

from zf.core.events.model import ZfEvent
from zf.runtime.fanout_dispatch_liveness import FanoutDispatchLivenessMixin
from zf.runtime.operator_intent import infer_operator_intent
from zf.runtime.supervisor_human_decisions import _human_decision_matches_escalation
from zf.runtime.task_map_evidence import _path_owned
from zf.runtime.terminal_events import event_run_scope
from zf.web.agent_turn_store import AgentTurnStore


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_event_run_scope_falls_back_to_single_known_run_without_name_error() -> None:
    started = ZfEvent(
        type="run.goal.started",
        actor="kernel",
        payload={"workflow_run_id": "run-alpha"},
    )
    unscoped = ZfEvent(type="worker.heartbeat", actor="dev", payload={})

    assert event_run_scope([started], unscoped) == "run-alpha"


def test_type_hints_resolve_without_undefined_names() -> None:
    assert "state_dir" in typing.get_type_hints(
        FanoutDispatchLivenessMixin._reader_dispatch_lost_event_after
    )
    assert "decision_payload" in typing.get_type_hints(
        _human_decision_matches_escalation
    )
    assert "states" in typing.get_type_hints(AgentTurnStore.list_turns)


def test_workflow_resume_apply_imports_cleanly_as_entry_module() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, 'src'); "
            "import zf.runtime.workflow_resume_apply as m; "
            "import zf.runtime.workflow_resume as r; "
            "assert m.apply_workflow_resume is r.apply_workflow_resume",
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr


def test_pricing_catalog_imports_without_httpx_installed() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import builtins, sys; sys.path.insert(0, 'src'); "
            "real_import = builtins.__import__; "
            "builtins.__import__ = lambda n, *a, **k: (_ for _ in ()).throw(ModuleNotFoundError(n)) if n == 'httpx' else real_import(n, *a, **k); "
            "from zf.core.cost.catalog import PricingCatalogStore; "
            "assert PricingCatalogStore is not None",
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr


def test_path_owned_does_not_misparse_dotfiles_traversal_or_single_star() -> None:
    assert _path_owned(".env", "env") is False
    assert _path_owned("env", ".env") is False
    assert _path_owned(".env", ".env") is True
    assert _path_owned("./src/app.py", "src/**") is True
    assert _path_owned("..secret/key.pem", "secret/**") is False
    assert _path_owned("src/foo/bar.py", "src/foo*") is False
    assert _path_owned("src/foobar.py", "src/foo*") is True
    assert _path_owned("src/foo/bar.py", "src/foo/**") is True


def test_operator_intent_does_not_leak_confirmation_or_hijack_diagnose() -> None:
    mixed = infer_operator_intent("帮我从 0 到 1 做一个新产品，顺便诊断为什么卡住")
    assert mixed["intent_type"] == "runtime_diagnose"
    assert mixed["requires_confirmation"] is False

    claude_stuck = infer_operator_intent("claude worker 卡住了，帮我诊断查看状态")
    assert claude_stuck["intent_type"] == "runtime_diagnose"
    assert claude_stuck["risk"] == "medium"
    assert claude_stuck["requires_owner_approval"] is False

    explicit_chat = infer_operator_intent("启动 claude 开发对话")
    assert explicit_chat["intent_type"] == "provider_dev_chat"
    assert explicit_chat["risk"] == "high"

    bare_provider = infer_operator_intent("打开 codex")
    assert bare_provider["intent_type"] == "provider_dev_chat"
