"""Tests for targeted cold-restart recovery by Task/Role (runtime, CLI `zf resume`, and Web API)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from zf.cli.main import main as cli_main
from zf.core.config.schema import ProjectConfig, RoleConfig, RuntimeConfig, RuntimeProviderHomeConfig, ZfConfig
from zf.core.events.log import EventLog
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.targeted_resume import execute_targeted_resume, plan_targeted_resume
from zf.web.server import create_app


def _seed_project(tmp_path: Path) -> tuple[Path, Path, Path, Path, ZfConfig]:
    repo = tmp_path / "repo"
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True)
    (state_dir / "kanban.json").write_text('{"tasks": [{"id": "T17", "title": "DB import", "status": "in_progress"}]}\n', encoding="utf-8")
    (state_dir / "events.jsonl").write_text("", encoding="utf-8")

    wt = state_dir / "workdirs" / "tasks" / "R42" / "T17" / "g1" / "project"
    wt.mkdir(parents=True)

    svc_codex = tmp_path / "svc-codex"
    rollout_dir = svc_codex / "sessions" / "2026" / "12" / "07"
    rollout_dir.mkdir(parents=True)
    (rollout_dir / "rollout-2026-12-07-thr-t17.jsonl").write_text(
        json.dumps({"type": "session_meta", "payload": {"id": "thr-t17", "cwd": str(wt)}}) + "\n",
        encoding="utf-8",
    )

    cfg = ZfConfig(
        project=ProjectConfig(name="resume-demo"),
        runtime=RuntimeConfig(
            provider_home=RuntimeProviderHomeConfig(
                mode="service_shared",
                service_codex_home=str(svc_codex),
            )
        ),
        roles=[
            RoleConfig(
                name="dev",
                instance_id="dev-lane-3",
                backend="codex",
                model="gpt-6.2-sol",
                permission_mode="bypass",
            ),
        ],
    )
    (repo / "zf.yaml").write_text(
        (
            'version: "1.0"\n'
            "project:\n"
            "  name: resume-demo\n"
            "runtime:\n"
            "  provider_home:\n"
            "    mode: service_shared\n"
            f"    service_codex_home: {svc_codex}\n"
            "roles:\n"
            "  - name: dev\n"
            "    backend: codex\n"
            "    model: gpt-6.2-sol\n"
            "    permission_mode: bypass\n"
        ),
        encoding="utf-8",
    )

    registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    with registry._locked():
        registry._task_stage_bindings["R42:T17:impl"] = {
            "workflow_run_id": "R42",
            "task_id": "T17",
            "stage": "impl",
            "provider": "codex",
            "provider_session_id": "thr-t17",
            "bound_role_instance": "dev-lane-3",
            "cwd": str(wt),
            "updated_at": "2026-12-07T02:00:00+00:00",
        }
        registry._meta["dev-lane-3"] = {
            "backend": "codex",
            "provider_session_id": "thr-t17",
            "cwd": str(wt),
        }
        registry._save()
    return repo, state_dir, wt, svc_codex, cfg


def test_targeted_resume_native_preserves_permissions_and_auto_degrades_on_switch_or_missing_history(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("ZF_PROVIDER_HOME_MODE", raising=False)
    repo, state_dir, wt, svc_codex, cfg = _seed_project(tmp_path)

    # 1. Native Codex resume preserves permission_mode=bypass + model flags and exact worktree cwd
    res_native = execute_targeted_resume(
        state_dir=state_dir,
        project_root=repo,
        config=cfg,
        task_id="T17",
        mode="auto",
    )
    assert res_native["ok"] is True
    assert res_native["resolved_mode"] == "native"
    assert res_native["cwd"] == str(wt)
    assert res_native["resume_argv"] == [
        "codex", "resume", "thr-t17", "--dangerously-bypass-approvals-and-sandbox", "-m", "gpt-6.2-sol"
    ]

    # 2. Cross-provider switch (codex -> claude-code) automatically degrades to handoff with persisted packet
    res_switch = execute_targeted_resume(
        state_dir=state_dir,
        project_root=repo,
        config=cfg,
        task_id="T17",
        mode="auto",
        provider_override="claude-code",
    )
    assert res_switch["ok"] is True
    assert res_switch["resolved_mode"] == "handoff"
    assert res_switch["fallback_reason"] == "provider_switched"
    assert "--dangerously-skip-permissions" in res_switch["resume_argv"]
    assert "--session-id" in res_switch["resume_argv"]
    packet = json.loads(Path(res_switch["handoff_packet_ref"]).read_text(encoding="utf-8"))
    assert packet["previous_provider"] == "codex"
    assert packet["next_provider"] == "claude-code"
    assert packet["handoff_columns"]["agent_notes"]["authorizes_execution"] is False

    # 3. Missing native history: mode=native fails closed, mode=auto degrades cleanly to handoff
    for rollout in (svc_codex / "sessions").rglob("*.jsonl"):
        rollout.unlink()
    plan_fail = plan_targeted_resume(
        state_dir=state_dir,
        project_root=repo,
        config=cfg,
        role_instance="dev-lane-3",
        mode="native",
    )
    assert plan_fail["ok"] is False
    assert plan_fail["fallback_reason"] == "native_history_missing"

    plan_auto = plan_targeted_resume(
        state_dir=state_dir,
        project_root=repo,
        config=cfg,
        role_instance="dev-lane-3",
        mode="auto",
    )
    assert plan_auto["ok"] is True
    assert plan_auto["resolved_mode"] == "handoff"
    assert plan_auto["fallback_reason"] == "native_history_missing"

    # 4. Active human takeover lease blocks resume fail-closed unless force_takeover=True
    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    reg.update_instance_meta("dev-lane-3", takeover_lease={"write_owner": "human_terminal", "lease_generation": 2})
    blocked = plan_targeted_resume(state_dir=state_dir, project_root=repo, config=cfg, task_id="T17")
    assert blocked["ok"] is False
    assert blocked["blocked_reason"] == "active_takeover_lease"

    events = [e.type for e in EventLog(state_dir / "events.jsonl").read_all()]
    assert events.count("task.resume.targeted") == 2


def test_targeted_resume_cli_and_web_api_endpoints(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.delenv("ZF_PROVIDER_HOME_MODE", raising=False)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "tok-resume")
    repo, state_dir, wt, _svc_codex, cfg = _seed_project(tmp_path)
    monkeypatch.chdir(repo)

    # CLI `zf resume --task T17 --dry-run --json`
    rc = cli_main(["resume", "--task", "T17", "--dry-run", "--json"])
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["ok"] is True
    assert cli_out["resolved_mode"] == "native"
    assert cli_out["cwd"] == str(wt)

    # Web API GET /resume-plan & token-gated POST /resume
    app = create_app(state_dir=state_dir, project_root=repo, config=cfg, read_only=False)
    client = TestClient(app)

    r_plan = client.get("/api/projects/default/tasks/T17/resume-plan?mode=auto")
    assert r_plan.status_code == 200
    assert r_plan.json()["resolved_mode"] == "native"

    assert client.post("/api/projects/default/tasks/T17/resume", json={"mode": "auto"}).status_code == 403

    r_exec = client.post(
        "/api/projects/default/tasks/T17/resume",
        headers={"X-ZF-Web-Token": "tok-resume"},
        json={"mode": "auto"},
    )
    assert r_exec.status_code == 200
    body = r_exec.json()
    assert body["resolved_mode"] == "native"
    assert "--dangerously-bypass-approvals-and-sandbox" in body["resume_argv"]


def test_targeted_resume_infers_dispatched_role_session_and_supports_antigravity(
    tmp_path: Path,
) -> None:
    """When task_stage_bindings is empty, infer dispatched role/run from events.jsonl and support agy CLI."""
    repo = tmp_path / "repo"
    state_dir = repo / ".zf"
    wt_codex = state_dir / "workdirs" / "dev-codex" / "project"
    wt_agy = state_dir / "workdirs" / "dev-agy" / "project"
    wt_codex.mkdir(parents=True)
    wt_agy.mkdir(parents=True)

    rollout = tmp_path / "rollout-codex-live.jsonl"
    rollout.write_text('{"type":"session_meta"}\n', encoding="utf-8")

    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    reg.bind_provider_session("dev-codex", "01a24fc7-adf1-7ee1-be23-0420c759d3e6", backend="codex", session_path=str(rollout))
    reg.mark_backend("dev-agy", "antigravity")

    (state_dir / "events.jsonl").write_text(
        "\n".join([
            json.dumps({
                "type": "task.dispatched",
                "task_id": "T-CODEX",
                "correlation_id": "sess-live-1",
                "payload": {"role": "dev-codex", "role_instance": "dev-codex"},
            }),
            json.dumps({
                "type": "task.dispatched",
                "task_id": "T-AGY",
                "correlation_id": "sess-live-1",
                "payload": {"role": "dev-agy", "role_instance": "dev-agy"},
            }),
        ]) + "\n",
        encoding="utf-8",
    )

    cfg = ZfConfig(
        project=ProjectConfig(name="mixed-resume"),
        runtime=RuntimeConfig(provider_home=RuntimeProviderHomeConfig(mode="user_shared")),
        roles=[
            RoleConfig(
                name="dev-codex",
                instance_id="dev-codex",
                backend="codex",
                model="gpt-6.1-sol",
                role_kind="writer",
                permission_mode="bypass",
                stages=["implement"],
            ),
            RoleConfig(
                name="dev-agy",
                instance_id="dev-agy",
                backend="antigravity",
                model="gemini-4-neon-medium",
                role_kind="writer",
                permission_mode="bypass",
                stages=["implement"],
            ),
        ],
    )

    plan_codex = plan_targeted_resume(state_dir=state_dir, project_root=repo, config=cfg, task_id="T-CODEX")
    assert plan_codex["ok"] is True
    assert plan_codex["role_instance"] == "dev-codex"
    assert plan_codex["workflow_run_id"] == "sess-live-1"
    assert plan_codex["resolved_mode"] == "native"
    assert plan_codex["native_history_found"] is True
    assert plan_codex["cwd"] == str(wt_codex)
    assert plan_codex["resume_argv"] == [
        "codex", "resume", "01a24fc7-adf1-7ee1-be23-0420c759d3e6", "--dangerously-bypass-approvals-and-sandbox", "-m", "gpt-6.1-sol",
    ]

    plan_agy = plan_targeted_resume(state_dir=state_dir, project_root=repo, config=cfg, task_id="T-AGY")
    assert plan_agy["ok"] is True
    assert plan_agy["role_instance"] == "dev-agy"
    assert plan_agy["provider"] == "antigravity"
    assert plan_agy["cwd"] == str(wt_agy)
    assert plan_agy["resume_argv"] == [
        "agy", "--dangerously-skip-permissions", "--model", "gemini-4-neon-medium",
    ]
