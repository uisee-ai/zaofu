"""Local credential selection for native clients. Never consult project-local Codex config."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from zf.core.config.schema import ZfConfig

from zf.integrations.controller import cpa_client


def workspace_credential(client: str) -> tuple[bool, str] | None:
    if (not os.getenv(cpa_client.URL_VARIABLE[client])
            or shutil.which(client) != str(cpa_client.WRAPPER_BIN / client)):
        return None
    if os.getenv("ZF_CPA_MODEL_GUARD") == "1":
        if os.getenv("ZF_CPA_ACCESS_PATH") == "direct":
            return False, "Conflicting Workspace CPA access paths"
        # Guarded inference receives a per-execution grant at admission.
        return True, "Workspace CPA model guard configured"
    try:
        cpa_client.read_key(cpa_client.KEY_FILE)
    except (OSError, ValueError):
        return False, "Workspace CPA inference credential unavailable"
    return True, "Workspace CPA inference credential configured"


def selected_provider(home: Path | None = None) -> tuple[str, dict]:
    home = home or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        raw = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", {}
    name = raw.get("model_provider", "")
    providers = raw.get("model_providers")
    provider = providers.get(name) if isinstance(name, str) and isinstance(providers, dict) else None
    return (name, provider) if isinstance(provider, dict) else ("", {})


def credential_variable(provider: dict) -> str:
    name = provider.get("env_key")
    return name if isinstance(name, str) and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) else ""


def codex_credential(*, execute_command: bool, home: Path | None = None) -> tuple[bool, str] | None:
    name, provider = selected_provider(home)
    if ("auth" in provider or "env_key" in provider) and not _operator_selection(home, (name, provider)):
        return False, "untrusted_provider_home"
    if "env_key" in provider:
        key = credential_variable(provider)
        if not key:
            return False, "invalid_provider_env_key"
        if not os.environ.get(key, "").strip():
            return False, f"missing_env:{key}"
        return True, f"API credential configured via {key}"
    auth = provider.get("auth")
    if not isinstance(auth, dict) or "command" not in auth:
        return None
    command, args = auth["command"], auth.get("args", [])
    if (not isinstance(command, str) or not isinstance(args, list)
            or not all(isinstance(a, str) for a in args) or not shutil.which(command)):
        return False, "credential_command_unavailable"
    if execute_command:
        try:
            result = subprocess.run([command, *args], stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=5, check=False)
        except (OSError, subprocess.SubprocessError):
            return False, "credential_command_unavailable"
        if result.returncode or not result.stdout.strip():
            return False, "credential_command_unavailable"
    return True, f"configured model-provider credentials ({name})"


def operator_homes() -> set[Path]:
    """Only process-level configuration can authorize a new credential source."""
    homes = [Path.home() / ".codex"]
    homes.extend(Path(value) for key in ("CODEX_HOME", "ZF_SERVICE_CODEX_HOME")
                 if (value := os.environ.get(key)))
    return {home.expanduser().resolve() for home in homes}


def _operator_selection(home: Path | None, selection: tuple[str, dict]) -> bool:
    if home is None:
        return True
    homes = operator_homes()
    return home.expanduser().resolve() in homes or any(selected_provider(source) == selection for source in homes)


def tmux_codex_key(argv: list[str]) -> str:
    """Match the selected worker provider to an operator-owned provider definition."""
    if workspace_credential("codex") is not None:
        return ""
    assignments = argv[1:] if argv and argv[0] == "env" else []
    home = None
    for assignment in assignments:
        key, sep, value = assignment.partition("=")
        if not sep:
            break
        if key == "CODEX_HOME":
            home = Path(value)
    selection = selected_provider(home)
    key = credential_variable(selection[1])
    if key and not _operator_selection(home, selection):
        raise ValueError("Worker credential configuration differs from the operator's Codex provider")
    return key


def workflow_codex_homes(config: ZfConfig, state_dir: Path | None, backend: str) -> list[Path | None]:
    from zf.runtime.provider_home_shared import provider_home_from_config, resolve_codex_home

    if backend not in {"codex", "codex-headless"}:
        return [None]
    scope, service_home, _ = provider_home_from_config(config)
    if scope == "service_shared":
        return [service_home or Path(os.getenv("ZF_SERVICE_CODEX_HOME") or Path.home() / ".codex")]
    if state_dir is None or scope == "user_shared" or backend != "codex":
        return [None]
    homes = []
    for role in config.roles:
        if getattr(role, "backend", "") != "codex":
            continue
        if getattr(role, "transport", "tmux") != "tmux":
            homes.append(None)
            continue
        home, _ = resolve_codex_home(state_dir=state_dir, role_instance_id=role.instance_id, scope=scope)
        # SpawnCoordinator seeds a new private worker from the operator's global Home.
        homes.append(home if (home / "config.toml").is_file() else Path.home() / ".codex")
    return list(dict.fromkeys(homes)) or [None]
