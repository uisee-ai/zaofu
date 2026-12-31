"""Tests for T11 shared provider home, concurrency locks, and project session adoption."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from zf.core.config.schema import RoleConfig
from zf.runtime.provider_home_shared import (
    adopt_manual_session_for_task,
    discover_project_native_sessions,
    ensure_claude_workspace_trusted,
    ensure_shared_codex_home_warm,
    purge_claude_session_entries_locked,
    resolve_codex_home,
)


def test_claude_workspace_trust_survives_16_concurrent_processes(tmp_path: Path) -> None:
    """Fix for T10-reproduced 90% lost-update / 20% corruption race on ~/.claude.json."""
    claude_cfg = tmp_path / ".claude.json"
    claude_cfg.write_text('{"projects": {}}\n', encoding="utf-8")
    src_root = Path(__file__).resolve().parents[1] / "src"
    worker_code = "\n".join([
        "import sys, time",
        "from pathlib import Path",
        f"sys.path.insert(0, {str(src_root)!r})",
        "from zf.runtime.provider_home_shared import ensure_claude_workspace_trusted",
        "start_at = float(sys.argv[3])",
        "while time.time() < start_at:",
        "    time.sleep(0.001)",
        "ok = ensure_claude_workspace_trusted(Path(sys.argv[2]), claude_config=Path(sys.argv[1]))",
        "assert ok",
    ])
    workers = 16
    targets = [tmp_path / "workdirs" / f"dev-lane-{i}" / "project" for i in range(workers)]
    for t in targets:
        t.mkdir(parents=True)

    start_at = time.time() + 0.15
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", worker_code, str(claude_cfg), str(target), str(start_at)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for target in targets
    ]
    for p in procs:
        out, err = p.communicate(timeout=15)
        assert p.returncode == 0, f"worker failed: {out} {err}"

    doc = json.loads(claude_cfg.read_text(encoding="utf-8"))
    projects = doc["projects"]
    assert len(projects) == workers
    for target in targets:
        assert projects[str(target.resolve())]["hasTrustDialogAccepted"] is True

    # Also verify locked session purge
    first_key = str(targets[0].resolve())
    projects[first_key]["lastSessionId"] = "sess-stale-1"
    claude_cfg.write_text(json.dumps(doc), encoding="utf-8")
    cleared = purge_claude_session_entries_locked("sess-stale-1", claude_config=claude_cfg)
    assert cleared == [f"{first_key}.lastSessionId"]
    after = json.loads(claude_cfg.read_text(encoding="utf-8"))
    assert after["projects"][first_key]["lastSessionId"] == ""


def test_shared_codex_home_cold_start_warmup_serializes_16_concurrent_callers(tmp_path: Path) -> None:
    """Fix for T10-reproduced 23/24 concurrent cold-start SQLite migration crash."""
    codex_home = tmp_path / "shared-codex-home"
    init_calls = 0
    init_lock = threading.Lock()
    barrier = threading.Barrier(16)

    def fake_initializer(target: Path) -> bool:
        nonlocal init_calls
        with init_lock:
            init_calls += 1
        time.sleep(0.05)
        (target / "state_5.sqlite").write_bytes(b"sqlite-warm")
        return True

    def worker(_idx: int) -> dict:
        barrier.wait(timeout=5.0)
        return ensure_shared_codex_home_warm(codex_home, initializer=fake_initializer)

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(worker, range(16)))

    assert all(r["ok"] for r in results)
    assert init_calls == 1
    assert sum(1 for r in results if r["warmed"]) == 1
    assert sum(1 for r in results if r["already_ready"]) == 15


def test_spawn_coordinator_shared_codex_home_creates_zero_per_role_homes(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from zf.core.events.log import EventLog
    from zf.core.state.role_sessions import RoleSessionRegistry
    from zf.runtime.spawn_coordinator import SpawnCoordinator

    project_root = tmp_path / "repo"
    project_root.mkdir()
    state_dir = project_root / ".zf"
    state_dir.mkdir()
    shared_home = tmp_path / "svc-codex-home"
    shared_home.mkdir()
    (shared_home / "state_5.sqlite").write_bytes(b"warm")
    personal_config = shared_home / "config.toml"
    personal_config.write_text("# operator config untouched\n", encoding="utf-8")

    monkeypatch.setenv("ZF_PROVIDER_HOME_MODE", "service_shared")
    monkeypatch.setenv("ZF_SERVICE_CODEX_HOME", str(shared_home))

    coord = SpawnCoordinator(
        state_dir=state_dir,
        project_root=project_root,
        transport=object(),  # type: ignore[arg-type]
        registry=RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root),
        event_log=EventLog(state_dir / "events.jsonl"),
    )
    role = RoleConfig(name="dev", instance_id="dev-lane-3", backend="codex")
    resolved = coord._prepare_codex_home(role)

    assert resolved == shared_home.resolve()
    assert not (state_dir / "workdirs" / "dev-lane-3" / "codex-home").exists()
    assert personal_config.read_text(encoding="utf-8") == "# operator config untouched\n"

    # Legacy private mode stays default when env unset
    monkeypatch.delenv("ZF_PROVIDER_HOME_MODE")
    legacy_path, legacy_scope = resolve_codex_home(state_dir=state_dir, role_instance_id="dev-lane-3")
    assert legacy_scope == "legacy_private"
    assert legacy_path == state_dir / "workdirs" / "dev-lane-3" / "codex-home"


@pytest.mark.parametrize("case", [
    "root", "linked", "candidate", "candidate_sibling", "missing", "mismatch", "relative", "external", "unrelated",
    "untrusted", "untrusted_worker", "invalid_config", "service_shared", "codex-app-server",
])
def test_codex_folder_consent_is_process_and_project_scoped(
    case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tomllib
    from unittest.mock import Mock

    from zf.core.config.schema import ZfConfig
    from zf.core.state.role_sessions import RoleSessionRegistry
    from zf.runtime.spawn_coordinator import SpawnCoordinator
    from zf.runtime.transport import TransportAdapter

    root = tmp_path / 'my.project "one"'
    root.mkdir()
    state = root / ".trial"
    state.mkdir()
    cfg = ZfConfig()
    cfg.runtime.provider_home.mode = "user_shared"
    cfg.runtime.workdirs.root = str(state / "custom-workers")
    monkeypatch.setenv("HOME", str(tmp_path))
    home = tmp_path / "shared"
    home.mkdir()
    (home / "state_5.sqlite").write_bytes(b"warm")
    config = home / "config.toml"
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("ZF_SERVICE_CODEX_HOME", str(home))
    monkeypatch.delenv("ZF_PROVIDER_HOME_MODE", raising=False)
    if case == "service_shared":
        monkeypatch.setenv("ZF_PROVIDER_HOME_MODE", "service_shared")
    monkeypatch.setenv("ZF_CODEX_TRUSTED_PROJECT_ROOT", str(root))
    if case == "missing":
        monkeypatch.delenv("ZF_CODEX_TRUSTED_PROJECT_ROOT")
    elif case == "relative":
        monkeypatch.chdir(root)
        monkeypatch.setenv("ZF_CODEX_TRUSTED_PROJECT_ROOT", ".")
    elif case == "mismatch":
        monkeypatch.setenv("ZF_CODEX_TRUSTED_PROJECT_ROOT", str(root.parent))
    cwd = root
    if case in {"linked", "candidate", "candidate_sibling", "untrusted_worker", "external", "unrelated"}:
        cwd = tmp_path / "external" if case == "external" else state / "custom-workers" / "dev" / "project"
        if case in {"candidate", "candidate_sibling"}:
            cwd = state / "candidates" / "TASK-PRD" / ("worktree" if case == "candidate" else "other")
        subprocess.run(["git", "init", "-q", root], check=True)
        if case == "unrelated":
            subprocess.run(["git", "init", "-q", cwd], check=True)
        else:
            subprocess.run(["git", "-C", root, "-c", "user.email=zf@example.invalid", "-c", "user.name=ZF",
                            "commit", "--allow-empty", "-qm", "test: seed isolated project"], check=True)
            subprocess.run(["git", "-C", root, "worktree", "add", "-q", "--detach", cwd], check=True)
    before = "# operator config\n"
    if case in {"untrusted", "untrusted_worker"}:
        before += f'[projects.{json.dumps(str(cwd))}]\ntrust_level = "untrusted"\n'
    if case == "invalid_config":
        before = "[projects."
    config.write_text(before)
    transport = Mock(spec=TransportAdapter)
    coordinator = SpawnCoordinator(
        state_dir=state, registry=RoleSessionRegistry(state / "role_sessions.yaml", str(root)),
        transport=transport, project_root=str(root), config=cfg,
    )
    role = RoleConfig(name="dev", backend="codex",
                      transport="codex-app-server" if case == "codex-app-server" else "tmux")
    coordinator.spawn(role, cwd=cwd)
    argv = transport.spawn.call_args.args[1]
    overrides = [tomllib.loads(arg)["projects"] for arg in argv if arg.startswith("projects=")]
    expected = [{str(root): {"trust_level": "trusted"}}] if case in {"root", "linked", "candidate"} else []
    assert overrides == expected
    assert config.read_text() == before


def test_project_native_session_discovery_isolates_projects_and_supports_explicit_adoption(
    tmp_path: Path,
) -> None:
    project_a = tmp_path / "proj-a"
    project_b = tmp_path / "proj-b"
    state_a = project_a / ".zf"
    wt_a = state_a / "workdirs" / "tasks" / "R1" / "T17-abc" / "g1" / "project"
    for d in (project_a, project_b, wt_a):
        d.mkdir(parents=True)

    codex_home = tmp_path / "shared-codex"
    sess_dir = codex_home / "sessions" / "2026" / "12" / "07"
    sess_dir.mkdir(parents=True)

    def _write_rollout(name: str, sid: str, cwd: Path) -> None:
        (sess_dir / name).write_text(
            json.dumps({"type": "session_meta", "payload": {"id": sid, "cwd": str(cwd)}}) + "\n",
            encoding="utf-8",
        )

    _write_rollout("rollout-a-main.jsonl", "sid-manual-a", project_a)
    _write_rollout("rollout-a-wt.jsonl", "sid-wt-a", wt_a)
    _write_rollout("rollout-b-other.jsonl", "sid-other-b", project_b)

    found = discover_project_native_sessions(
        project_a,
        state_dir=state_a,
        codex_home=codex_home,
    )
    assert {item["provider_session_id"] for item in found} == {"sid-manual-a", "sid-wt-a"}
    assert all(item["binding_source"] == "discoverable_manual" for item in found)

    # Reject adopting another project's session
    with pytest.raises(ValueError, match="outside authorized"):
        adopt_manual_session_for_task(
            state_dir=state_a,
            project_root=project_a,
            workflow_run_id="R1",
            task_id="T17",
            stage="impl",
            provider="codex",
            provider_session_id="sid-other-b",
            cwd=str(project_b),
        )

    # Explicitly adopt project_a's manual session into R1:T17:impl
    adopted = adopt_manual_session_for_task(
        state_dir=state_a,
        project_root=project_a,
        workflow_run_id="R1",
        task_id="T17",
        stage="impl",
        provider="codex",
        provider_session_id="sid-manual-a",
        cwd=str(project_a),
        display_title="数据库导入修复",
    )
    assert adopted["binding_key"] == "R1:T17:impl"
    assert adopted["binding_source"] == "manual_adopted"
    assert adopted["billing_started_at"]

    # Reject double-adopting an active session under a second task
    with pytest.raises(ValueError, match="active write_owner"):
        adopt_manual_session_for_task(
            state_dir=state_a,
            project_root=project_a,
            workflow_run_id="R1",
            task_id="T18",
            stage="impl",
            provider="codex",
            provider_session_id="sid-manual-a",
            cwd=str(project_a),
        )

    # Discovery now classifies sid-manual-a as manual_adopted bound to R1:T17:impl
    after = discover_project_native_sessions(project_a, state_dir=state_a, codex_home=codex_home)
    by_id = {item["provider_session_id"]: item for item in after}
    assert by_id["sid-manual-a"]["binding_source"] == "manual_adopted"
    assert by_id["sid-manual-a"]["bound_key"] == "R1:T17:impl"
    assert by_id["sid-wt-a"]["binding_source"] == "discoverable_manual"


def test_zf_yaml_runtime_provider_home_wires_single_codex_and_claude_home(
    tmp_path: Path, monkeypatch
) -> None:
    """zf.yaml runtime.provider_home configures one shared Codex + Claude home with zero per-role homes."""
    from zf.core.config.loader import load_config
    from zf.core.state.role_sessions import RoleSessionRegistry
    from zf.runtime.spawn_coordinator import SpawnCoordinator

    monkeypatch.delenv("ZF_PROVIDER_HOME_MODE", raising=False)
    monkeypatch.delenv("ZF_SERVICE_CODEX_HOME", raising=False)
    monkeypatch.delenv("ZF_SERVICE_CLAUDE_CONFIG_DIR", raising=False)

    service_codex = tmp_path / "svc-codex"
    service_codex.mkdir()
    (service_codex / "state_5.sqlite").write_bytes(b"warm")
    service_claude = tmp_path / "svc-claude"

    cfg_path = tmp_path / "zf.yaml"
    cfg_path.write_text(
        (
            'version: "1.0"\n'
            "project:\n"
            "  name: single-home\n"
            "runtime:\n"
            "  provider_home:\n"
            "    mode: service_shared\n"
            f"    service_codex_home: {service_codex}\n"
            f"    service_claude_config_dir: {service_claude}\n"
            "roles:\n"
            "  - name: dev\n"
            "    backend: codex\n"
            "  - name: review\n"
            "    backend: claude-code\n"
        ),
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    assert cfg.runtime.provider_home.mode == "service_shared"

    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", tmp_path)
    coord = SpawnCoordinator(
        config=cfg,
        state_dir=state_dir,
        project_root=tmp_path,
        registry=registry,
        transport=object(),
    )
    resolved_codex = coord._prepare_codex_home(cfg.roles[0])
    assert resolved_codex == service_codex.resolve()
    assert not (state_dir / "workdirs" / "dev" / "codex-home").exists()

    resolved_claude = coord._prepare_claude_home()
    assert resolved_claude == service_claude.resolve()
    wt = tmp_path / "wt-claude"
    wt.mkdir()
    coord._ensure_claude_workspace_trusted(wt)
    trust_data = json.loads((service_claude / ".claude.json").read_text(encoding="utf-8"))
    assert trust_data["projects"][str(wt.resolve())]["hasTrustDialogAccepted"] is True


def test_stateless_codex_hook_shim_ignores_manual_cli_and_routes_managed_env(
    tmp_path: Path, monkeypatch
) -> None:
    """--require-env-token exits 0 silently without ZF_HOOK_TOKEN and routes via ZF_STATE_DIR when set."""
    import argparse
    import io
    from zf.cli import hook_recv
    from zf.core.events.log import EventLog
    from zf.runtime.codex_hooks import render_stateless_codex_hook_shim

    shim = json.loads(render_stateless_codex_hook_shim())
    assert "--require-env-token" in shim["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    assert "--state-dir" not in shim["hooks"]["SessionStart"][0]["hooks"][0]["command"]

    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    monkeypatch.delenv("ZF_HOOK_TOKEN", raising=False)
    monkeypatch.delenv("ZF_STATE_DIR", raising=False)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"session_id": "manual-1"})))
    args = argparse.Namespace(
        event="codex.hook.session_start",
        state_dir=None,
        backend="codex",
        require_env_token=True,
    )
    assert hook_recv.run(args) == 0
    assert not (state_dir / "events.jsonl").exists()

    # Now simulate managed worker with ZF_STATE_DIR + ZF_HOOK_TOKEN + ZF_LAUNCH_NONCE
    monkeypatch.setenv("ZF_STATE_DIR", str(state_dir))
    monkeypatch.setenv("ZF_HOOK_TOKEN", "dev-lane-1")
    monkeypatch.setenv("ZF_LAUNCH_NONCE", "nonce-abc123")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"session_id": "managed-1", "cwd": str(tmp_path)})))
    assert hook_recv.run(args) == 0
    events = EventLog(state_dir / "events.jsonl").read_all()
    matched = [e for e in events if e.type == "codex.hook.session_start"]
    assert len(matched) == 1
    assert matched[0].payload.get("launch_nonce") == "nonce-abc123"
