"""Projections layer: operator (moved verbatim from web/server.py)."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from zf.core.config.schema import ZfConfig
from zf.runtime.provider_capabilities import provider_capability_for_backend
from zf.web.operator_contract import KANBAN_AGENT_ALLOWED_ACTIONS
import hashlib
import json
import os
import shlex
import shutil
from zf.web.projections.common import _line_count, _read_json_file
from zf.web.projections.summaries import _safe_session_segment, _skills


def _operator_skills_available(
    state_dir: Path,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
) -> dict:
    skills = _skills(state_dir, config=config, project_root=project_root, include_invocations=False)
    pool = skills.get("pool", []) if isinstance(skills, dict) else []
    enabled = skills.get("enabled", []) if isinstance(skills, dict) else []
    warnings = skills.get("warnings", []) if isinstance(skills, dict) else []
    names = {
        str(item.get("name") or "")
        for item in pool
        if isinstance(item, dict) and item.get("name")
    }
    for item in enabled:
        if not isinstance(item, dict):
            continue
        for skill in item.get("skills", []) or []:
            if skill:
                names.add(str(skill))
    return {
        "pool_path": str(skills.get("pool_path") or "") if isinstance(skills, dict) else "",
        "pool_count": len(pool) if isinstance(pool, list) else 0,
        "enabled_role_count": len(enabled) if isinstance(enabled, list) else 0,
        "names": sorted(names),
        "enabled_by_role": [
            {
                "role": str(item.get("role") or ""),
                "role_name": str(item.get("role_name") or ""),
                "backend": str(item.get("backend") or ""),
                "skills": list(item.get("skills", []) or []),
            }
            for item in enabled
            if isinstance(item, dict)
        ],
        "warnings": len(warnings) if isinstance(warnings, list) else 0,
    }


def _operator_task_evidence(state_dir: Path, task_id: str) -> dict:
    safe_task = _safe_session_segment(task_id)
    transcripts = []
    for path in sorted((state_dir / "operator" / "sessions").glob("*/kanban-agent.log")):
        session_key = path.parent.name
        if safe_task not in session_key and task_id not in session_key:
            continue
        transcripts.append({
            "kind": "operator_transcript",
            "path": str(path),
            "exists": path.exists(),
            "bytes": path.stat().st_size if path.exists() else 0,
            "lines": _line_count(path) if path.exists() else 0,
            "truth": "interaction_evidence_only",
        })
    current = _read_json_file(state_dir / "operator" / "kanban-agent.json")
    current_session = {}
    current_context_task_id = ""
    if isinstance(current, dict):
        current_context_task_id = str(current.get("context_task_id") or current.get("task_id") or "")
    if isinstance(current, dict) and current_context_task_id == task_id:
        current_session = {
            "session_id": str(current.get("session_id") or ""),
            "backend": str(current.get("backend") or ""),
            "status": str(current.get("status") or ""),
            "alive": bool(current.get("alive", False)),
            "scope": "project",
            "context_task_id": current_context_task_id,
            "transcript_path": str(current.get("transcript_path") or ""),
        }
    return {
        "transcript_truth": "interaction_evidence_only",
        "current_session": current_session,
        "transcripts": transcripts,
        "transcript_count": len(transcripts),
    }


def _operator_backend_options(*, configured_backend: str = "") -> list[dict[str, Any]]:
    from zf.core.config.provider_registry import target_provider_descriptors

    descriptors = target_provider_descriptors()
    workflow_ids = {d.workflow_id for d in descriptors}
    options: list[dict[str, Any]] = [
        {
            "id": "deterministic",
            "title": "deterministic",
            "available": True,
            "source": "builtin",
            "default": configured_backend not in workflow_ids,
            "capabilities": _operator_backend_capabilities("deterministic"),
        },
    ]
    for desc in descriptors:
        avail, reason = _operator_backend_command_status(desc.workflow_id)
        options.append({
            "id": desc.workflow_id,
            "title": desc.workflow_id,
            "available": avail,
            "reason": reason,
            "source": "cli",
            "default": configured_backend == desc.workflow_id,
            "capabilities": _operator_backend_capabilities(desc.workflow_id),
        })
    for desc in descriptors:
        avail, reason = _operator_backend_command_status(desc.headless_id)
        options.append({
            "id": desc.headless_id,
            "title": f"{desc.family} headless",
            "available": avail,
            "reason": reason,
            "source": "headless",
            "default": configured_backend == desc.headless_id,
            "capabilities": _operator_backend_capabilities(desc.headless_id),
        })
    return options


def _light_operator_agent_surface(*, configured_backend: str = "") -> dict[str, Any]:
    """Return just enough provider truth for the always-available Web chat."""
    from zf.integrations.controller.cpa_client import model_clients
    return {
        "configured_backend": configured_backend,
        "model_clients": model_clients(),
        "backends": _operator_backend_options(configured_backend=configured_backend),
    }


def _operator_backend_capabilities(backend: str) -> dict[str, Any]:
    from zf.core.config.provider_registry import target_headless_backends

    capabilities = provider_capability_for_backend(backend)
    if backend in set(target_headless_backends()):
        capabilities["cancel"] = "agent-session-cancel" in KANBAN_AGENT_ALLOWED_ACTIONS
    return capabilities


def _default_operator_backend(configured_backend: str = "") -> str:
    if configured_backend and _operator_backend_available(configured_backend):
        return configured_backend
    return "deterministic"


def _operator_backend_available(backend: str) -> bool:
    if backend == "deterministic":
        return True
    return _operator_backend_command_available(backend)


def _operator_backend_command_status(backend: str) -> tuple[bool, str]:
    from zf.core.config.provider_registry import get_provider_descriptor, resolve_cli_binary

    if backend == "codex":
        command = os.environ.get("ZF_KANBAN_AGENT_CODEX_CMD", "codex").strip()
    elif backend == "claude-code":
        command = os.environ.get("ZF_KANBAN_AGENT_CLAUDE_CMD", "claude").strip()
    elif backend == "codex-headless":
        command = os.environ.get(
            "ZF_KANBAN_AGENT_CODEX_HEADLESS_CMD",
            os.environ.get("ZF_KANBAN_AGENT_CODEX_CMD", "codex"),
        ).strip()
    elif backend == "claude-headless":
        command = os.environ.get(
            "ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD",
            os.environ.get("ZF_KANBAN_AGENT_CLAUDE_CMD", "claude"),
        ).strip()
    else:
        desc = get_provider_descriptor(backend)
        if desc is None:
            return False, f"unsupported backend {backend!r}"
        resolved = resolve_cli_binary(desc)
        if resolved:
            return True, ""
        binaries = ", ".join(desc.cli_binaries) or desc.workflow_id
        return False, f"missing CLI executable ({binaries})"
    binary = shlex.split(command)[0] if command else ""
    if binary and shutil.which(binary):
        return True, ""
    return False, f"missing CLI executable ({binary or backend})"


def _operator_backend_command_available(backend: str) -> bool:
    available, _ = _operator_backend_command_status(backend)
    return available


def _operator_session_id(
    state_dir: Path,
    *,
    backend: str,
    scope: str,
    task_id: str,
) -> str:
    project = hashlib.sha1(str(Path(state_dir).resolve()).encode("utf-8")).hexdigest()[:12]
    safe_backend = _safe_session_segment(backend or "deterministic")
    return f"kanban-agent:{project}:project:{safe_backend}"


def _operator_action_command(text: str) -> dict | None:
    raw = text.strip()
    if not raw.startswith("/action"):
        return None
    body = raw[len("/action"):].strip()
    if not body:
        return {
            "ok": False,
            "reason": "usage: /action ACTION_NAME {json_payload}",
        }
    try:
        if body.startswith("{"):
            data = json.loads(body)
            if not isinstance(data, dict):
                raise ValueError("action command JSON must be an object")
            action_name = str(data.get("action") or data.get("name") or "")
            if "payload" in data:
                payload = data.get("payload")
            else:
                payload = {key: value for key, value in data.items() if key not in {"action", "name"}}
        else:
            action_name, _, raw_payload = body.partition(" ")
            payload = json.loads(raw_payload) if raw_payload.strip() else {}
        if not action_name:
            raise ValueError("action name is required")
        if not isinstance(payload, dict):
            raise ValueError("action payload must be a JSON object")
    except (json.JSONDecodeError, ValueError) as exc:
        return {"ok": False, "reason": str(exc)}
    return {"ok": True, "action": action_name, "payload": payload}
