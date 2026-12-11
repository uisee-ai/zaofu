"""Batch 6 tests: private tmux socket, owner-claim reaping, remain-on-exit & resilience."""

from __future__ import annotations

import errno
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

from zf.core.config.loader import ConfigError, load_config
from zf.runtime.tmux import (
    PaneStatus,
    TmuxError,
    TmuxSession,
    TmuxTargetGoneError,
    TmuxTransientError,
)
from zf.runtime.tmux_socket import (
    OWNER_PID_FILENAME,
    is_tmux_target_gone,
    owner_is_gone,
    read_owner_claim,
    read_tmux_socket_metadata,
    reap_orphaned_tmux_server,
    resolve_private_tmux_socket,
    write_owner_claim,
    write_tmux_socket_metadata,
)
from zf.runtime.transport import TmuxTransport, make_transport


def _minimal_yaml(session_block: str = "") -> str:
    return f"""version: "2.0"
project:
  name: tmux-sock-test
  state_dir: .zf
{session_block}
roles:
  - name: dev
    backend: mock
    transport: tmux
"""


def test_session_config_defaults_to_private_socket_and_validates_modes(tmp_path: Path):
    cfg_default = tmp_path / "default.yaml"
    cfg_default.write_text(_minimal_yaml(), encoding="utf-8")
    loaded = load_config(cfg_default)
    assert loaded.session.tmux_socket_mode == "private"
    assert loaded.session.tmux_socket_path == ""

    cfg_legacy = tmp_path / "legacy.yaml"
    cfg_legacy.write_text(
        _minimal_yaml("session:\n  tmux_session: zf-leg\n  tmux_socket_mode: legacy\n"),
        encoding="utf-8",
    )
    loaded_legacy = load_config(cfg_legacy)
    assert loaded_legacy.session.tmux_socket_mode == "legacy"

    cfg_bad = tmp_path / "bad.yaml"
    cfg_bad.write_text(
        _minimal_yaml("session:\n  tmux_socket_mode: invalid-mode\n"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="tmux_socket_mode"):
        load_config(cfg_bad)


def test_resolve_private_tmux_socket_respects_unix_path_limit_and_overrides(tmp_path: Path):
    deep_root = tmp_path / ("very-long-repo-segment-" * 6)
    deep_state = deep_root / ".zf-deep-state"

    sock = resolve_private_tmux_socket(
        project_root=deep_root,
        state_dir=deep_state,
        session_name="zf-prod",
        socket_mode="private",
        env={},
    )
    assert sock is not None
    assert len(os.fsencode(str(sock))) <= 100

    # Legacy mode disables private -S socket
    assert resolve_private_tmux_socket(
        project_root=deep_root,
        state_dir=deep_state,
        session_name="zf-prod",
        socket_mode="legacy",
        env={},
    ) is None

    # TMUX_TMPDIR containment when within sun_path limit
    short_tmp = Path("/tmp") / "zf-tdir-short"
    contained = resolve_private_tmux_socket(
        project_root=deep_root,
        state_dir=deep_state,
        session_name="zf-prod",
        socket_mode="private",
        env={"TMUX_TMPDIR": str(short_tmp)},
    )
    assert contained is not None
    assert contained.parent == short_tmp

    # Explicit ZF_TMUX_SOCKET overrides even legacy mode
    override = resolve_private_tmux_socket(
        project_root=deep_root,
        state_dir=deep_state,
        session_name="zf-prod",
        socket_mode="legacy",
        env={"ZF_TMUX_SOCKET": "/tmp/custom-zf.sock"},
    )
    assert override == Path("/tmp/custom-zf.sock")


def test_owner_claim_roundtrip_and_conservative_reaper(tmp_path: Path):
    sock_dir = tmp_path / "sockdir"
    write_owner_claim(sock_dir, pid=os.getpid())
    claim = read_owner_claim(sock_dir)
    assert claim is not None
    assert claim.pid == os.getpid()
    assert not owner_is_gone(claim)

    # Dead PID -> owner_is_gone True when process_alive returns False
    assert owner_is_gone(claim, process_alive=lambda _pid: False) is True

    # Foreign boot_id -> never reap
    bad_dir = tmp_path / "foreign-boot"
    bad_dir.mkdir()
    (bad_dir / OWNER_PID_FILENAME).write_text(
        f"999999\npid_ns={claim.pid_ns}\nboot=different-boot-id\n",
        encoding="utf-8",
    )
    foreign = read_owner_claim(bad_dir)
    assert foreign is not None
    assert owner_is_gone(foreign, process_alive=lambda _pid: False) is False

    # Missing socket file with dead owner still removes stale owner.pid
    stale_dir = tmp_path / "stale"
    write_owner_claim(stale_dir, pid=999999)
    reaped = reap_orphaned_tmux_server(
        stale_dir / "tmux.sock",
        process_alive=lambda _pid: False,
    )
    assert reaped is True
    assert not (stale_dir / OWNER_PID_FILENAME).exists()


def test_tmux_session_private_prefix_attach_handle_and_error_classification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    sock = tmp_path / "private.sock"
    tmux = TmuxSession(
        session_name="zf-priv",
        dry_run=True,
        socket_path=sock,
        remain_on_exit=True,
    )
    tmux.create_session()
    create_cmd = next(c for c in tmux.command_log if "new-session" in c)
    assert f"-S {sock}" in create_cmd
    assert "-f /dev/null" in create_cmd
    assert "remain-on-exit on" in create_cmd
    assert "exit-empty off" in create_cmd

    # Attach handle carries -S <socket>
    handle = TmuxTransport(tmux).attach_handle(None)
    assert handle.argv == ["tmux", "-S", str(sock), "attach-session", "-t", "zf-priv"]

    # Error classification: target gone vs transient EAGAIN retry
    live_tmux = TmuxSession(session_name="zf-priv", dry_run=False, socket_path=sock)
    assert is_tmux_target_gone("no server running on /tmp/x/tmux.sock")

    def raise_gone(*args, **kwargs):
        raise subprocess.CalledProcessError(1, args[0], stderr="can't find session: zf-priv")

    monkeypatch.setattr("zf.runtime.tmux.subprocess.run", raise_gone)
    with pytest.raises(TmuxTargetGoneError):
        live_tmux._run(["tmux", "has-session", "-t", "=zf-priv"])

    # Transient EAGAIN retries and succeeds on 2nd attempt
    calls = {"n": 0}

    def flaky_run(args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError(errno.EAGAIN, "Resource temporarily unavailable")
        return subprocess.CompletedProcess(args, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr("zf.runtime.tmux.subprocess.run", flaky_run)
    monkeypatch.setattr("zf.runtime.tmux.time.sleep", lambda _: None)
    res = live_tmux._run(["tmux", "list-sessions"], capture=True)
    assert res.stdout == "ok\n"
    assert calls["n"] == 2

    # Persistent EAGAIN raises TmuxTransientError
    def always_eagain(*args, **kwargs):
        raise OSError(errno.EAGAIN, "Resource temporarily unavailable")

    monkeypatch.setattr("zf.runtime.tmux.subprocess.run", always_eagain)
    with pytest.raises(TmuxTransientError):
        live_tmux._run(["tmux", "list-sessions"])


def test_send_keys_chunks_large_payload_and_protects_special_key_names():
    tmux = TmuxSession(session_name="zf-chunk", dry_run=True)
    big_text = "x" * 9000
    tmux.send_keys("dev", big_text, enter=False)
    literal_calls = [c for c in tmux.command_log if "send-keys -l -t" in c]
    assert len(literal_calls) == 3  # 4096 + 4096 + 808

    tmux.command_log.clear()
    tmux.send_keys("dev", "Enter", enter=False)
    assert any("send-keys -l -t" in c and "-- Enter" in c for c in tmux.command_log)


def test_pane_status_reports_dead_pane_under_remain_on_exit(monkeypatch: pytest.MonkeyPatch):
    tmux = TmuxSession(session_name="zf-dead", dry_run=False, remain_on_exit=True)
    monkeypatch.setattr(
        tmux,
        "_run",
        lambda args, **kw: subprocess.CompletedProcess(args, 0, stdout="1|5555|137|9|codex\n", stderr=""),
    )
    status = tmux.pane_status("dev")
    assert status == PaneStatus(
        alive=False,
        dead=True,
        pane_pid="5555",
        dead_status=137,
        dead_signal=9,
        current_command="codex",
    )
    assert tmux.pane_alive("dev") is False


def test_socket_metadata_persistence_and_make_transport_wiring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg_path = tmp_path / "zf.yaml"
    cfg_path.write_text(_minimal_yaml("session:\n  tmux_session: zf-wire\n"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ZF_TMUX_SOCKET", raising=False)
    config = load_config(cfg_path)

    transport = make_transport(config, dry_run=True)
    dev_tx = transport.for_role("dev")
    assert isinstance(dev_tx, TmuxTransport)
    assert dev_tx.tmux.socket_path is not None
    assert dev_tx.tmux.remain_on_exit is True

    state_dir = tmp_path / ".zf"
    write_tmux_socket_metadata(
        state_dir,
        socket_path=dev_tx.tmux.socket_path,
        session_name="zf-wire",
        mode="private",
    )
    meta = read_tmux_socket_metadata(state_dir)
    assert meta["socket_path"] == str(dev_tx.tmux.socket_path)
    assert meta["session_name"] == "zf-wire"
    assert meta["mode"] == "private"


@pytest.mark.host
def test_real_private_tmux_server_remain_on_exit_and_orphan_reap():
    if not shutil.which("tmux"):
        pytest.skip("tmux is required for host private-socket test")
    with tempfile.TemporaryDirectory(prefix="zf-b6-sock-") as tmp:
        sock = Path(tmp) / "tmux.sock"
        tmux = TmuxSession(
            session_name="zf-b6-live",
            dry_run=False,
            socket_path=sock,
            remain_on_exit=True,
        )
        try:
            tmux.create_session()
            assert sock.exists()
            assert tmux.has_session()
            tmux.create_window("worker")
            tmux.send_keys("worker", "echo CRASH_MARKER_42; exit 42", submit_delay_s=0.1)

            # Wait for worker shell to exit into dead remain-on-exit pane
            deadline = time.monotonic() + 5.0
            status = tmux.pane_status("worker")
            while time.monotonic() < deadline and not status.dead:
                time.sleep(0.1)
                status = tmux.pane_status("worker")

            assert status.dead is True
            assert status.alive is False
            assert status.dead_status == 42
            assert tmux.pane_alive("worker") is False
            # Crash scrollback is preserved despite process exit!
            captured = tmux.capture_pane("worker", lines=50)
            assert "CRASH_MARKER_42" in captured

            # Simulate orphaned owner claim and verify reaper kills the server
            write_owner_claim(sock.parent, pid=99999999)
            reaped = reap_orphaned_tmux_server(sock, process_alive=lambda _pid: False)
            assert reaped is True
            assert not sock.exists()
            assert not tmux.has_session()
        finally:
            tmux.kill_server()
