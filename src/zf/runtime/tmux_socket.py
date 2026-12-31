"""Private per-project tmux socket management, ownership claims, and orphan reaping.

Inspired by production private-server tmux patterns:
- Each configured project runtime runs its own isolated tmux server on an
  explicit Unix domain socket (`tmux -S <socket_path> -f /dev/null`) rather
  than sharing the host user's default tmux server and `~/.tmux.conf`.
- Socket paths are kept well under the 104/108-byte `AF_UNIX` `sun_path`
  limit regardless of how deep the repository path is, while preserving
  `TMUX_TMPDIR` containment when an explicit test/operator directory is set.
- `owner.pid` qualifies ownership with Linux PID namespace and kernel
  `boot_id`, so orphan reaping never kills a server across container/host
  boundaries or PID reuse after reboot.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from zf.core.state.atomic_io import atomic_write_text


IS_LINUX = sys.platform.startswith("linux")
OWNER_PID_FILENAME = "owner.pid"
SOCKET_METADATA_REL = Path("processes") / "tmux-socket.json"
DEFAULT_TMUX_CONFIG_FILE = "/dev/null"

# Conservative byte ceiling safely below macOS (104B) and Linux (108B) sun_path.
_MAX_UNIX_SOCKET_PATH_BYTES = 100
_REAP_KILL_TIMEOUT_SECONDS = 10.0

_TARGET_GONE_MARKERS = (
    "no server running on",
    "can't find session",
    "can't find window",
    "can't find pane",
    "no such file or directory",
    "connection refused",
    "lost server",
)

_TRANSIENT_OS_ERRNOS = frozenset(
    code
    for name in ("EAGAIN", "EWOULDBLOCK", "ENOMEM", "EMFILE", "ENFILE", "EBUSY")
    if (code := getattr(os.errno if hasattr(os, "errno") else __import__("errno"), name, None)) is not None
)


def is_tmux_target_gone(stderr: str) -> bool:
    """Return True when tmux stderr proves the target/server is definitely gone."""
    lowered = str(stderr or "").strip().lower()
    if not lowered:
        return False
    return any(marker in lowered for marker in _TARGET_GONE_MARKERS)


def is_transient_tmux_os_error(exc: OSError) -> bool:
    """Return True for transient host resource errors where liveness is unknown."""
    return exc.errno in _TRANSIENT_OS_ERRNOS


@dataclass(frozen=True)
class OwnerClaim:
    """Process identity qualified by PID namespace and kernel boot ID."""

    pid: int
    pid_ns: str
    boot_id: str | None


def current_pid_namespace() -> str | None:
    if not IS_LINUX:
        return "none"
    try:
        return os.readlink("/proc/self/ns/pid")
    except OSError:
        return None


def current_boot_id() -> str | None:
    try:
        value = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
        return value or None
    except (OSError, UnicodeError):
        return None


def _process_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    if IS_LINUX:
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
            state = stat.rsplit(")", 1)[1].split()[0]
            if state == "Z":
                return False
        except (OSError, IndexError, ValueError):
            pass
    return True


def write_owner_claim(directory: Path, *, pid: int | None = None) -> Path:
    """Write qualified ownership metadata alongside a private tmux socket."""
    directory.mkdir(parents=True, exist_ok=True)
    owner_pid = os.getpid() if pid is None else int(pid)
    lines = [str(owner_pid), f"pid_ns={current_pid_namespace() or ''}"]
    boot_id = current_boot_id()
    if boot_id is not None:
        lines.append(f"boot={boot_id}")
    path = directory / OWNER_PID_FILENAME
    atomic_write_text(path, "\n".join(lines) + "\n")
    return path


def read_owner_claim(directory: Path) -> OwnerClaim | None:
    """Read qualified ownership metadata; return None on missing/unparseable data."""
    path = directory / OWNER_PID_FILENAME
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if not lines:
        return None
    try:
        pid = int(lines[0])
    except ValueError:
        return None
    fields = dict(line.split("=", 1) for line in lines[1:] if "=" in line)
    pid_ns = fields.get("pid_ns") or ""
    if pid <= 0 or not pid_ns:
        return None
    return OwnerClaim(pid=pid, pid_ns=pid_ns, boot_id=fields.get("boot") or None)


def owner_is_gone(
    claim: OwnerClaim,
    *,
    process_alive: Callable[[int], bool] = _process_alive,
) -> bool:
    """Require a confirmed dead process in the same boot and PID namespace."""
    boot_id = current_boot_id()
    if claim.boot_id != boot_id or (IS_LINUX and boot_id is None):
        return False
    pid_ns = current_pid_namespace()
    if pid_ns is None or claim.pid_ns != pid_ns:
        return False
    return not process_alive(claim.pid)


def _fits_unix_socket_limit(path: Path) -> bool:
    return len(os.fsencode(str(path))) <= _MAX_UNIX_SOCKET_PATH_BYTES


def _short_runtime_root(env: dict[str, str]) -> Path:
    xdg = str(env.get("XDG_RUNTIME_DIR") or "").strip()
    if xdg:
        xdg_path = Path(xdg)
        if xdg_path.is_dir() and os.access(xdg_path, os.W_OK | os.X_OK):
            candidate = xdg_path / "zf-tmux"
            if _fits_unix_socket_limit(candidate / ("0" * 12) / "tmux.sock"):
                return candidate
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return Path(tempfile.gettempdir()) / f"zf-tmux-{uid}"


def resolve_private_tmux_socket(
    *,
    project_root: Path,
    state_dir: Path,
    session_name: str,
    socket_mode: str = "private",
    explicit_socket_path: str = "",
    env: dict[str, str] | None = None,
) -> Path | None:
    """Resolve the tmux `-S` socket path for a project session, or None for legacy."""
    effective_env = os.environ if env is None else env
    env_override = str(effective_env.get("ZF_TMUX_SOCKET") or "").strip()
    if env_override:
        return Path(env_override).expanduser().resolve()

    mode = str(socket_mode or "private").strip().lower()
    if mode == "legacy":
        return None

    explicit = str(explicit_socket_path or "").strip()
    if explicit:
        raw = Path(explicit).expanduser()
        return raw.resolve() if raw.is_absolute() else (project_root / raw).resolve()

    key = f"{project_root.resolve()}|{state_dir.resolve()}|{session_name}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]

    # Respect explicit TMUX_TMPDIR isolation boundaries (tests & operators).
    tmux_tmpdir = str(effective_env.get("TMUX_TMPDIR") or "").strip()
    if tmux_tmpdir:
        tmpdir_path = Path(tmux_tmpdir)
        for name in (f"zf-{digest[:8]}.sock", "zf.sock"):
            candidate = tmpdir_path / name
            if _fits_unix_socket_limit(candidate):
                return candidate

    root = _short_runtime_root(dict(effective_env))
    candidate = root / digest / "tmux.sock"
    if _fits_unix_socket_limit(candidate):
        return candidate
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return Path("/tmp") / f"zf-t-{uid}" / f"{digest}.sock"


def resolve_config_tmux_socket(
    config: Any,
    *,
    project_root: Path,
    state_dir: Path,
) -> Path | None:
    """Resolve the private tmux socket path directly from a loaded ZfConfig."""
    session = getattr(config, "session", None)
    return resolve_private_tmux_socket(
        project_root=project_root,
        state_dir=state_dir,
        session_name=str(getattr(session, "tmux_session", "zf") or "zf"),
        socket_mode=str(getattr(session, "tmux_socket_mode", "private") or "private"),
        explicit_socket_path=str(getattr(session, "tmux_socket_path", "") or ""),
    )


def write_tmux_socket_metadata(
    state_dir: Path,
    *,
    socket_path: Path | None,
    session_name: str,
    mode: str,
) -> Path:
    """Persist active tmux socket metadata under `<state_dir>/processes/tmux-socket.json`."""
    payload: dict[str, Any] = {
        "mode": mode,
        "session_name": session_name,
        "socket_path": str(socket_path) if socket_path is not None else "",
        "owner_pid": os.getpid(),
    }
    target = Path(state_dir) / SOCKET_METADATA_REL
    atomic_write_text(target, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return target


def read_tmux_socket_metadata(state_dir: Path) -> dict[str, Any]:
    """Read persisted tmux socket metadata for `state_dir`, or empty dict."""
    target = Path(state_dir) / SOCKET_METADATA_REL
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def reap_orphaned_tmux_server(
    socket_path: Path,
    *,
    env: dict[str, str] | None = None,
    process_alive: Callable[[int], bool] = _process_alive,
) -> bool:
    """Kill and remove one private tmux server if its `owner.pid` claim is dead.

    Conservative by design: missing, unreadable, foreign-namespace, or live
    claims are never touched. If `kill-server` fails without proving the server
    is gone, the socket is preserved so a subsequent sweep can retry.
    """
    socket_path = Path(socket_path)
    socket_dir = socket_path.parent
    claim = read_owner_claim(socket_dir)
    if claim is None or not owner_is_gone(claim, process_alive=process_alive):
        return False

    if socket_path.exists():
        if not shutil.which("tmux"):
            return False
        run_env = dict(os.environ if env is None else env)
        run_env.pop("TMUX", None)
        run_env.pop("TMUX_PANE", None)
        try:
            result = subprocess.run(
                ["tmux", "-S", str(socket_path), "kill-server"],
                capture_output=True,
                text=True,
                timeout=_REAP_KILL_TIMEOUT_SECONDS,
                check=False,
                env=run_env,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        if result.returncode != 0 and socket_path.exists():
            if not is_tmux_target_gone(result.stderr):
                return False

    try:
        socket_path.unlink(missing_ok=True)
    except OSError:
        pass
    try:
        (socket_dir / OWNER_PID_FILENAME).unlink(missing_ok=True)
    except OSError:
        pass
    try:
        effective_env = os.environ if env is None else env
        configured_tmpdir = str(effective_env.get("TMUX_TMPDIR") or "").strip()
        is_tmux_tmpdir = False
        if configured_tmpdir:
            try:
                is_tmux_tmpdir = socket_dir.resolve() == Path(configured_tmpdir).resolve()
            except OSError:
                is_tmux_tmpdir = str(socket_dir) == configured_tmpdir
        if not is_tmux_tmpdir and socket_dir.exists() and not any(socket_dir.iterdir()):
            socket_dir.rmdir()
    except OSError:
        pass
    return True
