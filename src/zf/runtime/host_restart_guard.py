"""Host-restart safety boundary for Orchestrator startup.

Automated restarts initiated by a host supervisor (systemd, launchd, Docker,
external watchdog) must never impersonate explicit operator intervention.
Only an interactive human ``zf start`` may clear ``blocked_human`` worker
parking or a ``remediation_cascade`` safe-halt ``dispatch.paused`` marker.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

HOST_AUTO_RESTART_ENV = "ZF_HOST_AUTO_RESTART"
HOST_SUPERVISOR_UNIT_ENV = "ZF_HOST_SUPERVISOR_UNIT"

_TRUTHY = frozenset({"1", "true", "yes", "on"})


def is_automated_host_restart(
    *,
    host_restart: bool = False,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Return True when this startup was triggered by host/supervisor restart."""
    if host_restart:
        return True
    env = os.environ if environ is None else environ
    raw_flag = str(env.get(HOST_AUTO_RESTART_ENV, "") or "").strip().lower()
    if raw_flag in _TRUTHY:
        return True
    return bool(str(env.get(HOST_SUPERVISOR_UNIT_ENV, "") or "").strip())


def should_clear_operator_park_on_init(
    *,
    control_plane_only: bool = False,
    host_restart: bool = False,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Return True only for an explicit operator start, never for auto-restart."""
    if control_plane_only:
        return False
    return not is_automated_host_restart(
        host_restart=host_restart,
        environ=environ,
    )


__all__ = [
    "HOST_AUTO_RESTART_ENV",
    "HOST_SUPERVISOR_UNIT_ENV",
    "is_automated_host_restart",
    "should_clear_operator_park_on_init",
]
