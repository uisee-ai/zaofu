"""Carry the configured runtime and native input libraries into tmux workers."""

from contextvars import ContextVar
import os
from pathlib import Path
import shlex

_AGENT_ENV_KEYS = (
    "PYTHONPATH",
    "PATH",
    "VIRTUAL_ENV",
    "ZF_PROJECT_ROOT",
    "ZF_STATE_DIR",
    "ZF_CLI_CMD",
    "FUSE_LIBRARY_PATH",
)


def agent_env_prefix(cwd: Path | None = None) -> str:
    """Carry selected launch env into tmux panes.

    tmux panes inherit the long-lived tmux server environment, not
    reliably the current ``zf start`` process environment. A stale server
    can therefore launch Codex without the project PYTHONPATH; commands
    such as ``zf emit`` then import an older installed ZaoFu. Keep this
    narrow: only runtime resolution variables, never arbitrary secrets.
    """
    workspace_venv = (cwd / ".venv").resolve() if cwd is not None else None
    assignments: list[str] = []
    unset_keys: list[str] = []
    for key in _AGENT_ENV_KEYS:
        value = os.environ.get(key)
        if key == "VIRTUAL_ENV" and value and workspace_venv is not None:
            if Path(value).resolve() != workspace_venv:
                unset_keys.append(key)
                continue
        if value:
            assignments.append(shlex.quote(f"{key}={value}"))
    if not assignments and not unset_keys:
        return ""
    parts = ["/usr/bin/env"]
    for key in unset_keys:
        parts.extend(["-u", key])
    parts.extend(assignments)
    return " ".join(parts)

# A pane creation can run concurrently with another launch on the same server.
pane_credential_key: ContextVar[str] = ContextVar("pane_credential_key", default="")


def credential_pane_command(args: list[str], key: str, value: str) -> str:
    """Pass a pane-local binding through source-file stdin, never tmux argv or history."""
    # tmux parses double-quoted octal bytes literally, including quotes and newlines.
    setting = '"' + "".join(f"\\{b:03o}" for b in os.fsencode(f"{key}={value}")) + '"'
    return f"{args[1]} -e {setting} {shlex.join(args[2:])}\n"
