"""Focused tests for session gap fixes (task_stage_bindings, agy observer, catalog dedup,
retention coverage) and Verify/Judge/Candidate-Verify worktree optimization.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest

from zf.core.config.loader import ConfigError, load_config
from zf.core.config.schema import (
    GitIsolationConfig,
    ProjectConfig,
    RoleConfig,
    RuntimeConfig,
    RuntimeProviderHomeConfig,
    WorkdirConfig,
    ZfConfig,
)
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.retention_inventory import build_retention_inventory
from zf.runtime.session_catalog import build_session_catalog
from zf.runtime.targeted_resume import plan_targeted_resume
from zf.runtime.workdirs import WorkdirManager


def _init_repo(root: Path) -> str:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "opt@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Opt"], cwd=root, check=True)
    (root / "README.md").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True,
    ).stdout.strip()


def _create_agy_db(db_path: Path, rows: list[tuple[str, list[str], str]]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "CREATE TABLE conversation_summaries ("
            "conversation_id TEXT PRIMARY KEY, "
            "workspace_uris TEXT NOT NULL, "
            "last_modified_time TEXT NOT NULL, "
            "status TEXT NOT NULL DEFAULT ''"
            ")"
        )
        for cid, uris, mod_ts in rows:
            conn.execute(
                "INSERT INTO conversation_summaries (conversation_id, workspace_uris, last_modified_time, status) "
                "VALUES (?, ?, ?, 'CASCADE_RUN_STATUS_IDLE')",
                (cid, json.dumps(uris), mod_ts),
            )
        conn.commit()
    finally:
        conn.close()


def test_dispatch_task_stage_binding_backfills_agy_observer_and_seals_on_done(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    state_dir = repo / ".zf"
    wt_agy = state_dir / "workdirs" / "dev-agy" / "project"
    wt_agy.mkdir(parents=True)

    agy_home = tmp_path / "agy-home"
    agy_db = agy_home / "conversation_summaries.db"
    conv_id = "2b91c775-6485-449a-9344-c87140693326"
    (agy_home / "brain" / conv_id).mkdir(parents=True)
    _create_agy_db(
        agy_db,
        [
            ("other-conv", ["file:///other/project"], "2026-12-07 09:50:00.000000+00:00"),
            (conv_id, [f"file://{wt_agy.resolve().as_posix()}"], "2026-12-07 09:15:11.111642849+00:00"),
        ],
    )
    monkeypatch.setattr("zf.runtime.antigravity_session_observer.ANTIGRAVITY_CLI_HOME", agy_home)
    monkeypatch.setattr("zf.runtime.antigravity_session_observer.ANTIGRAVITY_SUMMARIES_DB", agy_db)

    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    binding = reg.record_dispatch_task_stage_binding(
        workflow_run_id="sess-live",
        task_id="TASK-T2",
        stage="impl",
        role_instance="dev-agy",
        backend="antigravity",
        cwd=wt_agy,
        display_title="T2 safe_divide",
    )
    assert binding["binding_key"] == "sess-live:TASK-T2:impl"
    assert binding["status"] == "active"

    observed = reg.observe_antigravity_session(
        "dev-agy",
        cwd=wt_agy,
        since_ts=0.0,
        max_wait_seconds=0.5,
        db_path=agy_db,
        brain_root=agy_home / "brain",
    )
    assert observed is not None
    assert observed[0] == conv_id

    # Binding automatically received the observed Antigravity conversation ID
    reloaded = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    b = reloaded.task_stage_bindings()["sess-live:TASK-T2:impl"]
    assert b["session_id"] == conv_id
    assert b["provider_session_id"] == conv_id
    assert b["provider_session_observed"] is True

    # Targeted cold-restart resume resolves native Antigravity resume!
    cfg = ZfConfig(
        project=ProjectConfig(name="agy-native"),
        runtime=RuntimeConfig(provider_home=RuntimeProviderHomeConfig(mode="user_shared")),
        roles=[
            RoleConfig(
                name="dev-agy",
                instance_id="dev-agy",
                backend="antigravity",
                model="gemini-4-neon-medium",
                role_kind="writer",
                permission_mode="bypass",
                stages=["implement"],
            )
        ],
    )
    plan = plan_targeted_resume(state_dir=state_dir, project_root=repo, config=cfg, task_id="TASK-T2")
    assert plan["ok"] is True
    assert plan["resolved_mode"] == "native"
    assert plan["provider"] == "antigravity"
    assert plan["provider_session_id"] == conv_id
    assert plan["native_history_found"] is True
    assert plan["cwd"] == str(wt_agy)
    assert plan["resume_argv"] == [
        "agy", "--resume", conv_id, "--dangerously-skip-permissions", "--model", "gemini-4-neon-medium",
    ]

    # Sealing on task done transitions binding cleanly from active -> sealed
    assert reloaded.seal_task_stage_bindings_for_task("TASK-T2") == 1
    assert reloaded.task_stage_bindings()["sess-live:TASK-T2:impl"]["status"] == "sealed"


def test_session_catalog_dedups_webchat_by_thread_key_and_avoids_cross_row_max_mixing(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    state_dir = repo / ".zf"
    threads_dir = state_dir / "operator" / "threads"
    threads_dir.mkdir(parents=True)

    # Canonical thread JSON for kanban:project-demo with Codex turn 1 + Antigravity turn 2
    (threads_dir / "thread-1.json").write_text(
        json.dumps({
            "thread_id": "829b261c-fa07-5368-a3ee-128d6f93f418",
            "thread_key": "kanban:project-demo",
            "scope": "project",
            "last_backend": "antigravity-headless",
            "turn_seq": 2,
            "providers": {
                "codex-headless": {"provider_session_id": "01a24fc1-codex", "synced_up_to_seq": 1},
                "antigravity-headless": {"provider_session_id": "11f5765f-agy", "synced_up_to_seq": 2},
            },
            "status": "completed",
            "updated_at": "2026-12-07T09:08:07Z",
        }),
        encoding="utf-8",
    )

    # webchat.sqlite3 has BOTH the mirrored conversation AND a separate unmirrored multi-provider conversation
    db = state_dir / "operator" / "webchat.sqlite3"
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "CREATE TABLE webchat_turn ("
            "conversation_id TEXT, provider_session_id TEXT, backend TEXT, updated_at TEXT)"
        )
        conn.executemany(
            "INSERT INTO webchat_turn VALUES (?, ?, ?, ?)",
            [
                ("kanban:project-demo", "01a24fc1-codex", "codex-headless", "2026-12-07T09:07:26Z"),
                ("kanban:project-demo", "11f5765f-agy", "antigravity-headless", "2026-12-07T09:08:07Z"),
                ("kanban:other-only-sqlite", "01-codex-old", "codex-headless", "2026-12-07T09:01:00Z"),
                ("kanban:other-only-sqlite", "99-agy-latest", "antigravity-headless", "2026-12-07T09:09:00Z"),
            ],
        )
        conn.commit()
    finally:
        conn.close()

    cat = build_session_catalog(state_dir, repo, scope="agent")
    assert len(cat["sessions"]) == 2
    by_title = {s["display_title"]: s for s in cat["sessions"]}
    assert "kanban:project-demo" in by_title
    assert by_title["kanban:project-demo"]["source_store"] == "operator/threads"
    # Second unmirrored conversation must preserve exact latest row pair (antigravity-headless + 99-agy-latest)
    other = by_title["kanban:other-only-sqlite"]
    assert other["provider"] == "antigravity-headless"
    assert other["provider_session_id"] == "99-agy-latest"


def test_retention_inventory_classifies_all_known_runtime_paths_without_unknowns(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    (state_dir / "events.jsonl").write_text("", encoding="utf-8")
    for rel in [
        "actions/pending.json",
        "attestations/a.json",
        "autoresearch/log.json",
        "briefings/dev-T1.md",
        "dispatch-terminal-ledger.json",
        "hooks/settings.json",
        "instructions/dev.md",
        "kanban-terminal-index.json",
        "locks/run.pid",
        "pane_bindings.json",
        "private/token.txt",
        "processes/web.pid",
        "resume_packets/T1.json",
        "runtime_consumers.json",
        "skills.lock.json",
        "state/cursor.json",
        "steer/queue.json",
        "task_docs/T1/task.md",
    ]:
        p = state_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}\n", encoding="utf-8")

    report = build_retention_inventory(state_dir)
    unknown_items = [
        item
        for group in ("protected", "candidates", "blocked")
        for item in report[group]
        if item["category"] == "unknown"
    ]
    assert unknown_items == []
    assert "unknown" not in report["categories"]


def test_zero_checkout_judge_and_candidate_verify_reuse_and_idle_writer_reuse(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    base_sha = _init_repo(repo)
    state_dir = repo / ".zf"
    state_dir.mkdir()

    # Create a candidate commit & candidate worktree at .zf/candidates/default/worktree
    cand_wt = state_dir / "candidates" / "default" / "worktree"
    cand_wt.parent.mkdir(parents=True)
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", "candidate/default", str(cand_wt), "HEAD"],
        cwd=repo,
        check=True,
    )
    (cand_wt / "app.py").write_text("VALUE = 42\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=cand_wt, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "candidate commit"], cwd=cand_wt, check=True)
    cand_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=cand_wt, capture_output=True, text=True, check=True,
    ).stdout.strip()

    judge_role = RoleConfig(name="judge", instance_id="judge", role_kind="reader", backend="mock")
    cand_verify_role = RoleConfig(name="verify", instance_id="verify-cand", role_kind="reader", backend="mock")
    dev_role = RoleConfig(name="dev", instance_id="dev-1", role_kind="writer", backend="mock")
    task_verify_role = RoleConfig(name="qa", instance_id="qa-1", role_kind="reader", backend="mock")

    # 1. Default mode ("auto"): Judge = zero checkout; Candidate Verify = reuses candidates/default/worktree
    cfg_auto = ZfConfig(
        project=ProjectConfig(name="verify-opt"),
        runtime=RuntimeConfig(
            workdirs=WorkdirConfig(enabled=True, mode="worktree", root=".zf/workdirs", reader_checkout_mode="auto"),
            git=GitIsolationConfig(candidate_branch_prefix="candidate"),
        ),
        roles=[dev_role, judge_role, cand_verify_role, task_verify_role],
    )
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg_auto)

    # Judge prepare() & pin_reader_target() create ZERO worktree
    j_plan = mgr.prepare(judge_role)
    assert j_plan.checkout_policy == "zero_checkout_judge"
    assert not (state_dir / "workdirs" / "judge" / "project").exists()
    pinned_j = mgr.pin_reader_target(judge_role, "candidate/default")
    assert pinned_j == cand_sha
    assert not (state_dir / "workdirs" / "judge" / "project").exists()
    assert mgr.effective_project_path(judge_role) == repo
    assert mgr.reset_reader_if_dirty(judge_role) == ""

    # Candidate Verify pin_reader_target() reuses .zf/candidates/default/worktree (ZERO duplicate checkout!)
    pinned_v = mgr.pin_reader_target(cand_verify_role, "candidate/default")
    assert pinned_v == cand_sha
    assert not (state_dir / "workdirs" / "verify-cand" / "project").exists()
    assert mgr.effective_project_path(cand_verify_role) == cand_wt
    v_meta = json.loads((state_dir / "workdirs" / "verify-cand" / "meta.json").read_text(encoding="utf-8"))
    assert v_meta["git_worktree_created"] is False
    assert v_meta["checkout_policy"] == "reuse_candidate_worktree"
    assert mgr.reset_reader_if_dirty(cand_verify_role) == ""

    # 2. Single-task Verify with reader_checkout_mode="reuse_if_idle"
    cfg_reuse = ZfConfig(
        project=ProjectConfig(name="verify-reuse"),
        runtime=RuntimeConfig(
            workdirs=WorkdirConfig(
                enabled=True, mode="worktree", root=".zf/workdirs", reader_checkout_mode="reuse_if_idle",
            ),
            git=GitIsolationConfig(task_ref_prefix="task"),
        ),
        roles=[dev_role, task_verify_role],
    )
    mgr_reuse = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg_reuse)
    dev_plan = mgr_reuse.prepare(dev_role)
    dev_wt = Path(dev_plan.project_path)
    (dev_wt / "feat.py").write_text("X = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "feat.py"], cwd=dev_wt, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "feat"], cwd=dev_wt, check=True)
    feat_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=dev_wt, capture_output=True, text=True, check=True,
    ).stdout.strip()
    subprocess.run(["git", "update-ref", "refs/heads/task/T-1", feat_sha], cwd=repo, check=True)

    # When writer is idle (awaiting_review), qa-1 reuses dev-1's worktree cleanly (0 extra checkout!)
    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    reg.record_heartbeat("dev-1", {"state": "awaiting_review", "current_task_id": "T-1"})
    checked = mgr_reuse.checkout_reader_task_ref(task_verify_role, "T-1")
    assert checked == "task/T-1"
    assert not (state_dir / "workdirs" / "qa-1" / "project").exists()
    assert mgr_reuse.effective_project_path(task_verify_role) == dev_wt

    # When writer is BUSY, another reader refuses reuse and creates an isolated detached worktree!
    reg.record_heartbeat("dev-1", {"state": "busy", "current_task_id": "T-2"})
    busy_verify = RoleConfig(name="qa", instance_id="qa-busy-fallback", role_kind="reader", backend="mock")
    mgr_reuse.checkout_reader_task_ref(busy_verify, "T-1")
    assert (state_dir / "workdirs" / "qa-busy-fallback" / "project" / ".git").exists()
    assert mgr_reuse.effective_project_path(busy_verify) == state_dir / "workdirs" / "qa-busy-fallback" / "project"


def test_loader_validates_reader_checkout_mode(tmp_path: Path) -> None:
    cfg_file = tmp_path / "zf.yaml"
    cfg_file.write_text(
        'version: "1.0"\nproject:\n  name: demo\nruntime:\n  workdirs:\n    enabled: true\n'
        '    mode: worktree\n    reader_checkout_mode: reuse_if_idle\nroles:\n  - name: dev\n    backend: mock\n',
        encoding="utf-8",
    )
    cfg = load_config(cfg_file)
    assert cfg.runtime.workdirs.reader_checkout_mode == "reuse_if_idle"

    bad_file = tmp_path / "bad.yaml"
    bad_file.write_text(
        'version: "1.0"\nproject:\n  name: demo\nruntime:\n  workdirs:\n    enabled: true\n'
        '    mode: worktree\n    reader_checkout_mode: bogus\nroles:\n  - name: dev\n    backend: mock\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="reader_checkout_mode"):
        load_config(bad_file)
