"""Bounded browser transport for a frozen three-file board. No application commands."""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from uuid import uuid4

from zf.core.config.browser import BrowserConfig

DRIVER = Path(__file__).with_name("browser_board.cjs")
IMAGE = "docker.io/mcp/playwright:latest"
RESET = "issue-board.reset.v1"
PERSIST = "issue-board.persist.v1"
JOURNEY = "static.journey.v1"
STEPS = ("seed", "filter", "clear", "reload")
SCENARIOS = {RESET: STEPS, JOURNEY: ("step1", "step2", "step3", "step4"), PERSIST: ("create", "refresh", "edit", "reload")}


def valid_proof(scenario: str, steps: list[dict]) -> bool:
    """Check native receipts again at the delivery boundary, including expected storage transitions."""
    if tuple(s.get("op") for s in steps) != SCENARIOS.get(scenario):
        return False
    if not all(s.get("ok") and s.get("png") and s.get("dataHash") for s in steps):
        return False
    hashes = [s["dataHash"] for s in steps]
    counts = [s.get("items") for s in steps]
    if scenario == JOURNEY:
        return steps[-1].get("action") == "expect" and steps[-1].get("matched") is True
    if scenario == PERSIST:
        return (counts == [1, 1, 1, 1] and hashes[0] == hashes[1] != hashes[2] == hashes[3]
                and [s.get("ticket_status") for s in steps] == ["待处理", "待处理", "已完成", "已完成"]
                and len({s.get("ticket_id_hash") for s in steps}) == 1 and bool(steps[0].get("ticket_id_hash")))
    return counts == [2, 1, 2, 2] and len(set(hashes)) == 1


FILES = ("index.html", "board.mjs", "model.mjs")


class Blocked(RuntimeError):
    """No success may be inferred from this attempt."""


class StartupFailure(Blocked):
    """Qualified tool unavailability before any project operation."""


def _binary(name: str) -> str:
    path = shutil.which(name)
    if not path or not os.path.isabs(path):
        raise StartupFailure(f"Missing {name}")
    return os.path.realpath(path)


def _command(policy: BrowserConfig, engine: str, name: str):
    native = engine == "agent-browser" and policy.runtime == "native"
    env = {
        k: os.environ[k]
        for k in ("LANG", "HOME", "PATH", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
        if k in os.environ
    }
    executable = _binary("agent-browser") if engine == "agent-browser" else ""
    ffmpeg = ""
    if policy.recording != "off":
        ffmpeg = _binary("zf-browser-ffmpeg" if shutil.which("zf-browser-ffmpeg") else "ffmpeg")
    if native:
        env["ZF_BROWSER_CHROME"] = _binary("google-chrome" if shutil.which("google-chrome") else "chromium")
        env["ZF_BROWSER_FFMPEG"] = ffmpeg
        return [_binary("node"), str(DRIVER)], env, ""
    tool = _binary(policy.container_engine)
    inspected = subprocess.run(
        [tool, "image", "inspect", IMAGE, "--format", "{{.Id}}"],
        env=env,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    image = inspected.stdout.strip().removeprefix("sha256:")
    if inspected.returncode or len(image) != 64 or any(c not in "abcdef0123456789" for c in image):
        raise Blocked("Local browser image unavailable")
    args = [
        tool,
        "run",
        "--rm",
        "-i",
        "--pull=never",
        "--network",
        "none",
        "--name",
        name,
        "--user",
        "1000:1000",
        "--security-opt",
        "no-new-privileges",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,size=256m",
        "--pids-limit",
        "512",
        "--memory",
        "900m",
        "--shm-size",
        "160m",
        "-e",
        "HOME=/tmp",
        "-w",
        "/app",
        "--entrypoint",
        "node",
        "-v",
        f"{DRIVER}:/app/zf-board.cjs:ro",
    ]
    probe_path = DRIVER.with_name("browser_metrics_probe.js")
    if probe_path.is_file():
        args.extend(["-v", f"{probe_path}:/app/browser_metrics_probe.js:ro"])
    if policy.container_engine == "docker":
        # Playwright v1.61.0 utils/docker/seccomp_profile.json (Microsoft, Apache-2.0).
        # Chromium needs namespace creation to keep its own sandbox enabled.
        args.extend(["--security-opt", f"seccomp={DRIVER.with_name('browser_seccomp.json')}"])
    if Path("/usr/share/fonts").is_dir():
        args.extend(["-v", "/usr/share/fonts:/usr/local/share/fonts/host:ro"])
    if executable:
        launcher = DRIVER.with_name("browser_chrome.sh")
        args.extend(["-v", f"{executable}:/usr/local/bin/agent-browser:ro",
                     "-v", f"{launcher}:/app/browser_chrome.sh:ro"])
    if ffmpeg:
        args.extend(["-v", f"{ffmpeg}:/usr/local/bin/ffmpeg:ro"])
    return [*args, image, "zf-board.cjs"], env, image


def _read(stream, replies):
    while True:
        line = stream.readline(32 * 1024)
        replies.put(line)
        if not line or not line.endswith(b"\n"):
            break


@contextmanager
def session(policy: BrowserConfig, engine: str, files: dict, deadline: float, cancelled):
    name = "zf-board-" + uuid4().hex
    command, env, image = _command(policy, engine, name)
    start = time.monotonic()
    proc = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
        cwd="/",
    )
    replies = queue.Queue()
    threading.Thread(target=_read, args=(proc.stdout, replies), daemon=True).start()

    def exchange(message: str):
        if cancelled() or time.monotonic() >= deadline:
            raise Blocked("Cancelled or expired")
        proc.stdin.write((message + "\n").encode())
        proc.stdin.flush()
        frame = bytearray()
        until = min(deadline, time.monotonic() + 45)
        # Poll cancellation by time, not per 4 KiB of video. Each check
        # requires a fresh read of the parent's run status.
        next_poll = time.monotonic() + 0.2
        while time.monotonic() < until:
            if time.monotonic() >= next_poll:
                if cancelled():
                    raise Blocked("Cancelled or expired")
                next_poll = time.monotonic() + 0.2
            try:
                raw = replies.get(timeout=0.2)
            except queue.Empty:
                continue
            if not raw or not raw.endswith(b"\n"):
                raise Blocked("Browser closed without a valid receipt")
            if raw.startswith(b"+"):
                frame.extend(raw[1:-1])
                if len(frame) > 14 * 1024 * 1024:
                    raise Blocked("Browser receipt too large")
                proc.stdin.write(b"ack\n")
                proc.stdin.flush()
                continue
            if not raw.startswith(b"="):
                raise Blocked("Invalid browser frame")
            frame.extend(raw[1:])
            return json.loads(frame)
        raise Blocked("Cancelled or expired")

    try:
        hello = exchange(json.dumps({"engine": engine, "recording": policy.recording, "files": files,
                                     "journey": policy.journey}))
        if hello.get("reason") == "dependency":
            raise StartupFailure("Missing browser dependency")
        if hello.get("status") != "ready" or not hello.get("sandbox"):
            raise Blocked("Browser preflight failed: " + hello.get("reason", "unknown"))
        hello.update(engine=engine, image=image, startup_ms=round((time.monotonic() - start) * 1000))
        yield hello, exchange
    finally:
        with suppress(OSError):
            proc.stdin.close()
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            if image:
                subprocess.run(
                    [command[0], "stop", "--time", "2", name],
                    timeout=10,
                    env=env,
                    capture_output=True,
                    check=False,
                )
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        proc.stdout.close()
        if proc.returncode:
            raise Blocked("Browser cleanup needs confirmation")


def run_check(policy, engine, files, deadline, cancelled, attempt, provider=None, progress=None):
    """The same frozen oracle applies to model-issued steps and independent replay."""
    scenario = attempt.get("scenario", RESET)
    sequence = SCENARIOS[scenario]
    if scenario != JOURNEY and policy.journey:
        from dataclasses import replace

        policy = replace(policy, journey=None)
    with session(policy, engine, files, deadline, cancelled) as (hello, exchange):
        attempt.update(hello)
        steps = attempt["steps"] = []

        def step(action):
            if cancelled() or time.monotonic() >= deadline:
                raise Blocked("Cancelled or expired")
            if len(steps) >= len(sequence) or action != sequence[len(steps)]:
                raise Blocked("Action outside confirmed scenario")
            start = time.monotonic()
            result = exchange(action)
            result["elapsed_ms"] = round((time.monotonic() - start) * 1000)
            if result.get("op") != action:
                raise Blocked("Action result unconfirmed")
            steps.append(result)
            if not result.get("ok"):
                raise Blocked("Static assertion failed" if scenario == JOURNEY else "Board assertion failed")
            if progress:
                progress(attempt["mode"], len(steps))
            return {k: result[k] for k in ("op", "items", "owner", "status", "ok")}

        if provider:
            provider(step, len(sequence), deadline, cancelled)
        else:
            for op in sequence:
                step(op)
        if len(steps) != len(sequence):
            raise Blocked("Incomplete board run")
        if scenario == JOURNEY and any(
            step.get("action") != expected["action"] or
            (expected["action"] == "expect" and step.get("matched") is not True)
            for step, expected in zip(steps, policy.journey["steps"])
        ):
            raise Blocked("Incomplete static proof")
        if not valid_proof(scenario, steps):
            raise Blocked("Incomplete board proof")
    attempt["status"] = "passed"


def ui_quality_summary(steps: list[dict]) -> dict:
    """Aggregate deterministic UI layout & PAINTED probe results across steps.

    Preserves ``unknown`` status if any probe timed out or crashed instead of
    converting infrastructure failure into a product-defect verdict.
    """
    probed = [step.get("uiMetrics") for step in steps if isinstance(step.get("uiMetrics"), dict)]
    if not probed:
        return {"status": "not_probed", "issues": [], "steps_probed": 0, "min_painted_ratio": None}
    unknowns = [item for item in probed if item.get("status") != "ok"]
    if unknowns:
        first = unknowns[0]
        return {
            "status": "unknown",
            "failure_stage": first.get("failure_stage", "browser_probe"),
            "exception_type": first.get("exception_type", "UnknownProbeError"),
            "error": first.get("error", ""),
            "issues": [],
            "steps_probed": len(probed),
            "min_painted_ratio": None,
        }
    issues = sorted({issue for item in probed for issue in (item.get("issues") or [])})
    ratios = [
        float(item["painted_ratio"])
        for item in probed
        if isinstance(item.get("painted_ratio"), (int, float))
    ]
    return {
        "status": "failed" if issues else "passed",
        "issues": issues,
        "steps_probed": len(probed),
        "min_painted_ratio": min(ratios) if ratios else 1.0,
        "metrics_by_step": [item.get("metrics") or {} for item in probed],
    }


_BROWSER_RESOURCE_GATE = None


def _browser_resource_gate():
    global _BROWSER_RESOURCE_GATE
    if _BROWSER_RESOURCE_GATE is None:
        from zf.runtime.live_preflight import DualResourceGate

        _BROWSER_RESOURCE_GATE = DualResourceGate(model_concurrency=4, verify_concurrency=1)
    return _BROWSER_RESOURCE_GATE


def run_ui_layout_probe(
    policy: BrowserConfig,
    files: dict[str, str],
    *,
    entry: str = "index.html",
    engine: str = "playwright",
    timeout_seconds: float = 35.0,
) -> dict:
    """Run one standalone containerized deterministic UI layout & PAINTED probe."""
    from dataclasses import replace

    probe_policy = replace(
        policy,
        recording="off",
        journey={"entry": entry, "steps": []},
    )
    deadline = time.monotonic() + max(5.0, float(timeout_seconds))
    try:
        with _browser_resource_gate().acquire_verify(timeout=max(5.0, float(timeout_seconds))):
            with session(probe_policy, engine, files, deadline, lambda: False) as (hello, exchange):
                result = exchange("ui_probe")
                summary = ui_quality_summary([result])
                return {
                    "engine": engine,
                    "image": hello.get("image", ""),
                    "startup_ms": hello.get("startup_ms", 0),
                    "ui_metrics": result.get("uiMetrics") or {},
                    "summary": summary,
                    "data_hash": result.get("dataHash", ""),
                }
    except (Blocked, TimeoutError) as exc:
        return {
            "engine": engine,
            "summary": {
                "status": "unknown",
                "failure_stage": "browser_probe",
                "exception_type": type(exc).__name__,
                "error": str(exc),
                "issues": [],
            },
        }
