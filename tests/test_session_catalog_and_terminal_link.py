"""Tests for Unified Session Catalog, cross-domain `zf resume --session`, and Web Terminal task linking."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from zf.cli.main import main as cli_main
from zf.core.config.schema import (
    ProjectConfig,
    RoleConfig,
    RuntimeConfig,
    RuntimeProviderHomeConfig,
    RuntimeWebTerminalConfig,
    ZfConfig,
)
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.session_catalog import build_session_catalog, resolve_catalog_session
from zf.runtime.targeted_resume import resume_by_session_id
from zf.web.server import create_app
from zf.web.terminal_backend import (
    HerdrProjectRuntime,
    HerdrTerminalResource,
    TerminalCapability,
    TerminalRuntimeError,
)
from zf.web.terminal_service import TerminalService


class _FakeTerminalBackend:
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
        return HerdrProjectRuntime(session_name=session_name, server_pid=4242)

    def create_terminal(self, *, runtime, workspace_id, project_root, label, agent_name, provider_kind, provider_args, start_timeout_seconds):
        return HerdrTerminalResource(
            workspace_id=workspace_id or "ws-1",
            tab_id="tab-1",
            pane_id="pane-1",
            terminal_id="herdr-term-1",
            agent_name=agent_name,
            native_id="codex-term-sid-1",
            native_session_source="herdr",
            launch_mode="agent_kind",
        )

    def list_agents(self, runtime):
        return []

    def terminal_exists(self, *, runtime, tab_id: str) -> bool:
        return True


def test_unified_session_catalog_aggregates_all_three_domains_and_resumes_by_id(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.delenv("ZF_PROVIDER_HOME_MODE", raising=False)
    repo = tmp_path / "repo"
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True)
    (state_dir / "kanban.json").write_text('{"tasks": [{"id": "T17", "title": "Fix import", "status": "in_progress"}]}\n', encoding="utf-8")
    (state_dir / "events.jsonl").write_text("", encoding="utf-8")

    wt = state_dir / "workdirs" / "tasks" / "R42" / "T17" / "g1" / "project"
    wt.mkdir(parents=True)
    svc_codex = tmp_path / "svc-codex"
    rollouts = svc_codex / "sessions" / "2026" / "12" / "07"
    rollouts.mkdir(parents=True)
    (rollouts / "rollout-2026-12-07-wf-codex-17.jsonl").write_text(
        json.dumps({"type": "session_meta", "payload": {"id": "wf-codex-17", "cwd": str(wt)}}) + "\n",
        encoding="utf-8",
    )

    cfg = ZfConfig(
        project=ProjectConfig(name="catalog-demo"),
        runtime=RuntimeConfig(
            provider_home=RuntimeProviderHomeConfig(mode="service_shared", service_codex_home=str(svc_codex)),
        ),
        roles=[RoleConfig(name="dev", instance_id="dev-lane-3", backend="codex", permission_mode="bypass")],
    )
    (repo / "zf.yaml").write_text(
        (
            'version: "1.0"\n'
            "project:\n"
            "  name: catalog-demo\n"
            "runtime:\n"
            "  provider_home:\n"
            "    mode: service_shared\n"
            f"    service_codex_home: {svc_codex}\n"
            "roles:\n"
            "  - name: dev\n"
            "    backend: codex\n"
            "    permission_mode: bypass\n"
        ),
        encoding="utf-8",
    )

    # 1. Workflow store: 1 active task binding + 1 resident role + 1 retired tombstone
    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    with reg._locked():
        reg._task_stage_bindings["task-stage-deadbeef"] = {
            "workflow_run_id": "R42",
            "task_id": "T17",
            "stage": "impl",
            "provider": "codex",
            "provider_session_id": "wf-codex-17",
            "bound_role_instance": "dev-lane-3",
            "cwd": str(wt),
            "status": "active",
            "updated_at": "2026-12-07T03:00:00+00:00",
        }
        reg._meta["dev-lane-3"] = {
            "backend": "codex",
            "provider_session_id": "wf-codex-17",
            "retired_codex_session_ids": ["old-retired-uuid-999"],
        }
        reg._meta["run-manager"] = {
            "backend": "codex",
            "provider_session_id": "rm-sid-1",
            "cwd": str(repo),
        }
        reg._save()

    # 2. ZaoFu / Kanban Agent thread store (with bridged Codex + Claude cursors)
    threads_dir = state_dir / "operator" / "threads"
    threads_dir.mkdir(parents=True)
    (threads_dir / "thread-abc123456789.json").write_text(
        json.dumps({
            "thread_id": "thread-abc123456789",
            "scope": "task",
            "task_id": "T17",
            "thread_key": "task:T17",
            "last_backend": "claude-headless",
            "turn_seq": 4,
            "providers": {
                "codex-headless": {"provider_session_id": "agent-codex-1", "synced_up_to_seq": 3},
                "claude-headless": {"provider_session_id": "agent-claude-1", "synced_up_to_seq": 4},
            },
            "status": "ok",
        }),
        encoding="utf-8",
    )

    # 3. Web Terminal linked to T17 in standalone mode + verify takeover link_mode & invalid rejection
    term_service = TerminalService(
        project_id="catalog-demo",
        project_root=repo,
        state_dir=state_dir,
        config=RuntimeWebTerminalConfig(enabled=True),
        allowed_providers=("codex", "claude-code"),
        backend=_FakeTerminalBackend(),
        usage_binding_wait_seconds=0.0,
    )
    term_rec = term_service.create_session(
        provider="codex",
        slot="t17-debug",
        title="T17 Debug Terminal",
        linked_task_id="T17",
        linked_binding_key="R42:T17:impl",
        link_mode="standalone",
    )
    assert term_rec.linked_task_id == "T17"
    assert term_rec.link_mode == "standalone"
    assert term_rec.projection()["link_mode"] == "standalone"

    try:
        term_service.create_session(provider="codex", slot="bad-link", link_mode="bogus")
        raise AssertionError("Expected TerminalRuntimeError for invalid link_mode")
    except TerminalRuntimeError as exc:
        assert exc.status_code == 422

    # Build full unified catalog across all 3 domains
    catalog = build_session_catalog(state_dir, repo, config=cfg)
    kinds = {s["entry_kind"] for s in catalog["sessions"]}
    assert kinds == {"workflow_task", "workflow_resident", "workflow_retired", "kanban_agent", "web_terminal"}
    assert catalog["counts"]["retired"] == 1

    # Filter active-only hides retired tombstone
    active_cat = build_session_catalog(state_dir, repo, config=cfg, active_only=True)
    assert all(s["status"] != "retired" for s in active_cat["sessions"])

    # Filter by task_id=T17 returns Workflow task + Kanban Agent + linked Web Terminal!
    t17_cat = build_session_catalog(state_dir, repo, config=cfg, task_id="T17")
    assert {s["entry_kind"] for s in t17_cat["sessions"]} == {"workflow_task", "kanban_agent", "web_terminal"}

    # Cross-domain `resume_by_session_id`:
    # a) Workflow task by readable key wf:R42:T17:impl
    r_wf = resume_by_session_id(state_dir=state_dir, project_root=repo, config=cfg, session_ref="wf:R42:T17:impl", dry_run=True)
    assert r_wf["ok"] is True
    assert r_wf["resolved_mode"] == "native"
    assert r_wf["cwd"] == str(wt)

    # b) Kanban Agent by provider_session_id (agent-claude-1)
    r_agent = resume_by_session_id(state_dir=state_dir, project_root=repo, config=cfg, session_ref="agent-claude-1", dry_run=True)
    assert r_agent["ok"] is True
    assert r_agent["target_kind"] == "kanban_agent"
    assert r_agent["synced_cursors"]["codex-headless"] == 3

    # c) Web Terminal by term:<session_id>
    r_term = resume_by_session_id(state_dir=state_dir, project_root=repo, config=cfg, session_ref=f"term:{term_rec.session_id}", dry_run=True)
    assert r_term["ok"] is True
    assert r_term["target_kind"] == "web_terminal"
    assert r_term["link_mode"] == "standalone"

    # d) Retired tombstone fails closed
    r_ret = resume_by_session_id(state_dir=state_dir, project_root=repo, config=cfg, session_ref="old-retired-uuid-999", dry_run=True)
    assert r_ret["ok"] is False
    assert "retired" in r_ret["error"]

    # CLI `zf sessions list --task T17 --json` & `zf resume --session wf:R42:T17:impl --dry-run --json`
    monkeypatch.chdir(repo)
    assert cli_main(["sessions", "list", "--task", "T17", "--json"]) == 0
    cli_cat = json.loads(capsys.readouterr().out)
    assert len(cli_cat["sessions"]) == 3

    assert cli_main(["resume", "--session", "wf:R42:T17:impl", "--dry-run", "--json"]) == 0
    cli_res = json.loads(capsys.readouterr().out)
    assert cli_res["ok"] is True and cli_res["zf_session_key"] == "wf:R42:T17:impl"

    # Web API GET /api/projects/default/sessions/catalog?task_id=T17
    app = create_app(state_dir=state_dir, project_root=repo, config=cfg, read_only=False)
    resp = TestClient(app).get("/api/projects/default/sessions/catalog?task_id=T17")
    assert resp.status_code == 200
    assert len(resp.json()["sessions"]) == 3
    entry, err = resolve_catalog_session(resp.json(), "wf:R42:T17:impl")
    assert entry is not None and err == ""


def test_session_catalog_links_resident_workflow_roles_from_dispatch_events(
    tmp_path: Path,
) -> None:
    """Resident role slots without explicit task_stage_bindings must link tasks from task.dispatched events."""
    repo = tmp_path / "repo"
    state_dir = repo / ".zf"
    wt_dev = state_dir / "workdirs" / "dev-codex" / "project"
    wt_qa = state_dir / "workdirs" / "qa" / "project"
    wt_dev.mkdir(parents=True)
    wt_qa.mkdir(parents=True)

    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", repo)
    reg.bind_provider_session("dev-codex", "01a24fc7-adf1-7ee1-be23-0420c759d3e6", backend="codex")
    reg.mark_backend("qa", "antigravity")

    (state_dir / "events.jsonl").write_text(
        "\n".join([
            json.dumps({"type": "task.dispatched", "task_id": "TASK-1", "payload": {"role": "dev-codex"}}),
            json.dumps({"type": "task.dispatched", "task_id": "TASK-1", "payload": {"role": "qa"}}),
        ]) + "\n",
        encoding="utf-8",
    )

    t1_cat = build_session_catalog(state_dir, repo, task_id="TASK-1")
    keys = {s["zf_session_key"] for s in t1_cat["sessions"]}
    assert keys == {"wf:resident:dev-codex", "wf:resident:qa"}
    dev_row = next(s for s in t1_cat["sessions"] if s["slot_instance"] == "dev-codex")
    assert dev_row["cwd"] == str(wt_dev)
    assert "TASK-1" in dev_row["linked_task_ids"]
