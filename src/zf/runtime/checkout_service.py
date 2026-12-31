"""Local, foreground project services. Never adopt a PID or URL from disk or a client."""

from __future__ import annotations

import http.client
import json
import os
import re
import signal
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from zf.core.config.project_context import ProjectContext
from zf.core.security.hash import sha256_file, sha256_json
from zf.core.security.redaction import redact_text
from zf.core.state.locks import FileLock
from zf.runtime.environment_readiness import setup_environment_matches
from zf.runtime.environment_usage import environment_in_use
from zf.runtime.required_environment import require_workspace_environment
from zf.runtime.worktree_env import SETUP_MARKER, _setup_digest, run_project_setup

_HOST = "127.0.0.1"
_SENSITIVE_LINE = re.compile(
    r"(?im)^.*(?:authorization\s*:|\bbearer\s+|(?:set-)?cookie\s*[=:]|"
    r"(?:token|password|passwd|secret|api[_-]?key|private[_-]?key)[\"']?\s*[:=]\s*[\"']|"
    r"--(?:token|password|secret|api-key)\s+|https?://\S+@|https?://\S+\?\S+|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----).*$"
)


def service_output(text: str) -> str:
    return _SENSITIVE_LINE.sub("[REDACTED]", redact_text(text))


def _physical_checkout(cwd: Path) -> tuple[int, int]:
    info = cwd.stat()
    return info.st_dev, info.st_ino


def _package_script(cwd: Path) -> tuple[str, str, str]:
    manifest = cwd / "package.json"
    if not manifest.is_file() or manifest.is_symlink():
        return "", "", ""
    raw = manifest.read_text()
    try:
        package = json.loads(raw)
    except json.JSONDecodeError:
        # A half-edited manifest cannot authorize a launch. Keep stop accessible.
        return "", "", sha256_json(raw)
    scripts = package.get("scripts") if isinstance(package, dict) else None
    if isinstance(scripts, dict):
        for name in ("dev", "start"):
            command = scripts.get(name)
            if isinstance(command, str) and command.strip():
                return f"package.json scripts.{name}", command.strip(), sha256_json(raw)
    return "", "", sha256_json(raw)


def _env(home: str) -> dict[str, str]:
    # No ZF credentials, provider variables, BASH_ENV or inherited git context.
    allowed = ("PATH", "LANG", "LC_ALL", "TZ")
    return {**{key: os.environ[key] for key in allowed if key in os.environ},
            "HOME": home, "TMPDIR": home, "PYTHONDONTWRITEBYTECODE": "1"}


def _setup_runner(argv: list[str], *, cwd: str, timeout: int, **kwargs: Any) -> subprocess.CompletedProcess[str]:
    # Keep the setup log bounded and terminate subprocesses on timeout too.
    with tempfile.TemporaryDirectory(prefix="zf-setup-") as home, tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(argv, cwd=cwd, env=_env(home), start_new_session=True,
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            return subprocess.CompletedProcess(argv, 124, "Environment preparation timed out.", "")
        log.seek(max(0, log.tell() - 16384))
        return subprocess.CompletedProcess(argv, code, service_output(log.read().decode(errors="replace")), "")


def _linux_listener(group: int, port: int) -> int | None:
    proc = Path("/proc")
    inodes = {
        fields[9] for line in (proc / "net/tcp").read_text().splitlines()[1:]
        if (fields := line.split()) and fields[1] == f"0100007F:{port:04X}" and fields[3] == "0A"
    }
    if len(inodes) != 1:
        return None
    target = f"socket:[{inodes.pop()}]"
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            if os.getpgid(pid) != group:
                continue
            for fd in (entry / "fd").iterdir():
                if os.readlink(fd) == target:
                    return pid
        except OSError:
            continue
    return None


def _listener(group: int, port: int) -> int | None:
    """Only an exact loopback listener in our still-owned process group qualifies."""
    try:
        if Path("/proc/net/tcp").exists():
            return _linux_listener(group, port)
        listing = subprocess.run(
            ["lsof", "-nP", "-a", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpn"],
            capture_output=True, text=True, timeout=2, check=False,
        )
        pid = None
        matches = []
        for line in listing.stdout.splitlines():
            if line.startswith("p"):
                pid = int(line[1:])
            elif pid and line == f"n{_HOST}:{port}":
                matches.append(pid)
        if len(matches) == 1 and os.getpgid(matches[0]) == group:
            return matches[0]
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


class ForegroundService:
    """The Popen handle is the authority for signalling this new session only."""

    def __init__(self, cwd: Path, command: str, directory: Path, identity: tuple[int, int]):
        self.id = uuid.uuid4().hex
        self.cwd = cwd
        self.identity = identity
        self.log = ""
        self.listener = None
        self.stopped = False
        with socket.socket() as reservation:
            reservation.bind((_HOST, 0))
            self.port = reservation.getsockname()[1]
        self.leases = ExitStack()
        try:
            # Switching the branch in-place must not free the physical process slot.
            slot = directory.parent / f"{sha256_json(str(cwd))}.lock"
            self.leases.enter_context(FileLock(slot, timeout_seconds=0))
            self.leases.enter_context(environment_in_use(cwd))
            env = _env(self.leases.enter_context(tempfile.TemporaryDirectory(prefix="zf-service-")))
            env.update(HOST=_HOST, PORT=str(self.port), PATH=f"{cwd / 'node_modules/.bin'}:{env.get('PATH', '')}")
            if _physical_checkout(cwd) != identity:
                raise ValueError("Worktree directory changed. Select it again.")
            # Execute the reviewed bytes directly. No implicit pre/post hooks or
            # second resolution of the command from a now-changed package.json.
            self.proc = subprocess.Popen(
                ["/bin/sh", "-c", command], cwd=cwd, env=env, start_new_session=True,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
        except BaseException:
            self.leases.close()
            raise
        self._lock = threading.Lock()
        threading.Thread(target=self._read_log, daemon=True).start()

    def _read_log(self) -> None:
        assert self.proc.stdout is not None
        with self.proc.stdout as output:
            while chunk := output.read1(4096):
                self.log = (self.log + chunk.decode(errors="replace"))[-16384:]
        # A service that exits without another browser poll must release its lease.
        while self.running():
            time.sleep(0.2)

    def running(self) -> bool:
        with self._lock:
            if self.proc.poll() is None:
                return True
            self.leases.close()
            return False

    def url(self) -> str:
        if not self.running() or _physical_checkout(self.cwd) != self.identity:
            return ""
        pid = _listener(self.proc.pid, self.port)
        if not pid or self.listener not in (None, pid):
            return ""
        connection = http.client.HTTPConnection(_HOST, self.port, timeout=1)
        try:
            connection.request("HEAD", "/")
            with connection.getresponse() as response:
                # Some GET-only development servers do not implement HEAD.
                if not 200 <= response.status < 300 and response.status not in (405, 501):
                    return ""
        except (OSError, http.client.HTTPException):
            return ""
        finally:
            connection.close()
        if self.running() and _listener(self.proc.pid, self.port) == pid:
            self.listener = pid
            return f"http://{_HOST}:{self.port}/"
        return ""

    def stop(self) -> None:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                with self._lock:
                    if self.proc.poll() is not None:
                        break
                    if os.getpgid(self.proc.pid) != self.proc.pid:
                        raise RuntimeError("Process group changed. Refusing to stop.")
                    os.killpg(self.proc.pid, sig)
                self.proc.wait(timeout=2)
            except ProcessLookupError:
                break
            except subprocess.TimeoutExpired:
                continue
        if self.running():
            raise RuntimeError("Service stop not confirmed.")
        self.stopped = True


class CheckoutService:
    def __init__(self, cwd: Path, checkout_id: str, state_dir: Path,
                 source_revision: Callable[[], tuple[str, str]]):
        self.source_revision = source_revision
        self.cwd = cwd
        self.checkout_id = checkout_id
        self.directory = state_dir / "chat-services" / checkout_id
        self.lock = threading.RLock()
        self.service: ForegroundService | None = None
        self.prepared = ""
        self.prepare_digest = ""
        self.setup_log = ""

    def _plan(self, ctx: ProjectContext) -> dict[str, Any]:
        identity = _physical_checkout(self.cwd)
        head, source = self.source_revision()
        project = ctx.config.project if ctx.config else None
        script = project.setup_script if project else ""
        required = ctx.config.runtime.workdirs.required_paths if ctx.config else []
        inputs = project.setup_inputs if project else []
        origin, start, manifest = _package_script(self.cwd)
        setup_issue = ""
        try:
            setup = _setup_digest(self.cwd, script, inputs) if script else ""
        except (OSError, ValueError) as exc:
            # A removed declaration input blocks execution, not log access or stop.
            setup = ""
            setup_issue = service_output(str(exc))
        config = sha256_file(ctx.config_path) if ctx.config_path.is_file() else ""
        base = [str(ctx.project_root), str(self.cwd), self.checkout_id, identity, str(ctx.config_path.resolve()),
                config, manifest, setup, required]
        prepared = sha256_json(base)
        ready = all((self.cwd / path).exists() for path in required)
        if script:
            marker = self.directory / SETUP_MARKER
            ready = (ready and not setup_issue and prepared == self.prepared and marker.is_file()
                     and marker.read_text().strip() == setup and setup_environment_matches(self.cwd, marker))

        def command(action: str, origin: str, text: str) -> dict[str, str]:
            return {"origin": origin, "command": service_output(text),
                    "digest": sha256_json([action, prepared, head, source, origin, text])}

        return {
            "cwd": str(self.cwd), "checkout_id": self.checkout_id, "head": head, "source_digest": source,
            "prepare": command("prepare", "zf.yaml project.scripts.setup", script),
            "start": command("start", origin, start),
            "ready": ready, "required": required, "setup_issue": setup_issue,
            "_prepared": prepared, "_start": start, "_identity": identity,
        }

    def summary(self) -> dict[str, Any]:
        """Discover the preview control without snapshotting files or probing the listener."""
        with self.lock:
            _, start, _ = _package_script(self.cwd)
            service = self.service
            running = bool(service and service.running())
            return {
                "checkout_id": self.checkout_id, "has_start": bool(start),
                "running": running, "port": service.port if service and running else None,
            }

    def status(self, ctx: ProjectContext) -> dict[str, Any]:
        with self.lock:
            plan = self._plan(ctx)
            service = self.service
            running = bool(service and service.running())
            url = service.url() if running and service else ""
            return {
                **{k: v for k, v in plan.items() if not k.startswith("_")},
                "service_id": service.id if service else "", "running": running, "url": url,
                "pid": service.proc.pid if service else None, "port": service.port if service else None,
                "exit_code": service.proc.returncode if service and not service.stopped else None,
                "log": service_output(self.setup_log + ("\n" + service.log if service else "")).strip(),
            }

    def change(self, ctx: ProjectContext, action: str, digest: str, service_id: str) -> None:
        with self.lock:
            if action == "stop":
                if not self.service or service_id != self.service.id:
                    raise ValueError("Service changed. Refresh before stopping.")
                self.service.stop()
                return
            plan = self._plan(ctx)
            if action not in {"prepare", "start"} or plan[action]["digest"] != digest:
                raise ValueError("Command or checkout changed. Review and confirm the command again.")
            if plan["setup_issue"]:
                raise ValueError(plan["setup_issue"])
            if self.service and self.service.running():
                if action == "start":
                    return
                raise ValueError("Stop the service before preparing this environment.")
            project = ctx.config.project if ctx.config else None
            script = project.setup_script if project else ""
            if plan[action]["command"] != (script if action == "prepare" else plan["_start"]):
                raise ValueError("Remove credentials or private URLs from the command before running it.")
            if action == "prepare":
                # A reviewed shell file may change while the zf.yaml command
                # itself (and therefore the shared setup marker) stays the same.
                force = not plan["ready"] or digest != self.prepare_digest
                self.prepared = ""
                self.setup_log = ""
                self.directory.mkdir(parents=True, exist_ok=True)

                def run(*args, **kwargs):
                    result = _setup_runner(*args, **kwargs)
                    self.setup_log = result.stdout
                    return result

                result = run_project_setup(
                    self.cwd, script, marker_dir=self.directory, force=force, required_paths=plan["required"],
                    setup_inputs=project.setup_inputs if project else [],
                    setup_scope=project.setup_scope if project else "workspace",
                    runner=run,
                )
                self.setup_log = self.setup_log or result.detail
                if not result.ok:
                    raise ValueError(result.detail or f"Setup failed with exit code {result.exit_code}.")
            require_workspace_environment(self.cwd, plan["required"], qualified_setup=bool(script))
            if action == "prepare":
                self.prepared = plan["_prepared"]
                self.prepare_digest = digest
            else:
                if not plan["ready"]:
                    raise ValueError("Prepare the environment first.")
                if not plan["_start"]:
                    raise ValueError("Declare scripts.dev or scripts.start in this worktree’s package.json.")
                self.service = ForegroundService(self.cwd, plan["_start"], self.directory, plan["_identity"])

    def close(self) -> None:
        with self.lock:
            if self.service:
                self.service.stop()
