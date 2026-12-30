"""Exercise the installed single-file launcher with a simulated Docker boundary."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
from threading import Barrier

import pytest


LAUNCHER = Path(__file__).parents[1] / "scripts" / "agent-browser-recovery"
IMAGE = "sha256:" + "a" * 64


class Docker:
    """Emulate the mounted files, daemon reuse and exec return codes."""

    barrier = None
    status = 0
    owner = None

    def __init__(self):
        self.active = {}
        self.launches = []
        self.scripts = []
        self.executions = []

    def __call__(self, argv, *, env, **kwargs):
        executable, op, *args = argv
        assert executable == "/usr/bin/docker"
        assert set(env) == {"PATH", "LANG"}
        code = 0
        output = ""
        if op == "container":
            output = args[-1]
            code = int(output not in self.active)
        elif op == "run":
            self.launches.append(args)
            output = args[args.index("--name") + 1]
            directory = next(x for x in args if x.endswith(":/out"))
            self.active[output] = Path(directory.removesuffix(":/out"))
        elif op == "inspect":
            output = (self.owner or args[-1].split("-")[-1]) + " " + IMAGE
        elif op == "stop":
            self.active.pop(args[-1])
        elif op == "exec":
            self.executions.append(args)
            work = self.active[args[1]]
            if self.barrier:
                self.barrier.wait(timeout=3)
            if "--init-script" in args:
                file = Path(args[args.index("--init-script") + 1])
                assert file.parent == Path("/out")
                self.scripts.append((work / file.name).read_bytes())
            if "screenshot" in args:
                file = Path(args[args.index("screenshot") + 1])
                assert file.parent == Path("/out")
                (work / file.name).write_bytes(b"reader screenshot")
            code = self.status
        else:
            pytest.fail(op)
        return subprocess.CompletedProcess(argv, code, output.encode())


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    root = tmp_path / "browser" / "recovery"
    root.mkdir(mode=0o700, parents=True)
    (root / "image").write_text(IMAGE)
    (root / "chromium-path").write_text("/chrome")
    evidence = tmp_path / "evidence"
    evidence.mkdir(mode=0o700)
    out = root.parent / "isolated-0123456789abcdef"
    monkeypatch.setenv("AGENT_BROWSER_OUT_DIR", str(out))
    monkeypatch.setenv("ZF_EVIDENCE_DIR", str(evidence))
    monkeypatch.setenv("AGENT_BROWSER_SESSION", "reader")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    for name in ("ARGS", "CDP", "EXECUTABLE_PATH", "AUTO_CONNECT"):
        monkeypatch.delenv(f"AGENT_BROWSER_{name}", raising=False)
    monkeypatch.setenv("ZF_CHROME", "/not-the-approved-browser")
    monkeypatch.setenv("DOCKER_HOST", "tcp://untrusted")
    docker = Docker()
    main = runpy.run_path(str(LAUNCHER))["main"]
    monkeypatch.setattr(subprocess, "run", docker)
    return lambda *args: main(root, list(args)), docker, evidence, out


def test_frozen_reader_calls_forward_script_and_publish_only_successful_screenshots(bundle, tmp_path):
    run, docker, evidence, out = bundle
    scratch = tmp_path / "scratch"
    scratch.mkdir(mode=0o700)
    script = scratch / "measure.js"
    script.write_bytes(b"window.start = performance.now()")
    assert run("--session", "reader", "--json", "--init-script", str(script), "open", "about:blank") == 0
    assert docker.scripts == [script.read_bytes()]
    assert run("open", "http://127.0.0.1:18731/attention?q=test") == 0
    assert run("eval", "window.secret") == 0
    target = evidence / "visible.png"
    docker.status = 1
    assert run("screenshot", str(target)) == 1
    assert not target.exists()
    docker.status = 0
    assert run("screenshot", str(target), "--full") == 0
    assert target.read_bytes() == b"reader screenshot"
    assert all(not list(d.iterdir()) for d in docker.active.values())
    assert run("--json", "close") == 0
    assert not docker.active
    launch, = docker.launches
    assert {"--read-only", "--pull=never", "no-new-privileges", "ZF_CHROME=/chrome", IMAGE,
            "AGENT_BROWSER_EXECUTABLE_PATH=/usr/local/bin/zf-chrome"} <= set(launch)
    assert not any(str(evidence) in arg or str(scratch) in arg for arg in launch)
    log = (out / ".sessions.jsonl").read_text()
    assert all(secret not in log for secret in ("secret", "attention", "reader", "visible"))
    assert [json.loads(row)["status"] for row in log.splitlines()] == [0, 0, 0, 1, 0, 0]


def test_parallel_probe_sessions_cannot_read_each_others_files_or_close_each_other(bundle, monkeypatch):
    run, docker, _, out = bundle
    monkeypatch.delenv("ZF_EVIDENCE_DIR")
    docker.barrier = Barrier(2)
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda s: run("--session", s, "open", "chrome://sandbox/"), ["a", "b"])) == [0, 0]
    docker.barrier = None
    assert len(set(docker.active.values())) == 2
    assert run("--session", "a", "close") == run("--session", "a", "close") == 0
    assert len(docker.active) == 1
    assert run("--session", "b", "close") == 0
    assert all(x.name.endswith(".lock") for x in out.iterdir())


@pytest.mark.parametrize("args", [
    ("--args", "--no-sandbox", "open", "about:blank"), ("open", "about:blank", "--disable-setuid-sandbox"),
    ("--no-sandbox", "open", "about:blank"), ("--session", "../outside", "open", "about:blank"),
    ("open", "http://localhost@other.invalid"), ("connect", "9222"), ("open", "about:blank", "--cdp=9222"),
    ("--executable-path", "/other", "open", "about:blank"), ("--config", "override.json", "open", "about:blank"),
    ("screenshot", "../outside.png"), ("screenshot", "existing.png"), ("screenshot", "link.png"),
])
def test_rejects_unsafe_options_and_paths_before_any_browser_is_started(bundle, args):
    run, docker, evidence, _ = bundle
    (evidence / "existing.png").write_bytes(b"original")
    (evidence / "link.png").symlink_to(evidence.parent / "outside.png")
    with pytest.raises(ValueError):
        run(*args)
    assert not docker.launches
    assert (evidence / "existing.png").read_bytes() == b"original"


def test_launch_override_cannot_disable_sandbox_through_environment(bundle, monkeypatch):
    run, docker, _, _ = bundle
    monkeypatch.setenv("AGENT_BROWSER_ARGS", "--no-sandbox")
    with pytest.raises(ValueError, match="launch overrides"):
        run("open", "about:blank")
    assert not docker.launches


def test_rejects_input_link_and_stale_container_identity(bundle):
    run, docker, evidence, _ = bundle
    target = evidence / "init.js"
    target.write_bytes(b"hidden")
    link = evidence / "link.js"
    link.symlink_to(target)
    with pytest.raises(ValueError):
        run("--init-script", str(link), "open", "about:blank")
    assert not docker.launches
    docker.owner = "wrong"
    with pytest.raises(ValueError, match="identity"):
        run("open", "about:blank")
    assert not docker.executions
