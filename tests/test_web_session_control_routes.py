"""Tests for token-gated Web API session discovery, manual adoption, and single-writer takeover routes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from zf.core.config.schema import ProjectConfig, RoleConfig, RuntimeConfig, RuntimeProviderHomeConfig, ZfConfig
from zf.core.events.log import EventLog
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.transport_codex_app_server import CodexAppServerTransport, TakeoverLeaseError
from zf.web.server import create_app


class _StubClient:
    def __init__(self, *args, **kwargs):
        self.running = False
        self.calls = []

    def is_running(self):
        return self.running

    def start(self):
        self.running = True

    def ensure_initialized(self):
        return {}

    def request(self, method, params=None, *, timeout_s=None):
        self.calls.append((method, params or {}))
        if method in {"thread/start", "thread/resume"}:
            return {"thread": {"id": (params or {}).get("threadId") or "thr-web-1"}}
        if method == "turn/start":
            return {"turn": {"id": "turn-1"}}
        return {}

    def drain_notifications(self):
        return []

    def close(self):
        self.running = False


def test_web_session_control_routes_discovery_adoption_and_takeover(tmp_path: Path, monkeypatch) -> None:
    project_a = tmp_path / "proj-a"
    project_b = tmp_path / "proj-b"
    state_a = project_a / ".zf"
    state_a.mkdir(parents=True)
    (state_a / "kanban.json").write_text('{"tasks": []}\n', encoding="utf-8")
    (state_a / "events.jsonl").write_text("", encoding="utf-8")
    project_b.mkdir(parents=True)

    service_codex = tmp_path / "svc-codex"
    rollouts = service_codex / "sessions" / "2026" / "12" / "07"
    rollouts.mkdir(parents=True)
    (rollouts / "rollout-a.jsonl").write_text(
        json.dumps({"type": "session_meta", "payload": {"id": "codex-a-1", "cwd": str(project_a)}}) + "\n",
        encoding="utf-8",
    )
    (rollouts / "rollout-b.jsonl").write_text(
        json.dumps({"type": "session_meta", "payload": {"id": "codex-b-1", "cwd": str(project_b)}}) + "\n",
        encoding="utf-8",
    )

    cfg = ZfConfig(
        project=ProjectConfig(name="proj-a"),
        runtime=RuntimeConfig(
            provider_home=RuntimeProviderHomeConfig(
                mode="service_shared",
                service_codex_home=str(service_codex),
            )
        ),
        roles=[RoleConfig(name="dev", instance_id="dev-lane-1", backend="codex", transport="codex-app-server")],
    )
    registry = RoleSessionRegistry(state_a / "role_sessions.yaml", project_a)
    registry.update_instance_meta(
        "dev-lane-1",
        backend="codex",
        transport="codex-app-server",
        provider_session_id="thr-web-1",
        cwd=str(project_a),
    )

    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "secret-token")
    monkeypatch.delenv("ZF_PROVIDER_HOME_MODE", raising=False)
    app = create_app(state_dir=state_a, project_root=project_a, config=cfg, read_only=False)
    client = TestClient(app)
    headers = {"X-ZF-Web-Token": "secret-token"}

    # 1. Project-scoped native session discovery (no cross-project leak)
    r_disc = client.get("/api/projects/default/native-sessions")
    assert r_disc.status_code == 200
    body_disc = r_disc.json()
    assert body_disc["provider_home_scope"] == "service_shared"
    ids = [s["provider_session_id"] for s in body_disc["sessions"]]
    assert ids == ["codex-a-1"]

    # 2. Manual session adoption requires token, rejects foreign cwd, and prevents double-adopt
    r_unauth = client.post(
        "/api/projects/default/tasks/T17/adopt-session",
        json={"provider": "codex", "provider_session_id": "codex-a-1", "cwd": str(project_a)},
    )
    assert r_unauth.status_code == 403

    r_foreign = client.post(
        "/api/projects/default/tasks/T17/adopt-session",
        headers=headers,
        json={"provider": "codex", "provider_session_id": "codex-b-1", "cwd": str(project_b)},
    )
    assert r_foreign.status_code == 400

    r_adopt = client.post(
        "/api/projects/default/tasks/T17/adopt-session",
        headers=headers,
        json={
            "provider": "codex",
            "provider_session_id": "codex-a-1",
            "cwd": str(project_a),
            "workflow_run_id": "R42",
            "stage": "impl",
            "display_title": "数据库导入修复",
        },
    )
    assert r_adopt.status_code == 200
    adopted = r_adopt.json()["binding"]
    assert adopted["binding_key"] == "R42:T17:impl"
    assert adopted["binding_source"] == "manual_adopted"
    assert adopted["billing_started_at"]

    r_conflict = client.post(
        "/api/projects/default/tasks/T18/adopt-session",
        headers=headers,
        json={"provider": "codex", "provider_session_id": "codex-a-1", "cwd": str(project_a), "workflow_run_id": "R42"},
    )
    assert r_conflict.status_code == 409

    # 3. Single-writer takeover via Web API blocks CodexAppServerTransport across process boundary
    assert client.post(
        "/api/projects/default/roles/dev-lane-1/takeover", headers=headers, json={"owner": " kernel "}
    ).status_code == 400
    r_take = client.post(
        "/api/projects/default/roles/dev-lane-1/takeover",
        headers=headers,
        json={"reason": "manual debug", "task_id": "T17"},
    )
    assert r_take.status_code == 200
    lease = r_take.json()["lease"]
    assert lease["write_owner"] == "human_terminal"
    assert lease["lease_generation"] == 1
    assert lease["resume_argv"] == ["codex", "resume", "thr-web-1"]

    # Second takeover fails closed with 409
    assert client.post("/api/projects/default/roles/dev-lane-1/takeover", headers=headers, json={}).status_code == 409

    # CodexAppServerTransport sees persisted lease in role_sessions.yaml and refuses send_task!
    transport = CodexAppServerTransport(
        state_a,
        RoleSessionRegistry(state_a / "role_sessions.yaml", project_a),
        project_root=project_a,
        codex_home=service_codex,
        provider_home_scope="legacy_private",
        client_factory=_StubClient,
    )
    role = cfg.roles[0]
    transport.spawn(role, [], cwd=project_a)
    briefing = state_a / "briefing.md"
    briefing.write_text("# T17", encoding="utf-8")
    try:
        try:
            transport.send_task("dev-lane-1", briefing, "must be blocked by web takeover")
            raise AssertionError("Expected TakeoverLeaseError")
        except TakeoverLeaseError:
            pass

        with pytest.raises(TakeoverLeaseError):
            transport.request_human_takeover("dev-lane-1")
        release = "/api/projects/default/roles/dev-lane-1/takeover/release"
        for payload in [{}, {"expected_generation": None}, {"expected_generation": True},
                        {"expected_generation": "1"}, {"expected_generation": 1.5},
                        {"expected_generation": "not-a-number"}]:
            assert client.post(release, headers=headers, json=payload).status_code == 400
        with pytest.raises(TakeoverLeaseError):
            transport.steer_turn("dev-lane-1", "stale window cannot steer")

        # Wrong generation release rejected with 409
        r_bad_rel = client.post(
            "/api/projects/default/roles/dev-lane-1/takeover/release",
            headers=headers,
            json={"expected_generation": 999},
        )
        assert r_bad_rel.status_code == 409

        # Matching generation release restores kernel write ownership
        r_rel = client.post(
            "/api/projects/default/roles/dev-lane-1/takeover/release",
            headers=headers,
            json={"expected_generation": 1, "task_id": "T17"},
        )
        assert r_rel.status_code == 200
        assert r_rel.json()["lease"]["write_owner"] == "kernel"

        assert client.post(release, headers=headers, json={"expected_generation": 2}).status_code == 409
        # Now automatic dispatch succeeds cleanly again
        transport.send_task("dev-lane-1", briefing, "allowed after release")
        takeover = "/api/projects/default/roles/dev-lane-1/takeover"
        assert client.post(takeover, headers=headers, json={}).status_code == 409
        with pytest.raises(TakeoverLeaseError):
            transport.send_task("dev-lane-1", briefing, "overlapping turn")

        def complete(turn_id):
            transport._ingest_notifications(
                "dev-lane-1",
                [{"method": "turn/completed", "params": {"threadId": "thr-web-1", "turnId": turn_id}}],
                context=None,
            )

        complete("earlier-turn")
        assert client.post(takeover, headers=headers, json={}).status_code == 409

        def interrupt_failed(*args, **kwargs):
            raise TimeoutError("interrupt not acknowledged")

        with monkeypatch.context() as m:
            m.setattr(transport._client, "request", interrupt_failed)
            with pytest.raises(TakeoverLeaseError):
                transport.request_human_takeover("dev-lane-1")
            transport.terminate("dev-lane-1")
            assert client.post(takeover, headers=headers, json={}).status_code == 409
        complete("turn-1")
        local = transport.request_human_takeover("dev-lane-1")
        assert client.post(takeover, headers=headers, json={}).status_code == 409
        transport.release_human_takeover("dev-lane-1", expected_generation=local["lease_generation"])
        assert client.post(takeover, headers=headers, json={}).status_code == 200
    finally:
        transport.shutdown()

    # Audit events landed in events.jsonl
    event_types = [e.type for e in EventLog(state_a / "events.jsonl").read_all()]
    assert "task.session.adopted" in event_types
    assert "task.attempt.takeover.granted" in event_types
    assert event_types.count("task.attempt.takeover.released") == 1

    # Read-only server blocks mutations with 403
    ro_client = TestClient(create_app(state_dir=state_a, project_root=project_a, config=cfg, read_only=True))
    assert ro_client.post(
        "/api/projects/default/roles/dev-lane-1/takeover", headers=headers, json={}
    ).status_code == 403
