"""Hardened setup execution, process-tree termination, CoW copy, and trust gate."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from zf.core.state.atomic_io import atomic_write_text

MAX_SETUP_LOG_BYTES = 64 * 1024
_TRUNCATION_MARKER = "\n...<output truncated in the middle>...\n"
_CONDA_ACTIVATION_KEYS = frozenset({
    "CONDA_SHLVL",
    "CONDA_PREFIX",
    "CONDA_DEFAULT_ENV",
    "CONDA_PROMPT_MODIFIER",
})
_CONDA_STACK_RE = re.compile(r"^(?:CONDA_PREFIX|CONDA_STACKED)_\d+$")
_KNOWN_REBUILDABLE_SHELL_ENTRIES = frozenset({
    ".venv",
    "node_modules",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "__pycache__",
})


def collapse_carriage_returns(text: str) -> str:
    """Resolve terminal progress-bar carriage returns line by line."""
    if "\r" not in text:
        return text
    out_lines: list[str] = []
    for raw_line in text.split("\n"):
        if "\r" not in raw_line:
            out_lines.append(raw_line)
            continue
        segments = raw_line.split("\r")
        resolved = ""
        for segment in segments:
            if segment:
                resolved = segment
        out_lines.append(resolved)
    return "\n".join(out_lines)


class MiddleTruncationLog:
    """Retain both head and tail bytes up to max_bytes, eliding only the middle."""

    def __init__(self, max_bytes: int = MAX_SETUP_LOG_BYTES) -> None:
        self.max_bytes = max(256, int(max_bytes))
        self.total_bytes = 0
        self._head = bytearray()
        self._tail = bytearray()
        self.truncated = False
        marker_len = len(_TRUNCATION_MARKER.encode("utf-8"))
        avail = max(64, self.max_bytes - marker_len)
        self._head_budget = avail // 2
        self._tail_budget = avail - self._head_budget

    def append(self, chunk: str) -> None:
        if not chunk:
            return
        raw = chunk.encode("utf-8", errors="replace")
        self.total_bytes += len(raw)
        if not self.truncated:
            if len(self._head) + len(raw) <= self.max_bytes:
                self._head.extend(raw)
                return
            combined = bytes(self._head) + raw
            self._head = bytearray(combined[: self._head_budget])
            self._tail = bytearray(combined[-self._tail_budget :])
            self.truncated = True
            return
        self._tail.extend(raw)
        if len(self._tail) > self._tail_budget:
            del self._tail[: len(self._tail) - self._tail_budget]

    def render(self) -> str:
        if not self.truncated:
            return collapse_carriage_returns(self._head.decode("utf-8", errors="replace"))
        head_text = self._head.decode("utf-8", errors="replace")
        tail_text = self._tail.decode("utf-8", errors="replace")
        return collapse_carriage_returns(f"{head_text}{_TRUNCATION_MARKER}{tail_text}")


def non_interactive_git_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return environment with unattended Git prompt guards enabled."""
    env = dict(os.environ if base_env is None else base_env)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    env["GIT_ASKPASS"] = ""
    env.setdefault("GIT_OPTIONAL_LOCKS", "0")
    return env


def sanitize_setup_host_env(env: dict[str, str]) -> dict[str, str]:
    """Strip leaked outer virtualenv and incoherent Conda activation state."""
    cleaned = dict(env)
    cleaned.pop("VIRTUAL_ENV", None)
    cleaned.pop("PYTHONHOME", None)
    shlvl_raw = cleaned.get("CONDA_SHLVL")
    if shlvl_raw is not None:
        try:
            shlvl = int(str(shlvl_raw).strip())
        except ValueError:
            shlvl = 0
        if shlvl > 0 and not cleaned.get("CONDA_PREFIX"):
            for key in list(cleaned):
                if key in _CONDA_ACTIVATION_KEYS or _CONDA_STACK_RE.match(key):
                    cleaned.pop(key, None)
    return cleaned


def build_setup_env(
    *,
    project_root: Path,
    worktree: Path,
    state_dir: Path | None = None,
    workspace_kind: str = "workspace",
    target_ref: str = "",
    base_env: dict[str, str] | None = None,
    extra_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build sanitized, non-interactive environment with standardized ZF_* vars."""
    env = non_interactive_git_env(sanitize_setup_host_env(
        dict(os.environ if base_env is None else base_env)
    ))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["ZF_ROOT_PATH"] = str(project_root.resolve())
    env["ZF_WORKTREE_PATH"] = str(worktree.resolve())
    if state_dir is not None:
        env["ZF_STATE_DIR"] = str(state_dir.resolve())
    env["ZF_WORKSPACE_KIND"] = str(workspace_kind or "workspace")
    if target_ref:
        env["ZF_TARGET_REF"] = str(target_ref)
    if extra_env:
        env.update(extra_env)
    return env


@dataclass(frozen=True)
class ProcessCommandResult:
    ok: bool
    exit_code: int | None
    output: str
    truncated: bool = False
    timed_out: bool = False
    cancelled: bool = False
    duration_ms: int = 0
    enospc: bool = False


def terminate_process_group(proc: subprocess.Popen[str], *, grace_s: float = 2.0) -> None:
    """Terminate an entire POSIX process group cleanly with SIGTERM then SIGKILL."""
    if proc.poll() is not None:
        return
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pgid = None
    if pgid is not None:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except OSError:
            pass
    else:
        try:
            proc.terminate()
        except OSError:
            pass
    deadline = time.monotonic() + max(0.05, grace_s)
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.02)
    if proc.poll() is None:
        if pgid is not None:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except OSError:
                pass
        else:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass


def run_process_group_command(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_s: float = 600.0,
    cancel_event: threading.Event | None = None,
    on_output: Callable[[str], None] | None = None,
    max_log_bytes: int = MAX_SETUP_LOG_BYTES,
    grace_s: float = 2.0,
) -> ProcessCommandResult:
    """Run a command in its own process group with tree kill and middle-truncated logs."""
    started = time.monotonic()
    log = MiddleTruncationLog(max_bytes=max_log_bytes)
    lock = threading.Lock()
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            start_new_session=True,
        )
    except OSError as exc:
        is_enospc = exc.errno == errno.ENOSPC
        return ProcessCommandResult(
            ok=False,
            exit_code=None,
            output=f"failed to start command: {exc}",
            duration_ms=int((time.monotonic() - started) * 1000),
            enospc=is_enospc,
        )

    def _drain() -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                with lock:
                    log.append(chunk)
                if on_output is not None:
                    try:
                        on_output(chunk)
                    except Exception:
                        pass
        except OSError:
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    reader = threading.Thread(target=_drain, daemon=True)
    reader.start()

    timed_out = False
    cancelled = False
    deadline = started + max(0.05, float(timeout_s))
    while proc.poll() is None:
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            terminate_process_group(proc, grace_s=grace_s)
            break
        if time.monotonic() >= deadline:
            timed_out = True
            terminate_process_group(proc, grace_s=grace_s)
            break
        time.sleep(0.02)

    reader.join(timeout=2.0)
    duration_ms = int((time.monotonic() - started) * 1000)
    with lock:
        rendered = log.render()
        truncated = log.truncated
    code = proc.returncode
    # Timed-out or cancelled hooks NEVER succeed even if a SIGTERM handler exits 0.
    if timed_out:
        suffix = f"Command timed out after {timeout_s:g}s."
        rendered = f"{rendered}\n{suffix}".strip() if rendered else suffix
        return ProcessCommandResult(
            ok=False,
            exit_code=code,
            output=rendered,
            truncated=truncated,
            timed_out=True,
            duration_ms=duration_ms,
        )
    if cancelled:
        suffix = "Command cancelled before completion."
        rendered = f"{rendered}\n{suffix}".strip() if rendered else suffix
        return ProcessCommandResult(
            ok=False,
            exit_code=code,
            output=rendered,
            truncated=truncated,
            cancelled=True,
            duration_ms=duration_ms,
        )
    is_enospc = "no space left on device" in rendered.lower() or "enospc" in rendered.lower()
    return ProcessCommandResult(
        ok=(code == 0),
        exit_code=code,
        output=rendered,
        truncated=truncated,
        duration_ms=duration_ms,
        enospc=is_enospc,
    )


def _path_size_bytes(path: Path, limit: int) -> int:
    if path.is_file() or path.is_symlink():
        try:
            return path.lstat().st_size
        except OSError:
            return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).lstat().st_size
            except OSError:
                continue
            if total > limit:
                return total
    return total


def copy_worktree_path(
    src: Path,
    dst: Path,
    *,
    max_bytes: int = 512 * 1024 * 1024,
) -> bool:
    """Copy a file or directory into a worktree, preferring CoW --reflink=auto."""
    if not src.exists() or dst.exists() or dst.is_symlink():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    cp_bin = shutil.which("cp")
    if cp_bin and os.name == "posix":
        probe = subprocess.run(
            [cp_bin, "-a", "--reflink=always", str(src), str(dst)],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        if probe.returncode == 0:
            return True
        if dst.exists():
            if dst.is_dir() and not dst.is_symlink():
                shutil.rmtree(dst, ignore_errors=True)
            else:
                dst.unlink(missing_ok=True)
    if max_bytes > 0 and _path_size_bytes(src, max_bytes) > max_bytes:
        raise RuntimeError(
            f"copy_paths target {src.name!r} exceeds copy_max_bytes ({max_bytes}) "
            "on a non-reflink filesystem; use project.scripts.setup instead"
        )
    if src.is_dir():
        shutil.copytree(src, dst, symlinks=True)
    else:
        shutil.copy2(src, dst)
    return True


def script_content_sha256(script: str) -> str:
    return hashlib.sha256(script.strip().encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SetupTrustDecision:
    allowed: bool
    effective_script: str
    digest: str
    reason: str = ""
    approval_required: bool = False
    used_local_override: bool = False


class SetupTrustStore:
    """Persist operator-approved setup script SHA-256 digests under state_dir."""

    def __init__(self, state_dir: Path) -> None:
        self.path = state_dir / "setup-trust.json"

    def _read(self) -> dict[str, object]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {"schema": "setup-trust.v1", "approved": {}}
        if not isinstance(data, dict) or not isinstance(data.get("approved"), dict):
            return {"schema": "setup-trust.v1", "approved": {}}
        return data

    def is_approved(self, digest: str) -> bool:
        if not digest:
            return False
        approved = self._read().get("approved") or {}
        return isinstance(approved, dict) and digest in approved

    def approve(self, digest: str, *, note: str = "") -> dict[str, object]:
        cleaned = digest.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", cleaned):
            raise ValueError("setup script approval requires a 64-character sha256 hex digest")
        data = self._read()
        approved = dict(data.get("approved") or {})
        entry = {
            "digest": cleaned,
            "approved_at": datetime.now(timezone.utc).isoformat(),
            "note": str(note or "").strip(),
        }
        approved[cleaned] = entry
        data["schema"] = "setup-trust.v1"
        data["approved"] = approved
        atomic_write_text(self.path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        return entry

    def list_approved(self) -> list[dict[str, object]]:
        approved = self._read().get("approved") or {}
        if not isinstance(approved, dict):
            return []
        return [dict(v) for v in approved.values() if isinstance(v, dict)]


def evaluate_setup_trust(
    state_dir: Path | None,
    script: str,
    *,
    untrusted_source: bool = False,
    policy: str = "trust",
    local_setup_script: str = "",
) -> SetupTrustDecision:
    """Gate setup script execution for untrusted sources and script-hash approval."""
    normalized_policy = str(policy or "trust").strip().lower()
    if normalized_policy == "local_only":
        local = str(local_setup_script or "").strip()
        return SetupTrustDecision(
            allowed=True,
            effective_script=local,
            digest=script_content_sha256(local) if local else "",
            reason="using local_only setup script override",
            used_local_override=True,
        )
    cleaned = str(script or "").strip()
    if not cleaned:
        return SetupTrustDecision(allowed=True, effective_script="", digest="")
    digest = script_content_sha256(cleaned)
    requires_check = untrusted_source or normalized_policy == "approve"
    if not requires_check:
        return SetupTrustDecision(allowed=True, effective_script=cleaned, digest=digest)
    if state_dir is not None and SetupTrustStore(state_dir).is_approved(digest):
        return SetupTrustDecision(allowed=True, effective_script=cleaned, digest=digest)
    why = (
        f"setup script blocked for untrusted source (sha256={digest}); "
        f"approve via `zf workdir approve-setup {digest}` or set project.setup_trust_policy=local_only"
        if untrusted_source
        else f"setup script sha256={digest} requires approval via `zf workdir approve-setup {digest}`"
    )
    return SetupTrustDecision(
        allowed=False,
        effective_script="",
        digest=digest,
        reason=why,
        approval_required=True,
    )


def heal_empty_worktree_shell(
    project_path: Path,
    *,
    extra_known_caches: Iterable[str] = (),
) -> bool:
    """Clear a non-git directory ONLY when every entry is a known rebuildable cache.

    Returns True if a cache-only shell was cleared, False if project_path did not
    exist or is already a git worktree. Raises RuntimeError fail-closed if unknown
    files exist inside the broken shell.
    """
    if not project_path.exists() or (project_path / ".git").exists():
        return False
    if not project_path.is_dir():
        raise RuntimeError(f"workdir project path exists and is not a directory: {project_path}")
    allowed = _KNOWN_REBUILDABLE_SHELL_ENTRIES | {
        str(p).strip().strip("/").split("/")[0]
        for p in extra_known_caches
        if str(p).strip().strip("/")
    }
    unknown = sorted(
        entry.name for entry in project_path.iterdir()
        if entry.name not in allowed
    )
    if unknown:
        raise RuntimeError(
            f"workdir project path exists without .git and contains unknown files "
            f"{unknown[:5]}: {project_path}; refusing automatic cleanup"
        )
    shutil.rmtree(project_path)
    return True


def run_teardown_hook(
    worktree: Path,
    script: str,
    *,
    project_root: Path,
    state_dir: Path | None = None,
    workspace_kind: str = "workspace",
    target_ref: str = "",
    timeout_s: float = 60.0,
) -> ProcessCommandResult:
    """Run an optional bounded teardown hook before worktree removal."""
    cleaned = str(script or "").strip()
    if not cleaned:
        return ProcessCommandResult(ok=True, exit_code=0, output="")
    env = build_setup_env(
        project_root=project_root,
        worktree=worktree,
        state_dir=state_dir,
        workspace_kind=workspace_kind,
        target_ref=target_ref,
    )
    return run_process_group_command(
        ["bash", "-c", cleaned],
        cwd=worktree,
        env=env,
        timeout_s=timeout_s,
    )
