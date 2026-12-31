"""A fixed host tool for Agent Browser. Never load dependencies into the kernel."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import os
import re
from pathlib import Path
import secrets
import shlex
import subprocess


def runner_path() -> Path:
    return Path.home() / ".local/share/zaofu/browser/recovery/agent-browser"


def runner_digest() -> str:
    """Pin the private bundle, including the ELF binary and library contents."""
    root = runner_path().parent
    if (root.is_symlink() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077
            or not os.access(runner_path(), os.X_OK) or not os.access(root / "agent-browser.native", os.X_OK)
            or not all((root / name).is_file() for name in ("image", "chromium-path", "chrome", "seccomp.json"))):
        raise ValueError("untrusted or incomplete browser recovery bundle")
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o022:
            raise ValueError("browser bundle must contain only private files")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError("unexpected browser bundle input")
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def runner_matches(expected: str) -> bool:
    try:
        return runner_digest() == expected
    except (OSError, ValueError):
        return False


def probe_browser(expected: str, *, require_sandbox: bool = False) -> bool:
    """Keep both sessions open together. Close only these two, including on timeout."""
    if not runner_matches(expected):
        return False
    env = {"HOME": str(Path.home()), "PATH": os.defpath, "LANG": "C.UTF-8"}
    nonce = secrets.token_hex(8)
    output = runner_path().parent.parent / ("isolated-" + nonce)
    env["AGENT_BROWSER_OUT_DIR"] = str(output)
    prefix = "zf-check-" + nonce
    opened: list[str] = []

    def run(name: str, *args: str) -> bool:
        try:
            result = subprocess.run([str(runner_path()), "--session", name, *args],
                                    cwd=runner_path().parent, env=env, timeout=12, check=False,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            if result.returncode != 0:
                return False
            if args == ("get", "text", "body"):
                return all(re.search(check, result.stdout, re.I) for check in (
                    rb"Seccomp-BPF sandbox\s+Yes\b", rb"PID namespaces\s+Yes\b",
                ))
            return args[0] != "get" or result.stdout.strip() == b"about:blank"
        except (OSError, subprocess.TimeoutExpired):
            return False

    ready = False
    try:
        for index in range(2):
            opened.append(f"{prefix}-{index}")
            if not run(opened[-1], "open", "about:blank"):
                return False
        ready = all(run(name, "get", "url") for name in opened)
        if ready and require_sandbox:
            ready = all(run(name, "open", "chrome://sandbox/") and run(name, "get", "text", "body")
                        for name in opened)
    finally:
        for name in opened:
            ready = run(name, "close") and ready
        if output.is_dir() and not output.is_symlink():
            for lock in output.glob(".*.lock"):
                lock.unlink(missing_ok=True)
            try:
                output.rmdir()
            except OSError:
                pass
    return ready


_output_dir: ContextVar[Path] = ContextVar("browser_output")
_active_reader: ContextVar[str] = ContextVar("browser_recovery_reader", default="")


@contextmanager
def browser_dispatch(role: str, scope: str):
    output_token = _output_dir.set(runner_path().parent.parent / ("isolated-" + hashlib.sha256(scope.encode()).hexdigest()[:16]))
    token = _active_reader.set(role)
    try:
        yield
    finally:
        _active_reader.reset(token)
        _output_dir.reset(output_token)


def browser_environment(role: str) -> list[str]:
    if not role or _active_reader.get() != role:
        return []
    return [f"AGENT_BROWSER_BIN={runner_path()}", f"AGENT_BROWSER_OUT_DIR={_output_dir.get()}"]


def browser_retry_guidance(role: str) -> str:
    if not browser_environment(role):
        return ""
    return (
        f" The approved isolated browser passed two simultaneous launches. For this retry only, "
        f"export {shlex.join(browser_environment(role))} before running the original frozen "
        "commands unchanged, including in a resumed shell. Use this runner for all browser sessions. "
        "Do not change the shared host or reuse the probe as product evidence. Report the measured outcome."
    )


def reader_browser_environment(role: str, evidence_dir: Path, config) -> list[str]:
    """Preflight the pinned local bundle before a verification Reader can use it."""
    policy = getattr(getattr(config, "runtime", None), "reader_browser", None)
    recovery = browser_environment(role)
    if not policy or not policy.enabled:
        return recovery
    if not probe_browser(policy.runner_sha256, require_sandbox=True) or not runner_matches(policy.runner_sha256):
        raise ValueError("reader_browser: pinned browser or Chromium sandbox preflight failed")
    if recovery:
        return recovery
    suffix = hashlib.sha256(os.fsencode(evidence_dir)).hexdigest()[:16]
    output = runner_path().parent.parent / ("isolated-" + suffix)
    output.mkdir(mode=0o700)
    return [f"AGENT_BROWSER_BIN={runner_path()}", f"AGENT_BROWSER_OUT_DIR={output}"]
