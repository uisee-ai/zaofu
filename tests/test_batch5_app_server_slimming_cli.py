"""Batch 5 tests: codex-app-server turn bridge + hybrid transport, ledger slimming, and zf prd run."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from zf.core.config.loader import load_config
from zf.core.config.schema import RoleConfig
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.transport import DispatchContext, make_transport
from zf.runtime.transport_codex_app_server import (
    CodexAppServerClient,
    CodexAppServerTransport,
)


class _BridgeFakeClient:
    """Fake app-server client supporting on_exit callback and queued notifications."""

    def __init__(self, cmd: list[str], *, cwd: Path, env: dict[str, str], timeout_s: float) -> None:
        self.cmd = cmd
        self.cwd = cwd
        self.env = env
        self.timeout_s = timeout_s
        self.running = False
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._notes: list[dict[str, Any]] = []
        self._on_exit = None
        self._seq = 0

    def set_on_exit(self, cb) -> None:
        self._on_exit = cb

    def is_running(self) -> bool:
        return self.running

    def start(self) -> None:
        self.running = True

    def ensure_initialized(self) -> dict[str, Any]:
        return {}

    def request(self, method: str, params: dict[str, Any] | None = None, *, timeout_s: float | None = None) -> dict[str, Any]:
        body = dict(params or {})
        self.calls.append((method, body))
        if method == "thread/start":
            self._seq += 1
            return {"thread": {"id": f"019a0000-0000-7000-8000-00000000000{self._seq}"}}
        if method == "turn/start":
            self._seq += 1
            return {"turn": {"id": f"turn-{self._seq}"}}
        return {}

    def push_notification(self, note: dict[str, Any]) -> None:
        self._notes.append(note)

    def simulate_crash(self, rc: int = 137) -> None:
        self.running = False
        if self._on_exit is not None:
            self._on_exit(rc, ["fatal: simulated crash"])

    def drain_notifications(self) -> list[dict[str, Any]]:
        out = list(self._notes)
        self._notes.clear()
        return out

    def close(self) -> None:
        self.running = False


def test_codex_app_server_bridges_turn_completed_failed_interrupted_and_process_exit(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    clients: list[_BridgeFakeClient] = []

    def _factory(cmd, *, cwd, env, timeout_s):
        c = _BridgeFakeClient(cmd, cwd=cwd, env=env, timeout_s=timeout_s)
        clients.append(c)
        return c

    registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", tmp_path)
    transport = CodexAppServerTransport(
        state_dir,
        registry,
        project_root=tmp_path,
        codex_home=tmp_path / "codex-home",
        provider_home_scope="legacy_private",
        client_factory=_factory,
        reader_sandbox="container_ro",
    )
    role = RoleConfig(
        name="verify-lane-0",
        instance_id="verify-lane-0",
        backend="codex",
        transport="codex-app-server",
        role_kind="reader",
        model="gpt-6.1-sol",
        model_reasoning_effort="low",
    )
    argv = [
        "env",
        f"ZF_PROJECT_ROOT={tmp_path}",
        f"ZF_STATE_DIR={state_dir}",
        "ZF_ROLE_INSTANCE=verify-lane-0",
        "ZF_RESULT_SUBMIT_TOKEN_FILE=/tmp/tok",
        "codex",
    ]
    transport.spawn(role, argv, cwd=tmp_path)
    client = clients[0]

    # Verify container_ro uses danger-full-access (avoiding bwrap EPERM), sets model, and injects ZF_* env per thread
    start_call = next(p for m, p in client.calls if m == "thread/start")
    assert start_call["sandbox"] == "danger-full-access"
    assert start_call["model"] == "gpt-6.1-sol"
    assert start_call["config"]["shell_environment_policy"]["set"]["ZF_ROLE_INSTANCE"] == "verify-lane-0"
    assert start_call["config"]["shell_environment_policy"]["set"]["ZF_RESULT_SUBMIT_TOKEN_FILE"] == "/tmp/tok"

    tid = transport.attach_handle("verify-lane-0").argv[2]
    assert str(registry.get("verify-lane-0")) == tid  # Valid UUID persisted to registry._entries

    briefing = state_dir / "b.md"
    briefing.write_text("Active task: T1\n", encoding="utf-8")

    # 1. Completed turn
    ctx = DispatchContext(task_id="T1", instance_id="verify-lane-0", attempt_id="att-1", operation_id="op-1", run_id="run-1")
    transport.send_task("verify-lane-0", briefing, "verify T1", context=ctx)
    turn_start = next(p for m, p in client.calls if m == "turn/start")
    assert turn_start["effort"] == "low"
    ev_open = transport.poll_events()
    opened = next(e for e in ev_open if e.type == "provider.turn.opened")
    assert opened.origin == "kernel"
    assert opened.actor == "verify-lane-0"
    assert opened.payload["transport"] == "codex-app-server"

    client.push_notification({
        "method": "turn/completed",
        "params": {"threadId": tid, "turn": {"id": opened.payload["turn_id"], "status": "completed", "error": None}},
    })
    ev_done = transport.poll_events()
    closed = next(e for e in ev_done if e.type == "provider.turn.closed")
    assert closed.origin == "kernel"
    assert closed.actor == "verify-lane-0"
    assert closed.task_id == "T1"
    assert closed.payload["provider_status"] == "completed"
    assert closed.payload["turn_id"] == opened.payload["turn_id"]

    # 2. Failed turn (rate limit) -> classified provider_stop_reason
    transport.send_task("verify-lane-0", briefing, "verify T1 retry", context=ctx)
    opened2 = next(e for e in transport.poll_events() if e.type == "provider.turn.opened")
    client.push_notification({
        "method": "turn/completed",
        "params": {
            "threadId": tid,
            "turn": {
                "id": opened2.payload["turn_id"],
                "status": "failed",
                "error": {"message": "429 rate limit exceeded"},
            },
        },
    })
    closed2 = next(e for e in transport.poll_events() if e.type == "provider.turn.closed")
    assert closed2.payload["provider_status"] == "failed"
    assert closed2.payload["provider_stop_reason"] == "rate_limited"

    # 3. Interrupted turn
    transport.send_task("verify-lane-0", briefing, "verify T1 int", context=ctx)
    opened3 = next(e for e in transport.poll_events() if e.type == "provider.turn.opened")
    client.push_notification({
        "method": "turn/completed",
        "params": {"threadId": tid, "turn": {"id": opened3.payload["turn_id"], "status": "interrupted"}},
    })
    closed3 = next(e for e in transport.poll_events() if e.type == "provider.turn.closed")
    assert closed3.payload["provider_status"] == "cancelled"
    assert closed3.payload["provider_stop_reason"] == "manual_interrupt"

    # 4. Unexpected process crash -> emits failed provider.turn.closed immediately
    transport.send_task("verify-lane-0", briefing, "verify T1 crash", context=ctx)
    opened4 = next(e for e in transport.poll_events() if e.type == "provider.turn.opened")
    client.simulate_crash(rc=137)
    closed4 = next(e for e in transport.poll_events() if e.type == "provider.turn.closed")
    assert closed4.payload["provider_status"] == "failed"
    assert closed4.payload["provider_stop_reason"] == "transport_error"
    assert closed4.payload["provider_event"] == "process_exit"
    assert closed4.payload["exit_code"] == 137
    assert closed4.payload["turn_id"] == opened4.payload["turn_id"]


def test_codex_app_server_client_background_reader_drains_notifications_and_detects_exit(tmp_path: Path) -> None:
    """Real subprocess test proving stdout reader drains async notifications without pipe deadlock and detects exit."""
    script = tmp_path / "fake_app_server.py"
    script.write_text(
        "import json, sys, time\n"
        "for line in sys.stdin:\n"
        "    msg = json.loads(line)\n"
        "    m = msg.get('method')\n"
        "    rid = msg.get('id')\n"
        "    if m == 'initialize':\n"
        "        print(json.dumps({'id': rid, 'result': {}}), flush=True)\n"
        "    elif m == 'turn/start':\n"
        "        print(json.dumps({'id': rid, 'result': {'turn': {'id': 't-async'}}}), flush=True)\n"
        "        time.sleep(0.05)\n"
        "        print(json.dumps({'method': 'turn/completed', 'params': {'threadId': 'th-1', 'turn': {'id': 't-async', 'status': 'completed'}}}), flush=True)\n"
        "        time.sleep(0.05)\n"
        "        sys.exit(42)\n",
        encoding="utf-8",
    )
    exits: list[tuple[int | None, list[str]]] = []
    client = CodexAppServerClient(
        [sys.executable, str(script)],
        cwd=tmp_path,
        timeout_s=5.0,
        on_exit=lambda rc, err: exits.append((rc, err)),
    )
    client.start()
    client.ensure_initialized()
    res = client.request("turn/start", {"threadId": "th-1"})
    assert res["turn"]["id"] == "t-async"

    # Wait briefly without calling request() — background stdout reader must receive turn/completed and exit!
    deadline = time.monotonic() + 3.0
    notes: list[dict[str, Any]] = []
    while time.monotonic() < deadline and (not notes or not exits):
        notes.extend(client.drain_notifications())
        if notes and exits:
            break
        time.sleep(0.02)
    assert any(n.get("method") == "turn/completed" for n in notes)
    assert len(exits) == 1 and exits[0][0] == 42


def test_prd_flow_readonly_transport_hybrid_mode_keeps_dev_on_tmux_and_readers_on_app_server(
    tmp_path: Path, monkeypatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    cfg_path = tmp_path / "zf.yaml"
    cfg_path.write_text(
        "apiVersion: zaofu.dev/v1\n"
        "kind: PrdFlow\n"
        "metadata:\n"
        "  name: hybrid-test\n"
        "  version: '5.1.0'\n"
        "spec:\n"
        "  prdReadiness: approved\n"
        "  planMode: task_map_only\n"
        "  changeSurface: library\n"
        "  readonlyTransport: codex-app-server\n"
        "  lanes: 2\n"
        "  backend: codex\n"
        "---\n"
        "apiVersion: zaofu.dev/v1\n"
        "kind: ZfConfig\n"
        "metadata:\n"
        "  name: hybrid-test\n"
        "  version: '5.1.0'\n"
        "spec:\n"
        "  version: '5.1.0'\n"
        "  project:\n"
        "    name: hybrid-test\n"
        "    state_dir: .zf\n",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    by_id = {r.instance_id: r for r in cfg.roles}
    assert by_id["orchestrator"].transport == "codex-app-server"
    assert by_id["judge-prd"].transport == "codex-app-server"
    assert by_id["verify-lane-0"].transport == "codex-app-server"
    assert by_id["verify-lane-1"].transport == "codex-app-server"
    assert by_id["dev-lane-0"].transport == "tmux"
    assert by_id["dev-lane-1"].transport == "tmux"

    composite = make_transport(cfg, dry_run=True)
    assert isinstance(composite.for_role("orchestrator"), CodexAppServerTransport)
    assert isinstance(composite.for_role("verify-lane-0"), CodexAppServerTransport)
    assert isinstance(composite.for_role("judge-prd"), CodexAppServerTransport)
    assert not isinstance(composite.for_role("dev-lane-0"), CodexAppServerTransport)
