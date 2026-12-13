"""Regression tests for PrdFlow v5 .zf retention inventory and completed-task native session resume."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from zf.core.config.schema import (
    ProjectConfig,
    RoleConfig,
    RuntimeConfig,
    RuntimeProviderHomeConfig,
    RuntimeWebTerminalConfig,
    ZfConfig,
)
from zf.core.events.model import ZfEvent
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.retention_inventory import build_retention_inventory
from zf.runtime.session_catalog import build_session_catalog
from zf.web.headless_agent import KanbanHeadlessAgent, HeadlessTurnResult
from zf.web.server import create_app
from zf.web.terminal_backend import (
    HerdrProjectRuntime,
    HerdrTerminalResource,
    TerminalCapability,
)
from zf.web.terminal_service import TerminalService


class _CapturingCodexHeadlessBackend:
    backend_id = "codex-headless"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def available(self) -> bool:
        return True

    def run_turn(self, **kwargs: Any) -> HeadlessTurnResult:
        self.calls.append(dict(kwargs))
        sid = str(kwargs.get("provider_session_id") or "fresh-sid-0001")
        on_sid = kwargs.get("on_session_id")
        if callable(on_sid):
            on_sid(sid)
        return HeadlessTurnResult(
            ok=True,
            status="completed",
            backend=self.backend_id,
            thread_id=str(kwargs.get("thread_id") or ""),
            provider_session_id=sid,
            reply=f"resumed={bool(kwargs.get('provider_session_id'))} sid={sid} cwd={kwargs.get('cwd')}",
            messages=[],
            usage={},
            resumed=bool(kwargs.get("provider_session_id")),
        )


class _CapturingTerminalBackend:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []

    def probe(self) -> TerminalCapability:
        return TerminalCapability(
            available=True,
            backend="herdr",
            binary="herdr",
            version="0.9.5",
            schema_available=True,
            observe_bridge=True,
            control_bridge=True,
            tab_rename=True,
        )

    def ensure_project_runtime(self, session_name: str) -> HerdrProjectRuntime:
        return HerdrProjectRuntime(session_name=session_name, server_pid=9001)

    def create_terminal(self, **kwargs: Any) -> HerdrTerminalResource:
        self.created.append(dict(kwargs))
        return HerdrTerminalResource(
            workspace_id=str(kwargs.get("workspace_id") or "ws-resume-1"),
            tab_id="tab-resume-1",
            pane_id="pane-resume-1",
            terminal_id="term-herdr-1",
            agent_name=str(kwargs.get("agent_name") or "zfresume"),
            native_id="",
            native_session_source="task_resume",
            launch_mode="agent_kind",
        )

    def list_agents(self, runtime: HerdrProjectRuntime) -> list[Any]:
        return []

    def terminal_exists(self, *, runtime: HerdrProjectRuntime, tab_id: str) -> bool:
        return True


def _setup_completed_task_env(tmp_path: Path, *, task_status: str = "done") -> tuple[Path, Path, Path, Path, str, ZfConfig]:
    repo = tmp_path / "repo"
    state_dir = repo / ".zf"
    task_wt = state_dir / "workdirs" / "tasks" / "wf-1" / "CALC-001-abc" / "g1" / "project"
    task_wt.mkdir(parents=True)
    svc_codex = tmp_path / "svc-codex"
    orig_sid = "01a250ac-0e22-78f0-9e1f-4ecc359e16c3"
    rollout = svc_codex / "sessions" / "2026" / "12" / "07" / f"rollout-2026-12-07T08-23-00-{orig_sid}.jsonl"
    rollout.parent.mkdir(parents=True)
    rollout.write_text(
        json.dumps({"type": "session_meta", "payload": {"id": orig_sid, "cwd": str(task_wt)}}) + "\n",
        encoding="utf-8",
    )

    (state_dir / "events.jsonl").write_text("", encoding="utf-8")
    (state_dir / "kanban.json").write_text(
        json.dumps([{"id": "CALC-001", "title": "Calc", "status": task_status, "assigned_to": "dev-lane-0"}]),
        encoding="utf-8",
    )
    (repo / "zf.yaml").write_text(
        (
            'version: "1.0"\n'
            "project:\n"
            "  name: calc-resume\n"
            "runtime:\n"
            "  provider_home:\n"
            "    mode: service_shared\n"
            f"    service_codex_home: {svc_codex}\n"
            "  web_terminal:\n"
            "    enabled: true\n"
            "roles:\n"
            "  - name: dev-lane-0\n"
            "    instance_id: dev-lane-0\n"
            "    backend: codex\n"
            "    model: gpt-6.1-sol\n"
            "    permission_mode: bypass\n"
            "    role_kind: writer\n"
        ),
        encoding="utf-8",
    )
    cfg = ZfConfig(
        project=ProjectConfig(name="calc-resume"),
        runtime=RuntimeConfig(
            provider_home=RuntimeProviderHomeConfig(mode="service_shared", service_codex_home=str(svc_codex)),
            web_terminal=RuntimeWebTerminalConfig(enabled=True),
        ),
        roles=[
            RoleConfig(
                name="dev-lane-0",
                instance_id="dev-lane-0",
                backend="codex",
                model="gpt-6.1-sol",
                permission_mode="bypass",
                role_kind="writer",
            )
        ],
    )
    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    binding = reg.bind_task_stage_session(
        workflow_run_id="wf-1",
        task_id="CALC-001",
        stage="impl",
        rework_affinity_id="map1:impl",
        role_instance="dev-lane-0",
        role_config_digest="digest-1",
        workspace_generation=1,
        placement_epoch=1,
        backend="codex",
    )
    reg.activate_task_stage_session(binding_key=binding["binding_key"], role_instance="dev-lane-0")
    reg.update_instance_meta("dev-lane-0", active_task_workspace=str(task_wt), cwd=str(task_wt))
    reg.record_dispatch_task_stage_binding(
        workflow_run_id="wf-1",
        task_id="CALC-001",
        stage="impl",
        role_instance="dev-lane-0",
        backend="codex",
        cwd=task_wt,
        display_title="Calc",
    )
    assert reg.bind_codex_session("dev-lane-0", orig_sid, session_path=rollout, observed_from="observer")
    if task_status == "done":
        reg.seal_task_stage_bindings_for_task("CALC-001")
    return repo, state_dir, task_wt, rollout, orig_sid, cfg


def test_retention_inventory_classifies_v5_runtime_tree_with_zero_unknowns(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    (state_dir / "kanban.json").write_text("[]\n", encoding="utf-8")
    # Write a pre-relocation plan_ports event (workdir-relative ref + logical_name) that must NOT
    # be misclassified as a dangling state_dir sidecar ref.
    ev = ZfEvent(
        type="workflow.call.result.reported",
        actor="planner",
        payload={
            "plan_ports": [
                {
                    "logical_name": "execution_spec",
                    "schema_version": "task-scoped-plan-input.v1",
                    "ref": "artifacts/plan/execution_spec.json",
                    "sha256": "a" * 64,
                }
            ]
        },
    )
    (state_dir / "events.jsonl").write_text(ev.to_json() + "\n", encoding="utf-8")

    # Populate all PrdFlow v5 runtime directories observed in live E2E
    for rel in [
        "fanouts/run-fanout-1/summary.json",
        "workflow-requests/wf-1/proposal.json",
        "runtime-skills/dev-lane-0/hash1/SKILL.md",
        "tmp/scratch-result.json",
        "candidates/PRD-RUN-1/worktree/src/app.py",
        "workdirs/dev-lane-0/scratch.txt",
        "terminal-resource-registry.v1.json",
        "terminal-cost.jsonl",
    ]:
        p = state_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("ok\n", encoding="utf-8")

    report = build_retention_inventory(state_dir)
    unknown = [
        item
        for group in ("protected", "candidates", "blocked")
        for item in report[group]
        if item["category"] == "unknown"
    ]
    assert unknown == []
    assert report["issues"] == []
    assert report["status"] == "ready"
    by_path = {
        item["path"]: item
        for group in ("protected", "candidates", "blocked")
        for item in report[group]
    }
    assert by_path["fanouts/**"]["category"] == "audit_required_sidecar"
    assert by_path["workflow-requests/**"]["category"] == "audit_required_sidecar"
    assert by_path["runtime-skills/dev-lane-0/hash1/SKILL.md"]["category"] == "rebuildable_projection"
    assert by_path["tmp/scratch-result.json"]["category"] == "rebuildable_projection"
    assert by_path["candidates/PRD-RUN-1/**"]["category"] == "active_candidate"
    assert by_path["workdirs/dev-lane-0/**"]["category"] == "recoverable_workdir"


def test_kanban_agent_seeds_completed_task_native_session_and_guards_active_task(tmp_path: Path) -> None:
    repo, state_dir, task_wt, _rollout, orig_sid, _cfg = _setup_completed_task_env(tmp_path, task_status="done")
    fake_backend = _CapturingCodexHeadlessBackend()
    runner = KanbanHeadlessAgent(
        state_dir=state_dir,
        project_root=repo,
        backends={"codex-headless": fake_backend},
    )

    result = runner.run_turn(
        backend="codex-headless",
        message="Continue from original session and verify tests",
        scope="task",
        task_id="CALC-001",
        thread_key="task:CALC-001",
    )
    assert result.ok is True
    assert result.provider_session_id == orig_sid
    assert result.resumed is True
    assert Path(fake_backend.calls[0]["cwd"]).resolve() == task_wt.resolve()
    assert fake_backend.calls[0]["provider_session_id"] == orig_sid
    assert result.telemetry["task_native_session_seed"]["provider_session_id"] == orig_sid
    assert result.telemetry["task_native_session_seed"]["seeded"] is True

    # Active kernel-owned in_progress task must NOT hijack live worker's native session
    repo2, state_dir2, _wt2, _r2, _sid2, _cfg2 = _setup_completed_task_env(tmp_path / "active", task_status="in_progress")
    fake_active = _CapturingCodexHeadlessBackend()
    runner2 = KanbanHeadlessAgent(
        state_dir=state_dir2,
        project_root=repo2,
        backends={"codex-headless": fake_active},
    )
    res2 = runner2.run_turn(
        backend="codex-headless",
        message="Inspect active task",
        scope="task",
        task_id="CALC-001",
        thread_key="task:CALC-001",
    )
    assert res2.ok is True
    assert fake_active.calls[0]["provider_session_id"] == ""
    assert "task_native_session_seed" not in (res2.telemetry or {})


def test_web_terminal_resumes_completed_task_native_session_in_worktree(tmp_path: Path) -> None:
    repo, state_dir, task_wt, rollout, orig_sid, cfg = _setup_completed_task_env(tmp_path, task_status="done")
    fake_term = _CapturingTerminalBackend()
    svc = TerminalService(
        project_id="calc-resume",
        project_root=repo,
        state_dir=state_dir,
        config=RuntimeWebTerminalConfig(enabled=True),
        allowed_providers=("codex",),
        backend=fake_term,
        usage_binding_wait_seconds=0.0,
        zf_config=cfg,
    )

    rec = svc.create_session(
        provider="codex",
        slot="resume-CALC-001",
        title="CALC-001 原会话",
        linked_task_id="CALC-001",
        link_mode="resume",
        stage="impl",
        resume_native=True,
    )
    assert rec.link_mode == "resume"
    assert rec.linked_task_id == "CALC-001"
    assert rec.provider_session_id == orig_sid
    assert rec.provider_session_path == str(rollout)
    assert Path(rec.project_root).resolve() == task_wt.resolve()

    assert len(fake_term.created) == 1
    created = fake_term.created[0]
    assert Path(created["project_root"]).resolve() == task_wt.resolve()
    assert created["provider_args"][:2] == ("resume", orig_sid)
    assert "-m" in created["provider_args"] and "gpt-6.1-sol" in created["provider_args"]

    proj = rec.projection()
    assert proj["cwd"] == str(task_wt.resolve())
    assert "provider_session_id" not in proj

    cat = build_session_catalog(state_dir, repo, config=cfg, task_id="CALC-001")
    term_rows = [row for row in cat["sessions"] if row["entry_kind"] == "web_terminal"]
    assert len(term_rows) == 1
    assert term_rows[0]["link_mode"] == "resume"
    assert term_rows[0]["provider_session_id"] == orig_sid
    assert Path(term_rows[0]["cwd"]).resolve() == task_wt.resolve()

    # Executing targeted resume with a UI stage like "static_gate" must reuse the canonical
    # task-stage-* binding rather than spawning a phantom empty-sid binding.
    from zf.runtime.targeted_resume import execute_targeted_resume

    exec_res = execute_targeted_resume(
        state_dir=state_dir, project_root=repo, config=cfg,
        task_id="CALC-001", stage="static_gate", mode="native",
    )
    assert exec_res["ok"] is True
    assert exec_res["binding_key"].startswith("task-stage-")
    assert exec_res["provider_session_id"] == orig_sid
    reloaded_bindings = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo).task_stage_bindings()
    assert len(reloaded_bindings) == 1

    # Also verify route forwarding via TestClient with missing history failing closed (409)
    rollout.unlink()
    app = create_app(state_dir=state_dir, project_root=repo, config=cfg, read_only=False)
    # TestClient calls real route validation when herdr isn't mocked; verify service directly fails closed (409)
    try:
        svc.create_session(
            provider="codex",
            slot="resume-missing",
            linked_task_id="CALC-001",
            link_mode="resume",
            resume_native=True,
        )
        raise AssertionError("expected 409 when native history is missing")
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 409
