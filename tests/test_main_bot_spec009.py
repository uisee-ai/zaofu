"""Backend verification suite for ZF-SPEC-009 (PRD preview/approve, unified workflow preview, Codex pool & driver telemetry)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
import pytest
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
        assert app_body["matched_routes"] == ["research:fixed"]
        matched = next(ev for ev in EventLog(state / "events.jsonl").read_all() if ev.id == app_body["workflow_plan_event_id"])
        options = matched.payload["request"]["options"]
        assert not any(option["recommended"] for option in options)
        assert "research:fixed" in " ".join(options[0]["guidance"]["evidence"])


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


@pytest.mark.parametrize("inline,light", [(False, False), (True, False), (False, True), (True, True)])
def test_approved_prd_fast_path_skips_scan_in_preview_and_workflow_request(
    tmp_path: Path,
    monkeypatch,
    inline: bool,
    light: bool,
) -> None:
    """Numbered ACs use OA compilation only on a planning-capable route."""
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "spec009-tok")
    headers = {"X-ZF-Web-Token": "spec009-tok"}
    root, state, _ = _make_git_project(tmp_path)
    repo_root = Path(__file__).resolve().parents[1]
    template = "zf-prd-light-v5.2.yaml" if light else "zf.yaml"
    (root / "zf.yaml").write_text((repo_root / template).read_text(encoding="utf-8"), encoding="utf-8")
    (root / "controllers").symlink_to(repo_root / "controllers")
    (root / "yoke").symlink_to(repo_root / "yoke")
    markdown = (
        "# Fast Path Library PRD\n\n"
        "change_surface: library\n\n"
        "## Product Overview\nAdd deterministic retry helper.\n\n"
        "## Acceptance Criteria\n"
        "- AC-001: GIVEN transient timeout, WHEN retry executes, THEN backoff completes.\n"
        "- AC-002: GIVEN max retries exceeded, WHEN retry finishes, THEN original error surfaces.\n"
    )
    if light:
        markdown += "\n## Implementation\n- 允许修改的文件仅为 `desk/dispatch.py` 和 `tests/test_dispatch.py`。\n"
    if not inline:
        (root / "docs" / "prd" / "fast-path.md").write_text(markdown, encoding="utf-8")
    subprocess.run(["git", "add", "--", "zf.yaml", *(["docs/prd/fast-path.md"] if not inline else [])], cwd=str(root), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add fast-path prd and zf.yaml"], cwd=str(root), check=True)

    cfg = load_config(root / "zf.yaml")
    app = create_app(state, project_root=root, config=cfg)

    with TestClient(app) as client:
        prd_api = "/api/projects/default/main-bot/threads/kanban:default/prd"
        if inline:
            from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent

            def agent(_self, **kwargs):
                return HeadlessTurnResult(
                    ok=True, status="completed", backend="codex-headless", thread_id="thread-1",
                    provider_session_id="provider-1", messages=[], usage={},
                    reply=json.dumps({"prd_draft": {"source_quote": kwargs["message"], "markdown": markdown}}),
                )

            monkeypatch.setattr(KanbanHeadlessAgent, "run_turn", agent)
            chat = client.post("/api/actions/chat-orchestrator", headers=headers, json={
                "backend": "codex-headless", "project_id": "default", "conversation_id": "kanban-agent:default",
                "thread_key": "kanban:default", "sync": True, "message": "请生成 PRD",
            })
            assert chat.status_code == 200
            v1 = client.get(prd_api).json()["latest"]
            assert v1["turn_id"] and not v1["source_path"]
        else:
            pub = client.post(prd_api + "/publish", json={"source_path": "docs/prd/fast-path.md"}, headers=headers)
            assert pub.status_code == 201
            v1 = pub.json()

        prev = client.get(
            "/api/projects/default/main-bot/threads/kanban:default/prd/preview",
            params={"revision": 1, "digest": v1["artifact_digest"]},
        )
        assert prev.status_code == 200
        assert prev.json()["routing_if_approved"]["recommended_prd_readiness"] == "approved"
        assert prev.json()["routing_if_approved"]["extracted_ac_count"] == 2
        assert prev.json()["routing_if_approved"]["detected_change_surface"] == "library"

        app_res = client.post(
            "/api/projects/default/main-bot/threads/kanban:default/prd/approve",
            json={
                "revision": 1,
                "artifact_ref": v1["artifact_ref"],
                "artifact_digest": v1["artifact_digest"],
                "auto_match_workflow": True,
            },
            headers=headers,
        )
        assert app_res.status_code == 200
        body = app_res.json()
        assert body["routing_recommendation"]["recommended_prd_readiness"] == "approved"
        if inline:
            assert client.post(prd_api + "/defer", json=body, headers=headers).status_code == 200
            body = client.post(prd_api + "/rematch", json=body, headers=headers).json()

        events = EventLog(state / "events.jsonl").read_all()
        plan_evs = [e for e in events if e.type == "kanban.agent.plan.requested"]
        assert len(plan_evs) == (2 if inline else 1)
        plan = plan_evs[-1]
        def visible_plans():
            return client.get("/api/projects/default/main-bot/overview").json()["pending_plan_requests"]

        assert any(row["request_event_id"] == plan.id for row in visible_plans())
        prd_opt = plan.payload["plan_request"]["options"][0]
        params = prd_opt["submit_payload"]["parameters"]
        assert body["workflow_preview"] == prd_opt["submit_payload"]
        assert body["workflow_preview"]["objective"] == "Add deterministic retry helper."
        assert TaskStore(state / "kanban.json").get(body["task_id"]).contract.behavior == body["workflow_preview"]["objective"]
        if light:
            assert prev.json()["routing_if_approved"]["flow_topology"] == "light"
            assert "recommended_plan_mode" not in body["routing_recommendation"]
            assert not {"plan_mode", "plan_review", "skip_scan"} & params.keys()
            preview = client.post("/api/projects/default/main-bot/workflow-preview",
                                  json=body["workflow_preview"], headers=headers)
            assert preview.status_code == 200, preview.text
            graph = preview.json()
            assert graph["preflight"] == "ready", graph["preflight_errors"]
            assert graph["fast_path"] == {"enabled": False}
            assert [n["id"] for n in graph["static_graph"]["nodes"]] == [
                "intake", "prd-lanes-impl", "prd-lanes-verify", "prd-lanes-final", "delivery",
            ]
            from zf.core.events.model import ZfEvent
            from tests.test_controller_rendered_fanout_runtime import _RecordingTransport
            from zf.runtime.orchestrator import Orchestrator
            from zf.runtime.result_submit import provision_role_submit_credential
            from zf.runtime.run_contract import build_run_contract, write_run_contract

            store = TaskStore(state / "kanban.json")
            anchor = store.get(body["task_id"])
            assert anchor.contract.verification == cfg.quality_gates["static"].required_checks[0]
            assert anchor.contract.scope == ["desk/dispatch.py", "tests/test_dispatch.py"]
            log = EventLog(state / "events.jsonl")
            req_res = client.post("/api/actions/workflow-request", headers=headers, json={
                "project_id": "default", "task_id": anchor.id, "kind": "prd", "prepare_workflow": True,
                "task_contract_digest": graph["task_contract_digest"], "thread_key": "kanban:default",
                "conversation_id": "kanban-agent:default", "objective": body["workflow_preview"]["objective"],
                "pattern_id": graph["route"]["entry_pattern_id"], "allow_missing_env": True, **params,
            })

            assert req_res.status_code == 202, req_res.text
            req = req_res.json()
            manifest = json.loads(Path(req["workflow_input_manifest_ref"]).read_text())

            entry = ZfEvent(type="prd.requested", actor="web", task_id=anchor.id, payload={
                "pdd_id": req["request_id"], "workflow_run_id": req["request_id"],
                "objective": anchor.title, "task_id": anchor.id,
                "workflow_input_manifest_ref": req["workflow_input_manifest_ref"],
                "prd_ref": manifest["source_ref"],
                "source_refs": manifest["source_refs"], "artifact_refs": manifest["artifact_refs"],
            })
            # The template checks out dev for the first implementation lane.
            subprocess.run(["git", "branch", "-m", "dev"], cwd=root, check=True)
            transport = _RecordingTransport()
            for role in cfg.roles:
                provision_role_submit_credential(state, role.instance_id)
            write_run_contract(state, build_run_contract(
                cfg, config_path=root / "zf.yaml", project_root=root, state_dir=state,
                workflow_input_manifest_ref=req["workflow_input_manifest_ref"],
            ))
            orchestrator = Orchestrator(state, cfg, transport)
            orchestrator.run_once(events=[entry])
            ready = next(e for e in log.read_all() if e.type == "task_map.ready")
            orchestrator.run_once(events=[ready])
            assert any(e.type == "task_map.admitted" for e in log.read_all())
            assert [role for role, *_ in transport.sent] == ["dev-lane-0"]
            task_map = json.loads((state / ready.payload["task_map_ref"]).read_text())
            item = task_map["tasks"][0]
            assert item["allowed_paths"] == anchor.contract.scope
            assert [c["command"] for c in item["validation"]["commands"]] == cfg.quality_gates["static"].required_checks
            return
        assert params["prd_readiness"] == "approved"
        assert params["plan_mode"] == "task_map_only"
        assert params["skip_scan"] is True
        assert params["change_surface"] == "library"
        assert params["plan_review"]["mode"] == "none"

        # 1. Static workflow preview reflects OA Task-Map Fast-Path (NO prd-scan, NO flow-discovery for library!)
        wf_static = client.post(
            "/api/projects/default/main-bot/workflow-preview",
            json={
                "route_id": "delivery:prd:standard",
                "task_id": body["task_id"],
                "objective": prd_opt["submit_payload"]["objective"],
                "parameters": params,
            },
            headers=headers,
        )
        assert wf_static.status_code == 200
        s_body = wf_static.json()
        assert s_body["preflight"] == "ready", s_body["preflight_errors"]
        assert s_body["scope"] == (["docs/prd/"] if inline else ["docs/prd/fast-path.md"])
        assert "AC-001" in " ".join(s_body["acceptance"])
        assert [line.split(":")[0] for line in s_body["acceptance"]] == ["AC-001", "AC-002"]
        assert s_body["task_contract_digest"]
        assert not any(e.type == "workflow.invoke.requested" for e in EventLog(state / "events.jsonl").read_all())
        for stale in ({"route_id": "unknown-route"}, {"request_id": "missing-request"}):
            assert client.post("/api/projects/default/main-bot/workflow-preview", json=stale).status_code == 404
        assert s_body["fast_path"]["enabled"] is True
        node_ids = [n["id"] for n in s_body["static_graph"]["nodes"]]
        assert "prd-scan" not in node_ids
        assert "prd-post-verify-discovery" not in node_ids
        assert "prd-plan" in node_ids
        plan_node = next(n for n in s_body["static_graph"]["nodes"] if n["id"] == "prd-plan")
        assert "orchestrator" in plan_node["label"].lower()

        if inline:
            for forged in ({"source_ref": "docs/prd/demo-feature.md"}, {"source_digest": "wrong"}, {"prd_revision": 2}):
                denied = client.post("/api/actions/workflow-request", headers=headers, json={
                    "project_id": "default", "task_id": body["task_id"], "kind": "prd", "prepare_workflow": True,
                    "task_contract_digest": s_body["task_contract_digest"], "thread_key": "kanban:default",
                    "conversation_id": "kanban-agent:default", "objective": prd_opt["submit_payload"]["objective"],
                    **params, **forged,
                })
                assert denied.status_code == 409 and denied.json()["status"] == "prd_source_mismatch", denied.text
            assert not client.get("/api/projects/default/workflow-requests").json()["items"]

        # 2. workflow-request materializes real PrdFlow fast-path candidate (Effective YAML + Diff, NO prd-scan!)
        req_res = client.post(
            "/api/actions/workflow-request",
            json={
                "project_id": "default",
                "task_id": body["task_id"],
                "kind": "prd",
                "prepare_workflow": True,
                "task_contract_digest": s_body["task_contract_digest"],
                "thread_key": "kanban:default",
                "conversation_id": "kanban-agent:default",
                "pattern_id": s_body["route"]["entry_pattern_id"],
                "objective": prd_opt["submit_payload"]["objective"],
                "allow_missing_env": True,
                **params,
            },
            headers=headers,
        )
        assert req_res.status_code == 202, req_res.text
        req_body = req_res.json()
        req_id = req_body["request_id"]
        assert req_id
        if inline:
            manifest = json.loads(Path(req_body["workflow_input_manifest_ref"]).read_text())
            assert Path(manifest["source_ref"]).read_text() == markdown
            assert manifest["source_refs"]["task_source_ref"] == v1["artifact_ref"]

        wf_req_prev = client.post(
            "/api/projects/default/main-bot/workflow-preview",
            json={"request_id": req_id, "route_id": "delivery:prd:standard", "task_id": body["task_id"]},
            headers=headers,
        )
        assert wf_req_prev.status_code == 200
        r_body = wf_req_prev.json()
        assert r_body["preview_mode"] == "request_graph"
        assert r_body["scope"] == s_body["scope"]
        assert r_body["acceptance"] == s_body["acceptance"]
        assert r_body["origin_binding"]["thread_key"] == "kanban:default"
        assert r_body["proposal_digest"] == req_body["proposal_digest"]
        assert not any(e.type == "workflow.invoke.requested" for e in EventLog(state / "events.jsonl").read_all())
        assert r_body["change_mode"] == "config_change"
        assert "prdReadiness: approved" in r_body["effective_config_yaml"]
        assert "skipScan: true" in r_body["effective_config_yaml"]
        assert "prd-scan" not in r_body["compiled_stages"]
        assert "prd-plan" in r_body["compiled_stages"]
        assert "prd-post-verify-discovery" not in r_body["compiled_stages"]
        assert "prd-scan" in r_body["config_diff"]
        assert "task_map_only" in r_body["config_diff"] or "skip_scan" in r_body["config_diff"]

        # 3. workflow-config-apply cleanly applies the reviewed fast-path config to zf.yaml
        detail = client.get(f"/api/projects/default/workflow-requests/{req_id}").json()
        prop = detail["proposal"]
        # A new draft for this exact PRD invalidates old pre-start approvals, even
        # when the caller only supplies a proposal descriptor for config apply.
        path = "/api/projects/default/main-bot/threads/kanban:default/prd"
        before = (root / "zf.yaml").read_bytes()
        blocked_actions = (
            ("workflow-start", prd_opt["submit_payload"]),
            ("workflow-submit", {"request_id": req_id, "kind": detail["result"]["kind"],
                                 "intake_ref": detail["links"]["intake_ref"], "allow_missing_env": True}),
            ("workflow-config-apply", {
                "proposal_id": prop["proposal_id"], "approval_ref": "web:stale",
                "validation_result_ref": prop["validation_result_ref"],
            }),
        )

        def reject_stale_tab(expected_status):
            for action, payload in blocked_actions:
                denied = client.post("/api/actions/" + action, headers=headers, json={
                    "project_id": "default", "proposal_ref": detail["result"]["proposal_ref"],
                    "proposal_digest": detail["result"]["proposal_digest"], **payload,
                    "idempotency_key": f"{expected_status}-{action}",
                })
                assert denied.status_code == 409 and denied.json()["status"] == expected_status, denied.text
            assert (root / "zf.yaml").read_bytes() == before

        if inline:
            reader = Path(manifest["source_ref"])
            reader.write_text("unapproved replacement")
            for action, payload in blocked_actions[1:]:
                rejected = client.post("/api/actions/" + action, headers=headers, json={
                    "project_id": "default", "proposal_ref": detail["result"]["proposal_ref"],
                    "proposal_digest": detail["result"]["proposal_digest"], **payload,
                    "idempotency_key": f"tampered-{action}",
                })
                assert rejected.status_code == 409 and rejected.json()["status"] == "workflow_task_stale", rejected.text
            assert (root / "zf.yaml").read_bytes() == before
            reader.write_text(markdown)
        revision = client.post(path + "/publish", headers=headers, json={
            "markdown": "# Fast path v2", "revises_revision": 1, "revises_digest": v1["artifact_digest"],
        }).json()
        assert client.get(f"/api/projects/default/workflow-requests/{req_id}").json()["prd_blocker"]
        def proposal_status():
            inbox = client.get("/api/projects/default/operator/inbox").json()
            return next(x["status"] for x in inbox["items"] if x.get("request_id") == req_id)

        assert proposal_status() == "superseded"
        reject_stale_tab("prd_revision_stale")
        assert client.post(path + "/withdraw", json=revision).status_code == 403
        assert client.post(path + "/withdraw", json=revision, headers=headers).status_code == 200
        assert proposal_status() == "pending"
        reject_stale_tab("prd_review_required")
        detail = client.get(f"/api/projects/default/workflow-requests/{req_id}").json()
        assert not detail["prd_blocker"]
        reviewed = detail["prd_review_event_id"]
        assert reviewed and not r_body["prd_review_event_id"]
        for params in [{"request_id": req_id}, prd_opt["submit_payload"]]:
            preview = client.post("/api/projects/default/main-bot/workflow-preview", json=params).json()
            assert preview["prd_review_event_id"] == reviewed
        apply_res = client.post(
            "/api/actions/workflow-config-apply",
            json={
                "project_id": "default",
                "request_id": req_id,
                "proposal_id": prop["proposal_id"],
                "prd_review_event_id": reviewed,
                "proposal_ref": detail["result"]["proposal_ref"],
                "proposal_digest": detail["result"]["proposal_digest"],
                "validation_result_ref": prop["validation_result_ref"],
                "approval_ref": f"web:workflow-proposal:{req_id}:{detail['result']['proposal_digest']}",
                "establish_delivery_baseline": True,
            },
            headers=headers,
        )
        assert apply_res.status_code in {200, 202}, apply_res.text
        assert apply_res.json().get("ok") is True
        applied_zf = (root / "zf.yaml").read_text(encoding="utf-8")
        assert "prdReadiness: approved" in applied_zf
        assert "skipScan: true" in applied_zf

        # Use the actual submit and invocation paths but never start a provider.
        monkeypatch.setattr(
            "zf.runtime.workflow_delivery.ensure_submitted_workflow_runtime",
            lambda value, **kw: value,
        )
        approval = {
            "request_id": req_id,
            "prd_review_event_id": reviewed,
            "proposal_ref": detail["result"]["proposal_ref"],
            "proposal_digest": r_body["proposal_digest"],
            "kind": detail["result"]["kind"],
            "intake_ref": detail["links"]["intake_ref"],
            "allow_missing_env": True,
        }
        envelope = {
            "project_id": "default", "payload": approval,
            "idempotency_key": f"web-submit-{req_id}-{r_body['proposal_digest']}-{reviewed}",
        }
        submit_url = "/api/projects/default/actions/workflow-submit"
        submitted = client.post(submit_url, headers=headers, json=envelope)
        assert submitted.status_code == 202, submitted.text
        replay = client.post(submit_url, headers=headers, json=envelope)
        assert replay.json()["idempotency"]["status"] == "replayed"
        invokes = [e for e in EventLog(state / "events.jsonl").read_all() if e.type == "workflow.invoke.requested"]
        assert len(invokes) == 1 and invokes[0].task_id == body["task_id"]
        assert not any(row["request_event_id"] == plan.id for row in visible_plans())
        from zf.runtime.kanban_plan_requests import plan_request_gate

        stale = plan_request_gate(
            EventLog(state / "events.jsonl").read_all(), request_event_id=plan.id,
            request_id=plan.payload["request"]["request_id"], revision=plan.payload["request"]["revision"],
        )
        assert stale == {"ok": False, "status": "workflow_already_submitted"}
        item = client.get("/api/projects/default/workflow-requests").json()["items"][0]
        assert item["request_id"] == req_id and item["run_id"]
        assert item["origin_binding"] == r_body["origin_binding"]
        # A second revision cannot modify or hide the submitted snapshot.
        change = client.post(path + "/publish", headers=headers, json={
            "markdown": "# Fast path v3", "revises_revision": 1, "revises_digest": v1["artifact_digest"],
        }).json()
        assert change["revision"] == 3
        frozen = client.get(f"/api/projects/default/workflow-requests/{req_id}").json()
        assert frozen["lifecycle"]["submitted"] and not frozen["prd_blocker"]
        assert frozen["result"]["run_id"] == item["run_id"]
        assert frozen["result"]["proposal_digest"] == r_body["proposal_digest"]


def test_main_agent_standard_preview_follows_candidate_verification():
    from zf.web.main_bot_workflow_preview import _build_static_graph_for_route

    cfg = load_config(Path(__file__).resolve().parents[1] / "zf-prd-v5.2.yaml")
    route = {"kind": "prd", "family": "delivery", "route_id": "delivery:prd:standard"}
    graph = _build_static_graph_for_route(cfg, route, {"plan_mode": "task_map_only"})
    order = ["intake", "prd-plan", "prd-lanes-impl", "prd-lanes-verify",
             "prd-post-verify-discovery", "prd-lanes-final", "delivery"]
    assert [node["id"] for node in graph["nodes"]] == order
    assert [(edge["source"], edge["target"]) for edge in graph["edges"]] == list(zip(order, order[1:]))


@pytest.mark.parametrize("writer", ["workspace_writer", "project_writer"])
def test_main_agent_prd_reply_requires_a_bound_structured_draft(tmp_path, monkeypatch, writer):
    from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent

    root, state, cfg = _make_git_project(tmp_path)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "prd-token")
    headers = {"X-ZF-Web-Token": "prd-token"}
    path = "/api/projects/default/main-bot/threads/main/prd"
    draft = {
        "source_quote": "请登记 PRD", "title": "Cart", "markdown": "# Cart\nQuantity",
        "acceptance": ["Remove at zero"], "summary": "Cart quantities", "exclusions": ["Payment"],
    }
    contexts = []

    def fake_turn(_agent, **kwargs):
        contexts.append(kwargs["context"])
        prompt = _agent._build_prompt(
            message=kwargs["message"], task_id="", context=kwargs["context"],
            permission_profile=kwargs["permission_profile"],
        )
        assert ('"prd_draft"' in prompt) == (kwargs["permission_profile"] != "read_only")
        assert ("AC-01" in prompt and "AC-02" in prompt) == (kwargs["permission_profile"] != "read_only")
        return HeadlessTurnResult(
            ok=True, status="completed", backend="codex-headless", thread_id="thread-1",
            provider_session_id="provider-1", reply=reply, messages=[], usage={},
        )

    monkeypatch.setattr(KanbanHeadlessAgent, "run_turn", fake_turn)
    with TestClient(create_app(state, project_root=root, config=cfg), headers=headers) as client:
        def chat(message, profile=writer):
            response = client.post("/api/actions/chat-orchestrator", json={
                "backend": "codex-headless", "project_id": "default", "conversation_id": "kanban-agent:default",
                "thread_key": "main", "sync": True, "message": message, "permission_profile": profile,
            })
            assert response.status_code == 200, response.text
            return client.get(path).json()["revisions"]

        reply = "# PRD\nDiscuss changes; docs/prd/demo-feature.md"
        assert chat("先讨论") == []
        reply = json.dumps({"prd_draft": draft})
        assert chat("先讨论，不生成") == []
        assert chat("请登记 PRD", "read_only") == []
        rev, = chat("请登记 PRD")
        assert rev["turn_id"] == contexts[-1]["turn_id"]
        assert rev["summary"] == draft["summary"]
        assert rev["acceptance"] == draft["acceptance"]
        assert rev["approval_state"] == "draft"
        published, = [e for e in EventLog(state / "events.jsonl").read_all()
                      if e.type == "main_bot.prd.published"]
        assert published.actor == "main-agent"
        assert published.payload["turn_id"] == rev["turn_id"]
        assert client.post(path.replace("/main/", "/other/") + "/publish", json={
            "turn_id": rev["turn_id"], "markdown": "# Other",
        }).status_code == 409
        reply = "已记录。"
        assert chat("好") == [rev]
        assert contexts[-1]["current_prd"]["artifact_digest"] == rev["artifact_digest"]
        assert not TaskStore(state / "kanban.json").list_all()
        approved = client.post(path + "/approve", json=rev).json()
        assert approved["workflow_preview"]["objective"] == draft["summary"]
        assert TaskStore(state / "kanban.json").get(approved["task_id"]).contract.behavior == draft["summary"]


def test_ask_plain_markdown_requires_explicit_turn_bound_publication_before_approval(tmp_path, monkeypatch):
    from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent

    root, state, cfg = _make_git_project(tmp_path)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "prd-token")
    headers = {"X-ZF-Web-Token": "prd-token"}
    path = "/api/projects/default/main-bot/threads/main/prd"
    context = {}

    def ask_turn(agent, **kwargs):
        context.update(kwargs["context"])
        assert kwargs["permission_profile"] == "project_writer"
        prompt = agent._build_prompt(
            message=kwargs["message"], task_id="", context=context, permission_profile="project_writer",
        )
        # Ask supports structured drafts. A plain Markdown reply still needs an owner action.
        assert '"prd_draft"' in prompt
        return HeadlessTurnResult(
            ok=True, status="completed", backend="codex-headless", thread_id="thread-1",
            provider_session_id="provider-1", reply="# Cart PRD", messages=[], usage={},
        )

    monkeypatch.setattr(KanbanHeadlessAgent, "run_turn", ask_turn)
    with TestClient(create_app(state, project_root=root, config=cfg)) as client:
        response = client.post("/api/actions/chat-orchestrator", headers=headers, json={
            "backend": "codex-headless", "project_id": "default", "conversation_id": "kanban-agent:default",
            "thread_key": "main", "sync": True, "message": "Draft a PRD", "permission_profile": "project_writer",
        })
        assert response.status_code == 200, response.text
        assert not client.get(path).json()["revisions"]
        body = {"turn_id": context["turn_id"], "markdown": "# Cart PRD\nEdited by owner"}
        assert client.post(path + "/publish", json=body).status_code in {401, 403}
        assert client.post(path.replace("/main/", "/other/") + "/publish", headers=headers, json=body).status_code == 409
        published = client.post(path + "/publish", headers=headers, json=body)
        assert published.status_code == 201, published.text
        assert published.json()["approval_state"] == "draft"
        assert client.post(path + "/publish", headers=headers, json=body).json()["event_id"] == published.json()["event_id"]
        assert not TaskStore(state / "kanban.json").list_all()


def test_prd_durable_defer_and_rematch_do_not_run_or_duplicate_tasks(tmp_path, monkeypatch):
    root, state, cfg = _make_git_project(tmp_path)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "prd-token")
    from zf.runtime.kanban_plan_requests import pending_kanban_plan_requests

    path = "/api/projects/default/main-bot/threads/main/prd"
    draft = {"markdown": "# Test\nTest flow.", "idempotency_key": "intent-1"}
    with TestClient(create_app(state, project_root=root, config=cfg), headers={"X-ZF-Web-Token": "prd-token"}) as client:
        v1 = client.post(path + "/publish", json=draft).json()
        assert client.post(path + "/publish", json=draft).json()["event_id"] == v1["event_id"]
        assert client.post(path + "/publish", json={**draft, "markdown": "# Conflict"}).status_code == 409
        assert client.post(path + "/approve", json={**v1, "conversation_id": "other"}).status_code == 409
        approved = client.post(path + "/approve", json=v1).json()
        plan_id = approved["workflow_plan_event_id"]
        assert plan_id
        assert client.post(path + "/rematch", json=approved).status_code == 409
        assert client.post(path + "/defer", json={**approved, "workflow_plan_event_id": "other"}).status_code == 409
        for _ in range(2):
            deferred = client.post(path + "/defer", json=approved)
            assert deferred.status_code == 200, deferred.text
        assert not pending_kanban_plan_requests(EventLog(state / "events.jsonl").read_all())
        receipt = client.get(path).json()["latest"]["approval"]
        assert receipt["workflow_deferred"] and receipt["actor"] == "web" and receipt["ts"]
        replay = client.post(path + "/approve", json=v1).json()
        assert replay["status"] == "already_approved" and replay["workflow_deferred"]
        resumed = client.post(path + "/rematch", json=approved).json()
        assert resumed["task_id"] == approved["task_id"]
        assert resumed["workflow_plan_event_id"] != plan_id
        assert client.post(path + "/rematch", json=approved).status_code == 409
        assert not client.get(path).json()["latest"]["approval"]["workflow_deferred"]
        events = EventLog(state / "events.jsonl").read_all()
        plans = [e.payload["plan_request"] for e in events if e.type == "kanban.agent.plan.requested"]
        assert len(plans) == 2 and plans[0]["request_id"] == plans[1]["request_id"]
        pending, = pending_kanban_plan_requests(events)
        assert pending["request_event_id"] == resumed["workflow_plan_event_id"]
        assert plans[1]["revision"] == plans[0]["revision"] + 1
        assert len([e for e in events if e.type == "kanban.agent.plan.answered"]) == 1
        assert len([e for e in events if e.type == "main_bot.prd.approved"]) == 1
        assert len(TaskStore(state / "kanban.json").list_all()) == 1
        assert not any(e.type in {"workflow.invoke.requested", "kanban.agent.turn.started"} for e in events)


def test_prd_withdrawal_replay_and_unavailable_comparison(tmp_path, monkeypatch):
    root, state, cfg = _make_git_project(tmp_path)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "prd-token")
    path = "/api/projects/default/main-bot/threads/main/prd"
    with TestClient(create_app(state, project_root=root, config=cfg), headers={"X-ZF-Web-Token": "prd-token"}) as client:
        v1 = client.post(path + "/publish", json={"markdown": "# Cart"}).json()
        with monkeypatch.context() as scoped:
            scoped.setattr("zf.web.main_bot_prd.workflow_route_catalog", lambda _: {"routes": []})
            approved = client.post(path + "/approve", json=v1).json()
        assert not approved["workflow_plan_event_id"]
        assert client.get(path).json()["latest"]["approval"]["workflow_plan_warning"]
        assert client.post(path + "/rematch", json=approved).json()["task_id"] == approved["task_id"]
        assert client.post(path + "/withdraw", json=v1).status_code == 409
        edit = {"markdown": "# Cart 2", "revises_revision": 1, "revises_digest": v1["artifact_digest"]}
        assert client.post(path + "/publish", json={**edit, "revises_digest": "wrong"}).status_code == 409
        v2 = client.post(path + "/publish", json=edit).json()
        assert client.get(path).json()["revisions"][0]["approval"]["workflow_paused"]
        assert client.post(path + "/withdraw", json={**v2, "artifact_digest": "wrong"}).status_code == 409
        assert client.post(path + "/withdraw", json=v2).json()["latest_revision"] == 1
        assert not client.get(path).json()["latest"]["approval"]["workflow_paused"]
        assert client.post(path + "/approve", json=v2).status_code == 409
        v3 = client.post(path + "/publish", json={"markdown": "# Unrelated"}).json()
        assert v3["revision"] == 3
        assert not client.get(path).json()["revisions"][0]["approval"]["workflow_paused"]
        v4 = client.post(path + "/publish", json={**edit, "revises_revision": 3,
                                                   "revises_digest": v3["artifact_digest"]}).json()
        (state / v3["artifact_ref"]).unlink()
        preview = client.get(path + "/preview", params={"revision": v4["revision"]}).json()
        assert preview["previous_revision"] == 3 and preview["diff_status"] == "unavailable"
        assert preview["markdown"] == edit["markdown"]


def test_prd_objective_ignores_routing_fields_in_legacy_summaries_and_front_matter():
    from zf.web.main_bot_prd import _extract_summary

    markdown = (
        "---\nchange_surface: library\nversion: 3\n---\n# Cart\n"
        "- **变更面**：library\nplan_mode: task_map_only\n\n## 目标\n购物车数量为零时移除商品。"
    )
    assert _extract_summary(markdown, "Cart", "change_surface: library") == "购物车数量为零时移除商品。"
    assert _extract_summary(markdown, "Cart", "修改购物车数量") == "修改购物车数量"


def test_light_issue_preview_excludes_full_prd_stages(tmp_path):
    import yaml
    from zf.cli.flow import draft_multi_kind_project_spec
    from zf.runtime.workflow_route_catalog import workflow_route_catalog
    from zf.web.main_bot_workflow_preview import _build_static_graph_for_route

    path = tmp_path / "zf.yaml"
    docs = draft_multi_kind_project_spec(project_root=tmp_path, backend="mock")
    path.write_text(yaml.safe_dump_all(docs))
    config = load_config(path)
    routes = workflow_route_catalog(config)["routes"]
    issue = next(r for r in routes if r["kind"] == "issue")
    assert any("prd-plan" in r["stages"] for r in routes if r["kind"] == "prd")
    nodes = _build_static_graph_for_route(config, issue)["nodes"]
    assert [n["id"] for n in nodes] == [
        "intake", "issue-lanes-impl", "issue-lanes-verify", "issue-lanes-final", "delivery",
    ]


@pytest.mark.parametrize("template,author", [("zf-prd-v5.yaml", "planner"), ("zf-prd-v5.2.yaml", "orchestrator")])
def test_prd_recommendation_uses_compiled_plan_author(template, author):
    from zf.web.main_bot_prd import _prd_routing

    config = load_config(Path(__file__).parents[1] / template)
    for approved in (False, True):
        rec = _prd_routing("Review checkout expiry", config, approved=approved)
        assert rec["recommended_plan_mode"] == "full"
        assert rec["recommended_plan_role"] == author
        assert rec["recommended_skip_scan"] is (author == "orchestrator")
        if author == "orchestrator":
            assert rec["recommended_plan_review"] == "none"
    fast = _prd_routing("- AC-1: Expired sessions fail.", config, approved=True)
    assert (fast["recommended_plan_mode"], fast["recommended_plan_role"]) == ("task_map_only", "orchestrator")


@pytest.mark.parametrize("params,fast", [
    ({}, False),
    ({"skip_scan": True}, False),
    ({"prd_readiness": "raw", "skip_scan": True, "plan_mode": "full"}, False),
    ({"prd_readiness": "approved", "plan_mode": "task_map_only"}, True),
])
def test_prd_v52_preview_keeps_scan_free_raw_requirements_in_full_mode(tmp_path, params, fast):
    from zf.runtime.workflow_route_catalog import workflow_route_catalog
    from zf.web.main_bot_workflow_preview import build_main_bot_workflow_preview

    config = load_config(Path(__file__).parents[1] / "zf-prd-v5.2.yaml")
    route = next(r for r in workflow_route_catalog(config)["routes"] if r["kind"] == "prd")
    preview = build_main_bot_workflow_preview(
        tmp_path / "state", tmp_path, config, project_id="shop",
        payload={"route_id": route["route_id"], "parameters": params},
    )
    path = preview["fast_path"]
    assert path["enabled"] is fast and path["plan_mode"] == ("task_map_only" if fast else "full")
    assert path["skip_scan"] and path["plan_review"] == "none"
    nodes = preview["static_graph"]["nodes"]
    assert [n["id"] for n in nodes[:2]] == ["intake", "prd-plan"]
    assert ("Approved PRD" in nodes[0]["label"]) is fast
    roles = preview["route"]["roles"]
    assert roles.count("orchestrator") == 1
    assert {"planner", "plan-critic", "product-scan", "tech-scan"}.isdisjoint(roles)
