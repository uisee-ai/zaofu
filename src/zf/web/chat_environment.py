"""Declare the selected project's dependencies before a chat provider holds its cwd."""

from __future__ import annotations

import logging
from pathlib import Path

from zf.core.config.loader import ConfigError, load_config
from zf.runtime.environment_resources import register_with_recovery, source_resource_paths

_LOG = logging.getLogger(__name__)


def declare_chat_environment(project_root: Path, state_dir: Path) -> None:
    """Use the authorized project's config, never the chat's selected checkout."""
    config_path = project_root / "zf.yaml"
    if not config_path.is_file():
        return
    try:
        config = load_config(config_path)
        if (project_root / config.project.state_dir).resolve() != state_dir.resolve():
            return
        workdirs = config.runtime.workdirs
        if workdirs.enabled:
            register_with_recovery(project_root, source_resource_paths(workdirs), timeout_seconds=1.5)
    except (ConfigError, OSError, ValueError) as exc:
        # A busy environment must not prevent discussion. Startup rechecks the fence.
        _LOG.warning("Cannot declare chat environment for %s: %s", project_root, exc)
