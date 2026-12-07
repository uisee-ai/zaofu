"""Regression tests for user_shared Codex session isolation and Task Pipeline stage binding."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from zf.cli.hook_recv import _resolve_hook_actor
from zf.core.config.schema import (
    ProjectConfig,
    RoleConfig,
    RuntimeConfig,
    RuntimeProviderHomeConfig,
    WorkdirConfig,
    ZfConfig,
)
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.core.state.task_stage_dispatch_bindings import resolve_dispatch_effective_cwd
from zf.runtime.session_catalog import build_session_catalog


def _write_codex_rollout(path: Path, sid: str, cwd: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        "timestamp": "2026-12-07T12:51:44.000Z",
        "type": "session_meta",
        "payload": {"id": sid, "cwd": str(cwd), "originator": "codex-tui"},
    }
    path.write_text(json.dumps(meta) + "\n", encoding="utf-8")


def test_user_shared_codex_observer_isolates_roles_by_target_cwd_and_never_steals(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    state_dir = project / ".zf"
    shared_sessions = tmp_path / "home-codex" / "sessions" / "2026" / "12" / "07"
    ws_product = state_dir / "workdirs" / "product-scan" / "project"
    ws_tech = state_dir / "workdirs" / "tech-scan" / "project"
    ws_dev = state_dir / "workdirs" / "tasks" / "wf-1" / "CALC-CORE" / "g1" / "project"
    ws_orch = state_dir / "workdirs" / "orchestrator" / "project"
    for p in (ws_product, ws_tech, ws_dev, ws_orch):
        p.mkdir(parents=True)

    u_prod = "01a25088-857a-7c20-ad29-8193fa101163"
    u_tech = "01a25088-94e9-7833-b60f-1cdf5702c200"
    u_dev = "01a2508f-62f3-75e3-a6cc-8fc8768680c1"
    f_prod = shared_sessions / f"rollout-2026-12-07T07-44-14-{u_prod}.jsonl"
    f_tech = shared_sessions / f"rollout-2026-12-07T07-44-18-{u_tech}.jsonl"
    f_dev = shared_sessions / f"rollout-2026-12-07T07-51-44-{u_dev}.jsonl"
    _write_codex_rollout(f_prod, u_prod, ws_product)
    _write_codex_rollout(f_tech, u_tech, ws_tech)
    _write_codex_rollout(f_dev, u_dev, ws_dev)
    now = time.time()
    os.utime(f_prod, (now - 3, now - 3))
    os.utime(f_tech, (now - 2, now - 2))
    os.utime(f_dev, (now - 1, now - 1))

    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=str(project))

    # Each role observes strictly its own target_cwd rollout, even though f_dev is newest.
    obs_prod = reg.observe_codex_session(
        "product-scan", since_ts=now - 60, max_wait_seconds=0.1,
        sessions_root=tmp_path / "home-codex" / "sessions", target_cwd=ws_product,
    )
    obs_tech = reg.observe_codex_session(
        "tech-scan", since_ts=now - 60, max_wait_seconds=0.1,
        sessions_root=tmp_path / "home-codex" / "sessions", target_cwd=ws_tech,
    )
    obs_dev = reg.observe_codex_session(
        "dev-lane-0", since_ts=now - 60, max_wait_seconds=0.1,
        sessions_root=tmp_path / "home-codex" / "sessions", target_cwd=ws_dev,
    )
    # orchestrator has not created its own rollout yet; it must NOT steal dev-lane-0's rollout.
    obs_orch = reg.observe_codex_session(
        "orchestrator", since_ts=now - 60, max_wait_seconds=0.05,
        sessions_root=tmp_path / "home-codex" / "sessions", target_cwd=ws_orch,
    )

    assert obs_prod is not None and str(obs_prod[0]) == u_prod
    assert obs_tech is not None and str(obs_tech[0]) == u_tech
    assert obs_dev is not None and str(obs_dev[0]) == u_dev
    assert obs_orch is None

    # Even if an observer directly attempts to bind a UUID already owned by dev-lane-0,
    # observed_from="observer" refuses to steal it.
    assert reg.bind_codex_session(
        "orchestrator", u_dev, session_path=f_dev, observed_from="observer",
    ) is False
    reloaded = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=str(project))
    assert str(reloaded.get("dev-lane-0")) == u_dev
    assert reloaded.get("orchestrator") is None
    assert reloaded.instance_meta()["dev-lane-0"].get("unbound_reason") is None


def test_user_shared_codex_hook_binds_session_from_env_actor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = tmp_path / "project"
    state_dir = project / ".zf"
    state_dir.mkdir(parents=True)
    shared_rollout = (
        tmp_path / "home-codex" / "sessions" / "2026" / "12" / "07"
        / "rollout-2026-12-07T07-51-44-01a2508f-62f3-75e3-a6cc-8fc8768680c1.jsonl"
    )
    _write_codex_rollout(
        shared_rollout,
        "01a2508f-62f3-75e3-a6cc-8fc8768680c1",
        project,
    )
    monkeypatch.setenv("ZF_ROLE_INSTANCE", "dev-lane-0")
    monkeypatch.setenv("ZF_HOOK_TOKEN", "dev-lane-0")

    actor = _resolve_hook_actor(
        state_dir=state_dir,
        project_root=project,
        event_type="codex.hook.pre_tool_use",
        payload={"transcript_path": str(shared_rollout)},
        session_id="01a2508f-62f3-75e3-a6cc-8fc8768680c1",
    )
    assert actor == "dev-lane-0"
    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=str(project))
    assert str(reg.get("dev-lane-0")) == "01a2508f-62f3-75e3-a6cc-8fc8768680c1"
    assert reg.get_path("dev-lane-0") == shared_rollout


def test_dispatch_binding_preserves_canonical_task_pipeline_key_and_workspace_cwd(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    state_dir = project / ".zf"
    task_ws = state_dir / "workdirs" / "tasks" / "wf-1" / "CALC-CORE-abc" / "g1" / "project"
    task_ws.mkdir(parents=True)

    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=str(project))
    canonical = reg.bind_task_stage_session(
        workflow_run_id="wf-1",
        task_id="CALC-CORE",
        stage="impl",
        rework_affinity_id="map-hash:impl",
        role_instance="dev-lane-0",
        role_config_digest="cfg-digest-1",
        workspace_generation=1,
        placement_epoch=1,
        backend="codex",
    )
    reg.activate_task_stage_session(
        binding_key=canonical["binding_key"],
        role_instance="dev-lane-0",
    )
    reg.update_instance_meta("dev-lane-0", active_task_workspace=str(task_ws))

    cfg = ZfConfig(
        project=ProjectConfig(name="demo"),
        runtime=RuntimeConfig(
            provider_home=RuntimeProviderHomeConfig(mode="user_shared"),
            workdirs=WorkdirConfig(enabled=True, mode="worktree", root=".zf/workdirs"),
        ),
        roles=[RoleConfig(name="dev-lane-0", instance_id="dev-lane-0", backend="codex", role_kind="writer")],
    )
    resolved_cwd = resolve_dispatch_effective_cwd(
        state_dir=state_dir,
        project_root=project,
        config=cfg,
        role=cfg.roles[0],
        registry=reg,
    )
    assert resolved_cwd == task_ws

    updated = reg.record_dispatch_task_stage_binding(
        workflow_run_id="wf-1",
        task_id="CALC-CORE",
        stage="impl",
        role_instance="dev-lane-0",
        backend="codex",
        cwd=resolved_cwd,
        display_title="Implement multiply and safe_divide",
    )
    # Must update canonical task-stage-* binding in place without creating a duplicate or clobbering key.
    assert updated["binding_key"] == canonical["binding_key"]
    assert updated["cwd"] == str(task_ws)
    assert updated["display_title"] == "Implement multiply and safe_divide"

    reloaded = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=str(project))
    assert list(reloaded.task_stage_bindings().keys()) == [canonical["binding_key"]]
    meta = reloaded.instance_meta()["dev-lane-0"]
    assert meta["active_task_stage_binding_key"] == canonical["binding_key"]
    assert meta["cwd"] == str(task_ws)

    # Observing Codex session backfills the canonical task-stage-* binding directly.
    sid = "01a2508f-62f3-75e3-a6cc-8fc8768680c1"
    rollout = tmp_path / f"rollout-{sid}.jsonl"
    _write_codex_rollout(rollout, sid, task_ws)
    assert reloaded.bind_codex_session("dev-lane-0", sid, session_path=rollout, observed_from="observer")
    final_binding = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=str(project)).task_stage_bindings()[canonical["binding_key"]]
    assert final_binding["provider_session_id"] == sid
    assert final_binding["provider_session_observed"] is True
    assert final_binding["cwd"] == str(task_ws)

    cat = build_session_catalog(state_dir, project, scope="workflow")
    wf_rows = [row for row in cat["sessions"] if row["task_id"] == "CALC-CORE"]
    assert len(wf_rows) == 1
    assert wf_rows[0]["zf_session_key"] == "wf:wf-1:CALC-CORE:impl"
    assert wf_rows[0]["provider_session_id"] == sid
    assert wf_rows[0]["cwd"] == str(task_ws)
