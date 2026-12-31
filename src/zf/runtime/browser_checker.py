"""Conservative diagnostics for explicitly approved Playwright entry scripts."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from pathlib import Path

from zf.core.config.host_verification import HostVerificationConfig, browser_script_path


_MAX_SCRIPT_BYTES = 20 * 1024 * 1024
_JS_TEXT = re.compile(
    r"//[^\n\r]*|/\*[\s\S]*?(?:\*/|\Z)"
    r"""|"(?:\\.|[^"\\]++)*"|'(?:\\.|[^'\\]++)*'|\x60(?:\\.|[^\x60\\]++)*\x60"""
)


def _read_script(root: Path, script: str) -> bytes:
    """Pin each directory so a concurrent link replacement cannot redirect the read."""
    path = Path(script)
    if ".git" in path.parts:
        raise ValueError(f"Browser checker {script} cannot traverse .git")
    directory = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in path.parts[:-1]:
            child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError(f"Browser checker {script} must be a regular file")
            data = stream.read(_MAX_SCRIPT_BYTES + 1)
    finally:
        os.close(directory)
    if len(data) > _MAX_SCRIPT_BYTES:
        raise ValueError(f"Browser checker {script} exceeds 20 MiB")
    return data


def _check_source(source: str, script: str) -> None:
    # Ignore comments and string claims. This detects common configuration mistakes,
    # not actual sandbox state, which must be verified independently in the container.
    def mask(match: re.Match[str]) -> str:
        token = match[0]
        if token.startswith("/"):
            return " "
        if "--no-sandbox" in token or "--disable-setuid-sandbox" in token:
            raise ValueError(f"Browser checker {script} must remove --no-sandbox and --disable-setuid-sandbox")
        return "chromiumSandbox" if token[1:-1] == "chromiumSandbox" else "STRING"

    code = _JS_TEXT.sub(mask, source)
    declarations = re.findall(r"\bchromiumSandbox\s*\]?\s*:\s*([^,}]*)", code)
    if (not declarations or any(value.strip() != "true" for value in declarations)
            or re.search(r"\bchromiumSandbox\s*\]?\s*=(?!=)", code)):
        raise ValueError(f"Browser checker {script} must declare chromiumSandbox: true without overrides")


def validate_browser_checker(policy: HostVerificationConfig, project_root: Path, command: str) -> None:
    """Check only an explicitly selected entry point. Never execute project code."""
    if command not in policy.browser_commands:
        return
    if not policy.enabled or policy.network != "none" or command not in policy.commands:
        raise ValueError("Browser checker requires an approved host command with network=none")
    script = browser_script_path(command)
    digest = policy.protected_files.get(script)
    if not digest:
        raise ValueError(f"Browser checker {script} must be pinned in protected_files")
    try:
        data = _read_script(project_root, script)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Browser checker {script} does not match its protected_files SHA-256")
        source = data.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"Browser checker {script} requires a readable UTF-8 project file without symlinks") from exc
    _check_source(source, script)
