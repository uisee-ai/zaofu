"""Regression tests for T02 verified audit fixes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from zf.cli.main import main
from zf.cli.start import _acquire_lock
from zf.core.config.loader import load_config, validate_config
from zf.core.errors.circuit_breaker import CircuitBreaker, CircuitState
from zf.core.events.factory import event_log_from_project
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.security.signing import EventSigner


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_config_env_expansion_blocks_yaml_injection_and_ignores_comments(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("ZF_INJ_NAME", "legit\n  state_dir: /injected/from/env")
    monkeypatch.delenv("ZF_UNSET_COMMENT_VAR", raising=False)
    yml = tmp_path / "zf.yaml"
    yml.write_text(
        "# Comment mentioning ${ZF_UNSET_COMMENT_VAR} must not fail\n"
        'version: "1.0"\n'
        "project:\n"
        "  name: ${ZF_INJ_NAME}\n"
        "  state_dir: .zf-safe\n"
        "roles:\n"
        "  - name: dev\n"
        "    backend: claude\n",
        encoding="utf-8",
    )

    cfg = load_config(yml)
    assert cfg.project.state_dir == ".zf-safe"
    assert "state_dir: /injected/from/env" in cfg.project.name


def test_validate_config_handles_non_mapping_sections_and_zero_values(
    tmp_path: Path,
) -> None:
    bad = tmp_path / "zf.yaml"
    bad.write_text(
        'version: "1.0"\n'
        "project:\n  name: demo\n"
        "orchestrator: invalid_scalar\n"
        "roles:\n  - name: dev\n    backend: claude\n",
        encoding="utf-8",
    )
    errors = validate_config(bad)
    assert errors and any("orchestrator" in err for err in errors)

    proj = tmp_path / "zero_proj"
    proj.mkdir()
    (proj / "zf.yaml").write_text(
        'version: "1.0"\n'
        "project:\n  name: demo\n"
        "integrations:\n  feishu:\n    enabled: true\n"
        "roles:\n  - name: dev\n    backend: claude\n",
        encoding="utf-8",
    )
    (proj / "feishu.yaml").write_text(
        "feishu_identity:\n"
        "  enabled: true\n"
        "  replay_window_seconds: 0\n",
        encoding="utf-8",
    )
    cfg = load_config(proj / "zf.yaml")
    assert cfg.integrations.feishu_identity is not None
    assert cfg.integrations.feishu_identity.replay_window_seconds == 0


def test_emit_with_explicit_state_dir_preserves_event_signing(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZF_TEST_SIGN_KEY", "test-hmac-signing-secret")
    (tmp_path / "zf.yaml").write_text(
        'version: "1.0"\n'
        "project:\n  name: signed-proj\n  state_dir: .zf-default\n"
        "security:\n  event_signing:\n    enabled: true\n    secret_env: ZF_TEST_SIGN_KEY\n"
        "roles:\n  - name: dev\n    backend: claude\n",
        encoding="utf-8",
    )
    explicit_dir = tmp_path / ".zf-override"
    explicit_dir.mkdir()

    rc = main([
        "emit",
        "task.created",
        "--actor",
        "dev",
        "--payload",
        '{"title":"ok","status":"backlog"}',
        "--state-dir",
        str(explicit_dir),
    ])
    assert rc == 0
    raw = (explicit_dir / "events.jsonl").read_text(encoding="utf-8")
    assert '"sig"' in raw

    cfg = load_config(tmp_path / "zf.yaml")
    elog = event_log_from_project(explicit_dir, config=cfg)
    events = elog.read_all()
    assert [e.type for e in events] == ["task.created"]


def test_acquire_lock_does_not_truncate_live_pid_on_contention(
    tmp_path: Path,
) -> None:
    lock_file = tmp_path / "loop.lock"
    fh1 = _acquire_lock(lock_file)
    assert fh1 is not None
    try:
        fh1.seek(0)
        fh1.truncate()
        fh1.write("99999")
        fh1.flush()

        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; sys.path.insert(0, 'src'); "
                "from pathlib import Path; "
                "from zf.cli.start import _acquire_lock; "
                f"assert _acquire_lock(Path({str(lock_file)!r})) is None",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert proc.returncode == 0, proc.stderr
        assert lock_file.read_text(encoding="utf-8") == "99999"
    finally:
        fh1.close()


def test_event_log_decode_malformed_envelopes_and_read_all_tamper_safety(
    tmp_path: Path,
) -> None:
    signer = EventSigner(b"test-secret")
    bad_path = tmp_path / "bad.jsonl"
    bad_path.write_text(
        '{"event": {"type": "x"}, "sig": 123}\n'
        '{"event": "not-a-dict", "sig": "abc"}\n',
        encoding="utf-8",
    )
    decoded = EventLog(bad_path, signer=signer).read_all()
    assert [e.type for e in decoded] == ["event.malformed", "event.malformed"]

    signed_path = tmp_path / "signed.jsonl"
    elog = EventLog(signed_path, signer=signer)
    elog.append(ZfEvent(type="task.created", actor="kernel", payload={"nested": {"v": "orig"}}))

    first = elog.read_all()
    first[0].payload["nested"]["v"] = "mutated"
    assert elog.read_all()[0].payload["nested"]["v"] == "orig"

    orig_bytes = signed_path.read_bytes()
    prefix = '{"type":"forged.unsigned","actor":"attacker","payload":{"p":"'
    suffix = '"}}\n'
    pad = len(orig_bytes) - len(prefix.encode()) - len(suffix.encode())
    forged = (prefix + ("x" * max(0, pad)) + suffix).encode()
    assert len(forged) == len(orig_bytes)
    signed_path.write_bytes(forged)
    before = signed_path.stat()
    os.utime(signed_path, ns=(before.st_atime_ns, before.st_mtime_ns))

    assert [e.type for e in elog.read_all()] == ["event.malformed"]


def test_circuit_breaker_fails_closed_on_corrupted_store(tmp_path: Path) -> None:
    cb_path = tmp_path / "breakers.json"
    cb = CircuitBreaker(
        key=("role", "dev"),
        max_failures=1,
        window_seconds=60.0,
        store_path=cb_path,
    )
    cb.record_failure("boom")
    assert cb.state() == CircuitState.OPEN

    cb_path.write_text("{corrupt-json", encoding="utf-8")
    assert cb.state() == CircuitState.OPEN
