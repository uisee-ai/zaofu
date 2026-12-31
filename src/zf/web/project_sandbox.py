"""Isolated local Main Agent commands. Only the host broker selects mounts."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Iterator

# Keep the provider's environment, agent sockets, home and network out of the shell.
_RUNTIME = ("/usr/bin", "/usr/lib", "/usr/lib64", "/usr/share", "/etc/ld.so.cache",
            "/etc/alternatives", "/etc/passwd", "/etc/group", "/etc/localtime")
_SYSTEM = {"bin", "dev", "etc", "lib", "lib64", "proc", "root", "run", "sbin", "sys", "usr"}
_LIMIT = 64 * 1024
HOST_CHECK = "On Linux, ask the operator to check bubblewrap with bash scripts/setup-codex-sandbox.sh --check."


def directory_id(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def check_directory(path: Path, *, external_to: Path | None = None) -> Path:
    """Validate the requested path lexically before pinning its directory identity."""
    if (path.anchor != "/" or len(path.parts) < 3 or path.parts[1] in _SYSTEM
            or (path.parts[1] == "home" and len(path.parts) <= 3)
            or path == Path.home() or path in Path.home().parents
            or any(not part.isprintable() or part != part.strip() or part in (".", "..") for part in path.parts)):
        raise ValueError("Choose a specific project directory.")
    if external_to is not None:
        if (path.is_relative_to(external_to) or external_to.is_relative_to(path)
                or any(p.startswith(".") for p in path.parts)):
            raise ValueError("Choose a separate, non-hidden directory, not a home or project parent.")
    return path


@contextmanager
def pinned(path: Path) -> Iterator[int]:
    """Open every component without following links, including after operator review."""
    flags = getattr(os, "O_PATH", os.O_RDONLY) | os.O_NOFOLLOW | os.O_DIRECTORY
    fd = os.open("/", flags)
    try:
        for part in path.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def sandbox_argv(root: Path, fd: int, *, writable: bool, state: Path) -> list[str]:
    """Run in a fresh mount, network, IPC and PID namespace. Never retry on the host."""
    if sys.platform != "linux" or not Path("/usr/bin/bwrap").is_file():
        raise OSError("Project isolation requires Linux bubblewrap. No command ran.")
    check_directory(root)
    argv = ["/usr/bin/bwrap", "--die-with-parent", "--new-session", "--unshare-all",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/tmp/home"]
    for path in _RUNTIME:
        if Path(path).exists():
            argv += ["--ro-bind", path, path]
    for name in ("bin", "lib", "lib64"):
        if Path("/usr", name).exists():
            argv += ["--symlink", "usr/" + name, "/" + name]
    # A separately installed Node binary is a runtime, not permission to mount its package tree.
    node = shutil.which("node")
    if node and not Path("/usr/bin/node").exists():
        argv += ["--ro-bind", str(Path(node).resolve(strict=True)), "/runtime/node"]
    argv += ["--bind-fd" if writable else "--ro-bind-fd", str(fd), str(root)]
    if state.is_relative_to(root):
        if state == root:
            raise ValueError("Project and runtime directories must differ.")
        if state.is_dir():
            argv += ["--tmpfs", str(state), "--remount-ro", str(state)]
    return argv + ["--chdir", str(root)]


def sandbox_env() -> dict[str, str]:
    return {"PATH": "/runtime:/usr/bin:/bin", "HOME": "/tmp/home", "LANG": "C.UTF-8",
            "TMPDIR": "/tmp", "GIT_TERMINAL_PROMPT": "0"}


def launch_cli(args: list[str], cwd: Path, env: dict[str, str], tools=None) -> subprocess.Popen:
    """A custom stream driver cannot negotiate tools. Contain the driver itself instead."""
    with (pinned(tools.root) if tools else nullcontext()) as fd:
        if tools:
            if directory_id(os.fstat(fd)) != tools.identity:
                raise OSError("Project changed before launch")
            prefix = sandbox_argv(tools.root, fd, writable=tools.writable, state=tools.state)
            executable = Path(shutil.which(args[0]) or args[0]).resolve(strict=True)
            if not executable.is_relative_to("/usr/bin"):
                if executable == Path(sys.executable).resolve() and sys.base_prefix not in ("/usr", "/"):
                    lib = str(Path(sys.base_prefix) / "lib")
                    prefix += ["--ro-bind", str(executable), str(executable), "--ro-bind", lib, lib]
                else:
                    prefix += ["--ro-bind", str(executable), "/runtime/provider"]
                    executable = Path("/runtime/provider")
            args = [*prefix, "--", str(executable), *args[1:]]
            env = sandbox_env()
        return subprocess.Popen(args, cwd=str(cwd), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=env, pass_fds=(fd,) if tools else ())


def run_isolated(root: Path, fd: int, command: str, *, writable: bool, state: Path,
                 timeout: float = 120) -> tuple[bool, str]:
    try:
        argv = sandbox_argv(root, fd, writable=writable, state=state)
    except OSError:
        if sys.platform == "linux" and not Path("/usr/bin/bwrap").is_file():
            return False, f"Project isolation unavailable. Missing /usr/bin/bwrap. No command ran. {HOST_CHECK}"
        return False, f"Project isolation unavailable. No command ran. {HOST_CHECK}"
    argv += ["--", "/bin/bash", "--noprofile", "--norc", "-c", command]
    env = sandbox_env()
    with tempfile.TemporaryFile() as output:
        try:
            result = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                    env=env, cwd="/", pass_fds=(fd,), timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            return False, "Isolated command timed out."
        output.seek(0)
        data = output.read(_LIMIT + 1)
    body = data[:_LIMIT].decode("utf-8", errors="replace")
    if len(data) > _LIMIT:
        body += "\n[output truncated]"
    if result.returncode and body.startswith("bwrap:"):
        body += f"\n{HOST_CHECK}"
    return result.returncode == 0, f"Exit {result.returncode}\n{body}"


def probe_project_sandbox() -> tuple[bool, str]:
    """Probe the same read-only shell as Main Agent without opening a user's project."""
    if sys.platform != "linux":
        return False, "Project isolation requires Linux bubblewrap."
    try:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with pinned(root) as fd:
                return run_isolated(root, fd, "true", writable=False, state=root.parent, timeout=5)
    except (OSError, ValueError) as exc:
        return False, str(exc)


def check_project_sandbox() -> bool:
    ok, detail = probe_project_sandbox()
    if not ok:
        print(detail.removesuffix(HOST_CHECK).rstrip(), file=sys.stderr)
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if check_project_sandbox() else 1)
