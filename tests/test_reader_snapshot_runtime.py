"""End-to-end tests for ZF-SPEC-005 runtime lifecycle, taint gates, and Web projection."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from zf.core.config.schema import (
    ProjectConfig,
    RoleConfig,
    RuntimeConfig,
    WorkdirConfig,
    ZfConfig,
)
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.call_result_runtime import admit_runtime_call_result
from zf.runtime.cancelled_run_workers import stop_cancelled_dispatch
from zf.runtime.reader_snapshot_runtime import (
    ensure_reader_transport_cwd,
    make_setup_progress_sink,
    persist_role_snapshot_env,
    read_setup_progress,
    reader_snapshot_env_assignments,
    release_reader_snapshot_leases_for_event,
    snapshot_taint_rejection_reason,
    track_active_setup,
)
from zf.runtime.reader_snapshots import ReaderSnapshotPool
from zf.runtime.reader_target_dispatch import pin_reader_target_or_defer
from zf.runtime.setup_execution import SetupTrustStore
from zf.runtime.spawn_coordinator import SpawnCoordinator
from zf.runtime.transport_stream_json import StreamJsonTransport
from zf.runtime.workdirs import WorkdirManager
from zf.web.projections.agents import project_reader_snapshots


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def _init_repo(tmp_path: Path) -> tuple[Path, str, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "zf@example.com")
    _git(repo, "config", "user.name", "ZF")
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "initial")
    c1 = _git(repo, "rev-parse", "HEAD")
    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "second")
    c2 = _git(repo, "rev-parse", "HEAD")
    return repo, c1, c2


def _make_config(
    *,
    setup_script: str = "",
    strategy: str = "commit_snapshot",
    roles: list[RoleConfig] | None = None,
) -> ZfConfig:
    return ZfConfig(
        project=ProjectConfig(
            name="demo",
            state_dir=".zf",
            setup_script=setup_script,
        ),
        roles=roles
        or [
            RoleConfig(
                name="review",
                instance_id="review-1",
                role_kind="reader",
                backend="claude-code",
                transport="stream-json",
                reader_workspace_tier="source_only",
            ),
            RoleConfig(
                name="verify",
                instance_id="verify-1",
                role_kind="reader",
                backend="codex",
                transport="tmux",
                reader_workspace_tier="runnable",
            ),
        ],
        runtime=RuntimeConfig(
            workdirs=WorkdirConfig(
                enabled=True,
                mode="worktree",
                reader_strategy=strategy,
            )
        ),
    )


def test_auto_lease_release_on_fanout_and_run_terminal_events(tmp_path: Path) -> None:
    repo, c1, _ = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    cfg = _make_config()
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)

    review = cfg.roles[0]
    verify = cfg.roles[1]
    l1 = pool.acquire(review, c1, operation_id="op-r1", run_id="run-1", fanout_id="fan-1")
    l2 = pool.acquire(verify, c1, operation_id="op-v1", run_id="run-1", fanout_id="fan-2")
    persist_role_snapshot_env(state_dir, review.instance_id, l1.env_overrides)
    persist_role_snapshot_env(state_dir, verify.instance_id, l2.env_overrides)
    assert Path(l1.lease_path).exists()
    assert Path(l2.lease_path).exists()

    runtime = SimpleNamespace(state_dir=state_dir, project_root=repo, config=cfg)

    # 1. fanout.child.completed releases matching operation lease & clears role-env
    released = release_reader_snapshot_leases_for_event(
        runtime,
        ZfEvent(
            type="fanout.child.completed",
            actor="review-1",
            payload={"role_instance": "review-1", "operation_id": "op-r1"},
            correlation_id="run-1",
        ),
    )
    assert released == 1
    assert not Path(l1.lease_path).exists()
    assert reader_snapshot_env_assignments(state_dir, "review-1") == []
    # verify-1 lease untouched
    assert Path(l2.lease_path).exists()

    # 2. fanout.cancelled releases by fanout_id even without role_instance/operation_id
    released_fanout = release_reader_snapshot_leases_for_event(
        runtime,
        ZfEvent(
            type="fanout.cancelled",
            actor="zf-cli",
            payload={"fanout_id": "fan-2"},
            correlation_id="run-1",
        ),
    )
    assert released_fanout == 1
    assert not Path(l2.lease_path).exists()
    assert reader_snapshot_env_assignments(state_dir, "verify-1") == []

    # 3. run.cancelled releases by run_id alone
    l3 = pool.acquire(review, c1, operation_id="op-r3", run_id="run-99", fanout_id="fan-99")
    assert Path(l3.lease_path).exists()
    released_run = release_reader_snapshot_leases_for_event(
        runtime,
        ZfEvent(
            type="run.cancelled",
            actor="operator",
            payload={"workflow_run_id": "run-99"},
            correlation_id="run-99",
        ),
    )
    assert released_run == 1
    assert not Path(l3.lease_path).exists()


def test_stop_cancelled_dispatch_cancels_setup_and_releases_leases(tmp_path: Path) -> None:
    repo, c1, _ = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    cfg = _make_config()
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)
    review = cfg.roles[0]
    lease = pool.acquire(review, c1, operation_id="op-cancel", run_id="run-c")
    assert Path(lease.lease_path).exists()

    events_path = state_dir / "events.jsonl"
    log = EventLog(events_path)
    writer = EventWriter(log)
    writer.append(
        ZfEvent(
            type="fanout.child.dispatched",
            actor="zf-cli",
            payload={
                "role_instance": "review-1",
                "dispatch_id": "disp-1",
                "operation_id": "op-cancel",
            },
            correlation_id="run-c",
        )
    )

    terminated: list[str] = []

    class _FakeTransport:
        def terminate(self, role_instance: str) -> None:
            terminated.append(role_instance)

        def is_alive(self, role_instance: str) -> bool:
            return False

    states: list[tuple[str, str]] = []
    runtime = SimpleNamespace(
        state_dir=state_dir,
        project_root=repo,
        config=cfg,
        event_log=log,
        event_writer=writer,
        task_store=SimpleNamespace(get=lambda _tid: None),
        transport=_FakeTransport(),
        _set_worker_state=lambda role, st, **_kw: states.append((role, st)),
        _clear_active_task=lambda _role: None,
    )

    cancel_event_obj = ZfEvent(
        type="run.cancelled",
        actor="operator",
        payload={"workflow_run_id": "run-c"},
        correlation_id="run-c",
    )
    with track_active_setup(key="setup-k1", run_id="run-c", role_instance="review-1") as cancel_ev:
        assert not cancel_ev.is_set()
        stop_cancelled_dispatch(
            runtime,
            role_instance="review-1",
            task_id="T-1",
            dispatch_id="disp-1",
            events=[],
            cancellation=cancel_event_obj,
        )
        assert cancel_ev.is_set()

    assert terminated == ["review-1"]
    assert not Path(lease.lease_path).exists()
    assert any(st == "idle" for _, st in states)


def test_setup_cancel_event_and_progress_projection(tmp_path: Path) -> None:
    repo, c1, _ = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    cfg = _make_config(setup_script="sleep 30")
    verify = cfg.roles[1]
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg)
    progress_sink = make_setup_progress_sink(
        state_dir,
        entry_key="run-live:verify-1",
        role_instance="verify-1",
        run_id="run-live",
        commit=c1,
    )
    runtime = SimpleNamespace(state_dir=state_dir, project_root=repo, config=cfg)

    errors: list[Exception] = []

    def _worker() -> None:
        try:
            with track_active_setup(
                key="live-setup",
                run_id="run-live",
                role_instance="verify-1",
            ) as cancel_ev:
                mgr.pin_reader_snapshot(
                    verify,
                    c1,
                    operation_id="op-live",
                    run_id="run-live",
                    cancel_event=cancel_ev,
                    on_progress=progress_sink,
                )
        except Exception as exc:
            errors.append(exc)

    t0 = time.monotonic()
    th = threading.Thread(target=_worker, daemon=True)
    th.start()

    # Wait until setup stage is persisted to workdirs-setup.json, then cancel the run.
    deadline = time.monotonic() + 10.0
    saw_progress = False
    while time.monotonic() < deadline and th.is_alive():
        prog = read_setup_progress(state_dir)
        entry = prog["entries"].get("run-live:verify-1") or {}
        if entry.get("stage") in {"project_setup", "git_checkout", "env_provision"}:
            saw_progress = True
            if entry.get("stage") == "project_setup":
                break
        time.sleep(0.05)

    release_reader_snapshot_leases_for_event(
        runtime,
        ZfEvent(
            type="run.cancelled",
            actor="operator",
            payload={"workflow_run_id": "run-live"},
            correlation_id="run-live",
        ),
    )
    th.join(timeout=10.0)
    elapsed = time.monotonic() - t0

    assert not th.is_alive()
    assert elapsed < 10.0
    assert saw_progress
    assert errors, "cancelled setup must fail instead of succeeding"
    assert "cancelled" in str(errors[0]).lower()
    persisted = read_setup_progress(state_dir)
    assert "run-live:verify-1" in persisted["entries"]


def test_env_injection_stream_json_and_spawn_coordinator(tmp_path: Path) -> None:
    repo, c1, _ = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    cfg = _make_config()
    review = cfg.roles[0]
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)
    lease = pool.acquire(review, c1, operation_id="op-env")

    # 1. StreamJsonTransport gets env_overrides + ZF_ROLE_INSTANCE + updated cwd directly
    class _FakeRegistry:
        def get_or_create(self, _name: str) -> str:
            return "sess-1"

    sj = StreamJsonTransport(state_dir=state_dir, registry=_FakeRegistry())
    sj.register_role(review, cwd=repo)
    runtime = SimpleNamespace(state_dir=state_dir, project_root=repo, config=cfg, transport=sj)
    ready, respawned = ensure_reader_transport_cwd(runtime, review, lease)
    assert ready is True
    assert respawned is False
    assert sj._cwd_by_role["review-1"] == Path(lease.project_path)
    assert sj._env_by_role["review-1"]["PYTHONDONTWRITEBYTECODE"] == "1"
    assert sj._env_by_role["review-1"]["ZF_ROLE_INSTANCE"] == "review-1"
    assert sj._env_by_role["review-1"]["ZF_READER_SCRATCH_DIR"] == lease.scratch_dir

    # 2. SpawnCoordinator reads persisted .role-env assignments into its env_prefix argv
    assignments = reader_snapshot_env_assignments(state_dir, "review-1")
    assert "PYTHONDONTWRITEBYTECODE=1" in assignments
    assert "ZF_ROLE_INSTANCE=review-1" in assignments
    assert f"ZF_READER_SCRATCH_DIR={lease.scratch_dir}" in assignments

    captured_argv: list[list[str]] = []

    class _CaptureTransport:
        def spawn(self, role: RoleConfig, argv: list[str], *, cwd: Path | None = None) -> None:
            captured_argv.append(list(argv))

        def is_alive(self, _role_instance: str) -> bool:
            return False

    registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    coord = SpawnCoordinator(
        state_dir=state_dir,
        project_root=repo,
        config=cfg,
        transport=_CaptureTransport(),
        registry=registry,
    )
    coord.spawn(review, cwd=Path(lease.project_path))
    assert captured_argv
    flat = captured_argv[0]
    assert "PYTHONDONTWRITEBYTECODE=1" in flat
    assert f"ZF_READER_SCRATCH_DIR={lease.scratch_dir}" in flat


def test_tmux_stale_pane_auto_respawn_and_fail_closed_rebind(tmp_path: Path) -> None:
    repo, c1, c2 = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    cfg = _make_config()
    verify = cfg.roles[1]
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)
    lease_c1 = pool.acquire(verify, c1, operation_id="op-c1")
    lease_c2 = pool.acquire(verify, c2, operation_id="op-c2")

    # Case A: live Tmux-style transport sitting in C1 gets terminated & respawned in C2.
    class _FakeTmuxTransport:
        def __init__(self, initial_cwd: Path, *, allow_respawn: bool = True) -> None:
            self._expected_cwds: dict[str, Path] = {"verify-1": initial_cwd}
            self._pane_cwd: dict[str, Path] = {"verify-1": initial_cwd}
            self._alive = True
            self.terminated: list[str] = []
            self.allow_respawn = allow_respawn

        def is_alive(self, role_name: str) -> bool:
            return self._alive and role_name in self._pane_cwd

        def pane_current_path(self, role_name: str) -> str:
            p = self._pane_cwd.get(role_name) if self._alive else None
            return str(p) if p is not None else ""

        def terminate(self, role_name: str) -> None:
            self.terminated.append(role_name)
            self._alive = False
            self._pane_cwd.pop(role_name, None)

        def respawn_into(self, role_name: str, cwd: Path) -> None:
            if self.allow_respawn:
                self._alive = True
                self._pane_cwd[role_name] = cwd
                self._expected_cwds[role_name] = cwd

    tmux_ok = _FakeTmuxTransport(Path(lease_c1.project_path), allow_respawn=True)
    spawned: list[tuple[str, Path]] = []

    def _spawn_ok(role: RoleConfig, *, cwd: Path) -> None:
        spawned.append((role.instance_id, cwd))
        tmux_ok.respawn_into(role.instance_id, cwd)

    rt_ok = SimpleNamespace(
        state_dir=state_dir,
        project_root=repo,
        config=cfg,
        transport=tmux_ok,
        _spawn_role=_spawn_ok,
    )
    ready, respawned = ensure_reader_transport_cwd(rt_ok, verify, lease_c2)
    assert ready is True
    assert respawned is True
    assert tmux_ok.terminated == ["verify-1"]
    assert spawned == [("verify-1", Path(lease_c2.project_path))]

    # Case B: transport cannot rebind -> pin_reader_target_or_defer fails closed & releases lease.
    pool.release_lease(Path(lease_c1.lease_path))
    pool.release_lease(Path(lease_c2.lease_path))
    events_path = state_dir / "events.jsonl"
    log = EventLog(events_path)
    writer = EventWriter(log)

    class _StubbornTmuxTransport:
        def __init__(self, stuck_cwd: Path) -> None:
            self._expected_cwds: dict[str, Path] = {"verify-1": stuck_cwd}
            self._stuck = stuck_cwd

        def is_alive(self, _role_name: str) -> bool:
            return True

        def pane_current_path(self, _role_name: str) -> str:
            return str(self._stuck)

        def terminate(self, _role_name: str) -> None:
            pass  # refuses to die / remains stuck in stale dir

    rt_bad = SimpleNamespace(
        state_dir=state_dir,
        project_root=repo,
        config=cfg,
        transport=_StubbornTmuxTransport(Path(lease_c1.project_path)),
        event_writer=writer,
        event_log=log,
        _fanout_target_ref_is_project_path=lambda _ref: False,
        _spawn_role=lambda _role, **_kw: None,
    )
    ctx = SimpleNamespace(fanout_id="fan-bad", trace_id="run-bad", stage_id="verify")
    child = SimpleNamespace(child_id="ch-1", payload={"operation_id": "op-bad"})
    ok = pin_reader_target_or_defer(
        rt_bad,
        role=verify,
        target_ref=c2,
        context=ctx,
        child=child,
        run_id="run-bad-1",
        causation_id="ev-0",
    )
    assert ok is False
    emitted = log.read_all()
    assert any(
        e.type == "fanout.child.failed" and e.payload.get("reason") == "reader_cwd_rebind_failed"
        for e in emitted
    )
    # Lease acquired during failed dispatch must be cleaned up immediately.
    assert not Path(child.payload["snapshot_lease_path"]).exists()


def test_tainted_snapshot_rejected_in_call_result_admission(tmp_path: Path) -> None:
    repo, c1, _ = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    cfg = _make_config()
    review = cfg.roles[0]
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)
    lease = pool.acquire(review, c1, operation_id="op-taint")

    # Dirty the shared snapshot and mark tainted
    (Path(lease.project_path) / "oops.txt").write_text("mutated!\n", encoding="utf-8")
    quarantine = pool.check_and_quarantine_if_dirty(Path(lease.project_path))
    assert quarantine["tainted"] is True

    events_path = state_dir / "events.jsonl"
    log = EventLog(events_path)
    writer = EventWriter(log)
    runtime = SimpleNamespace(
        state_dir=state_dir,
        project_root=repo,
        config=cfg,
        event_log=log,
        event_writer=writer,
    )

    assert (
        snapshot_taint_rejection_reason(runtime, workdir=lease.project_path)
        == "snapshot_tainted_requires_clean_reverify"
    )
    assert (
        snapshot_taint_rejection_reason(runtime, snapshot_id=lease.snapshot_id)
        == "snapshot_tainted_requires_clean_reverify"
    )

    event = ZfEvent(
        type="review.approved",
        actor="review-1",
        payload={
            "operation_id": "op-taint",
            "request_hash": "req-hash-1",
            "workdir": lease.project_path,
            "snapshot_id": lease.snapshot_id,
        },
        correlation_id="run-taint",
    )
    outcome = admit_runtime_call_result(runtime, event, mode="blocking")
    assert outcome.status == "rejected"
    assert outcome.admitted is False
    assert outcome.issues
    assert outcome.issues[0]["code"] == "snapshot_tainted"
    assert "tainted" in outcome.issues[0]["message"]


def test_web_workdirs_snapshots_readonly_projection_and_route(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from zf.web.server import create_app

    repo, c1, _ = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    cfg = _make_config()
    review = cfg.roles[0]
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)
    lease = pool.acquire(review, c1, operation_id="op-web", run_id="run-web")

    sink = make_setup_progress_sink(
        state_dir,
        entry_key="run-web:review-1",
        role_instance="review-1",
        run_id="run-web",
        commit=c1,
    )
    sink({"snapshot_id": lease.snapshot_id, "tier": "source_only", "stage": "ready", "detail": "ok"})
    digest = "a" * 64
    SetupTrustStore(state_dir).approve(digest, note="verified")

    direct = project_reader_snapshots(state_dir, config=cfg, project_root=repo)
    assert direct["schema"] == "workdirs-snapshots.v1"
    assert direct["strategy"] == "commit_snapshot"
    assert direct["summary"]["total"] == 1
    assert direct["summary"]["active_leases"] == 1
    assert len(direct["setup_progress"]) == 1
    assert any(item["digest"] == digest for item in direct["approved_setup_digests"])

    app = create_app(state_dir, config=cfg, project_root=repo)
    client = TestClient(app)

    # /api/workdirs keeps backward-compatible list response
    resp_legacy = client.get("/api/workdirs")
    assert resp_legacy.status_code == 200
    assert isinstance(resp_legacy.json(), list)

    # /api/workdirs/snapshots returns read-only snapshot pool + setup progress projection
    resp = client.get("/api/workdirs/snapshots")
    assert resp.status_code == 200
    body = resp.json()
    assert body["schema"] == "workdirs-snapshots.v1"
    assert body["strategy"] == "commit_snapshot"
    assert body["summary"]["total"] == 1
    assert body["snapshots"][0]["snapshot_id"] == lease.snapshot_id
    assert body["setup_progress"][0]["stage"] == "ready"
    assert body["approved_setup_digests"][0]["digest"] == digest


def test_prepare_reuses_pinned_non_head_lease_and_scan_uses_source_only(tmp_path: Path) -> None:
    repo, c1, c2 = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    scan_role = RoleConfig(
        name="product-scan",
        instance_id="product-scan",
        role_kind="reader",
        backend="codex",
        transport="tmux",
    )
    verify_role = RoleConfig(
        name="verify-lane-0",
        instance_id="verify-lane-0",
        role_kind="reader",
        backend="codex",
        transport="tmux",
    )
    cfg = _make_config(roles=[scan_role, verify_role])
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg)

    # Catch #3: product-scan defaults to source_only (requires_runnable defaults to False)
    scan_lease = mgr.pin_reader_snapshot(
        scan_role,
        c2,
        operation_id="run-fanout-scan-1",
        run_id="wf-1",
        fanout_id="fan-scan-1",
    )
    assert scan_lease.tier == "source_only"

    # Catch #2: prepare() for on-demand verify role pinned to non-HEAD c1 reuses exact c1 lease
    verify_lease = mgr.pin_reader_snapshot(
        verify_role,
        c1,
        operation_id="run-fanout-verify-1",
        run_id="wf-1",
        fanout_id="fan-verify-1",
    )
    assert verify_lease.tier == "runnable"
    assert verify_lease.commit == c1
    plan = mgr.prepare(verify_role)
    assert plan.project_path == verify_lease.project_path
    assert plan.source_ref == c1

    # No duplicate empty-operation_id lease was minted by prepare()
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)
    verify_row = next(r for r in pool.doctor() if r["snapshot_id"] == verify_lease.snapshot_id)
    assert verify_row["active_leases"] == 1

    # Catch #4: fanout.child.completed with wop-* operation_id + child run_id releases the lease
    runtime = SimpleNamespace(state_dir=state_dir, project_root=repo, config=cfg)
    released = release_reader_snapshot_leases_for_event(
        runtime,
        ZfEvent(
            type="fanout.child.completed",
            actor="zf-cli",
            payload={
                "role_instance": "product-scan",
                "operation_id": "wop-prd-scan-product-scan-999",
                "run_id": "run-fanout-scan-1",
                "fanout_id": "fan-scan-1",
                "workflow_run_id": "wf-1",
            },
            correlation_id="wf-1",
        ),
    )
    assert released == 1
    assert not Path(scan_lease.lease_path).exists()


def test_registered_controller_assembly_preserves_workdirs_snapshot_config(tmp_path: Path) -> None:
    import yaml
    from zf.runtime.workflow_registered_controller import assemble_controller, controller_catalog

    repo, _, _ = _init_repo(tmp_path)
    zaofu_root = Path(__file__).resolve().parents[1]
    (repo / "req.md").write_text("# mini\n", encoding="utf-8")
    docs_in = list(yaml.safe_load_all((zaofu_root / "zf-prd-v5.yaml").read_text(encoding="utf-8")))
    docs_in[0]["spec"]["prdRef"] = "req.md"
    docs_in[1]["spec"]["profile_sources"] = [
        str(zaofu_root / p) for p in docs_in[1]["spec"]["profile_sources"]
    ]
    docs_in[1]["spec"]["skill_sources"] = [
        {"name": "zaofu-skills", "path": str(zaofu_root / "skills"), "mode": "readonly"}
    ]
    docs_in[1]["spec"]["runtime"]["workdirs"] = {
        "enabled": True,
        "mode": "worktree",
        "provision_paths": [],
        "required_paths": [],
        "copy_paths": ["config/local"],
        "copy_max_bytes": 123456,
        "reader_strategy": "commit_snapshot",
        "snapshot_max_retained": 4,
    }
    base_path = repo / "zf.yaml"
    base_path.write_text(yaml.safe_dump_all(docs_in, sort_keys=False), encoding="utf-8")
    _git(repo, "add", "req.md", "zf.yaml")
    _git(repo, "commit", "-m", "add zf.yaml")

    catalog = controller_catalog()
    entry = catalog["zaofu-prd-v5-production-codex"]
    assembled = assemble_controller(
        base_path=base_path,
        short_spec={
            "flow_family": "PrdFlow",
            "parameters": {
                "controller_id": entry["id"],
                "controller_digest": entry["digest"],
                "verification_commands": ["python3 -m compileall -q src"],
            },
        },
        requirement={"source_ref": "req.md", "target_root": "."},
    )
    zf_doc = next(d for d in assembled if d.get("kind") == "ZfConfig")
    wd = zf_doc["spec"]["runtime"]["workdirs"]
    assert wd["reader_strategy"] == "commit_snapshot"
    assert wd["copy_paths"] == ["config/local"]
    assert wd["copy_max_bytes"] == 123456
    assert wd["snapshot_max_retained"] == 4


def test_planner_gets_exclusive_source_only_snapshot_and_plan_docs_do_not_taint(tmp_path: Path) -> None:
    repo, c1, _ = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    planner = RoleConfig(
        name="planner",
        instance_id="planner",
        role_kind="reader",
        backend="codex",
        transport="tmux",
    )
    cfg = _make_config(roles=[planner])
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg)

    lease = mgr.pin_reader_snapshot(planner, c1, operation_id="run-plan-1", run_id="wf-p1", fanout_id="fan-p1")
    assert lease.tier == "source_only"
    assert lease.exclusive is True
    assert lease.snapshot_id.startswith("exclusive/")
    # prepare() reuses the exact pinned exclusive snapshot
    plan = mgr.prepare(planner)
    assert plan.project_path == lease.project_path

    # Authorized untracked docs/plans/* inside planner's exclusive snapshot does NOT taint it
    plan_doc = Path(lease.project_path) / "docs" / "plans" / "prd-plan-planner-plan.md"
    plan_doc.parent.mkdir(parents=True, exist_ok=True)
    plan_doc.write_text("# plan\n", encoding="utf-8")
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)
    check = pool.check_and_quarantine_if_dirty(Path(lease.project_path), actor="planner")
    assert check["tainted"] is False
    assert pool.is_snapshot_tainted(Path(lease.project_path)) is False

    # Mutating a tracked source file STILL taints even an exclusive snapshot
    (Path(lease.project_path) / "app.py").write_text("MUTATED\n", encoding="utf-8")
    check_bad = pool.check_and_quarantine_if_dirty(Path(lease.project_path), actor="planner")
    assert check_bad["tainted"] is True


def test_hook_workdir_scope_frames_resolves_active_snapshot_lease(tmp_path: Path) -> None:
    from zf.cli.hook_workdir_guard import workdir_scope_frames

    repo, c1, _ = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    events_path = state_dir / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    log = EventLog(events_path)

    planner = RoleConfig(
        name="planner",
        instance_id="planner",
        role_kind="reader",
        backend="codex",
        transport="tmux",
    )
    cfg = _make_config(roles=[planner])
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg)
    lease = mgr.pin_reader_snapshot(planner, c1, operation_id="op-plan-hook", run_id="wf-h1", fanout_id="fan-h1")

    # No legacy .zf/workdirs/planner/project exists; scope frames must resolve against the active snapshot.
    assert not (state_dir / "workdirs" / "planner" / "project").exists()
    frames = workdir_scope_frames(
        state_dir,
        log,
        "planner",
        ["artifacts/plan/task_map.json", "docs/plans/plan.md", str(repo / "outside.py")],
        cwd=lease.project_path,
    )
    assert frames["artifacts/plan/task_map.json"] == "artifacts/plan/task_map.json"
    assert frames["docs/plans/plan.md"] == "docs/plans/plan.md"
    assert frames[str(repo / "outside.py")] is None

    # Catch #8: even if lease file is absent (e.g. after dispatch_lost retry), manifest workdir still resolves.
    ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg).release_lease(Path(lease.lease_path))
    EventWriter(log).append(
        ZfEvent(
            type="fanout.child.dispatched",
            actor="zf-cli",
            payload={"fanout_id": "fan-h1", "child_id": "planner", "role_instance": "planner"},
        )
    )
    manifest_dir = state_dir / "fanouts" / "fan-h1"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    (manifest_dir / "manifest.json").write_text(
        json.dumps({
            "fanout_id": "fan-h1",
            "children": [{"child_id": "planner", "role_instance": "planner", "payload": {"workdir": lease.project_path}}],
        }),
        encoding="utf-8",
    )
    frames_after_retry = workdir_scope_frames(
        state_dir,
        log,
        "planner",
        ["artifacts/plan/task_map.json", str(repo / "outside.py")],
        cwd=lease.project_path,
    )
    assert frames_after_retry["artifacts/plan/task_map.json"] == "artifacts/plan/task_map.json"
    assert frames_after_retry[str(repo / "outside.py")] is None


def test_prepare_fanout_synth_reports_relocates_from_manifest_snapshot_workdir(tmp_path: Path) -> None:
    from zf.runtime.fanout_artifact_refs import prepare_fanout_synth_reports

    repo, c1, _ = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    planner = RoleConfig(
        name="planner",
        instance_id="planner",
        role_kind="reader",
        backend="codex",
        transport="tmux",
    )
    cfg = _make_config(roles=[planner])
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg)
    lease = mgr.pin_reader_snapshot(planner, c1, operation_id="op-reloc-1", run_id="wf-r1", fanout_id="fan-r1")

    # Author plan port inside the exclusive snapshot (no legacy workdirs/planner/project exists)
    plan_dir = Path(lease.project_path) / "artifacts" / "plan"
    plan_dir.mkdir(parents=True, exist_ok=True)
    (plan_dir / "task_map.json").write_text('{"tasks": []}\n', encoding="utf-8")

    # Even after lease is released (as happens on fanout.child.completed before synth), manifest holds workdir
    ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg).release_lease(Path(lease.lease_path))

    manifest = {
        "fanout_id": "fan-r1",
        "children": [
            {
                "child_id": "planner",
                "role_instance": "planner",
                "payload": {
                    "workdir": lease.project_path,
                    "snapshot_id": lease.snapshot_id,
                },
            }
        ],
    }
    reports = [
        {
            "child_id": "planner",
            "role_instance": "planner",
            "report": {
                "child_id": "planner",
                "task_map_ref": "artifacts/plan/task_map.json",
                "plan_ports": [
                    {"logical_name": "task_map", "ref": "artifacts/plan/task_map.json"}
                ],
            },
        }
    ]
    prepared = prepare_fanout_synth_reports(
        reports=reports,
        manifest=manifest,
        state_dir=state_dir,
        project_root=repo,
        config=cfg,
        roles=[planner],
    )
    relocated_ref = prepared[0]["report"]["task_map_ref"]
    assert relocated_ref.startswith("artifacts/fanouts/fan-r1/")
    assert (state_dir / relocated_ref).is_file()
    port_ref = prepared[0]["report"]["plan_ports"][0]["ref"]
    assert port_ref == relocated_ref


def test_checkout_reader_ref_and_synth_lease_release_in_commit_snapshot_mode(tmp_path: Path) -> None:
    repo, _c1, c2 = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    critic = RoleConfig(
        name="plan-critic",
        instance_id="plan-critic",
        role_kind="reader",
        backend="codex",
        transport="tmux",
    )
    cfg = _make_config(roles=[critic])
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg)

    # Legacy workdirs/plan-critic/project does not exist in commit_snapshot mode.
    pinned = mgr.checkout_reader_ref(
        critic,
        "HEAD",
        operation_id="run-fan-plan-synth",
        run_id="wf-synth-1",
        fanout_id="fan-plan",
    )
    assert pinned == c2
    assert not (state_dir / "workdirs" / "plan-critic" / "project").exists()

    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)
    assert pool.active_lease_for_role("plan-critic") is not None

    # Completing fanout.synth.completed releases the synth lease cleanly.
    rt = SimpleNamespace(state_dir=state_dir, project_root=repo, config=cfg)
    released = release_reader_snapshot_leases_for_event(
        rt,
        ZfEvent(
            type="fanout.synth.completed",
            actor="plan-critic",
            payload={
                "fanout_id": "fan-plan",
                "trace_id": "wf-synth-1",
                "run_id": "run-fan-plan-synth",
                "role_instance": "plan-critic",
                "status": "completed",
            },
        ),
    )
    assert released == 1
    assert pool.active_lease_for_role("plan-critic") is None


def test_ensure_reader_transport_cwd_uses_orchestrator_ensure_role_active(tmp_path: Path) -> None:
    repo, c1, _ = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    planner = RoleConfig(
        name="planner",
        instance_id="planner",
        role_kind="reader",
        backend="codex",
        transport="tmux",
    )
    cfg = _make_config(roles=[planner])
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)
    lease_1 = pool.acquire(planner, c1, operation_id="op-plan-1")
    lease_2 = pool.acquire(planner, c1, operation_id="op-plan-2")
    assert lease_1.project_path != lease_2.project_path

    class _TmuxStub:
        def __init__(self, initial: Path) -> None:
            self._expected_cwds: dict[str, Path] = {"planner": initial}
            self._cwd: dict[str, Path] = {"planner": initial}
            self._alive = True
            self.terminated: list[str] = []

        def is_alive(self, role_name: str) -> bool:
            return self._alive and role_name in self._cwd

        def pane_current_path(self, role_name: str) -> str:
            return str(self._cwd[role_name]) if self._alive and role_name in self._cwd else ""

        def terminate(self, role_name: str) -> None:
            self.terminated.append(role_name)
            self._alive = False
            self._cwd.pop(role_name, None)

        def respawn(self, role_name: str, cwd: Path) -> None:
            self._alive = True
            self._cwd[role_name] = cwd
            self._expected_cwds[role_name] = cwd

    transport = _TmuxStub(Path(lease_1.project_path))
    cleared: list[str] = []
    activated: list[tuple[str, Path]] = []

    class _RegStub:
        def clear(self, instance_id: str) -> None:
            cleared.append(instance_id)

    def _ensure_active(role: RoleConfig, *, spawn_cwd: Path | None = None) -> bool:
        assert spawn_cwd is not None
        activated.append((role.instance_id, spawn_cwd))
        transport.respawn(role.instance_id, spawn_cwd)
        return True

    rt = SimpleNamespace(
        state_dir=state_dir,
        project_root=repo,
        config=cfg,
        transport=transport,
        _role_lifecycle_registry=lambda: _RegStub(),
        _role_is_on_demand=lambda _role: True,
        _ensure_role_active=_ensure_active,
    )
    ready, respawned = ensure_reader_transport_cwd(rt, planner, lease_2)
    assert ready is True
    assert respawned is True
    assert transport.terminated == ["planner"]
    assert cleared == ["planner"]
    assert activated == [("planner", Path(lease_2.project_path))]


def test_reset_reader_if_dirty_without_override_uses_active_snapshot(tmp_path: Path) -> None:
    repo, c1, _ = _init_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    cfg = _make_config()
    review = cfg.roles[0]
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg)
    lease = mgr.pin_reader_snapshot(review, c1, operation_id="op-dirty-1")
    (Path(lease.project_path) / "README.md").write_text("tampered\n", encoding="utf-8")

    status = mgr.reset_reader_if_dirty(review)
    assert "README.md" in status
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)
    assert pool.is_snapshot_tainted(Path(lease.project_path)) is True





