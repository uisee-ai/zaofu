"""End-to-end deterministic tests for ZF-SPEC-005 reader commit snapshot pool & CLI."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from zf.cli.hook_recv import _resolve_hook_actor
from zf.cli.hook_workdir_guard import actor_from_workdir_cwd, explicit_actor_from_hook
from zf.cli.workdir import (
    _run_approve_setup,
    _run_clean_snapshots,
    _run_doctor,
    _run_snapshots,
)
from zf.core.config.schema import ProjectConfig, RoleConfig, RuntimeConfig, WorkdirConfig, ZfConfig
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.reader_snapshots import (
    ReaderSnapshotPool,
    SetupApprovalRequiredError,
    open_mailbox_held_roles,
    rebind_transport_expected_cwd,
)
from zf.runtime.setup_execution import SetupTrustStore, script_content_sha256
from zf.runtime.workdirs import WorkdirManager


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return res.stdout.strip()


def _make_repo(tmp_path: Path) -> tuple[Path, str, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "commit A")
    commit_a = _git(repo, "rev-parse", "HEAD")

    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "commit B")
    commit_b = _git(repo, "rev-parse", "HEAD")
    return repo, commit_a, commit_b


def _make_config(
    *,
    setup_script: str = "",
    teardown_script: str = "",
    reader_strategy: str = "commit_snapshot",
    setup_trust_policy: str = "trust",
    local_setup_script: str = "",
    roles: list[RoleConfig] | None = None,
) -> ZfConfig:
    return ZfConfig(
        project=ProjectConfig(
            name="demo",
            state_dir=".zf",
            setup_script=setup_script,
            setup_steps=[setup_script] if setup_script else [],
            teardown_script=teardown_script,
            setup_trust_policy=setup_trust_policy,
            local_setup_script=local_setup_script,
        ),
        roles=roles or [
            RoleConfig(name="research", instance_id="research-1", role_kind="reader", reader_workspace_tier="source_only"),
            RoleConfig(name="research", instance_id="research-2", role_kind="reader", reader_workspace_tier="source_only"),
            RoleConfig(name="verify", instance_id="verify-0", role_kind="reader", reader_workspace_tier="runnable"),
            RoleConfig(name="verify", instance_id="verify-1", role_kind="reader", reader_workspace_tier="runnable"),
            RoleConfig(name="verify", instance_id="verify-ex", role_kind="reader", reader_workspace_tier="exclusive"),
        ],
        runtime=RuntimeConfig(
            workdirs=WorkdirConfig(
                enabled=True,
                mode="worktree",
                root=".zf/workdirs",
                reader_strategy=reader_strategy,
            )
        ),
    )


def test_rw01_source_only_sharing_cross_run_isolation_and_bypass_upgrade(tmp_path: Path) -> None:
    repo, commit_a, commit_b = _make_repo(tmp_path)
    state_dir = repo / ".zf"
    setup_counter = tmp_path / "setup.count"
    cfg = _make_config(setup_script=f"echo x >> {str(setup_counter)!r}")
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)

    r1, r2, v0 = cfg.roles[0], cfg.roles[1], cfg.roles[2]
    lease1 = pool.acquire(r1, commit_a, operation_id="op-r1")
    lease2 = pool.acquire(r2, commit_a, operation_id="op-r2")

    # RW-01-A: both pure-read roles share one source_only snapshot without running setup.
    assert lease1.tier == "source_only"
    assert lease2.tier == "source_only"
    assert lease2.reused is True
    assert lease1.project_path == lease2.project_path
    assert not setup_counter.exists()

    # RW-01-B: Run 2 on commit B gets separate snapshot while Run 1 stays pinned on commit A.
    lease_b = pool.acquire(r1, commit_b, operation_id="op-run2-r1")
    assert lease_b.project_path != lease1.project_path
    assert (Path(lease1.project_path) / "app.py").read_text() == "VALUE = 1\n"
    assert (Path(lease_b.project_path) / "app.py").read_text() == "VALUE = 2\n"

    # RW-01-D: active source_only readers block in-place upgrade -> runnable bypasses cleanly.
    lease_v_bypass = pool.acquire(v0, commit_a, operation_id="op-v0")
    assert lease_v_bypass.tier == "runnable"
    assert lease_v_bypass.project_path != lease1.project_path
    assert "runnable/" in lease_v_bypass.snapshot_id
    assert len(setup_counter.read_text().splitlines()) == 1

    # After source_only readers release leases, another commit can upgrade in place.
    lease_b_only = pool.acquire(r2, commit_b, operation_id="op-b2")
    pool.release_lease(lease_b)
    pool.release_lease(lease_b_only)
    lease_b_up = pool.acquire(v0, commit_b, operation_id="op-vb")
    assert lease_b_up.upgraded is True
    assert lease_b_up.tier == "runnable"
    assert lease_b_up.project_path == lease_b.project_path


def test_rw02_singleflight_concurrent_prepare_and_exclusive_slot(tmp_path: Path) -> None:
    repo, commit_a, _ = _make_repo(tmp_path)
    state_dir = repo / ".zf"
    setup_counter = tmp_path / "setup.count"
    cfg = _make_config(setup_script=f"sleep 0.15; echo run >> {str(setup_counter)!r}")
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)

    results = []
    errors = []

    def worker(role: RoleConfig, op_id: str) -> None:
        try:
            results.append(pool.acquire(role, commit_a, operation_id=op_id))
        except Exception as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=worker, args=(cfg.roles[2], "op-1")),
        threading.Thread(target=worker, args=(cfg.roles[3], "op-2")),
        threading.Thread(target=worker, args=(cfg.roles[2], "op-3")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert len(results) == 3
    assert len({r.project_path for r in results}) == 1
    assert len({r.scratch_dir for r in results}) == 3
    # Setup ran ONCE despite 3 simultaneous callers (singleflight).
    assert len(setup_counter.read_text().splitlines()) == 1
    assert all(r.env_overrides["PYTHONDONTWRITEBYTECODE"] == "1" for r in results)

    # RW-02-D: exclusive role gets isolated slot.
    ex_lease = pool.acquire(cfg.roles[4], commit_a, operation_id="op-ex")
    assert ex_lease.exclusive is True
    assert ex_lease.project_path != results[0].project_path


def test_rw02_taint_quarantine_and_interrupted_preparing_recovery(tmp_path: Path) -> None:
    repo, commit_a, _ = _make_repo(tmp_path)
    state_dir = repo / ".zf"
    cfg = _make_config()
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)

    v0, v1 = cfg.roles[2], cfg.roles[3]
    l0 = pool.acquire(v0, commit_a, operation_id="op-0")
    l1 = pool.acquire(v1, commit_a, operation_id="op-1")
    assert l0.project_path == l1.project_path

    # Simulate a reader mutating protected source on a host CLI without pre-tool hook (RW-02-C / RW-03-E).
    (Path(l0.project_path) / "app.py").write_text("MUTATED = 999\n", encoding="utf-8")
    verdict = pool.check_and_quarantine_if_dirty(
        Path(l0.project_path),
        actor="verify-0",
        operation_id="op-0",
        trigger_event="fanout.child.completed",
    )
    assert verdict["dirty"] is True
    assert verdict["tainted"] is True
    assert verdict["reset"] is False
    assert pool.is_snapshot_tainted(Path(l0.project_path)) is True
    # Active sibling directory was NOT reset underneath it.
    assert (Path(l1.project_path) / "app.py").read_text() == "MUTATED = 999\n"

    # Subsequent reader gets routed to a fresh clean revision slot!
    l2 = pool.acquire(v0, commit_a, operation_id="op-2")
    assert l2.project_path != l0.project_path
    assert (Path(l2.project_path) / "app.py").read_text() == "VALUE = 1\n"
    assert pool.is_snapshot_tainted(Path(l2.project_path)) is False

    # RW-02-E: simulate crashed/interrupted preparing snapshot -> never reused as ready, rebuilt cleanly.
    snap_dir = Path(l2.snapshot_dir)
    pool.release_lease(l2)
    meta_path = snap_dir / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta["status"] = "preparing"
    meta_path.write_text(json.dumps(meta))
    l3 = pool.acquire(v0, commit_a, operation_id="op-3")
    assert l3.reused is False
    assert l3.status == "ready"


def test_rw03_explicit_hook_actor_and_transport_cwd_rebind(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    snap_cwd = state_dir / "workdirs" / "snapshots" / "shared" / "deadbeef" / "project"
    snap_cwd.mkdir(parents=True)

    # RW-03-A: shared snapshot path never reports "snapshots" as actor.
    assert actor_from_workdir_cwd(state_dir, {"cwd": str(snap_cwd)}) == ""
    assert explicit_actor_from_hook({"cwd": str(snap_cwd), "role_instance": "verify-1"}) == "verify-1"
    resolved = _resolve_hook_actor(
        state_dir=state_dir,
        project_root=tmp_path,
        event_type="claude.hook.pre_tool_use",
        payload={"cwd": str(snap_cwd), "role_instance": "verify-1"},
        session_id="",
    )
    assert resolved == "verify-1"

    # RW-03-C: stream-json updates cwd and drops stale session_used; tmux flags live stale pane.
    fake_sj = SimpleNamespace(_cwd_by_role={"verify-0": Path("/old/snap")}, _session_used={"verify-0"})
    assert rebind_transport_expected_cwd(fake_sj, "verify-0", snap_cwd) is True
    assert fake_sj._cwd_by_role["verify-0"] == snap_cwd.resolve(strict=False)
    assert "verify-0" not in fake_sj._session_used

    fake_tmux_stale = SimpleNamespace(
        _expected_cwds={},
        tmux=SimpleNamespace(dry_run=False),
        is_alive=lambda _r: True,
        pane_current_path=lambda _r: "/old/snap",
    )
    assert rebind_transport_expected_cwd(fake_tmux_stale, "verify-0", snap_cwd) is False


def test_rw05_rw06_mailbox_retention_untrusted_approval_and_cli_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, commit_a, _ = _make_repo(tmp_path)
    state_dir = repo / ".zf"
    setup_cmd = "echo approved > .approved.flag"
    digest = script_content_sha256(setup_cmd)
    cfg = _make_config(setup_script=setup_cmd, setup_trust_policy="approve")
    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)

    # RW-06: unapproved setup script blocks runnable snapshot preparation.
    with pytest.raises(SetupApprovalRequiredError) as exc_info:
        pool.acquire(cfg.roles[2], commit_a, operation_id="op-gated", untrusted_source=True)
    assert exc_info.value.digest == digest

    # Approve via SetupTrustStore -> acquire succeeds.
    SetupTrustStore(state_dir).approve(digest, note="ok")
    lease = pool.acquire(cfg.roles[2], commit_a, operation_id="op-ok", untrusted_source=True)
    assert (Path(lease.project_path) / ".approved.flag").exists()
    pool.release_lease(lease)

    # RW-05-C: open durable mailbox obligation holds snapshot from cleanup.
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(
        type="workflow.mailbox.accepted",
        actor="kernel",
        origin="kernel",
        payload={
            "message_key": "msg-1",
            "recipients": [{"mode": "obligation", "role": "verify-0"}],
        },
    ))
    held = open_mailbox_held_roles(state_dir)
    assert "verify-0" in held
    retained = pool.clean(include_idle=True, mailbox_held_roles=held)
    assert any(r["action"] == "retained" and "mailbox" in r["reason"] for r in retained)

    # Acknowledge mailbox obligation -> snapshot becomes reclaimable (after removing untracked flag).
    (Path(lease.project_path) / ".approved.flag").unlink()
    writer.append(ZfEvent(
        type="workflow.mailbox.acknowledged",
        actor="verify-0",
        origin="kernel",
        payload={
            "items": [{"message_key": "msg-1", "recipient": {"mode": "obligation", "role": "verify-0"}}],
        },
    ))
    assert "verify-0" not in open_mailbox_held_roles(state_dir)

    # Wire CLI subcommands (`zf workdir doctor/snapshots/clean-snapshots/approve-setup`).
    monkeypatch.setattr("zf.cli.workdir._load_runtime", lambda: (repo, state_dir, cfg))
    assert _run_snapshots(SimpleNamespace(as_json=True)) == 0
    snap_out = json.loads(capsys.readouterr().out)
    assert len(snap_out["snapshots"]) == 1

    assert _run_approve_setup(SimpleNamespace(digest=digest, note="cli-ok")) == 0
    assert "Approved setup script" in capsys.readouterr().out

    assert _run_clean_snapshots(SimpleNamespace(dry_run=False, keep_idle=False, max_retained=None, as_json=True)) == 0
    clean_out = json.loads(capsys.readouterr().out)
    assert clean_out["results"][0]["action"] == "removed"

    # Legacy rollback mode still works cleanly.
    legacy_cfg = _make_config(reader_strategy="role")
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=legacy_cfg)
    plan = mgr.prepare(legacy_cfg.roles[2])
    assert Path(plan.project_path) == state_dir / "workdirs" / "verify-0" / "project"
    assert _run_doctor(SimpleNamespace(as_json=True)) in {0, 1}
    capsys.readouterr()


def test_workdir_manager_empty_shell_healing_mailbox_block_and_teardown(tmp_path: Path) -> None:
    repo, _, _ = _make_repo(tmp_path)
    state_dir = repo / ".zf"
    teardown_flag = tmp_path / "td.flag"
    writer_role = RoleConfig(name="dev", instance_id="dev-1", role_kind="writer")
    cfg = _make_config(
        teardown_script=f"echo done > {str(teardown_flag)!r}",
        reader_strategy="role",
        roles=[writer_role],
    )
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg)

    # Seed an empty cache-only shell without .git -> prepare() heals it cleanly (RW-05-A).
    shell_project = state_dir / "workdirs" / "dev-1" / "project"
    (shell_project / ".pytest_cache").mkdir(parents=True)
    from zf.core.safety import write_workdir_owner_marker

    write_workdir_owner_marker(
        shell_project.parent,
        project_name="demo",
        instance_id="dev-1",
        project_root=repo,
        created_by="zf-workdir-manager",
    )
    plan = mgr.prepare(writer_role)
    assert (Path(plan.project_path) / ".git").exists()

    # Open durable mailbox obligation blocks removal (RW-05-C).
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(
        type="workflow.mailbox.accepted",
        actor="kernel",
        origin="kernel",
        payload={
            "message_key": "msg-dev",
            "recipients": [{"mode": "execution", "actor": "dev-1"}],
        },
    ))
    blocked = mgr.remove(writer_role)
    assert blocked.status == "blocked"
    assert "mailbox" in blocked.reason

    # After mailbox acknowledgement, remove() runs teardown hook and succeeds.
    writer.append(ZfEvent(
        type="workflow.mailbox.acknowledged",
        actor="dev-1",
        origin="kernel",
        payload={
            "items": [{"message_key": "msg-dev", "recipient": {"mode": "execution", "actor": "dev-1"}}],
        },
    ))
    removed = mgr.remove(writer_role)
    assert removed.removed is True
    assert teardown_flag.read_text(encoding="utf-8").strip() == "done"


def test_pin_reader_target_or_defer_snapshot_dispatch_and_approval_wait(tmp_path: Path) -> None:
    from zf.runtime.candidate_execution_equivalence import consumer_dependency_digest
    from zf.runtime.reader_target_dispatch import pin_reader_target_or_defer

    repo, commit_a, _ = _make_repo(tmp_path)
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    setup_cmd = "echo ok > .snap-ready"
    cfg = _make_config(setup_script=setup_cmd, setup_trust_policy="approve")
    cfg.runtime.workdirs.required_paths = [".snap-ready"]

    deferred: list[dict] = []
    emitted: list[ZfEvent] = []
    fake_sj = SimpleNamespace(_cwd_by_role={}, _session_used=set())
    fake_runtime = SimpleNamespace(
        config=cfg,
        state_dir=state_dir,
        project_root=repo,
        transport=fake_sj,
        event_writer=SimpleNamespace(append=emitted.append),
        _fanout_target_ref_is_project_path=lambda _ref: False,
        _emit_fanout_dispatch_deferred_once=lambda **kw: deferred.append(kw),
    )
    context = SimpleNamespace(fanout_id="f1", trace_id="run-1", stage_id="verify")
    child = SimpleNamespace(child_id="c1", payload={"operation_id": "op-1", "untrusted_source": True})

    # Unapproved script defers cleanly with waiting_setup_approval instead of infra crash.
    ok = pin_reader_target_or_defer(
        fake_runtime,
        role=cfg.roles[2],
        target_ref=commit_a,
        context=context,
        child=child,
        run_id="r1",
        causation_id="evt-0",
    )
    assert ok is False
    assert deferred[-1]["reason"] == "setup_script_approval_required"
    assert deferred[-1]["state"] == "waiting_setup_approval"
    digest = child.payload["pending_setup_digest"]
    assert digest == script_content_sha256(setup_cmd)

    # After operator approval, pin_reader_target_or_defer succeeds and rebinds transport cwd.
    SetupTrustStore(state_dir).approve(digest, note="reviewed")
    ok2 = pin_reader_target_or_defer(
        fake_runtime,
        role=cfg.roles[2],
        target_ref=commit_a,
        context=context,
        child=child,
        run_id="r1",
        causation_id="evt-0",
    )
    assert ok2 is True
    assert child.payload["target_commit"] == commit_a
    assert "snapshots/" in child.payload["workdir"]
    assert fake_sj._cwd_by_role["verify-0"] == Path(child.payload["workdir"]).resolve(strict=False)

    # consumer_dependency_digest accepts clean shared snapshot and rejects tainted snapshot.
    dep = consumer_dependency_digest(
        fake_runtime,
        {
            "role_instance": "verify-0",
            "target_commit": commit_a,
            "workdir": child.payload["workdir"],
        },
    )
    assert dep is not None

    pool = ReaderSnapshotPool(state_dir=state_dir, project_root=repo, config=cfg)
    (Path(child.payload["workdir"]) / "app.py").write_text("DIRTY = 1\n", encoding="utf-8")
    pool.check_and_quarantine_if_dirty(Path(child.payload["workdir"]), actor="verify-0")
    assert (
        consumer_dependency_digest(
            fake_runtime,
            {
                "role_instance": "verify-0",
                "target_commit": commit_a,
                "workdir": child.payload["workdir"],
            },
        )
        is None
    )


