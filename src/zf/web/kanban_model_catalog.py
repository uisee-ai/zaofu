"""Discover the Codex models and efforts advertised by the installed provider."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from zf.web.codex_models import read_codex_models
from zf.web.headless_agent import CodexHeadlessBackend, HeadlessThreadStore, _CodexRpcClient


def codex_model_catalog(
    project_root: Path, *, state_dir: Path | None = None, thread_key: str = "", task_id: str = "",
) -> dict[str, Any]:
    backend = CodexHeadlessBackend()
    if not backend.available():
        raise RuntimeError("Codex provider unavailable")
    client = _CodexRpcClient(
        backend.build_args(), cwd=project_root, timeout_s=10, tool_timeout_s=10,
    )
    try:
        client.start()
        client.request("initialize", {
            "clientInfo": {"name": "zaofu-model-catalog", "title": "ZaoFu", "version": "1"},
            "capabilities": {"experimentalApi": True},
        })
        client.notify("initialized")
        defaults: dict[str, Any] = {"model": None, "effort": None, "source": "unknown"}
        try:
            config = client.request("config/read", {"cwd": str(project_root), "includeLayers": False}).get("config") or {}
            if isinstance(config, dict):
                defaults = {"model": _public_value(config.get("model")),
                            "effort": _public_value(config.get("model_reasoning_effort")), "source": "provider_config"}
        except RuntimeError:
            pass
        if state_dir is not None and thread_key:
            thread = HeadlessThreadStore(state_dir=state_dir, project_root=project_root).load(thread_key=thread_key, task_id=task_id)
            providers = thread.get("providers")
            provider = providers.get("codex-headless", {}) if isinstance(providers, dict) else {}
            if isinstance(provider, dict):
                baseline = provider.get("one_turn_model_restore")
                if isinstance(baseline, dict) and baseline.get("model") and baseline.get("thinking_level"):
                    defaults = {"model": _public_value(baseline.get("model")),
                                "effort": _public_value(baseline.get("thinking_level")), "source": "session_baseline"}
                elif provider.get("provider_session_id"):
                    defaults = {"model": None, "effort": None, "source": "unknown"}
                    try:
                        read = client.request("thread/read", {"threadId": str(provider["provider_session_id"]), "includeTurns": False})
                        current = read.get("thread") or {}
                        if isinstance(current, dict):
                            defaults = {"model": _public_value(current.get("model")),
                                        "effort": _public_value(current.get("reasoningEffort")), "source": "provider_session"}
                    except RuntimeError:
                        pass
        rows = read_codex_models(client.request)
    finally:
        client.close()
    return {"backend": "codex-headless", "models": rows, "session_defaults": defaults}


def _public_value(value: Any) -> str | None:
    return value if isinstance(value, str) and 0 < len(value) <= 128 and value.strip() == value else None
