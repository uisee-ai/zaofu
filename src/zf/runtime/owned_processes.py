"""Environment-tagged orphan process discovery and cleanup (CD-06).

``pidfile`` + ``killpg`` alone can miss escaped grandchild processes that call
``setsid`` or outlive an overwritten pidfile. Every managed sidecar launched by
ZaoFu can inherit a state-dir-scoped non-``ZF_*`` ownership tag so child
processes retain it even when ``repair_process_environment`` strips ``ZF_*``
variables. On teardown, scanning ``/proc/*/environ`` locates and reaps only
processes owned by the exact ``state_dir`` while strictly excluding the caller
and all of its ancestor PIDs.
"""

from __future__ import annotations

import os
import signal
import time
from pathlib import Path
from typing import Any

OWNED_SIDECAR_STATE_DIR_ENV = "ZAOFU_OWNED_SIDECAR_STATE_DIR"
OWNED_PROCESS_TAG_ENV = "ZAOFU_OWNED_PROCESS_TAG"


def owned_process_env(
    state_dir: Path,
    *,
    tag: str = "autoresearch-resident",
) -> dict[str, str]:
    """Return non-``ZF_*`` env markers inherited by owned sidecars and children."""
    resolved = str(Path(state_dir).resolve(strict=False))
    env = {OWNED_SIDECAR_STATE_DIR_ENV: resolved}
    if tag:
        env[OWNED_PROCESS_TAG_ENV] = str(tag)
    return env


def _ancestor_pids(pid: int) -> set[int]:
    """Walk ``/proc/<pid>/stat`` PPID chain so cleanup never signals self/ancestors."""
    ancestors: set[int] = {pid}
    current = pid
    for _ in range(64):
        try:
            raw = Path(f"/proc/{current}/stat").read_text(encoding="utf-8")
            fields = raw.rsplit(") ", 1)[1].split()
            ppid = int(fields[1])
        except (IndexError, OSError, ValueError):
            break
        if ppid <= 1 or ppid in ancestors:
            break
        ancestors.add(ppid)
        current = ppid
    return ancestors


def _process_state(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return raw.rsplit(") ", 1)[1].split()[0]
    except (IndexError, OSError, ValueError):
        return ""


def _read_proc_environ(pid: int) -> dict[str, str]:
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return {}
    out: dict[str, str] = {}
    for entry in raw.split(b"\0"):
        if b"=" not in entry:
            continue
        key_b, val_b = entry.split(b"=", 1)
        try:
            key = key_b.decode("utf-8", errors="ignore")
            val = val_b.decode("utf-8", errors="ignore")
        except Exception:
            continue
        out[key] = val
    return out


def find_owned_pids(
    state_dir: Path,
    *,
    tag: str = "",
    exclude_pids: set[int] | None = None,
) -> list[int]:
    """Return live non-zombie PIDs carrying the exact state_dir ownership tag."""
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return []
    expected_state = str(Path(state_dir).resolve(strict=False))
    protected = _ancestor_pids(os.getpid())
    if exclude_pids:
        protected.update(exclude_pids)

    matched: list[int] = []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid <= 1 or pid in protected:
            continue
        state = _process_state(pid)
        if not state or state == "Z":
            continue
        env = _read_proc_environ(pid)
        if env.get(OWNED_SIDECAR_STATE_DIR_ENV) != expected_state:
            continue
        if tag and env.get(OWNED_PROCESS_TAG_ENV) != tag:
            continue
        matched.append(pid)
    return sorted(matched)


def cleanup_owned_processes(
    state_dir: Path,
    *,
    tag: str = "",
    timeout: float = 5.0,
    exclude_pids: set[int] | None = None,
) -> dict[str, Any]:
    """Reap all live processes owned by ``state_dir`` with SIGTERM -> SIGKILL."""
    matched = find_owned_pids(state_dir, tag=tag, exclude_pids=exclude_pids)
    if not matched:
        return {
            "matched_pids": [],
            "terminated_pids": [],
            "killed_pids": [],
            "remaining_pids": [],
        }

    terminated: list[int] = []
    for pid in matched:
        try:
            os.kill(pid, signal.SIGTERM)
            terminated.append(pid)
        except (OSError, ProcessLookupError):
            pass

    deadline = time.monotonic() + max(timeout, 0.0)
    remaining = matched
    while remaining and time.monotonic() < deadline:
        remaining = [
            pid for pid in remaining
            if _process_state(pid) not in {"", "Z"}
        ]
        if remaining:
            time.sleep(0.05)

    killed: list[int] = []
    for pid in remaining:
        try:
            os.kill(pid, signal.SIGKILL)
            killed.append(pid)
        except (OSError, ProcessLookupError):
            pass

    if killed:
        kill_deadline = time.monotonic() + 2.0
        while time.monotonic() < kill_deadline:
            remaining = [
                pid for pid in remaining
                if _process_state(pid) not in {"", "Z"}
            ]
            if not remaining:
                break
            time.sleep(0.05)
    else:
        remaining = [
            pid for pid in remaining
            if _process_state(pid) not in {"", "Z"}
        ]

    return {
        "matched_pids": matched,
        "terminated_pids": terminated,
        "killed_pids": killed,
        "remaining_pids": remaining,
    }


__all__ = [
    "OWNED_PROCESS_TAG_ENV",
    "OWNED_SIDECAR_STATE_DIR_ENV",
    "cleanup_owned_processes",
    "find_owned_pids",
    "owned_process_env",
]
