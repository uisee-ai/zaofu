"""Backend verification suite for ZF-SPEC-009 (PRD preview/approve, unified workflow preview, Codex pool & driver telemetry)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
from fastapi.testclient import TestClient

from zf.core.config.loader import load_config
from zf.core.config.schema import (
    FanoutAggregateConfig,
    FanoutChildConfig,
    ProjectConfig,
    RoleConfig,
    WorkflowConfig,
    WorkflowStageConfig,
    ZfConfig,
)
from zf.core.events import EventLog
from zf.core.task.store import TaskStore
from zf.web.codex_app_server_pool import CodexAppServerPool
from zf.web.codex_rpc_mux import CodexSharedServerKey
from zf.web.headless_agent import CodexHeadlessBackend
from zf.web.server import create_app


def _make_git_project(tmp_path: Path) -> tuple[Path, Path, ZfConfig]:
    subprocess.run(["git", "init", "-q"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.email", "test@zaofu.dev"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.name", "ZaoFu Test"], cwd=str(tmp_path), check=True)
    (tmp_path / "docs" / "prd").mkdir(parents=True)
    (tmp_path / "docs" / "prd" / "demo-feature.md").write_text(
        "# Demo Feature PRD\n\nBuild an interactive workflow preview surface inside Main Bot.\n\n"
        "## Acceptance Criteria\n- Render PRD preview with digest verification.\n"
        "- Auto-match eligible workflow routes after PRD approval.\n",
        encoding="utf-8",
    )
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(tmp_path), check=True)

    state = tmp_path / ".zf"
    state.mkdir()
    (state / "events.jsonl").write_text("", encoding="utf-8")
    (state / "kanban.json").write_text('{"tasks": []}\n', encoding="utf-8")

    roles = [
        RoleConfig(name=name, backend="mock", role_kind="reader")
        for name in ("source_researcher", "product_analyst", "technical_analyst", "risk_critic", "synthesizer")
    ]
    roles.append(RoleConfig(name="planner", backend="mock", role_kind="reader"))
    cfg = ZfConfig(
        version="1.0",
        project=ProjectConfig(name="demo", state_dir=".zf"),
        roles=roles,
        workflow=WorkflowConfig(
            stages=[
                WorkflowStageConfig(
                    id="research-fanout",
                    trigger="workflow.invoke.requested",
                    topology="fanout_reader",
                    roles=[r.name for r in roles if r.name != "planner"],
                    children=[
                        FanoutChildConfig(role_instance=n, payload={"child_id": n})
                        for n in ("source_researcher", "product_analyst", "technical_analyst", "risk_critic")
                    ],
                    aggregate=FanoutAggregateConfig(
                        mode="wait_for_all",
                        child_success_event="research.child.completed",
                        child_failure_event="research.child.failed",
                        synth_role="synthesizer",
                        success_event="research.fanout.completed",
                        failure_event="research.fanout.failed",
                    ),
                ),
            ],
        ),
    )
    return tmp_path, state, cfg


def test_main_bot_prd_publish_preview_digest_guard_and_approve_auto_match(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "spec009-tok")
    headers = {"X-ZF-Web-Token": "spec009-tok"}
    root, state, cfg = _make_git_project(tmp_path)
    app = create_app(state, project_root=root, config=cfg)

    with TestClient(app) as client:
        # 1. Overview exposes provider_drivers telemetry
        ov = client.get("/api/projects/default/main-bot/overview")
        assert ov.status_code == 200
        drivers = ov.json()["provider_drivers"]
        assert "codex-headless" in drivers
        assert drivers["claude-headless"]["effective_driver"] in {"claude_agent_sdk", "cli_stream_json"}
        assert drivers["antigravity-headless"]["effective_driver"] == "acp"

        # 2. List detects workspace docs/prd/*.md candidate before publishing
        lst0 = client.get("/api/projects/default/main-bot/threads/kanban:default/prd")
        assert lst0.status_code == 200
        assert lst0.json()["approval_state"] == "none"
        assert any(f["path"] == "docs/prd/demo-feature.md" for f in lst0.json()["detected_prd_files"])

        # 3. Publish v1 from workspace file
        pub1 = client.post(
            "/api/projects/default/main-bot/threads/kanban:default/prd/publish",
            json={"source_path": "docs/prd/demo-feature.md"},
            headers=headers,
        )
        assert pub1.status_code == 201
        v1 = pub1.json()
        assert v1["revision"] == 1
        assert v1["artifact_digest"].startswith("sha256:")

        # 4. Preview with wrong digest -> fail-closed 409
        bad_prev = client.get(
            "/api/projects/default/main-bot/threads/kanban:default/prd/preview",
            params={"revision": 1, "digest": "sha256:0000bad"},
        )
        assert bad_prev.status_code == 409

        # 5. Publish v2 inline -> preview v2 includes diff_from_previous
        pub2 = client.post(
            "/api/projects/default/main-bot/threads/kanban:default/prd/publish",
            json={
                "source_path": "docs/prd/demo-feature.md",
                "title": "Demo Feature PRD v2",
                "markdown": (
                    "# Demo Feature PRD v2\n\nUpdated scope with unified workflow preview.\n\n"
                    "## Acceptance Criteria\n- Digest-bound PRD approval.\n- Pre-start workflow preview.\n"
                ),
            },
            headers=headers,
        )
        assert pub2.status_code == 201
        v2 = pub2.json()
        assert v2["revision"] == 2

        prev2 = client.get(
            "/api/projects/default/main-bot/threads/kanban:default/prd/preview",
            params={"revision": 2, "digest": v2["artifact_digest"]},
        )
        assert prev2.status_code == 200
        prev2_body = prev2.json()
        assert prev2_body["schema_version"] == "main-bot-prd-preview.v1"
        assert "PRD v1" in prev2_body["diff_from_previous"]
        assert "read_views" in prev2_body

        # 6. Approving stale v1 -> fail-closed 409
        stale_app = client.post(
            "/api/projects/default/main-bot/threads/kanban:default/prd/approve",
            json={
                "revision": 1,
                "artifact_ref": v1["artifact_ref"],
                "artifact_digest": v1["artifact_digest"],
            },
            headers=headers,
        )
        assert stale_app.status_code == 409

        # 7. Approve v2 -> creates compliant Task with product_contract_ref & emits task_workflow Plan (NO worker start!)
        ok_app = client.post(
            "/api/projects/default/main-bot/threads/kanban:default/prd/approve",
            json={
                "revision": 2,
                "artifact_ref": v2["artifact_ref"],
                "artifact_digest": v2["artifact_digest"],
                "auto_match_workflow": True,
            },
            headers=headers,
        )
        assert ok_app.status_code == 200
        app_body = ok_app.json()
        assert app_body["status"] == "approved"
        assert app_body["task_id"].startswith("TASK-PRD-")
        assert app_body["workflow_plan_event_id"]
        assert "research:fixed" in app_body["matched_routes"]

        # Verify Task persisted with product_contract_ref and NO workflow.invoke.requested emitted
        task = TaskStore(state / "kanban.json").get(app_body["task_id"])
        assert task is not None
        assert task.contract.product_contract_ref == "docs/prd/demo-feature.md"
        events = EventLog(state / "events.jsonl").read_all()
        assert not any(ev.type == "workflow.invoke.requested" for ev in events)
        assert any(ev.type == "kanban.agent.plan.requested" and ev.id == app_body["workflow_plan_event_id"] for ev in events)

        # 8. Idempotent re-approve returns already_approved
        replay = client.post(
            "/api/projects/default/main-bot/threads/kanban:default/prd/approve",
            json={
                "revision": 2,
                "artifact_ref": v2["artifact_ref"],
                "artifact_digest": v2["artifact_digest"],
            },
            headers=headers,
        )
        assert replay.status_code == 200
        assert replay.json()["status"] == "already_approved"
        assert replay.json()["task_id"] == app_body["task_id"]

        # 9. Unified workflow preview returns static_graph for research:fixed
        wf_prev = client.post(
            "/api/projects/default/main-bot/workflow-preview",
            json={"route_id": "research:fixed", "task_id": app_body["task_id"]},
        )
        assert wf_prev.status_code == 200
        wf_body = wf_prev.json()
        assert wf_body["schema_version"] == "main-bot-workflow-preview.v1"
        assert wf_body["preview_mode"] == "static_route"
        node_ids = {n["id"] for n in wf_body["static_graph"]["nodes"]}
        assert {"source_researcher", "risk_critic", "synthesizer"}.issubset(node_ids)
        assert wf_body["can_prepare_request"] is False


def test_codex_app_server_pool_reuses_process_and_isolates_concurrent_threads(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Two concurrent Codex threads share one persistent App Server with zero cross-contamination."""
    fake_server = tmp_path / "fake_codex_pool_server.py"
    fake_server.write_text(
        """
import json, os, sys, threading, time
pid = os.getpid()
counter = 0
lock = threading.Lock()
def send(obj):
    with lock:
        sys.stdout.write(json.dumps(obj) + "\\n")
        sys.stdout.flush()

def run_turn(tid, text):
    time.sleep(0.05)
    send({"jsonrpc": "2.0", "method": "item/agentMessage/delta", "params": {"threadId": tid, "itemId": f"msg-{tid}", "delta": f"reply:{tid}:{pid}:{text}"}})
    send({"jsonrpc": "2.0", "method": "turn/completed", "params": {"threadId": tid, "turn": {"id": f"turn-{tid}", "status": "completed"}}})

for line in sys.stdin:
    req = json.loads(line)
    method = req.get("method")
    rid = req.get("id")
    params = req.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": rid, "result": {"server": "fake-pool", "pid": pid}})
    elif method == "thread/start":
        counter += 1
        tid = f"codex-tid-{counter}"
        send({"jsonrpc": "2.0", "id": rid, "result": {"thread": {"id": tid}}})
    elif method == "turn/start":
        tid = params["threadId"]
        text = params["input"][0]["text"]
        send({"jsonrpc": "2.0", "id": rid, "result": {"turn": {"id": f"turn-{tid}"}}})
        threading.Thread(target=run_turn, args=(tid, text), daemon=True).start()
""",
        encoding="utf-8",
    )

    pool = CodexAppServerPool(idle_ttl_s=60.0)
    monkeypatch.setenv("ZF_CODEX_POOL_ENABLED", "1")
    monkeypatch.setattr("zf.web.codex_app_server_pool.CODEX_APP_SERVER_POOL", pool)

    backend = CodexHeadlessBackend(command=f"{sys.executable} {fake_server}")
    results: dict[str, object] = {}

    def _worker(tag: str) -> None:
        results[tag] = backend.run_turn(
            prompt=f"hello-{tag}",
            cwd=tmp_path,
            system_prompt="",
            thread_id=f"local-{tag}",
            provider_session_id="",
            on_session_id=lambda _sid: None,
            on_message=None,
            timeout_s=10.0,
            permission_profile="workspace_writer",
        )

    try:
        t1 = threading.Thread(target=_worker, args=("A",))
        t2 = threading.Thread(target=_worker, args=("B",))
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)

        r_a = results["A"]
        r_b = results["B"]
        assert r_a.ok and r_b.ok
        assert r_a.telemetry["pooled"] is True
        assert r_b.telemetry["pooled"] is True
        assert r_a.telemetry["effective_driver"] == "codex_app_server_pool"
        # Extract server PID embedded in each reply -> MUST be the exact same shared process!
        pid_a = r_a.reply.split(":")[2]
        pid_b = r_b.reply.split(":")[2]
        assert pid_a == pid_b
        # Zero cross-contamination between concurrent turns!
        assert "hello-A" in r_a.reply and "hello-B" not in r_a.reply
        assert "hello-B" in r_b.reply and "hello-A" not in r_b.reply
        assert pool.stats()["alive_servers"] == 1
    finally:
        pool.shutdown_all()


def test_main_bot_prd_approve_caps_plan_options_for_three_plus_routes(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """When zf.yaml exposes 3+ routes, PRD approve keeps 2 routes + 1 defer (total 3) so plan validation succeeds."""
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "spec009-tok")
    headers = {"X-ZF-Web-Token": "spec009-tok"}
    root, state, _ = _make_git_project(tmp_path)
    repo_zf = Path(__file__).resolve().parents[1] / "zf.yaml"
    cfg = load_config(repo_zf)
    app = create_app(state, project_root=root, config=cfg)

    with TestClient(app) as client:
        pub = client.post(
            "/api/projects/default/main-bot/threads/kanban:default/prd/publish",
            json={"source_path": "docs/prd/demo-feature.md"},
            headers=headers,
        )
        assert pub.status_code == 201
        v1 = pub.json()
        app_res = client.post(
            "/api/projects/default/main-bot/threads/kanban:default/prd/approve",
            json={
                "revision": v1["revision"],
                "artifact_ref": v1["artifact_ref"],
                "artifact_digest": v1["artifact_digest"],
                "auto_match_workflow": True,
            },
            headers=headers,
        )
        assert app_res.status_code == 200
        body = app_res.json()
        assert body["workflow_plan_event_id"], f"Expected non-empty workflow_plan_event_id, got {body}"
        assert body["matched_routes"] == ["delivery:prd:standard", "research:fixed"]
        events = EventLog(state / "events.jsonl").read_all()
        plan_evs = [e for e in events if e.type == "kanban.agent.plan.requested"]
        assert len(plan_evs) == 1
        opts = plan_evs[0].payload["plan_request"]["options"]
        assert len(opts) == 3
        assert opts[-1]["submit_mode"] == "continue"
