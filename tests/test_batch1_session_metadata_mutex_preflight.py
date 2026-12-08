"""Batch 1 regression tests: session catalog/resume alignment, metadata fixes, cross-entry mutex, and preflight."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from zf.core.config.schema import (
    ProjectConfig,
    RoleConfig,
    RuntimeConfig,
    RuntimeProviderHomeConfig,
    RuntimeWebTerminalConfig,
    WorkdirConfig,
    ZfConfig,
)
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.core.state.task_stage_dispatch_bindings import resolve_dispatch_effective_cwd
from zf.runtime.preflight import run_environment_advisory_checks
from zf.runtime.session_catalog import build_session_catalog
from zf.runtime.targeted_resume import plan_targeted_resume
from zf.web.headless_agent import HeadlessMessage, HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.native_session_mutex import (
    NativeSessionInUseError,
    acquire_kanban_agent_native_session_lock,
    probe_kanban_agent_native_session_lock,
)
from zf.web.task_worktree_cwd import resolve_task_handoff_cwd
from zf.web.terminal_backend import (
    HerdrProjectRuntime,
    HerdrTerminalResource,
    TerminalCapability,
    TerminalRuntimeError,
)
from zf.web.terminal_service import TerminalService


class _StubTerminalBackend:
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

    def create_terminal(
        self,
        *,
        runtime,
        workspace_id,
        project_root,
        label,
        agent_name,
        provider_kind,
        provider_args,
        start_timeout_seconds,
    ):
        return HerdrTerminalResource(
            workspace_id=workspace_id or "w1",
            tab_id="w1:t1",
            pane_id="w1:p1",
            terminal_id="term-stub-1",
            agent_name=agent_name,
            native_id="01a250ac-0e22-78f0-9e1f-4ecc359e16c3",
            native_session_source="task_resume",
            launch_mode="agent_kind",
        )

    def list_agents(self, runtime):
        return []

    def terminal_exists(self, *, runtime, tab_id: str) -> bool:
        return True


def _setup_completed_task_with_impl_and_verify(tmp_path: Path):
    repo = tmp_path / "repo"
    state_dir = repo / ".zf"
    wt = state_dir / "workdirs" / "tasks" / "wf-1" / "CALC-001-ccfe21a4f45b" / "g1" / "project"
    wt.mkdir(parents=True)
    (state_dir / "kanban.json").write_text(
        json.dumps({"tasks": [{"id": "CALC-001", "title": "Calc", "status": "done"}]}) + "\n",
        encoding="utf-8",
    )
    (state_dir / "events.jsonl").write_text("", encoding="utf-8")

    svc_codex = tmp_path / "codex-home"
    rdir = svc_codex / "sessions" / "2026" / "12" / "08"
    rdir.mkdir(parents=True)
    impl_sid = "01a250ac-0e22-78f0-9e1f-4ecc359e16c3"
    verify_sid = "01a250ae-80b0-7442-912b-aebb08d89e23"
    (rdir / f"rollout-2026-12-08-{impl_sid}.jsonl").write_text(
        json.dumps({"type": "session_meta", "payload": {"id": impl_sid, "cwd": str(wt)}}) + "\n",
        encoding="utf-8",
    )
    (rdir / f"rollout-2026-12-08-{verify_sid}.jsonl").write_text(
        json.dumps({"type": "session_meta", "payload": {"id": verify_sid, "cwd": str(wt)}}) + "\n",
        encoding="utf-8",
    )

    cfg = ZfConfig(
        project=ProjectConfig(name="batch1-demo"),
        runtime=RuntimeConfig(
            provider_home=RuntimeProviderHomeConfig(mode="service_shared", service_codex_home=str(svc_codex)),
            web_terminal=RuntimeWebTerminalConfig(enabled=True),
        ),
        roles=[
            RoleConfig(name="dev", instance_id="dev-lane-0", role_kind="writer", backend="codex", permission_mode="bypass"),
            RoleConfig(name="verify", instance_id="verify-lane-0", role_kind="reader", backend="codex", permission_mode="bypass"),
        ],
    )
    (repo / "zf.yaml").write_text(
        (
            'version: "1.0"\n'
            "project:\n  name: batch1-demo\n"
            "runtime:\n  provider_home:\n    mode: service_shared\n"
            f"    service_codex_home: {svc_codex}\n"
            "roles:\n"
            "  - name: dev\n    instance_id: dev-lane-0\n    role_kind: writer\n    backend: codex\n"
            "  - name: verify\n    instance_id: verify-lane-0\n    role_kind: reader\n    backend: codex\n"
        ),
        encoding="utf-8",
    )

    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    with reg._locked():
        reg._task_stage_bindings["task-stage-impl-111"] = {
            "workflow_run_id": "wf-1",
            "task_id": "CALC-001",
            "stage": "impl",
            "provider": "codex",
            "provider_session_id": impl_sid,
            "bound_role_instance": "dev-lane-0",
            "cwd": str(wt),
            "status": "archived",
            "updated_at": "2026-12-08T01:00:00+00:00",
        }
        reg._task_stage_bindings["task-stage-verify-222"] = {
            "workflow_run_id": "wf-1",
            "task_id": "CALC-001",
            "stage": "verify",
            "provider": "codex",
            "provider_session_id": verify_sid,
            "bound_role_instance": "verify-lane-0",
            "cwd": str(wt),
            "status": "archived",
            "updated_at": "2026-12-08T01:05:00+00:00",
        }
        reg._meta["dev-lane-0"] = {
            "backend": "codex",
            "lifecycle_state": "suspended",
            "cwd": str(wt),
        }
        reg._meta["verify-lane-0"] = {
            "backend": "codex",
            "provider_session_id": verify_sid,
            "lifecycle_state": "suspended",
            "cwd": str(wt),
        }
        reg._save()
    # Rotate dev-lane-0 like task_pipeline_terminal does — must mark synthetic seed, not real UUID
    reg.rotate("dev-lane-0")
    return repo, state_dir, wt, cfg, impl_sid, verify_sid


def test_archived_bindings_resumable_suspended_slots_accurate_and_impl_preferred(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ZF_PROVIDER_HOME_MODE", raising=False)
    repo, state_dir, wt, cfg, impl_sid, verify_sid = _setup_completed_task_with_impl_and_verify(tmp_path)

    # 1. Session catalog marks archived task bindings resumable=True, suspended slots status=suspended,
    # and does NOT expose synthetic uuid5 rotation seed as a live resumable session.
    catalog = build_session_catalog(state_dir, repo, config=cfg)
    by_key = {item["zf_session_key"]: item for item in catalog["sessions"]}
    assert by_key["wf:wf-1:CALC-001:impl"]["status"] == "archived"
    assert by_key["wf:wf-1:CALC-001:impl"]["resumable"] is True
    assert by_key["wf:wf-1:CALC-001:verify"]["resumable"] is True

    assert by_key["wf:resident:dev-lane-0"]["status"] == "suspended"
    assert by_key["wf:resident:dev-lane-0"]["provider_session_id"] == ""
    assert by_key["wf:resident:dev-lane-0"]["resumable"] is False

    assert by_key["wf:resident:verify-lane-0"]["status"] == "suspended"
    assert by_key["wf:resident:verify-lane-0"]["provider_session_id"] == verify_sid
    assert by_key["wf:resident:verify-lane-0"]["resumable"] is True

    # 2. Targeted resume without explicit stage (or with stale non-session stage 'static_gate') prefers impl over verify
    plan_default = plan_targeted_resume(state_dir=state_dir, project_root=repo, config=cfg, task_id="CALC-001")
    assert plan_default["ok"] is True
    assert plan_default["stage"] == "impl"
    assert plan_default["provider_session_id"] == impl_sid
    assert plan_default["binding_key"] == "task-stage-impl-111"

    plan_stale_stage = plan_targeted_resume(
        state_dir=state_dir, project_root=repo, config=cfg, task_id="CALC-001", stage="static_gate",
    )
    assert plan_stale_stage["ok"] is True
    assert plan_stale_stage["stage"] == "impl"
    assert plan_stale_stage["binding_key"] == "task-stage-impl-111"

    # Explicit --stage verify still honors verify
    plan_verify = plan_targeted_resume(
        state_dir=state_dir, project_root=repo, config=cfg, task_id="CALC-001", stage="verify",
    )
    assert plan_verify["ok"] is True
    assert plan_verify["stage"] == "verify"
    assert plan_verify["provider_session_id"] == verify_sid


def test_hashed_task_workspace_glob_and_candidate_cwd_override(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    state_dir = repo / ".zf"
    wt_hashed = state_dir / "workdirs" / "tasks" / "wf-1" / "CALC-001-ccfe21a4f45b" / "g1" / "project"
    wt_other = state_dir / "workdirs" / "tasks" / "wf-1" / "CALC-0010-123456789abc" / "g1" / "project"
    cand_wt = state_dir / "candidates" / "PRD-1" / "worktree"
    wt_hashed.mkdir(parents=True)
    wt_other.mkdir(parents=True)
    cand_wt.mkdir(parents=True)

    # Without role_sessions.yaml, hashed workspace glob resolves CALC-001 cleanly and ignores CALC-0010
    resolved = resolve_task_handoff_cwd(
        state_dir=state_dir, project_root=repo, scope="task", task_id="CALC-001",
    )
    assert resolved.path == wt_hashed.resolve()
    assert resolved.source == "task_workspace"

    # resolve_dispatch_effective_cwd prefers explicit candidate spawn_cwd over stale active_task_workspace
    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    reg.update_instance_meta("verify-lane-0", active_task_workspace=str(wt_hashed))
    role = SimpleNamespace(instance_id="verify-lane-0", name="verify", role_kind="reader")
    eff = resolve_dispatch_effective_cwd(
        state_dir=state_dir,
        project_root=repo,
        config=ZfConfig(project=ProjectConfig(name="demo")),
        role=role,
        registry=reg,
        spawn_cwd=cand_wt,
    )
    assert eff == cand_wt


def test_cross_entry_native_session_mutex_between_web_terminal_and_kanban_agent(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ZF_PROVIDER_HOME_MODE", raising=False)
    repo, state_dir, _wt, cfg, impl_sid, _verify_sid = _setup_completed_task_with_impl_and_verify(tmp_path)

    svc = TerminalService(
        project_id="batch1-demo",
        project_root=repo,
        state_dir=state_dir,
        config=RuntimeWebTerminalConfig(enabled=True),
        allowed_providers=("codex",),
        zf_config=cfg,
        backend=_StubTerminalBackend(),
        usage_binding_wait_seconds=0.0,
    )

    # 1. Holding Kanban Agent in-flight lock blocks Web Terminal native resume with 409
    with acquire_kanban_agent_native_session_lock(state_dir, impl_sid, thread_id="thr-1", backend="codex-headless"):
        assert probe_kanban_agent_native_session_lock(state_dir, impl_sid) is not None
        with pytest.raises(TerminalRuntimeError) as exc_info:
            svc.create_session(
                provider="codex",
                slot="resume-CALC-001-impl",
                linked_task_id="CALC-001",
                linked_binding_key="manual:CALC-001:static_gate",
                link_mode="resume",
                stage="static_gate",
                resume_native=True,
            )
        assert exc_info.value.code == "native_session_in_use"
        assert exc_info.value.status_code == 409

    # 2. Once Kanban lock is released, Web Terminal succeeds AND canonicalizes linked_binding_key
    rec = svc.create_session(
        provider="codex",
        slot="resume-CALC-001-impl",
        linked_task_id="CALC-001",
        linked_binding_key="manual:CALC-001:static_gate",
        link_mode="resume",
        stage="static_gate",
        resume_native=True,
    )
    assert rec.linked_binding_key == "task-stage-impl-111"
    assert rec.provider_session_id == impl_sid

    # 3. Second Web Terminal slot trying to attach the same native UUID fails closed with 409
    with pytest.raises(TerminalRuntimeError) as dup_exc:
        svc.create_session(
            provider="codex",
            slot="resume-CALC-001-second",
            linked_task_id="CALC-001",
            link_mode="resume",
            resume_native=True,
        )
    assert dup_exc.value.code == "native_session_in_use"

    # 4. Active Web Terminal blocks Kanban Agent from concurrently writing to the same native UUID
    class _DummyAdapter:
        backend_id = "codex-headless"

        def available(self) -> bool:
            return True

        def run_turn(self, **kwargs):
            return HeadlessTurnResult(
                ok=True, status="ok", backend="codex-headless",
                thread_id=kwargs["thread_id"], provider_session_id=impl_sid,
                reply="should not run", messages=[], usage={},
            )

    agent = KanbanHeadlessAgent(
        state_dir=state_dir,
        project_root=repo,
        backends={"codex-headless": _DummyAdapter()},
    )
    blocked = agent.run_turn(
        backend="codex-headless",
        message="check concurrent write",
        scope="task",
        task_id="CALC-001",
        thread_key="task:CALC-001",
    )
    assert blocked.ok is False
    assert blocked.status == "native_session_in_use"
    assert "Web Terminal" in blocked.error

    # With fresh_session=True, Kanban Agent bypasses the locked native UUID cleanly
    fresh = agent.run_turn(
        backend="codex-headless",
        message="start fresh instead",
        scope="task",
        task_id="CALC-001",
        thread_key="task:CALC-001",
        context={"fresh_session": True},
    )
    assert fresh.ok is True


def test_environment_advisory_preflight_checks_report_models_herdr_and_sandbox(monkeypatch) -> None:
    cfg = ZfConfig(
        project=ProjectConfig(name="preflight-demo"),
        runtime=RuntimeConfig(
            web_terminal=RuntimeWebTerminalConfig(enabled=True, herdr_binary="/nonexistent/herdr"),
            workdirs=WorkdirConfig(reader_sandbox="provider_readonly"),
        ),
        roles=[
            RoleConfig(name="verify", instance_id="verify-lane-0", role_kind="reader", backend="codex", model="gpt-6.2-sol"),
        ],
    )
    monkeypatch.setattr("zf.runtime.preflight.shutil.which", lambda name: None if name == "bwrap" else "/usr/bin/codex")
    monkeypatch.setattr(
        "zf.runtime.preflight.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="Logged in using ChatGPT\n", stderr=""),
    )
    results = {item.name: item for item in run_environment_advisory_checks(cfg)}
    assert results["codex_model_readiness"].ok is False
    assert "gpt-6.2-sol" in results["codex_model_readiness"].detail
    assert results["web_terminal_herdr"].ok is False
    assert results["reader_sandbox_capability"].ok is False
    assert "bwrap" in results["reader_sandbox_capability"].detail
