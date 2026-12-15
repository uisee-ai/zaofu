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
    # Inventory must never execute a credential helper or a provider command override.
    from zf.runtime.provider_credentials import codex_credential, workspace_credential

    client = {"codex-headless": "codex", "claude-headless": "claude"}.get(backend)
    if not client:
        return "unknown"
    override = os.getenv(f"ZF_KANBAN_AGENT_{client.upper()}_HEADLESS_CMD") or os.getenv(
        f"ZF_KANBAN_AGENT_{client.upper()}_CMD")
    if override and override != client and override != shutil.which(client):
        return "unknown"
    managed = workspace_credential(client)
    if managed is not None:
        return "configured" if managed[0] else "workspace_credential_unavailable"
    if client != "codex":
        return "unknown"
    credential = codex_credential(execute_command=False)
    if credential is not None:
        return "configured" if credential[0] else credential[1]
    if any(os.getenv(key, "").strip() for key in ("CODEX_API_KEY", "OPENAI_API_KEY")):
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
    reason = "" if login in {"authenticated", "configured", "unknown"} else login
    chat = reason if available else "missing_cli"
    unsupported = "unsupported_permissions"
    return {
        "available": not chat, "login": login, "inference": "untested", "tool_execution": "untested",
        "reasons": {
            "chat": chat, "team": chat if backend in _BOARD else unsupported,
            "browser": (reason if native else "missing_cli") if backend in _BOARD else unsupported,
        },
    }


def _inventory(backend: str) -> dict[str, Any]:
    from zf.web.main_bot_text_chat import text_only_reason

    row = _capabilities(backend)
    reason = row["reasons"]["chat"] or text_only_reason(backend)
    row["reasons"]["text_only"] = reason
    row["text_only"] = not reason
    return row


def providers() -> list[dict[str, Any]]:
    return [{
        "id": d.headless_id, "commands": d.cli_binaries, "protocol": d.kanban_protocol,
        "resume": d.supports_native_resume_kanban, "models": d.supports_model_selection,
        "usage": d.supports_usage_reader_workflow, **_inventory(d.headless_id),
    } for d in target_provider_descriptors()]


def require_provider(backend: str, surface: str) -> None:
    if not any(d.headless_id == backend for d in target_provider_descriptors()):
        raise ValueError("Unknown provider")
    row = _inventory(backend) if surface == "text_only" else _capabilities(backend)
    reason = row["reasons"][surface]
    if reason:
        raise ValueError(f"{backend}: {reason}")
