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


# ---------------------------------------------------------------------------
# Batch 5.2: events.jsonl payload slimming + `zf prd run` ergonomic CLI
# ---------------------------------------------------------------------------

def test_hook_recv_slims_oversized_tool_input_without_weakening_write_guard(tmp_path: Path, monkeypatch) -> None:
    import argparse
    from zf.cli.hook_recv import run as hook_recv_run
    from zf.core.events.log import EventLog

    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    big_content = "line\n" * 4000  # ~20 KB
    payload = {
        "session_id": "s-slim-1",
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": "src/big.py", "content": big_content},
    }
    monkeypatch.setattr("sys.stdin", type("S", (), {"read": staticmethod(lambda: json.dumps(payload))})())
    rc = hook_recv_run(argparse.Namespace(
        event="codex.hook.pre_tool_use",
        state_dir=str(state_dir),
        backend="codex",
    ))
    assert rc == 0
    events = EventLog(state_dir / "events.jsonl").read_all()
    ev = [e for e in events if e.type == "codex.hook.pre_tool_use"][-1]
    assert ev.payload["tool_input"]["file_path"] == "src/big.py"
    assert ev.payload["tool_input"]["_tool_input_truncated"] is True
    assert ev.payload["tool_input"]["_tool_input_original_bytes"] > 10000
    assert (state_dir / "events.jsonl").stat().st_size < 2000


def test_session_tailer_keeps_agent_events_slim_with_tail_preserved(tmp_path: Path) -> None:
    from zf.core.events.log import EventLog
    from zf.runtime.session_tailer import CodexSessionTailer

    log = EventLog(tmp_path / "events.jsonl")
    tailer = CodexSessionTailer(log)
    raw = json.dumps({
        "type": "response_item",
        "payload": {
            "type": "function_call_output",
            "call_id": "call-1",
            "output": "start\n" + ("noise line\n" * 400) + "==== 18 passed in 0.03s ====",
        },
    })
    tailer._emit_from_line("dev-lane-0", raw)
    events = log.read_all()
    assert len(events) == 1
    content = events[0].payload["content"]
    assert len(content) <= 460
    assert "18 passed in 0.03s" in content


def test_zf_prd_run_preview_propose_and_token_gated_apply(tmp_path: Path, monkeypatch, capsys) -> None:
    import subprocess
    from zf.cli.main import build_parser
    from zf.core.events.log import EventLog
    from zf.core.task.store import TaskStore

    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    (tmp_path / "docs" / "prd").mkdir(parents=True)
    prd = tmp_path / "docs" / "prd" / "mini-calc.md"
    prd.write_text(
        "# Mini Calc PRD\n\n"
        "- Status: approved\n"
        "- Change surface: library\n\n"
        "## Acceptance Criteria\n"
        "- AC-001: Add multiply.\n"
        "- AC-002: Add safe_divide.\n",
        encoding="utf-8",
    )
    (tmp_path / "zf.yaml").write_text(
        "apiVersion: zaofu.dev/v1\n"
        "kind: PrdFlow\n"
        "metadata:\n"
        "  name: prd-run-test\n"
        "  version: '5.1.0'\n"
        "spec:\n"
        "  prdReadiness: approved\n"
        "  planMode: task_map_only\n"
        "  changeSurface: library\n"
        "  lanes: 2\n"
        "  backend: codex\n"
        "---\n"
        "apiVersion: zaofu.dev/v1\n"
        "kind: ZfConfig\n"
        "metadata:\n"
        "  name: prd-run-test\n"
        "  version: '5.1.0'\n"
        "spec:\n"
        "  version: '5.1.0'\n"
        "  project:\n"
        "    name: prd-run-test\n"
        "    state_dir: .zf\n"
        "  workflow:\n"
        "    candidate_quality_source: task_contract_required\n"
        "    kind_routes:\n"
        "      prd:\n"
        "        pattern_id: prd-plan\n"
        "        default_tier: standard\n"
        "    dag:\n"
        "      external_triggers: [prd.requested]\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)
    (tmp_path / ".zf").mkdir()

    monkeypatch.chdir(tmp_path)
    parser = build_parser()

    # 1. Preview mode does NOT mutate kanban.json
    args = parser.parse_args(["prd", "run", "docs/prd/mini-calc.md", "--format", "json"])
    rc = args.func(args)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["status"] == "preview"
    assert out["prd_ref"] == "docs/prd/mini-calc.md"
    assert out["acceptance_ids"] == ["AC-001", "AC-002"]
    assert not (tmp_path / ".zf" / "kanban.json").exists()

    # 2. --apply WITHOUT valid token MUST fail closed (exit code 3), never weakening admission gate
    monkeypatch.setenv("ZF_WORKFLOW_ACTION_TOKEN", "secret-tok-123")
    args_bad = parser.parse_args([
        "prd", "run", "docs/prd/mini-calc.md",
        "--apply", "--authorization-token", "wrong-token", "--format", "json",
    ])
    rc_bad = args_bad.func(args_bad)
    out_bad = json.loads(capsys.readouterr().out)
    assert rc_bad == 3
    assert out_bad["status"] == "authorization_invalid"

    # Keep this authorization test independent of the developer's provider login.
    probes = []

    def provider_probe(backend, *, codex_home: Path | None = None):
        assert codex_home is None or isinstance(codex_home, Path)
        probes.append(backend)
        return backend == "codex", "isolated CLI fixture"

    monkeypatch.setattr("zf.runtime.preflight._probe_provider_auth", provider_probe)
    # 3. --apply WITH valid token executes full canonical propose + apply transaction
    args_ok = parser.parse_args([
        "prd", "run", "docs/prd/mini-calc.md",
        "--apply", "--authorization-ref", "approval:test",
        "--authorization-token", "secret-tok-123",
        "--format", "json",
    ])
    rc_ok = args_ok.func(args_ok)
    out_ok = json.loads(capsys.readouterr().out)
    assert probes and set(probes) == {"codex"}
    assert rc_ok == 0
    assert out_ok["ok"] is True
    assert TaskStore(tmp_path / ".zf" / "kanban.json").get("PRD-MINI-CALC") is not None
    etypes = [e.type for e in EventLog(tmp_path / ".zf" / "events.jsonl").read_all()]
    assert "operator.action.proposed" in etypes
    assert "workflow.invoke.accepted" in etypes or "workflow.invoke.requested" in etypes


def test_codex_app_server_starts_fresh_thread_on_cwd_or_credential_rotation_and_dedupes_usage(
    tmp_path: Path,
) -> None:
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
    )
    wt_task = tmp_path / "wt-task"
    wt_cand = tmp_path / "wt-cand"
    wt_task.mkdir()
    wt_cand.mkdir()

    transport.spawn(role, ["env", "ZF_ARTIFACT_READ_TOKEN_FILE=/tmp/tok-1", "codex"], cwd=wt_task)
    tid1 = transport.attach_handle("verify-lane-0").argv[2]

    # Duplicate tokenUsage notifications with identical totalTokens are deduplicated
    clients[0].push_notification({
        "method": "thread/tokenUsage/updated",
        "params": {"threadId": tid1, "turnId": "t1", "tokenUsage": {"total": {"totalTokens": 5000}}},
    })
    clients[0].push_notification({
        "method": "thread/tokenUsage/updated",
        "params": {"threadId": tid1, "turnId": "t1", "tokenUsage": {"total": {"totalTokens": 5000}}},
    })
    clients[0].push_notification({
        "method": "thread/tokenUsage/updated",
        "params": {"threadId": tid1, "turnId": "t1", "tokenUsage": {"total": {"totalTokens": 8000}}},
    })
    usage_evs = [e for e in transport.poll_events() if e.type == "agent.usage"]
    assert [e.payload["total_tokens"] for e in usage_evs] == [5000, 8000]

    # Simulate task completion rotation + candidate worktree respawn with rotated credential file
    transport.terminate("verify-lane-0")
    registry.rotate("verify-lane-0")
    transport.spawn(role, ["env", "ZF_ARTIFACT_READ_TOKEN_FILE=/tmp/tok-2", "codex"], cwd=wt_cand)
    tid2 = transport.attach_handle("verify-lane-0").argv[2]

    assert tid2 != tid1
    start_calls = [p for m, p in clients[0].calls if m == "thread/start"]
    assert len(start_calls) == 2
    assert start_calls[-1]["cwd"] == str(wt_cand)
    assert start_calls[-1]["config"]["shell_environment_policy"]["set"]["ZF_ARTIFACT_READ_TOKEN_FILE"] == "/tmp/tok-2"
    assert not any(m == "thread/resume" for m, _ in clients[0].calls)


def test_zf_prd_run_light_route_uses_executable_verification_command(tmp_path: Path, monkeypatch, capsys) -> None:
    import subprocess
    from zf.cli.main import build_parser
    from zf.core.config.loader import load_config
    from zf.core.events import EventLog, EventWriter, ZfEvent
    from zf.core.task.store import TaskStore
    from zf.runtime.light_flow import maybe_synthesize_light_task_map

    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    (tmp_path / "docs" / "prd").mkdir(parents=True)
    (tmp_path / "docs" / "prd" / "billing.md").write_text(
        "# Billing PRD\n\n- AC-1: Reconcile invoices.\n",
        encoding="utf-8",
    )
    (tmp_path / "zf.yaml").write_text(
        "apiVersion: zaofu.dev/v1\n"
        "kind: PrdFlow\n"
        "metadata:\n"
        "  name: prd-light-test\n"
        "  version: '5.2.0'\n"
        "spec:\n"
        "  topology: light\n"
        "  lanes: 1\n"
        "  backend: codex\n"
        "  prdRef: docs/prd/billing.md\n"
        "---\n"
        "apiVersion: zaofu.dev/v1\n"
        "kind: ZfConfig\n"
        "metadata:\n"
        "  name: prd-light-test\n"
        "  version: '5.2.0'\n"
        "spec:\n"
        "  version: '5.2.0'\n"
        "  project:\n"
        "    name: prd-light-test\n"
        "    state_dir: .zf\n"
        "  quality_gates:\n"
        "    static:\n"
        "      enabled: true\n"
        "      required_checks:\n"
        "        - python3 -m compileall -q src tests\n"
        "        - npm --prefix web run typecheck\n"
        "  workflow:\n"
        "    candidate_quality_source: task_contract_required\n"
        "    kind_routes:\n"
        "      prd:\n"
        "        pattern_id: prd-lanes-impl\n"
        "        default_tier: light\n"
        "    dag:\n"
        "      external_triggers: [prd.requested, task_map.ready]\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp_path, check=True)
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()

    monkeypatch.chdir(tmp_path)
    parser = build_parser()
    args = parser.parse_args(["prd", "run", "docs/prd/billing.md", "--propose", "--format", "json"])
    rc = args.func(args)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0, json.dumps(out, ensure_ascii=False)

    store = TaskStore(state_dir / "kanban.json")
    anchor = store.get("PRD-BILLING")
    assert anchor is not None
    # Must NEVER emit prose "Verify all acceptance criteria..." into light-flow verification
    assert anchor.contract.verification == "python3 -m compileall -q src tests"

    cfg = load_config(tmp_path / "zf.yaml")
    log = EventLog(state_dir / "events.jsonl")
    emitted = maybe_synthesize_light_task_map(
        event=ZfEvent(
            type="prd.requested",
            actor="zf-cli",
            task_id="PRD-BILLING",
            payload={"task_id": "PRD-BILLING", "pdd_id": "wf-light", "objective": "Billing PRD"},
        ),
        config=cfg,
        state_dir=state_dir,
        event_writer=EventWriter(log),
        events=[],
        task_store=store,
    )
    assert emitted is not None
    task_map = json.loads((state_dir / "artifacts" / "wf-light" / "task_map.json").read_text())
    cmds = [c["command"] for c in task_map["tasks"][0]["validation"]["commands"]]
    assert cmds == [
        "python3 -m compileall -q src tests",
        "npm --prefix web run typecheck",
    ]



