"""Tests for reader worktree handoff alignment, ZaoFu Agent task worktree cwd,
and pre-tool L0-a reader read-only guard.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tests.test_hook_recv_codex import _invoke
from tests.test_role_lifecycle_runtime import RecordingTransport
from zf.core.config.loader import load_config
from zf.core.config.schema import RoleConfig, RoleLifecycleConfig
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.core.task.schema import Task, TaskContract
from zf.core.task.store import TaskStore
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.reader_workspace_sync import (
    ensure_reader_cwd_aligned,
    fanout_reader_workdir_briefing_lines,
)
from zf.runtime.workdirs import WorkdirManager
from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.task_worktree_cwd import resolve_task_handoff_cwd


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def _init_repo(root: Path) -> str:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "test@zaofu.local")
    _git(root, "config", "user.name", "ZaoFu Test")
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "initial")
    return _git(root, "rev-parse", "HEAD")


def _write_reuse_config(
    root: Path,
    *,
    reviewer_lifecycle: str = "on_demand",
    reader_checkout_mode: str = "reuse_if_idle",
) -> Path:
    cfg = {
        "version": "1.0",
        "project": {"name": "handoff-test", "state_dir": ".zf"},
        "session": {"tmux_session": "handoff-test"},
        "runtime": {
            "workdirs": {
                "enabled": True,
                "mode": "worktree",
                "reader_checkout_mode": reader_checkout_mode,
            },
            "git": {
                "candidate_base_ref": "main",
                "task_ref_prefix": "task",
            },
        },
        "roles": [
            {
                "name": "dev-codex",
                "backend": "codex",
                "role_kind": "writer",
                "publishes": ["dev.build.done"],
                "permission_mode": "bypass",
            },
            {
                "name": "dev-agy",
                "backend": "antigravity",
                "role_kind": "writer",
                "publishes": ["dev.build.done"],
                "permission_mode": "bypass",
            },
            {
                "name": "reviewer",
                "backend": "codex",
                "role_kind": "reader",
                "publishes": ["review.approved", "review.rejected"],
                "permission_mode": "bypass",
                "lifecycle": {"mode": reviewer_lifecycle},
            },
            {
                "name": "judge",
                "backend": "claude-code",
                "role_kind": "reader",
                "publishes": ["judge.passed", "judge.failed"],
                "permission_mode": "bypass",
                "lifecycle": {"mode": "on_demand"},
            },
        ],
    }
    path = root / "zf.yaml"
    path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return path


class _PathAwareTransport(RecordingTransport):
    """RecordingTransport that exposes live pane current_path like TmuxTransport."""

    def __init__(self) -> None:
        super().__init__()
        self.cwd_by_role: dict[str, Path] = {}

    def spawn(self, role, argv, *, cwd=None):
        super().spawn(role, argv, cwd=cwd)
        if cwd is not None:
            self.cwd_by_role[role.instance_id] = Path(cwd).resolve()

    def terminate(self, role_name: str):
        self.cwd_by_role.pop(role_name, None)
        super().terminate(role_name)

    def lifecycle_snapshot(self, role_name: str):
        alive = self.is_alive(role_name)
        cwd = str(self.cwd_by_role.get(role_name, "")) if alive else ""
        return SimpleNamespace(
            role_name=role_name,
            alive=alive,
            current_path=cwd,
            pane_pid="",
            current_command="",
            process_probe={},
        )


def _prepare_writer_task_commit(
    manager: WorkdirManager,
    writer_role: RoleConfig,
    *,
    task_id: str,
    filename: str,
    content: str,
) -> tuple[Path, str]:
    plan = manager.prepare(writer_role)
    wt = Path(plan.project_path)
    target = wt / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(wt, "add", "-A")
    _git(wt, "commit", "-m", f"impl {task_id}")
    sha = _git(wt, "rev-parse", "HEAD")
    _git(manager.project_root, "update-ref", f"refs/heads/task/{task_id}", sha)
    refs_dir = manager.state_dir / "refs"
    refs_dir.mkdir(parents=True, exist_ok=True)
    (refs_dir / f"{task_id}.json").write_text(
        json.dumps({"task_id": task_id, "task_ref": f"task/{task_id}", "head": sha}),
        encoding="utf-8",
    )
    return wt.resolve(), sha


def test_dispatch_task_checks_out_reader_reuse_before_on_demand_activation(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    cfg_path = _write_reuse_config(tmp_path, reviewer_lifecycle="on_demand")
    config = load_config(cfg_path)
    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)

    manager = WorkdirManager(state_dir=state_dir, project_root=tmp_path, config=config)
    dev_codex = next(r for r in config.roles if r.name == "dev-codex")
    reviewer = next(r for r in config.roles if r.name == "reviewer")
    dev_wt, sha = _prepare_writer_task_commit(
        manager, dev_codex, task_id="T-1", filename="src/t1.py", content="X = 1\n"
    )

    store = TaskStore(state_dir / "kanban.json")
    task = Task(
        id="T-1",
        title="Task 1",
        status="in_progress",
        contract=TaskContract(behavior="Implement T-1", verification="pytest -q"),
    )
    store.add(task)

    transport = _PathAwareTransport()
    orch = Orchestrator(state_dir, config, transport, project_root=tmp_path)
    ok = orch._dispatch_task(task, reviewer)

    assert ok is True
    assert len(transport.spawned) == 1
    spawned_role, _, spawned_cwd = transport.spawned[0]
    assert spawned_role == "reviewer"
    assert Path(spawned_cwd).resolve() == dev_wt

    briefing = (state_dir / "briefings" / "reviewer-T-1.md").read_text(encoding="utf-8")
    assert "## Runtime Workdir" in briefing
    assert f"- workdir_path: `{dev_wt}`" in briefing
    assert "- checkout_policy: `reuse_idle_writer_worktree`" in briefing
    assert "- reused_workspace: `true`" in briefing
    assert f"- source_commit: `{sha}`" in briefing


def test_live_on_demand_and_eager_readers_realign_cwd_when_reused_worktree_switches(
    tmp_path: Path,
) -> None:
    _init_repo(tmp_path)
    cfg_path = _write_reuse_config(tmp_path, reviewer_lifecycle="on_demand")
    config = load_config(cfg_path)
    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)

    manager = WorkdirManager(state_dir=state_dir, project_root=tmp_path, config=config)
    dev_codex = next(r for r in config.roles if r.name == "dev-codex")
    dev_agy = next(r for r in config.roles if r.name == "dev-agy")
    reviewer = next(r for r in config.roles if r.name == "reviewer")

    wt1, _ = _prepare_writer_task_commit(
        manager, dev_codex, task_id="T-1", filename="src/t1.py", content="A = 1\n"
    )
    wt2, _ = _prepare_writer_task_commit(
        manager, dev_agy, task_id="T-2", filename="src/t2.py", content="B = 2\n"
    )

    store = TaskStore(state_dir / "kanban.json")
    t1 = Task(id="T-1", title="T1", status="in_progress", contract=TaskContract(behavior="T1"))
    t2 = Task(id="T-2", title="T2", status="backlog", contract=TaskContract(behavior="T2"))
    store.add(t1)
    store.add(t2)

    transport = _PathAwareTransport()
    orch = Orchestrator(state_dir, config, transport, project_root=tmp_path)

    # First dispatch activates reviewer in dev-codex worktree.
    assert orch._dispatch_task(t1, reviewer) is True
    assert transport.cwd_by_role["reviewer"] == wt1

    # Complete T-1 and settle its task-attempt lease so reviewer is cleanly idle,
    # then dispatch T-2 (reuses dev-agy worktree).
    from zf.runtime.task_attempt_runtime import task_attempt_store

    store.update("T-1", status="done")
    attempts = task_attempt_store(orch)
    for row in attempts.current_rows():
        if row.get("task_id") == "T-1":
            attempts.update(
                row["attempt_id"],
                status="succeeded",
                updated_at="2026-12-07T06:00:00Z",
            )
    orch._set_worker_state("reviewer", "idle", reason="t1 done", force=True)

    assert orch._dispatch_task(t2, reviewer) is True
    assert "reviewer" in transport.terminated
    assert transport.cwd_by_role["reviewer"] == wt2

    events = EventLog(state_dir / "events.jsonl").read_all()
    assert any(
        e.type == "worker.recycled"
        and e.payload.get("reason") == "reader_workdir_cwd_drift"
        and e.payload.get("expected_cwd") == str(wt2)
        for e in events
    )

    # Now verify eager mode respawns immediately on drift too.
    reviewer.lifecycle = RoleLifecycleConfig(mode="eager")
    store.update("T-2", status="done")
    orch._set_worker_state("reviewer", "idle", reason="t2 done", force=True)
    # Switch reviewer metadata back to wt1 while live pane is still in wt2.
    manager.checkout_reader_task_ref(reviewer, "T-1")
    aligned, status = ensure_reader_cwd_aligned(orch, reviewer, task_id="T-1")
    assert aligned is True
    assert status == "realigned"
    assert transport.cwd_by_role["reviewer"] == wt1


def test_busy_live_reader_cwd_drift_defers_without_killing_or_mutating_kanban(
    tmp_path: Path,
) -> None:
    _init_repo(tmp_path)
    cfg_path = _write_reuse_config(tmp_path, reviewer_lifecycle="on_demand")
    config = load_config(cfg_path)
    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)

    manager = WorkdirManager(state_dir=state_dir, project_root=tmp_path, config=config)
    dev_codex = next(r for r in config.roles if r.name == "dev-codex")
    dev_agy = next(r for r in config.roles if r.name == "dev-agy")
    reviewer = next(r for r in config.roles if r.name == "reviewer")
    wt1, _ = _prepare_writer_task_commit(
        manager, dev_codex, task_id="T-1", filename="src/t1.py", content="A = 1\n"
    )
    _prepare_writer_task_commit(
        manager, dev_agy, task_id="T-2", filename="src/t2.py", content="B = 2\n"
    )

    store = TaskStore(state_dir / "kanban.json")
    t2 = Task(id="T-2", title="T2", status="backlog", contract=TaskContract(behavior="T2"))
    store.add(t2)

    transport = _PathAwareTransport()
    transport.spawn(reviewer, ["mock"], cwd=wt1)
    orch = Orchestrator(state_dir, config, transport, project_root=tmp_path)
    orch._set_worker_state("reviewer", "busy", reason="reviewing T-1", task_id="T-1", force=True)

    assert orch._dispatch_task(t2, reviewer) is False
    assert transport.is_alive("reviewer") is True
    assert "reviewer" not in transport.terminated
    assert store.get("T-2").status == "backlog"
    events = EventLog(state_dir / "events.jsonl").read_all()
    assert any(
        e.type == "worker.drift.detected" and e.payload.get("deferred") is True
        for e in events
    )


def test_fanout_reader_workdir_briefing_lines_cover_zero_checkout_and_reused_candidate(
    tmp_path: Path,
) -> None:
    head = _init_repo(tmp_path)
    cfg_path = _write_reuse_config(tmp_path, reader_checkout_mode="auto")
    config = load_config(cfg_path)
    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    manager = WorkdirManager(state_dir=state_dir, project_root=tmp_path, config=config)

    judge = next(r for r in config.roles if r.name == "judge")
    manager.prepare(judge)
    judge_lines = "\n".join(
        fanout_reader_workdir_briefing_lines(
            state_dir=state_dir,
            project_root=tmp_path,
            config=config,
            role=judge,
        )
    )
    assert f"`{tmp_path}`" in judge_lines
    assert "zero_checkout_judge" in judge_lines

    # Prepare a clean candidate worktree and pin reviewer to it.
    cand_wt = state_dir / "candidates" / "PDD-1" / "worktree"
    cand_wt.parent.mkdir(parents=True, exist_ok=True)
    _git(tmp_path, "branch", "candidate/PDD-1", head)
    _git(tmp_path, "worktree", "add", "--detach", str(cand_wt), head)
    reviewer = next(r for r in config.roles if r.name == "reviewer")
    pinned = manager.pin_reader_target(reviewer, "candidate/PDD-1")
    assert pinned == head
    cand_lines = "\n".join(
        fanout_reader_workdir_briefing_lines(
            state_dir=state_dir,
            project_root=tmp_path,
            config=config,
            role=reviewer,
            target_ref="candidate/PDD-1",
            target_commit=pinned,
        )
    )
    assert f"`{cand_wt}`" in cand_lines
    assert "reuse_candidate_worktree" in cand_lines
    assert "reused_workspace=true" in cand_lines


class _CaptureHeadlessBackend:
    def __init__(self, backend_id: str) -> None:
        self.backend_id = backend_id
        self.calls: list[dict] = []

    def available(self) -> bool:
        return True

    def run_turn(
        self,
        *,
        prompt: str,
        cwd: Path,
        system_prompt: str,
        thread_id: str,
        provider_session_id: str,
        on_session_id,
        on_message,
        timeout_s: float,
        **kwargs,
    ) -> HeadlessTurnResult:
        sid = provider_session_id or f"sid-{self.backend_id}-{len(self.calls) + 1}"
        on_session_id(sid)
        self.calls.append({
            "cwd": Path(cwd).resolve(),
            "prompt": prompt,
            "provider_session_id": provider_session_id,
        })
        return HeadlessTurnResult(
            ok=True,
            status="completed",
            backend=self.backend_id,
            thread_id=thread_id,
            provider_session_id=sid,
            reply=f"reply from {self.backend_id} in {Path(cwd).name}",
            messages=[],
            usage={},
            resumed=bool(provider_session_id),
        )


def test_zaofu_agent_task_scope_passes_task_worktree_across_provider_handoff_and_rotation(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "repo"
    project_root.mkdir()
    state_dir = project_root / ".zf"
    state_dir.mkdir()
    task_wt = state_dir / "workdirs" / "dev-codex" / "project"
    task_wt.mkdir(parents=True)
    outside = tmp_path / "outside-evil"
    outside.mkdir()

    # Unauthorized context workdir outside project_root/state_dir must be ignored.
    guarded = resolve_task_handoff_cwd(
        state_dir=state_dir,
        project_root=project_root,
        scope="task",
        task_id="T-99",
        context={"workdir": str(outside)},
    )
    assert guarded.path == project_root.resolve()
    assert guarded.is_worktree is False

    # Turn 1 before task has a worktree: runs in project_root.
    codex_be = _CaptureHeadlessBackend("codex-headless")
    agy_be = _CaptureHeadlessBackend("antigravity-headless")
    agent = KanbanHeadlessAgent(
        state_dir=state_dir,
        project_root=project_root,
        backends={"codex-headless": codex_be, "antigravity-headless": agy_be},
    )
    r1 = agent.run_turn(
        backend="codex-headless",
        message="Discuss task T-99 plan",
        scope="task",
        task_id="T-99",
    )
    assert r1.ok is True
    assert codex_be.calls[-1]["cwd"] == project_root.resolve()

    # Now task T-99 acquires a worktree binding in role_sessions.yaml.
    registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=str(project_root))
    registry.record_dispatch_task_stage_binding(
        workflow_run_id="run-1",
        task_id="T-99",
        stage="impl",
        role_instance="dev-codex",
        backend="codex",
        cwd=str(task_wt),
    )

    # Cross-provider handoff to Antigravity immediately lands in task_wt + mentions workdir in bridge!
    r2 = agent.run_turn(
        backend="antigravity-headless",
        message="Inspect code in worktree and continue",
        scope="task",
        task_id="T-99",
    )
    assert r2.ok is True
    assert agy_be.calls[-1]["cwd"] == task_wt.resolve()
    assert f"active_workdir: {task_wt.resolve()}" in agy_be.calls[-1]["prompt"]
    assert f"workdir={task_wt.resolve()}" in agy_be.calls[-1]["prompt"]
    assert "Discuss task T-99 plan" in agy_be.calls[-1]["prompt"]

    # Same-provider continuation (Codex) after worktree appeared rotates cleanly without blocking!
    r3 = agent.run_turn(
        backend="codex-headless",
        message="Follow up in the new worktree",
        scope="task",
        task_id="T-99",
    )
    assert r3.ok is True
    assert r3.fallback_reason == "task_worktree_switched"
    assert codex_be.calls[-1]["cwd"] == task_wt.resolve()
    assert codex_be.calls[-1]["provider_session_id"] == ""
    assert "Inspect code in worktree and continue" in codex_be.calls[-1]["prompt"]


def test_reader_readonly_hook_guard_blocks_source_writes_in_reused_worktree_but_allows_emit_and_scratch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _init_repo(tmp_path)
    _write_reuse_config(tmp_path, reader_checkout_mode="reuse_if_idle")
    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)
    reused_writer_wt = state_dir / "workdirs" / "dev-codex" / "project"
    reused_writer_wt.mkdir(parents=True, exist_ok=True)
    (reused_writer_wt / "src").mkdir(exist_ok=True)
    target_src = reused_writer_wt / "src" / "app.py"
    target_src.write_text("VALUE = 1\n", encoding="utf-8")

    # Simulate reviewer running inside dev-codex's reused worktree.
    monkeypatch.setenv("ZF_ROLE_INSTANCE", "reviewer")
    monkeypatch.setenv("ZF_HOOK_TOKEN", "reviewer")

    # 1. Native Write by reviewer in reused dev-codex worktree -> MUST attribute to reviewer & BLOCK!
    code = _invoke(
        state_dir,
        event="claude.hook.pre_tool_use",
        backend="claude-code",
        payload={
            "session_id": "",
            "cwd": str(reused_writer_wt),
            "tool_name": "Write",
            "tool_input": {"file_path": str(target_src), "content": "HACKED = True\n"},
        },
        monkeypatch=monkeypatch,
    )
    assert code == 2
    events = EventLog(state_dir / "events.jsonl").read_all()
    hook_evt = [e for e in events if e.type == "claude.hook.pre_tool_use"][-1]
    assert hook_evt.actor == "reviewer"
    rejected = [e for e in events if e.type == "worker.scope_write.rejected"][-1]
    assert rejected.payload["reason"] == "reader_readonly_guard"
    assert rejected.payload["worker"] == "reviewer"

    # 2. Mutating shell command (sed -i) -> BLOCK!
    code_shell = _invoke(
        state_dir,
        event="codex.hook.pre_tool_use",
        backend="codex",
        payload={
            "session_id": "",
            "cwd": str(reused_writer_wt),
            "tool_name": "Bash",
            "tool_input": {"command": "sed -i 's/1/2/' src/app.py"},
        },
        monkeypatch=monkeypatch,
    )
    assert code_shell == 2

    # 3. Read-only pytest / git diff / controlled zf emit -> ALLOWED!
    for cmd in (
        "python3 -m pytest -q",
        "git diff HEAD~1",
        "zf emit review.approved --task T-1 --actor reviewer",
    ):
        allowed = _invoke(
            state_dir,
            event="codex.hook.pre_tool_use",
            backend="codex",
            payload={
                "session_id": "",
                "cwd": str(reused_writer_wt),
                "tool_name": "Bash",
                "tool_input": {"command": cmd},
            },
            monkeypatch=monkeypatch,
        )
        assert allowed == 0, f"expected reader command to be allowed: {cmd}"

    # 4. Authorized fanout result draft Edit -> ALLOWED!
    from zf.runtime.fanout_result_draft import prepare_fanout_result_draft

    draft_path = prepare_fanout_result_draft(
        state_dir,
        run_id="run-fanout-1-reviewer",
        label="success",
        payload={"role_instance": "reviewer", "summary": "placeholder"},
    )
    EventWriter(EventLog(state_dir / "events.jsonl")).append(
        ZfEvent(
            type="fanout.child.dispatched",
            actor="orchestrator",
            payload={
                "fanout_id": "fanout-1",
                "child_id": "reviewer",
                "run_id": "run-fanout-1-reviewer",
                "role_instance": "reviewer",
                "result_drafts": [draft_path],
            },
        )
    )
    draft_code = _invoke(
        state_dir,
        event="claude.hook.pre_tool_use",
        backend="claude-code",
        payload={
            "session_id": "",
            "cwd": str(reused_writer_wt),
            "tool_name": "Edit",
            "tool_input": {"file_path": draft_path, "old_string": "a", "new_string": "b"},
        },
        monkeypatch=monkeypatch,
    )
    assert draft_code == 0

    # 5. Writer role (dev-codex) in the same worktree -> ALLOWED!
    monkeypatch.setenv("ZF_ROLE_INSTANCE", "dev-codex")
    monkeypatch.setenv("ZF_HOOK_TOKEN", "dev-codex")
    writer_code = _invoke(
        state_dir,
        event="claude.hook.pre_tool_use",
        backend="claude-code",
        payload={
            "session_id": "",
            "cwd": str(reused_writer_wt),
            "tool_name": "Write",
            "tool_input": {"file_path": str(target_src), "content": "VALUE = 2\n"},
        },
        monkeypatch=monkeypatch,
    )
    assert writer_code == 0


def test_provider_hard_readonly_sandbox_flags_policy_preflight_and_resume(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from zf.core.config.loader import ConfigError
    from zf.core.config.schema import ProviderSessionConfig
    from zf.runtime.backend import ClaudeCodeAdapter, CodexAdapter
    from zf.runtime.provider_sandbox import probe_configured_codex_sandbox
    from zf.runtime.provider_session_config import resolve_effective_provider_session
    from zf.runtime.spawn_coordinator import SpawnCoordinator
    from zf.runtime.targeted_resume import plan_targeted_resume

    _init_repo(tmp_path)
    cfg_data = {
        "version": "1.0",
        "project": {"name": "ro-sandbox-test", "state_dir": ".zf"},
        "session": {"tmux_session": "ro-sandbox-test"},
        "runtime": {
            "workdirs": {
                "enabled": True,
                "mode": "worktree",
                "reader_sandbox": "provider_readonly",
            },
        },
        "roles": [
            {
                "name": "dev-codex",
                "backend": "codex",
                "role_kind": "writer",
                "publishes": ["dev.build.done"],
                "permission_mode": "bypass",
            },
            {
                "name": "reviewer",
                "backend": "codex",
                "role_kind": "reader",
                "publishes": ["review.approved"],
                "permission_mode": "bypass",
            },
            {
                "name": "judge",
                "backend": "claude-code",
                "role_kind": "reader",
                "publishes": ["judge.passed"],
                "permission_mode": "bypass",
                "provider_session": {"native_delegation": False},
            },
        ],
    }
    cfg_path = tmp_path / "zf.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg_data, sort_keys=False), encoding="utf-8")
    config = load_config(cfg_path)
    state_dir = tmp_path / ".zf"
    state_dir.mkdir(parents=True, exist_ok=True)

    # 1. Invalid reader_sandbox value rejected fail-closed.
    bad_cfg = tmp_path / "bad.yaml"
    bad_data = {**cfg_data, "runtime": {"workdirs": {"reader_sandbox": "invalid"}}}
    bad_cfg.write_text(yaml.safe_dump(bad_data, sort_keys=False), encoding="utf-8")
    with pytest.raises(ConfigError, match="reader_sandbox"):
        load_config(bad_cfg)

    # 2. Per-role Claude read-only merges disallowedTools cleanly & preserves Edit when allowed.
    claude_ro = RoleConfig(
        name="qa",
        backend="claude-code",
        provider_session=ProviderSessionConfig(sandbox="read-only", native_delegation=False),
    )
    claude_argv = ClaudeCodeAdapter().build_command(claude_ro)
    idx = claude_argv.index("--disallowedTools")
    assert claude_argv[idx + 1 : idx + 7] == [
        "Agent", "Task", "Write", "Edit", "MultiEdit", "NotebookEdit",
    ]
    claude_draft_ro = RoleConfig(
        name="qa-draft",
        backend="claude-code",
        allowed_tools=["Read", "Edit"],
        provider_session=ProviderSessionConfig(sandbox="read-only"),
    )
    draft_argv = ClaudeCodeAdapter().build_command(claude_draft_ro)
    d_idx = draft_argv.index("--disallowedTools")
    assert draft_argv[d_idx + 1 : d_idx + 3] == ["Write", "NotebookEdit"]
    assert "Edit" not in draft_argv[d_idx + 1 :]

    # Unsupported backend (antigravity) rejects sandbox="read-only".
    agy_ro = RoleConfig(
        name="agy-reader",
        backend="antigravity",
        provider_session=ProviderSessionConfig(sandbox="read-only"),
    )
    with pytest.raises(ValueError, match="sandbox"):
        resolve_effective_provider_session(state_dir=state_dir, role=agy_ro)

    # 3. SpawnCoordinator automatically hardens reader roles under reader_sandbox=provider_readonly,
    #    leaves writers untouched, and forwards --add-dir <state_dir> for Codex zf emit compatibility.
    transport = _PathAwareTransport()
    event_log = EventLog(state_dir / "events.jsonl")
    registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=str(tmp_path))
    coordinator = SpawnCoordinator(
        state_dir=state_dir,
        project_root=tmp_path,
        config=config,
        transport=transport,
        registry=registry,
        event_log=event_log,
    )
    dev_role = next(r for r in config.roles if r.name == "dev-codex")
    rev_role = next(r for r in config.roles if r.name == "reviewer")
    judge_role = next(r for r in config.roles if r.name == "judge")

    coordinator.spawn(dev_role, cwd=tmp_path)
    coordinator.spawn(rev_role, cwd=tmp_path)
    coordinator.spawn(judge_role, cwd=tmp_path)

    dev_argv = transport.spawned[0][1]
    rev_argv = transport.spawned[1][1]
    judge_argv = transport.spawned[2][1]

    assert "--dangerously-bypass-approvals-and-sandbox" in dev_argv
    assert "--sandbox" not in dev_argv

    assert "--dangerously-bypass-approvals-and-sandbox" not in rev_argv
    assert rev_argv[rev_argv.index("--sandbox") + 1] == "read-only"
    assert rev_argv[rev_argv.index("--ask-for-approval") + 1] == "never"
    assert rev_argv[rev_argv.index("--add-dir") + 1] == str(state_dir.resolve())

    j_idx = judge_argv.index("--disallowedTools")
    assert judge_argv[j_idx + 1 : j_idx + 7] == [
        "Agent", "Task", "Write", "Edit", "MultiEdit", "NotebookEdit",
    ]
    assert judge_argv[judge_argv.index("--add-dir") + 1] == str(state_dir.resolve())

    policy_events = [
        e for e in event_log.read_all()
        if e.type == "worker.policy.applied"
        and e.payload.get("policy_id") == "reader_provider_readonly.v1"
    ]
    assert {e.payload["role"] for e in policy_events} == {"reviewer", "judge"}

    # 4. Codex sandbox preflight probes reader roles when reader_sandbox=provider_readonly.
    monkeypatch.setattr(
        "zf.runtime.provider_sandbox.probe_codex_sandbox",
        lambda *_a, **_kw: {"phase": "bound_input", "command": [], "returncode": 0, "stdout": "", "stderr": ""},
    )
    probe = probe_configured_codex_sandbox(config, tmp_path)
    assert probe is not None
    assert probe["roles"] == ["reviewer"]

    # 5. Targeted cold-restart resume preserves provider hard read-only flags.
    registry.record_dispatch_task_stage_binding(
        workflow_run_id="run-ro",
        task_id="T-RO",
        stage="review",
        role_instance="reviewer",
        backend="codex",
        cwd=str(tmp_path),
    )
    resume_plan = plan_targeted_resume(
        state_dir=state_dir,
        project_root=tmp_path,
        config=config,
        task_id="T-RO",
        mode="handoff",
    )
    assert resume_plan["ok"] is True
    assert "--dangerously-bypass-approvals-and-sandbox" not in resume_plan["resume_argv"]
    assert resume_plan["resume_argv"][resume_plan["resume_argv"].index("--sandbox") + 1] == "read-only"
    assert resume_plan["resume_argv"][resume_plan["resume_argv"].index("--add-dir") + 1] == str(state_dir.resolve())

    # 6. CodexAdapter direct test with explicit sandbox="read-only".
    direct_codex = RoleConfig(
        name="direct-rev",
        backend="codex",
        provider_session=ProviderSessionConfig(sandbox="read-only"),
    )
    direct_argv = CodexAdapter().build_command(direct_codex)
    assert "--dangerously-bypass-approvals-and-sandbox" not in direct_argv
    assert direct_argv[direct_argv.index("--sandbox") + 1] == "read-only"
    assert direct_argv[direct_argv.index("--ask-for-approval") + 1] == "never"

