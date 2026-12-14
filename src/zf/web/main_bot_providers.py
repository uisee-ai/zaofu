"""Non-interactive availability checks shared by Main Agent entry points."""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Any

from zf.core.config.provider_registry import target_provider_descriptors
from zf.web.projections.operator import _operator_backend_command_status

# Only these adapters implement the bounded board tool and Team approval contracts.
_BOARD = {"codex-headless": "codex", "antigravity-headless": "agy"}


def _login(backend: str) -> str:
    # Never read credentials or run an administrator's command override as a probe.
    if backend != "codex-headless" or any(os.getenv(name) for name in (
        "ZF_KANBAN_AGENT_CODEX_HEADLESS_CMD", "ZF_KANBAN_AGENT_CODEX_CMD", "CODEX_API_KEY", "OPENAI_API_KEY",
    )):
        return "unknown"
    try:
        check = subprocess.run(["codex", "login", "status"], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=2, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    if check.returncode == 0:
        return "authenticated"
    if b"not logged in" in (check.stdout + check.stderr).lower():
        return "login_required"
    return "unknown"


def _capabilities(backend: str) -> dict[str, Any]:
    available, _ = _operator_backend_command_status(backend)
    native = backend in _BOARD and bool(shutil.which(_BOARD[backend]))
    login = _login(backend) if available or native else "unknown"
    reason = "login_required" if login == "login_required" else ""
    chat = reason if available else "missing_cli"
    unsupported = "unsupported_permissions"
    return {"available": not chat, "login": login, "reasons": {
        "chat": chat, "team": chat if backend in _BOARD else unsupported,
        "browser": (reason if native else "missing_cli") if backend in _BOARD else unsupported,
    }}


def providers() -> list[dict[str, Any]]:
    return [{
        "id": d.headless_id, "commands": d.cli_binaries, "protocol": d.kanban_protocol,
        "resume": d.supports_native_resume_kanban, "models": d.supports_model_selection,
        "usage": d.supports_usage_reader_workflow, **_capabilities(d.headless_id),
    } for d in target_provider_descriptors()]


def require_provider(backend: str, surface: str) -> None:
    if not any(d.headless_id == backend for d in target_provider_descriptors()):
        raise ValueError("Unknown provider")
    reason = _capabilities(backend)["reasons"][surface]
    if reason:
        raise ValueError(f"{backend}: {reason}")
