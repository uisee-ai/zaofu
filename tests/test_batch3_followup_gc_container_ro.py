"""Batch 3 tests: completed-task worktree re-verify/re-integrate, safe .zf GC/prune, and container_ro sandbox."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from zf.cli.hook_reader_guard import evaluate_reader_readonly_guard
from zf.cli.main import main as cli_main
from zf.core.config.loader import load_config
from zf.core.config.schema import (
    ProjectConfig,
    RoleConfig,
    RuntimeConfig,
    WorkdirConfig,
    ZfConfig,
)
from zf.core.events.log import EventLog
from zf.core.events.writer import EventWriter
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.retention_prune import execute_retention_prune
from zf.runtime.task_worktree_followup import (
    inspect_task_worktree_followup,
    reverify_and_reintegrate_task_worktree,
)
from zf.web.server import create_app


def _init_git_repo_with_task_worktree(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "test_calc.py").write_text(
        "from calc import add\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "calc.py", "test_calc.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    state_dir = repo / ".zf"
    wt = state_dir / "workdirs" / "tasks" / "wf-1" / "T-1-abcdef123456" / "g1" / "project"
    wt.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "worktree", "add", "-b", "task/T-1", str(wt), "main"], cwd=repo, check=True, capture_output=True)

    (state_dir / "kanban.json").write_text(
        json.dumps({
            "tasks": [{
                "id": "T-1",
                "title": "Calc task",
                "status": "done",
                "contract": {"verification": "python3 -c 'import calc; assert calc.is_even(4)'"},
            }]
        }) + "\n",
        encoding="utf-8",
    )
    (state_dir / "events.jsonl").write_text("", encoding="utf-8")
    return repo, state_dir, wt


def test_task_worktree_followup_reverify_and_reintegrate_cli_and_web(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "tok-reint")
    repo, state_dir, wt = _init_git_repo_with_task_worktree(tmp_path)

    # Initially clean
    before = inspect_task_worktree_followup(state_dir=state_dir, project_root=repo, task_id="T-1")
    assert before["has_worktree"] is True
    assert before["has_changes"] is False

    # Simulate user editing resumed completed task in Web Terminal (broken implementation first)
    (wt / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n\ndef is_even(n):\n    return n % 2 == 1\n",
        encoding="utf-8",
    )
    dirty = inspect_task_worktree_followup(state_dir=state_dir, project_root=repo, task_id="T-1")
    assert dirty["has_changes"] is True
    assert "calc.py" in dirty["dirty_files"]

    # Fail-closed when verification fails
    failed = reverify_and_reintegrate_task_worktree(state_dir=state_dir, project_root=repo, task_id="T-1")
    assert failed["ok"] is False
    assert failed["reason"] == "verification_failed"
    assert "is_even" not in (repo / "calc.py").read_text(encoding="utf-8")

    # Fix implementation and re-integrate via token-gated Web API
    (wt / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n\ndef is_even(n):\n    return n % 2 == 0\n",
        encoding="utf-8",
    )
    cfg = ZfConfig(project=ProjectConfig(name="reint-demo"))
    app = create_app(state_dir=state_dir, project_root=repo, config=cfg, read_only=False)
    client = TestClient(app)

    r_info = client.get("/api/projects/default/tasks/T-1/worktree-followup")
    assert r_info.status_code == 200
    assert r_info.json()["has_changes"] is True

    # Missing token rejected 403
    assert client.post("/api/projects/default/tasks/T-1/worktree-reintegrate", json={}).status_code == 403

    r_ok = client.post(
        "/api/projects/default/tasks/T-1/worktree-reintegrate",
        headers={"X-ZF-Web-Token": "tok-reint"},
        json={},
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["ok"] is True
    assert body["target_branch"] == "main"
    assert "is_even" in (repo / "calc.py").read_text(encoding="utf-8")

    # Clean after reintegration + audited event recorded
    after = inspect_task_worktree_followup(state_dir=state_dir, project_root=repo, task_id="T-1")
    assert after["has_changes"] is False
    events = [e.type for e in EventLog(state_dir / "events.jsonl").read_all()]
    assert "task.worktree.reintegrated" in events


def test_safe_retention_prune_log_rotation_and_user_shared_codex_cleanup(tmp_path: Path, monkeypatch, capsys) -> None:
    repo = tmp_path / "repo"
    state_dir = repo / ".zf"
    (state_dir / "tmp").mkdir(parents=True)
    (state_dir / "logs").mkdir(parents=True)
    (state_dir / "workdirs" / "tasks" / "wf-1" / "T-1" / "g1" / "project").mkdir(parents=True)
    wt = state_dir / "workdirs" / "tasks" / "wf-1" / "T-1" / "g1" / "project"

    # Canonical truth files (must NEVER be deleted!)
    (state_dir / "events.jsonl").write_text("", encoding="utf-8")
    (state_dir / "kanban.json").write_text('{"tasks": []}\n', encoding="utf-8")
    (state_dir / "tmp" / "scratch.json").write_text('{"ok": true}\n', encoding="utf-8")
    (state_dir / "logs" / "runtime.jsonl").write_text("x" * 2048, encoding="utf-8")

    # Seed user_shared Codex rollouts: 1 old inactive project rollout, 1 active project rollout, 1 unrelated project rollout
    codex_home = tmp_path / "codex-home"
    sdir = codex_home / "sessions" / "2026" / "11" / "01"
    sdir.mkdir(parents=True)
    old_ro = sdir / "rollout-old-inactive.jsonl"
    active_ro = sdir / "rollout-active.jsonl"
    foreign_ro = sdir / "rollout-foreign.jsonl"
    old_ro.write_text(json.dumps({"type": "session_meta", "payload": {"id": "sid-old", "cwd": str(wt)}}) + "\n", encoding="utf-8")
    active_ro.write_text(json.dumps({"type": "session_meta", "payload": {"id": "sid-active", "cwd": str(wt)}}) + "\n", encoding="utf-8")
    foreign_ro.write_text(json.dumps({"type": "session_meta", "payload": {"id": "sid-foreign", "cwd": str(tmp_path / "other-project")}}) + "\n", encoding="utf-8")
    old_ts = time.time() - 10 * 86400
    for f in (old_ro, active_ro, foreign_ro):
        os.utime(f, (old_ts, old_ts))

    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    with reg._locked():
        reg._task_stage_bindings["wf-1:T-1:impl"] = {
            "task_id": "T-1",
            "stage": "impl",
            "provider_session_id": "sid-active",
            "status": "active",
        }
        reg._save()

    # Dry-run leaves everything untouched
    dry = execute_retention_prune(
        state_dir,
        project_root=repo,
        apply=False,
        rotate_logs=True,
        log_max_bytes=1024,
        prune_user_shared_codex_days=7,
        codex_home=codex_home,
    )
    assert dry["mode"] == "dry-run"
    assert (state_dir / "tmp" / "scratch.json").exists()
    assert old_ro.exists()

    # Apply prunes ONLY eligible projection, rotates oversized log, removes ONLY old inactive project rollout
    applied = execute_retention_prune(
        state_dir,
        project_root=repo,
        apply=True,
        rotate_logs=True,
        log_max_bytes=1024,
        prune_user_shared_codex_days=7,
        codex_home=codex_home,
    )
    assert applied["mode"] == "apply"
    assert not (state_dir / "tmp" / "scratch.json").exists()
    assert (state_dir / "events.jsonl").exists()
    assert (state_dir / "kanban.json").exists()
    assert (state_dir / "logs" / "runtime.jsonl.1").exists()
    assert (state_dir / "logs" / "runtime.jsonl").stat().st_size == 0
    assert not old_ro.exists()
    assert active_ro.exists()
    assert foreign_ro.exists()

    # CLI `zf state prune --json` works end-to-end
    (repo / "zf.yaml").write_text('version: "1.0"\nproject:\n  name: prune-demo\n  state_dir: .zf\n', encoding="utf-8")
    monkeypatch.chdir(repo)
    assert cli_main(["state", "prune", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["schema_version"] == "runtime-retention-prune.v1"


def test_container_ro_sandbox_loads_and_blocks_stealth_shell_writes(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True)
    (state_dir / "events.jsonl").write_text("", encoding="utf-8")
    cfg_file = repo / "zf.yaml"
    cfg_file.write_text(
        (
            'version: "1.0"\n'
            "project:\n  name: container-ro-demo\n  state_dir: .zf\n"
            "runtime:\n  workdirs:\n    reader_sandbox: container_ro\n"
            "roles:\n"
            "  - name: verify\n    instance_id: verify-lane-0\n    role_kind: reader\n    backend: codex\n"
        ),
        encoding="utf-8",
    )
    cfg = load_config(cfg_file)
    assert cfg.runtime.workdirs.reader_sandbox == "container_ro"

    elog = EventLog(state_dir / "events.jsonl")
    ewriter = EventWriter(elog)

    # Stealth python write blocked with exit code 2
    rc_py = evaluate_reader_readonly_guard(
        config=cfg,
        state_dir=state_dir,
        project_root=repo,
        event_type="codex.hook.pre_tool_use",
        actor="verify-lane-0",
        event_payload={
            "tool_name": "Bash",
            "tool_input": {"command": "python3 -c \"open('calc.py', 'w').write('hack')\""},
            "cwd": str(repo),
        },
        event_log=elog,
        event_writer=ewriter,
        causation_id=None,
        should_check_actor=lambda _a: True,
        active_task_id_for_actor=lambda _l, _a: "T-1",
    )
    assert rc_py == 2

    # Stealth git commit blocked with exit code 2
    rc_git = evaluate_reader_readonly_guard(
        config=cfg,
        state_dir=state_dir,
        project_root=repo,
        event_type="codex.hook.pre_tool_use",
        actor="verify-lane-0",
        event_payload={
            "tool_name": "Bash",
            "tool_input": {"command": "git commit -m 'rogue'"},
            "cwd": str(repo),
        },
        event_log=elog,
        event_writer=ewriter,
        causation_id=None,
        should_check_actor=lambda _a: True,
        active_task_id_for_actor=lambda _l, _a: "T-1",
    )
    assert rc_git == 2

    # Sanctioned zf emit & read-only pytest still allowed (rc == 0)
    rc_ok = evaluate_reader_readonly_guard(
        config=cfg,
        state_dir=state_dir,
        project_root=repo,
        event_type="codex.hook.pre_tool_use",
        actor="verify-lane-0",
        event_payload={
            "tool_name": "Bash",
            "tool_input": {"command": "zf emit test.passed --task T-1"},
            "cwd": str(repo),
        },
        event_log=elog,
        event_writer=ewriter,
        causation_id=None,
        should_check_actor=lambda _a: True,
        active_task_id_for_actor=lambda _l, _a: "T-1",
    )
    assert rc_ok == 0


def test_start_boot_reconcile_interrupts_orphaned_running_operations_after_crash(tmp_path: Path) -> None:
    """After an ungraceful SIGKILL crash, full zf start must suspend orphaned running ops."""
    from zf.cli.start import _requeue_inflight_for_start
    from zf.core.config.schema import ZfConfig
    from zf.core.events import EventLog, EventWriter
    from zf.core.task.schema import Task
    from zf.core.task.store import TaskStore
    from zf.runtime.workflow_operation import WorkflowOperationService, reduce_workflow_operations

    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True)
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    store = TaskStore(state_dir / "kanban.json")
    store.add(Task(id="CALC-MUL", title="mul", status="in_progress", assigned_to="dev-lane-0", active_dispatch_id="d1"))
    svc = WorkflowOperationService(state_dir=state_dir, event_log=log, event_writer=writer)
    ensured = svc.ensure_operation(
        workflow_run_id="run-crash-1",
        operation_id="op-calc-mul",
        operation_type="task_pipeline_stage",
        request={"task_pipeline_stage": "impl"},
        task_id="CALC-MUL",
    )
    svc.mark_started(
        operation_id="op-calc-mul",
        request_hash=ensured.request_hash,
        workflow_run_id="run-crash-1",
        task_id="CALC-MUL",
        dispatch_id="d1",
    )

    # control_plane_only=True must preserve live operations & tasks
    assert _requeue_inflight_for_start(state_dir=state_dir, config=ZfConfig(), control_plane_only=True) is False
    assert reduce_workflow_operations(log.read_all())["op-calc-mul"]["status"] == "running"
    assert store.get("CALC-MUL").status == "in_progress"

    # Full zf start boot reconcile must interrupt orphaned running ops AND requeue tasks
    assert _requeue_inflight_for_start(state_dir=state_dir, config=ZfConfig(), control_plane_only=False) is True
    op_after = reduce_workflow_operations(log.read_all())["op-calc-mul"]
    assert op_after["status"] == "suspended"
    assert op_after["reason"] == "zf_start_boot_reconcile"
    assert store.get("CALC-MUL").status == "backlog"


def test_task_worktree_reintegrate_dedups_already_shipped_commit_and_ignores_untracked_runtime_dirs(tmp_path: Path) -> None:
    """Real ship cherry-picks the original task commit to main under a new SHA, and runtime writes untracked .codex/."""
    repo, state_dir, wt = _init_git_repo_with_task_worktree(tmp_path)

    # 1. Original task commit in worktree, then cherry-picked onto main (different SHA, same patch-id!)
    (wt / "ops.py").write_text("def mul(a, b):\n    return a * b\n", encoding="utf-8")
    subprocess.run(["git", "add", "ops.py"], cwd=wt, check=True)
    subprocess.run(["git", "commit", "-m", "feat: mul"], cwd=wt, check=True, capture_output=True)
    orig_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=wt, check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "cherry-pick", orig_sha], cwd=repo, check=True, capture_output=True)

    # Runtime leaves untracked .codex/ and artifacts/ dirs in project_root
    (repo / ".codex").mkdir(exist_ok=True)
    (repo / ".codex" / "config.toml").write_text("# runtime\n", encoding="utf-8")
    (repo / "artifacts").mkdir(exist_ok=True)
    (repo / "artifacts" / "manifest.json").write_text("{}\n", encoding="utf-8")

    # Before follow-up edit, inspect must see 0 genuinely unintegrated commits
    clean_info = inspect_task_worktree_followup(state_dir=state_dir, project_root=repo, task_id="T-1")
    assert clean_info["has_changes"] is False
    assert clean_info["ahead_commits"] == []

    # 2. Follow-up edit in completed task worktree -> re-verify & re-integrate must cherry-pick ONLY the follow-up commit
    (wt / "followup.py").write_text("VALUE = 42\n", encoding="utf-8")
    res = reverify_and_reintegrate_task_worktree(
        state_dir=state_dir,
        project_root=repo,
        task_id="T-1",
        verification_command="python3 -c 'import followup; assert followup.VALUE == 42'",
    )
    assert res["ok"] is True
    assert len(res["source_commits"]) == 1
    assert (repo / "followup.py").read_text(encoding="utf-8") == "VALUE = 42\n"
    after_info = inspect_task_worktree_followup(state_dir=state_dir, project_root=repo, task_id="T-1")
    assert after_info["has_changes"] is False



