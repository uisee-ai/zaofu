"""Focused regression tests for P0 security, isolation, and settlement fixes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from zf.core.events.model import ZfEvent
from zf.core.state.task_attempts import TaskAttemptStore
from zf.runtime.provider_operation_stop import _active_attempt
from zf.runtime.task_attempt_operation_settlement import settle_admitted_operation_attempt
from zf.runtime.terminal_events import event_run_scope
from zf.web.agent_conversation_store import AgentConversationStore, ConversationConflict
from zf.web.agent_session_runtime import AgentSessionRunRegistry, run_key
from zf.web.agent_turn_contract import AgentTurnConflict
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.server import create_app
from zf.web.terminal_backend import TerminalRuntimeError
from zf.web.terminal_environment import terminal_subprocess_env
from zf.web.terminal_gateway import AttachmentTicketStore
from zf.web.terminal_routes import build_terminal_router


def test_conversation_store_blocks_message_id_path_traversal(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    kanban = state_dir / "kanban.json"
    kanban.parent.mkdir(parents=True, exist_ok=True)
    kanban.write_text('{"sentinel": true}\n', encoding="utf-8")
    store = AgentConversationStore(state_dir)

    with pytest.raises(ValueError, match="invalid message_id"):
        store.add_message(
            project_id="proj-1",
            conversation_id="conv-1",
            thread_id="main",
            role="user",
            origin="webchat",
            content="attempt overwrite",
            message_id="../../kanban",
        )
    assert kanban.read_text(encoding="utf-8") == '{"sentinel": true}\n'


def test_conversation_store_rejects_cross_scope_message_id_reuse(tmp_path: Path) -> None:
    store = AgentConversationStore(tmp_path / ".zf")
    store.add_message(
        project_id="proj-a",
        conversation_id="conv-a",
        thread_id="thread-a",
        role="user",
        origin="webchat",
        content="same body",
        message_id="msg-fixed-1",
    )
    with pytest.raises(ConversationConflict, match="another scope"):
        store.add_message(
            project_id="proj-b",
            conversation_id="conv-b",
            thread_id="thread-b",
            role="user",
            origin="webchat",
            content="same body",
            message_id="msg-fixed-1",
        )


def test_event_run_scope_handles_unscoped_single_run_event() -> None:
    started = ZfEvent(type="run.started", actor="kernel", payload={"run_id": "run-1"})
    unscoped = ZfEvent(type="dev.build.done", actor="dev", task_id="T1", payload={})
    assert event_run_scope([started, unscoped], unscoped) == "run-1"


def test_settle_admitted_attempt_fails_closed_on_mismatched_dispatch_and_clears_stale_failure(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    store = TaskAttemptStore(state_dir / "task_attempts.json")
    ensured = store.ensure_for_dispatch(
        dispatch_id="disp-live",
        run_id="run-1",
        task_id="T1",
        role="dev",
        instance_id="dev-1",
        operation_id="op-1",
        briefing_ref="briefings/T1.md",
        created_at="2026-12-07T00:00:00+00:00",
        lease_expires_at="2026-12-07T01:00:00+00:00",
        max_attempts=3,
    )
    row = ensured.attempt
    store.update(
        row["attempt_id"],
        status="expired",
        updated_at="2026-12-07T00:10:00+00:00",
        failure_reason="lease expired",
        failure_class="lease_expired",
        recovery_owner="run_manager",
        retryable=True,
    )
    emitted: list[ZfEvent] = []
    runtime = SimpleNamespace(
        state_dir=state_dir,
        config=SimpleNamespace(
            project=SimpleNamespace(state_dir=str(state_dir)),
            runtime=SimpleNamespace(task_attempts=SimpleNamespace(mode="shadow")),
        ),
        event_log=SimpleNamespace(path=state_dir / "events.jsonl", read_all=lambda: list(emitted)),
        event_writer=SimpleNamespace(append=lambda event: emitted.append(event)),
    )

    mismatched_source = ZfEvent(
        id="ev-src-other",
        type="dev.build.done",
        actor="dev-2",
        task_id="T1",
        payload={"dispatch_id": "disp-other-replica"},
    )
    mismatched_admission = ZfEvent(
        id="ev-adm-other",
        type="call.result.admitted",
        actor="kernel",
        task_id="T1",
        payload={
            "operation_id": "op-1",
            "workflow_run_id": "run-1",
            "admitted_call_result_ref": {"source_event_id": mismatched_source.id},
        },
    )
    assert (
        settle_admitted_operation_attempt(
            runtime,
            mismatched_admission,
            store=store,
            events_by_id={mismatched_source.id: mismatched_source},
        )
        is False
    )

    matching_source = ZfEvent(
        id="ev-src-live",
        type="dev.build.done",
        actor="dev-1",
        task_id="T1",
        payload={"dispatch_id": "disp-live"},
    )
    matching_admission = ZfEvent(
        id="ev-adm-live",
        type="call.result.admitted",
        actor="kernel",
        task_id="T1",
        payload={
            "operation_id": "op-1",
            "workflow_run_id": "run-1",
            "admitted_call_result_ref": {"source_event_id": matching_source.id},
        },
    )
    assert (
        settle_admitted_operation_attempt(
            runtime,
            matching_admission,
            store=store,
            events_by_id={matching_source.id: matching_source},
        )
        is True
    )
    settled = store.get(row["attempt_id"])
    assert settled is not None
    assert settled["status"] == "succeeded"
    assert settled["failure_class"] == ""
    assert settled["failure_reason"] == ""
    assert settled["recovery_owner"] == ""
    succeeded_events = [e for e in emitted if e.type == "task.attempt.succeeded"]
    assert succeeded_events and succeeded_events[-1].payload["failure_class"] == ""


def test_provider_operation_stop_active_attempt_fails_closed_on_unrelated_task_or_worker(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / ".zf"
    store = TaskAttemptStore(state_dir / "task_attempts.json")
    store.ensure_for_dispatch(
        dispatch_id="disp-1",
        run_id="run-1",
        task_id="T-LIVE",
        role="dev",
        instance_id="dev-1",
        operation_id="op-live",
        briefing_ref="briefings/T-LIVE.md",
        created_at="2026-12-07T00:00:00+00:00",
        lease_expires_at="2026-12-07T02:00:00+00:00",
        max_attempts=3,
    )
    runtime = SimpleNamespace(
        state_dir=state_dir,
        event_log=SimpleNamespace(path=state_dir / "events.jsonl"),
    )
    unrelated_task_event = ZfEvent(
        type="agent.api_blocked",
        actor="dev-1",
        task_id="T-STALE",
        payload={"reason": "quota"},
    )
    assert _active_attempt(runtime, unrelated_task_event, unrelated_task_event.payload) is None

    unrelated_worker_event = ZfEvent(
        type="agent.api_blocked",
        actor="dev-2",
        task_id="T-LIVE",
        payload={"instance_id": "dev-2", "reason": "quota"},
    )
    assert _active_attempt(runtime, unrelated_worker_event, unrelated_worker_event.payload) is None

    control_plane_event = ZfEvent(
        type="agent.api_blocked",
        actor="orchestrator",
        task_id="T-LIVE",
        payload={"reason": "quota"},
    )
    matched = _active_attempt(runtime, control_plane_event, control_plane_event.payload)
    assert matched is not None
    assert matched["task_id"] == "T-LIVE"


def test_terminal_ws_releases_ticket_slot_when_bridge_spec_fails() -> None:
    tickets = AttachmentTicketStore()

    class _FailingService:
        project_id = "proj-1"
        config = SimpleNamespace(
            enabled=True,
            allowed_origins=(),
            max_attachments_per_session=1,
            ticket_ttl_seconds=30,
        )

        def bridge_spec(self, *args, **kwargs):
            raise TerminalRuntimeError("terminal_not_active", "stopped", status_code=409)

    app = FastAPI()
    router = build_terminal_router(
        resolve_ctx=lambda pid: SimpleNamespace(
            project_root=Path("/tmp"),
            state_dir=Path("/tmp/.zf"),
            config=None,
        ),
        authorize_mutation=lambda *args, **kwargs: None,
        service_factory=lambda pid, ctx: _FailingService(),
        ticket_store=tickets,
    )
    app.include_router(router)
    client = TestClient(app)

    for _ in range(3):
        issued = tickets.issue(
            project_id="proj-1",
            session_id="term-1",
            mode="observe",
            takeover=False,
            cols=80,
            rows=24,
            ttl_seconds=30,
            max_attachments=1,
            browser_binding="",
        )
        with pytest.raises(Exception):
            with client.websocket_connect(
                "/api/projects/proj-1/terminal-sessions/term-1/observe",
                headers={"origin": "http://testserver"},
                subprotocols=["zf-terminal-v1", issued.token],
            ):
                pass
    next_ticket = tickets.issue(
        project_id="proj-1",
        session_id="term-1",
        mode="observe",
        takeover=False,
        cols=80,
        rows=24,
        ttl_seconds=30,
        max_attachments=1,
        browser_binding="",
    )
    assert next_ticket.token


def test_headless_agent_preserves_backend_telemetry(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"

    class _FakeBackend:
        backend_id = "codex-headless"

        def available(self) -> bool:
            return True

        def run_turn(self, **kwargs) -> HeadlessTurnResult:
            return HeadlessTurnResult(
                ok=True,
                backend="codex-headless",
                status="completed",
                reply="done",
                thread_id=str(kwargs.get("thread_id") or "t1"),
                provider_session_id="thread-123",
                messages=(),
                usage={},
                telemetry={"input_delivery": "unknown", "custom_flag": True},
            )

    agent = KanbanHeadlessAgent(
        project_root=tmp_path,
        state_dir=state_dir,
        backends={"codex-headless": _FakeBackend()},
    )
    res = agent.run_turn(
        backend="codex-headless",
        message="hello",
        thread_key="kanban:main",
        context={"project_id": "proj-1"},
    )
    assert res.telemetry.get("input_delivery") == "unknown"
    assert res.telemetry.get("custom_flag") is True


def test_terminal_subprocess_env_strips_controller_and_provider_nesting_vars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZF_CPA_INFERENCE_KEY", "secret-key")
    monkeypatch.setenv("ZF_CONTROLLER_WORKSPACE_CONFIG", "/tmp/secret.json")
    monkeypatch.setenv("ZF_WEB_TRUSTED_SESSION", "sess-secret")
    monkeypatch.setenv("DSH_SESSION_ID", "dsh-1")
    monkeypatch.setenv("QODER_SESSION_ID", "qoder-1")
    monkeypatch.setenv("AGY_SESSION_ID", "agy-1")
    monkeypatch.setenv("ANTIGRAVITY_SESSION_ID", "ag-1")
    monkeypatch.setenv("SAFE_USER_VAR", "keep-me")

    env = terminal_subprocess_env()
    for stripped in (
        "ZF_CPA_INFERENCE_KEY",
        "ZF_CONTROLLER_WORKSPACE_CONFIG",
        "ZF_WEB_TRUSTED_SESSION",
        "DSH_SESSION_ID",
        "QODER_SESSION_ID",
        "AGY_SESSION_ID",
        "ANTIGRAVITY_SESSION_ID",
    ):
        assert stripped not in env
    assert env["SAFE_USER_VAR"] == "keep-me"


def test_agent_session_run_registry_scopes_by_project_and_evicts_finished() -> None:
    registry = AgentSessionRunRegistry()
    key_a = run_key(run_id="run-1", thread_id="main", project_id="proj-a")
    key_b = run_key(run_id="run-1", thread_id="main", project_id="proj-b")
    registry.begin(key_a, provider="codex-headless")
    registry.begin(key_b, provider="claude-headless")

    registry.cancel(key_a)
    assert registry.is_cancelled(key_a) is True
    assert registry.is_cancelled(key_b) is False

    registry.finish(key_b)
    assert (key_b.project_id, key_b.run_id, key_b.thread_id) not in registry._records


def test_turn_store_persists_expired_interaction_and_accepts_approved_decision(
    tmp_path: Path,
) -> None:
    store = AgentTurnStore(tmp_path / ".zf")
    turn, _ = store.submit(
        project_id="proj-1",
        conversation_id="conv-1",
        thread_id="main",
        backend="codex-headless",
        permission_profile="workspace_writer",
        idempotency_key="idem-1",
    )
    claim = store.claim(turn["turn_id"], owner="w1")
    past = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    expired_item, _ = store.request_interaction(
        turn_id=turn["turn_id"],
        attempt_id=claim.attempt_id,
        kind="tool_approval",
        request={"tool": "shell", "args_digest": "sha256:exp", "summary": "run ls"},
        currentness={"tool": "shell"},
        expires_at=past,
    )
    with pytest.raises(AgentTurnConflict, match="expired"):
        store.answer_interaction(
            expired_item["interaction_id"],
            revision=1,
            response={"decision": "approve"},
        )
    persisted = store.get_interaction(expired_item["interaction_id"], revision=1)
    assert persisted["status"] == "expired"

    live_item, _ = store.request_interaction(
        turn_id=turn["turn_id"],
        attempt_id=claim.attempt_id,
        kind="tool_approval",
        request={"tool": "shell", "args_digest": "sha256:live", "summary": "run ls live"},
        currentness={"tool": "shell", "arg": "ls"},
    )
    store.answer_interaction(
        live_item["interaction_id"],
        revision=1,
        response={"decision": "approved"},
    )
    consumed, changed = store.consume_interaction(
        live_item["interaction_id"],
        revision=1,
        expected_currentness={"tool": "shell", "arg": "ls"},
    )
    assert changed is True
    assert consumed["status"] == "consumed"


def test_webchat_profile_proposal_clamps_client_permission_ceiling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = tmp_path / ".zf"
    state.mkdir()
    (state / "kanban.json").write_text('{"schema_version":"kanban.v1","tasks":[]}\n', encoding="utf-8")
    (state / "events.jsonl").write_text("", encoding="utf-8")
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "p0-token")
    headers = {"x-zf-web-token": "p0-token"}
    with TestClient(create_app(state, project_root=tmp_path)) as client:
        resp = client.post(
            "/api/projects/default/webchat/profiles/kanban-agent/proposals",
            headers=headers,
            json={
                "permission_ceiling": "dangerous_full",
                "profile": {
                    "profile_id": "kanban-agent",
                    "provider": "codex-headless",
                    "permission_profile": "dangerous_full",
                    "role": "operator",
                },
            },
        )
        assert resp.status_code == 200, resp.text
        validation = resp.json()["proposal"]["validation"]
        assert validation["valid"] is False
        assert any("ceiling" in str(err.get("reason") or "") for err in validation["errors"])
