"""Short-lived, scenario-scoped MCP bridge for a confirmed browser pilot."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from zf.web.acp_headless import AcpJsonRpcClient
from zf.web.browser_runner import JOURNEY, PERSIST, RESET, SCENARIOS, Blocked

PROMPT = (
    "The user already confirmed this exact browser check. Execute it now, no plan artifact or proposal. "
    "Use only the zfboard MCP board_step tool in this empty workspace. No files, shell or other tools. "
    "Verify the isolated issue board. Call seed, filter, clear, reload, one call per step with op. "
    "After each check the count: 2, 1, 2, 2. Stop on any failure or unexpected response. "
    "Do not repeat an action. End with a short count summary."
)


def _permission(params: dict, expected: str) -> dict:
    call = params.get("toolCall") or {}
    args = {"ServerName": "zfboard", "ToolName": "board_step", "Arguments": {"op": expected}}
    allowed = bool(
        expected
        and call.get("name") == "call_mcp_tool"
        and call.get("rawInput") == args
        and call.get("args", args) == args
    )
    return {"behavior": "allow" if allowed else "deny"}


@contextmanager
def _model(backend, directory, args, expected, deadline, scenario):
    instructions = PROMPT
    if scenario == JOURNEY:
        instructions = (
            "Execute the confirmed local browser journey with the zfboard MCP board_step tool only. "
            "Call op step1, step2, step3, step4 in order, one each. Stop on failure. No other tools."
        )
    if scenario == PERSIST:
        instructions = (
            "The user confirmed this exact check. Use only the zfboard MCP board_step tool. "
            "No files, shell or other tools. Call create, refresh, edit, reload in order, "
            "one call per step with op. Expect one ticket throughout. Stop on failure. Do not retry."
        )
    # CLI credentials remain with the provider, outside the browser. Never pass
    # Dashboard mutation tokens, Git helpers, or the project environment to it.
    env = {
        key: value
        for key, value in os.environ.items()
        if key
        in {
            "PATH",
            "HOME",
            "USER",
            "LANG",
            "CODEX_HOME",
            "OPENAI_API_KEY",
            "CODEX_API_KEY",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
            "SSL_CERT_FILE",
            "XDG_RUNTIME_DIR",
            "DBUS_SESSION_BUS_ADDRESS",
            "XDG_CONFIG_HOME",
        }
    }
    if backend == "codex-headless":
        command = [
            "codex",
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "-s",
            "read-only",
            "-c",
            "mcp_servers.zfboard.command=" + json.dumps(sys.executable),
            "-c",
            "mcp_servers.zfboard.args=" + json.dumps(args),
            "-c",
            'mcp_servers.zfboard.enabled_tools=["board_step"]',
            instructions,
        ]
        proc = subprocess.Popen(
            command,
            cwd=directory,
            env=env,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            yield lambda: proc.poll() is not None
        finally:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
        return
    if backend != "antigravity-headless":
        raise Blocked("Unsupported browser provider")
    client = AcpJsonRpcClient(
        ["agy", "acp"],
        cwd=directory,
        env=env,
        permission_profile="read_only",
        on_permission_request=lambda p: _permission(p, expected()),
    )
    done = threading.Event()

    def prompt():
        try:
            client.request("initialize", {"protocolVersion": 1, "clientCapabilities": {}}, timeout=15)
            server = {"name": "zfboard", "command": sys.executable, "args": args, "env": []}
            new = client.request("session/new", {"cwd": str(directory), "mcpServers": [server]}, timeout=30)
            session = new["sessionId"]
            client.request("session/set_mode", {"sessionId": session, "modeId": "plan"}, timeout=10)
            client.request(
                "session/prompt",
                {
                    "sessionId": session,
                    "prompt": [
                        {
                            "type": "text",
                            "text": instructions
                            + ' Use call_mcp_tool ServerName="zfboard", ToolName="board_step", '
                            f'Arguments={{"op":"{expected()}"}} for the first step. If unavailable say unavailable and stop.',
                        }
                    ],
                },
                timeout=max(1, deadline - time.monotonic()),
            )
        except Exception:
            # The broker admits only tool receipts, never provider text or raw errors.
            pass
        finally:
            done.set()

    try:
        threading.Thread(target=prompt, daemon=True).start()
        yield done.is_set
    finally:
        done.wait(2)
        client.close()


def browser_provider(backend, calls, budget, scenario=RESET):
    sequence = SCENARIOS[scenario]

    def drive(step, count, deadline, cancelled):
        def expected():
            return sequence[len(calls)] if len(calls) < count else ""

        with TemporaryDirectory(prefix="zf-mcp-") as base, socket.socket(socket.AF_UNIX) as listener:
            folder = Path(base)
            address = str(folder / "control.sock")
            listener.bind(address)
            listener.listen(1)
            listener.settimeout(0.25)
            args = ["-I", str(Path(__file__).with_name("browser_tool.py")), address, *sequence]
            with _model(backend, folder, args, expected, deadline, scenario) as ended:
                while expected():
                    if cancelled() or time.monotonic() >= deadline:
                        raise Blocked("Browser provider stopped or expired")
                    try:
                        connection, _ = listener.accept()
                    except socket.timeout:
                        if ended():
                            raise Blocked("Provider ended before all MCP actions were confirmed")
                        continue
                    with connection:
                        connection.settimeout(3)
                        with connection.makefile("rb") as stream:
                            op = stream.readline(64).decode().strip()
                        if op != expected() or len(calls) >= budget:
                            raise Blocked("Invalid or duplicate browser tool action")
                        receipt = step(op)
                        calls.append({"tool": "zfboard/board_step", **receipt})
                        connection.sendall((json.dumps(receipt) + "\n").encode())

    return drive
