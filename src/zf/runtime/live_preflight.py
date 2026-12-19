"""Live executable preflight and dual-semaphore resource guard (CD-10).

Verifies real execution capabilities (git repository/identity, Python runtime,
pytest, and optional containerized browser render probe) instead of relying on
mere binary existence checks, and separates model-call concurrency from heavy
local verification / browser concurrency.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

PREFLIGHT_SCHEMA = "live-preflight.v1"


@dataclass(frozen=True)
class PreflightCheckResult:
    name: str
    status: str  # passed | failed | unknown | skipped
    duration_ms: int
    detail: str = ""
    failure_stage: str = "preflight"
    exception_type: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "duration_ms": self.duration_ms,
            "detail": self.detail,
            "failure_stage": self.failure_stage,
            "exception_type": self.exception_type,
        }


def _run_probe(name: str, argv: list[str], *, cwd: Path, timeout: float = 15.0) -> PreflightCheckResult:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        elapsed_ms = round((time.monotonic() - started) * 1000)
        if proc.returncode == 0:
            return PreflightCheckResult(
                name=name,
                status="passed",
                duration_ms=elapsed_ms,
                detail=(proc.stdout or "").strip()[:200],
            )
        return PreflightCheckResult(
            name=name,
            status="failed",
            duration_ms=elapsed_ms,
            detail=(proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300],
        )
    except subprocess.TimeoutExpired as exc:
        elapsed_ms = round((time.monotonic() - started) * 1000)
        return PreflightCheckResult(
            name=name,
            status="unknown",
            duration_ms=elapsed_ms,
            detail=f"probe timed out after {timeout}s",
            exception_type=type(exc).__name__,
        )
    except OSError as exc:
        elapsed_ms = round((time.monotonic() - started) * 1000)
        return PreflightCheckResult(
            name=name,
            status="failed",
            duration_ms=elapsed_ms,
            detail=str(exc)[:300],
            exception_type=type(exc).__name__,
        )


def _probe_browser_container(*, timeout: float = 20.0) -> PreflightCheckResult:
    from zf.web.browser_runner import IMAGE

    started = time.monotonic()
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return PreflightCheckResult(
            name="browser_container",
            status="failed",
            duration_ms=round((time.monotonic() - started) * 1000),
            detail="docker binary not found",
            failure_stage="browser_probe",
        )
    inspect = _run_probe(
        "browser_container_image",
        [docker_bin, "image", "inspect", IMAGE, "--format", "{{.Id}}"],
        cwd=Path("/"),
        timeout=min(timeout, 10.0),
    )
    if inspect.status != "passed":
        return PreflightCheckResult(
            name="browser_container",
            status="unknown" if inspect.status == "unknown" else "failed",
            duration_ms=inspect.duration_ms,
            detail=f"image {IMAGE} unavailable: {inspect.detail}",
            failure_stage="browser_probe",
            exception_type=inspect.exception_type,
        )
    # Run an actual 2-frame distinct-render probe inside the read-only container.
    probe_script = (
        "const pw=require('playwright');"
        "(async()=>{"
        "const b=await pw.chromium.launch({channel:'chromium',chromiumSandbox:true});"
        "const p=await b.newPage({viewport:{width:320,height:180}});"
        "await p.setContent('<main id=a style=\"background:#fff;color:#000;padding:12px\">Frame-A</main>');"
        "const f1=await p.screenshot();"
        "await p.setContent('<main id=b style=\"background:#111;color:#fff;padding:12px\">Frame-B</main>');"
        "const f2=await p.screenshot();"
        "await b.close();"
        "if(f1.equals(f2))throw new Error('identical_frames');"
        "console.log(JSON.stringify({frame1_bytes:f1.length,frame2_bytes:f2.length,distinct:true}));"
        "})().catch(e=>{console.error(e.name+':'+e.message);process.exit(1);});"
    )
    seccomp = Path(__file__).resolve().parent.parent / "web" / "browser_seccomp.json"
    cmd = [
        docker_bin, "run", "--rm", "--pull=never", "--network", "none",
        "--user", "1000:1000", "--security-opt", "no-new-privileges",
        "--read-only", "--tmpfs", "/tmp:rw,size=128m",
        "--pids-limit", "256", "--memory", "640m", "--shm-size", "128m",
        "-e", "HOME=/tmp", "-w", "/app", "--entrypoint", "node",
    ]
    if seccomp.is_file():
        cmd.extend(["--security-opt", f"seccomp={seccomp}"])
    cmd.extend([IMAGE, "-e", probe_script])
    res = _run_probe("browser_container", cmd, cwd=Path("/"), timeout=timeout)
    return PreflightCheckResult(
        name="browser_container",
        status=res.status,
        duration_ms=res.duration_ms,
        detail=res.detail,
        failure_stage="browser_probe",
        exception_type=res.exception_type,
    )


def run_live_preflight(
    *,
    project_root: Path,
    check_browser: bool = False,
    timeout_seconds: float = 20.0,
) -> dict[str, Any]:
    """Run live minimal-program probes to validate execution readiness."""
    root = Path(project_root).resolve()
    checks: list[PreflightCheckResult] = [
        _run_probe(
            "python_runtime",
            [sys.executable, "-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"],
            cwd=root,
            timeout=timeout_seconds,
        ),
        _run_probe(
            "git_worktree",
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=root,
            timeout=timeout_seconds,
        ),
        _run_probe(
            "pytest_runner",
            [sys.executable, "-m", "pytest", "--version"],
            cwd=root,
            timeout=timeout_seconds,
        ),
    ]
    if check_browser:
        checks.append(_probe_browser_container(timeout=timeout_seconds))

    failed = [c.name for c in checks if c.status == "failed"]
    unknown = [c.name for c in checks if c.status == "unknown"]
    status = "passed" if not failed and not unknown else ("failed" if failed else "unknown")
    return {
        "schema_version": PREFLIGHT_SCHEMA,
        "ok": status == "passed",
        "status": status,
        "project_root": str(root),
        "checks": [c.to_dict() for c in checks],
        "failed_checks": failed,
        "unknown_checks": unknown,
    }


class DualResourceGate:
    """Separate concurrency pools for model turns vs heavy verification/browser runs."""

    def __init__(self, *, model_concurrency: int = 4, verify_concurrency: int = 1) -> None:
        self.model_limit = max(1, int(model_concurrency))
        self.verify_limit = max(1, int(verify_concurrency))
        self._model_sem = threading.BoundedSemaphore(self.model_limit)
        self._verify_sem = threading.BoundedSemaphore(self.verify_limit)
        self._lock = threading.Lock()
        self._active_models = 0
        self._active_verifies = 0
        self._peak_models = 0
        self._peak_verifies = 0

    @contextmanager
    def acquire_model(self, timeout: float | None = None) -> Iterator[None]:
        acquired = (
            self._model_sem.acquire(timeout=timeout)
            if timeout is not None
            else self._model_sem.acquire()
        )
        if not acquired:
            raise TimeoutError("model concurrency semaphore timed out")
        with self._lock:
            self._active_models += 1
            self._peak_models = max(self._peak_models, self._active_models)
        try:
            yield
        finally:
            with self._lock:
                self._active_models -= 1
            self._model_sem.release()

    @contextmanager
    def acquire_verify(self, timeout: float | None = None) -> Iterator[None]:
        acquired = (
            self._verify_sem.acquire(timeout=timeout)
            if timeout is not None
            else self._verify_sem.acquire()
        )
        if not acquired:
            raise TimeoutError("verify concurrency semaphore timed out")
        with self._lock:
            self._active_verifies += 1
            self._peak_verifies = max(self._peak_verifies, self._active_verifies)
        try:
            yield
        finally:
            with self._lock:
                self._active_verifies -= 1
            self._verify_sem.release()

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return {
                "model_limit": self.model_limit,
                "verify_limit": self.verify_limit,
                "active_models": self._active_models,
                "active_verifies": self._active_verifies,
                "peak_models": self._peak_models,
                "peak_verifies": self._peak_verifies,
            }


__all__ = [
    "DualResourceGate",
    "PREFLIGHT_SCHEMA",
    "PreflightCheckResult",
    "run_live_preflight",
]
