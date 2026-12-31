"""T12 tests: multiplexed CodexAppServerTransport, takeover lease, skills/extraRoots, and make_transport wiring."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from zf.core.config.loader import load_config
from zf.core.config.schema import ProjectConfig, RoleConfig, ZfConfig
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.transport import DispatchContext, make_transport
from zf.runtime.transport_codex_app_server import (
    CodexAppServerTransport,
    TakeoverLeaseError,
)


class _FakeCodexAppServerClient:
    """In-process deterministic mock of `codex app-server --listen stdio://`."""

    instances: list["_FakeCodexAppServerClient"] = []

    def __init__(self, cmd: list[str], *, cwd: Path, env: dict[str, str], timeout_s: float) -> None:
        self.cmd = cmd
        self.cwd = cwd
        self.env = env
        self.timeout_s = timeout_s
        self.running = False
        self.initialized = False
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.threads: dict[str, dict[str, Any]] = {}
        self._thread_seq = 0
        self._turn_seq = 0
        self._pending_notifications: list[dict[str, Any]] = []
        self.__class__.instances.append(self)

    def is_running(self) -> bool:
        return self.running

    def start(self) -> None:
        self.running = True

    def ensure_initialized(self) -> dict[str, Any]:
        self.initialized = True
        return {"codexHome": self.env.get("CODEX_HOME", "")}

    def request(self, method: str, params: dict[str, Any] | None = None, *, timeout_s: float | None = None) -> dict[str, Any]:
        body = dict(params or {})
        self.calls.append((method, body))
        if method == "thread/start":
            self._thread_seq += 1
            tid = f"019a-thread-{self._thread_seq:03d}"
            self.threads[tid] = {"id": tid, "cwd": body.get("cwd", "")}
            return {"thread": self.threads[tid]}
        if method == "thread/resume":
            tid = str(body.get("threadId") or "")
            if tid in self.threads:
                return {"thread": self.threads[tid]}
            raise RuntimeError(f"unknown thread: {tid}")
        if method == "turn/start":
            self._turn_seq += 1
            turn_id = f"turn-{self._turn_seq:03d}"
            self._pending_notifications.append({
                "method": "thread/tokenUsage/updated",
                "params": {"threadId": body.get("threadId"), "input_tokens": 120, "output_tokens": 40},
            })
            return {"turn": {"id": turn_id}}
        if method in {"turn/interrupt", "turn/steer", "skills/extraRoots/set", "thread/compact/start"}:
            return {"ok": True}
        return {}

    def drain_notifications(self) -> list[dict[str, Any]]:
        out = list(self._pending_notifications)
        self._pending_notifications.clear()
        return out

    def close(self) -> None:
        self.running = False


def test_multiplexed_8_plus_8_lanes_share_one_app_server_and_enforce_single_writer_takeover(
    tmp_path: Path,
) -> None:
    _FakeCodexAppServerClient.instances.clear()
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    shared_home = tmp_path / "shared-codex-home"
    shared_home.mkdir()
    (shared_home / "state_5.sqlite").write_bytes(b"warm")

    registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", tmp_path)
    transport = CodexAppServerTransport(
        state_dir,
        registry,
        project_root=tmp_path,
        codex_home=shared_home,
        provider_home_scope="service_shared",
        client_factory=_FakeCodexAppServerClient,
    )

    skill_root = state_dir / "runtime-skills" / "verify" / "abc123"
    skill_root.mkdir(parents=True)
    transport.configure_extra_skill_roots([skill_root])

    # Spawn 8 impl + 8 verify lanes on ONE single multiplexed app-server client
    roles: list[RoleConfig] = []
    for idx in range(8):
        roles.append(RoleConfig(name="dev", instance_id=f"dev-lane-{idx}", backend="codex", transport="codex-app-server", role_kind="writer"))
        roles.append(RoleConfig(name="verify", instance_id=f"verify-lane-{idx}", backend="codex", transport="codex-app-server", role_kind="reader"))

    for role in roles:
        role_cwd = state_dir / "workdirs" / "tasks" / "R1" / f"{role.instance_id}-dir" / "g1" / "project"
        role_cwd.mkdir(parents=True)
        transport.spawn(role, [], cwd=role_cwd)

    assert len(_FakeCodexAppServerClient.instances) == 1
    client = _FakeCodexAppServerClient.instances[0]
    assert len(client.threads) == 16
    assert any(m == "skills/extraRoots/set" for m, _ in client.calls)

    # Dispatch to dev-lane-0 and verify-lane-0
    briefing = state_dir / "briefings" / "t17.md"
    briefing.parent.mkdir(parents=True)
    briefing.write_text("Active task: T17\n", encoding="utf-8")
    transport.send_task(
        "dev-lane-0",
        briefing,
        "implement T17",
        context=DispatchContext(task_id="T17", instance_id="dev-lane-0", attempt_id="att-1"),
    )
    events = transport.poll_events()
    assert any(e.type == "agent.turn.dispatched" for e in events)
    assert any(e.type == "agent.usage" for e in events)

    # Level-3 Human takeover on dev-lane-0: interrupts active turn, locks automatic writes,
    # while dev-lane-1 continues unaffected!
    with pytest.raises(TakeoverLeaseError):
        transport.request_human_takeover("dev-lane-0", owner="kernel")
    takeover = transport.request_human_takeover("dev-lane-0", reason="manual pg debug", task_id="T17")
    assert takeover["ok"] is True
    assert takeover["interrupted_active_turn"] is True
    assert takeover["resume_argv"][:2] == ["codex", "resume"]
    assert transport.attach_handle("dev-lane-0").argv == takeover["resume_argv"]
    assert any(m == "turn/interrupt" for m, _ in client.calls)

    # Automatic dispatch & steer on taken-over role MUST fail-closed with TakeoverLeaseError
    with pytest.raises(TakeoverLeaseError):
        transport.send_task("dev-lane-0", briefing, "should fail while human owns lease")
    with pytest.raises(TakeoverLeaseError):
        transport.steer_turn("dev-lane-0", "should also fail")

    # Other lane (dev-lane-1) continues dispatching normally!
    transport.send_task("dev-lane-1", briefing, "implement T18")

    for invalid in (None, True, 1.5, "1"):
        with pytest.raises(TakeoverLeaseError):
            transport.release_human_takeover("dev-lane-0", expected_generation=invalid)
    # Wrong generation release rejected; matching generation releases cleanly
    with pytest.raises(TakeoverLeaseError):
        transport.release_human_takeover("dev-lane-0", expected_generation=999)
    released = transport.release_human_takeover("dev-lane-0", expected_generation=takeover["lease_generation"], task_id="T17")
    assert released["write_owner"] == "kernel"

    with pytest.raises(TakeoverLeaseError):
        transport.release_human_takeover("dev-lane-0", expected_generation=takeover["lease_generation"])
    # Automatic dispatch resumes cleanly after release
    transport.send_task("dev-lane-0", briefing, "continue after human return")
    takeover_events = [e.type for e in transport.poll_events()]
    assert "task.attempt.takeover.granted" in takeover_events
    assert "task.attempt.takeover.released" in takeover_events

    transport.shutdown()
    assert not transport.is_session_running()


def test_codex_app_server_transport_restart_resumes_persisted_thread(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    clients: list[_FakeCodexAppServerClient] = []

    def _factory(argv, *, cwd, env, timeout_s):
        c = _FakeCodexAppServerClient(argv, cwd=cwd, env=env, timeout_s=timeout_s)
        clients.append(c)
        return c

    wt = tmp_path / "wt-resume"
    wt.mkdir()
    role = RoleConfig(name="dev", instance_id="dev-1", backend="codex", transport="codex-app-server")

    t1 = CodexAppServerTransport(
        state_dir,
        RoleSessionRegistry(state_dir / "role_sessions.yaml", tmp_path),
        project_root=tmp_path,
        codex_home=tmp_path / "codex-home",
        provider_home_scope="legacy_private",
        client_factory=_factory,
    )
    t1.spawn(role, [], cwd=wt)
    tid1 = t1.attach_handle("dev-1").argv[2]
    t1.shutdown()

    t2 = CodexAppServerTransport(
        state_dir,
        RoleSessionRegistry(state_dir / "role_sessions.yaml", tmp_path),
        project_root=tmp_path,
        codex_home=tmp_path / "codex-home",
        provider_home_scope="legacy_private",
        client_factory=_factory,
    )
    t2.spawn(role, [], cwd=wt)
    assert t2.attach_handle("dev-1").argv == ["codex", "resume", tid1]
    assert any(m == "thread/resume" and p.get("threadId") == tid1 for m, p in clients[1].calls)
    t2.shutdown()


def test_make_transport_wires_codex_app_server_from_zf_yaml(tmp_path: Path, monkeypatch) -> None:
    from zf.core.config.loader import ConfigError

    monkeypatch.chdir(tmp_path)
    cfg_path = tmp_path / "zf.yaml"
    cfg_path.write_text(
        (
            'version: "1.0"\n'
            "project:\n"
            "  name: t12-wiring\n"
            "roles:\n"
            "  - name: dev\n"
            "    backend: codex\n"
            "    transport: codex-app-server\n"
            "  - name: review\n"
            "    backend: mock\n"
            "    transport: tmux\n"
        ),
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    composite = make_transport(cfg, dry_run=True)
    assert isinstance(composite.for_role("dev"), CodexAppServerTransport)
    assert not isinstance(composite.for_role("review"), CodexAppServerTransport)

    bad_cfg = tmp_path / "bad.yaml"
    bad_cfg.write_text(
        (
            'version: "1.0"\n'
            "project:\n"
            "  name: t12-bad\n"
            "roles:\n"
            "  - name: dev\n"
            "    backend: claude-code\n"
            "    transport: codex-app-server\n"
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="requires backend=codex"):
        load_config(bad_cfg)


@pytest.mark.skipif(shutil.which("codex") is None, reason="codex CLI not installed")
def test_codex_app_server_transport_real_isolated_multicwd_and_resume(tmp_path: Path) -> None:
    """Zero-token real codex-cli protocol smoke: warm shared home + 2 distinct cwds + restart recovery."""
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    codex_home = tmp_path / "isolated-codex-home"
    wt1 = tmp_path / "wt1"
    wt2 = tmp_path / "wt2"
    wt1.mkdir()
    wt2.mkdir()
    skill_root = state_dir / "runtime-skills" / "demo" / "v1"
    (skill_root / "t12-skill").mkdir(parents=True)
    (skill_root / "t12-skill" / "SKILL.md").write_text(
        "---\nname: t12-skill\ndescription: t12 smoke\n---\n# T12\n",
        encoding="utf-8",
    )

    registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", tmp_path)
    transport = CodexAppServerTransport(
        state_dir,
        registry,
        project_root=tmp_path,
        codex_home=codex_home,
        provider_home_scope="service_shared",
    )
    try:
        transport.configure_extra_skill_roots([skill_root])
        r1 = RoleConfig(name="dev", instance_id="dev-1", backend="codex", transport="codex-app-server")
        r2 = RoleConfig(name="verify", instance_id="verify-1", backend="codex", transport="codex-app-server", role_kind="reader")
        transport.spawn(r1, [], cwd=wt1)
        transport.spawn(r2, [], cwd=wt2)

        argv1 = transport.attach_handle("dev-1").argv
        argv2 = transport.attach_handle("verify-1").argv
        assert argv1[:2] == ["codex", "resume"]
        assert argv2[:2] == ["codex", "resume"]
        assert argv1[2] != argv2[2]
        tid1 = argv1[2]
        assert RoleSessionRegistry(state_dir / "role_sessions.yaml", tmp_path)._meta["dev-1"]["provider_session_id"] == tid1
    finally:
        transport.shutdown()

    # Restart a fresh transport instance: a 0-turn Codex thread has no rollout file on disk yet,
    # so thread/resume fails with "no rollout found" and spawn() must fall back cleanly to a live thread.
    transport2 = CodexAppServerTransport(
        state_dir,
        RoleSessionRegistry(state_dir / "role_sessions.yaml", tmp_path),
        project_root=tmp_path,
        codex_home=codex_home,
        provider_home_scope="service_shared",
    )
    try:
        transport2.spawn(r1, [], cwd=wt1)
        argv_after = transport2.attach_handle("dev-1").argv
        assert argv_after[:2] == ["codex", "resume"]
        assert len(argv_after[2]) >= 16
        assert transport2.is_alive("dev-1") is True
    finally:
        transport2.shutdown()
