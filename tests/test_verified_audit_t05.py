"""Focused regression tests for T05 verified Web & WebChat audit findings."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import Mock

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.profile.detector import detect
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.web import webchat_execution_bridge as bridge
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.server import create_app


def _init_state(tmp_path: Path) -> Path:
    state = tmp_path / ".zf"
    state.mkdir(parents=True, exist_ok=True)
    (state / "kanban.json").write_text("[]", encoding="utf-8")
    (state / "feature_list.json").write_text("[]", encoding="utf-8")
    EventLog(state / "events.jsonl").append(ZfEvent(type="loop.started", actor="test"))
    return state


def test_t05_standalone_csrf_blocks_cross_origin_and_text_plain_mutations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "ws-home"))
    monkeypatch.setenv("ZF_WEB_TRUSTED_SESSION", "1")
    monkeypatch.delenv("ZF_WEB_ACTION_TOKEN", raising=False)
    monkeypatch.delenv("ZF_WEB_PASSCODE", raising=False)

    state = _init_state(tmp_path)
    store = TaskStore(state / "kanban.json")
    store.add(Task(id="T-CSRF-1", title="CSRF target", status="backlog"))

    client = TestClient(create_app(state, project_root=tmp_path))

    # 1) Cross-origin simple text/plain POST must be rejected with 403
    r_evil_text = client.post(
        "/api/actions/update-task",
        headers={
            "Origin": "https://evil.attacker.example",
            "Content-Type": "text/plain",
        },
        content='{"task_id":"T-CSRF-1","status":"in_progress"}',
    )
    assert r_evil_text.status_code == 403
    assert store.get("T-CSRF-1").status == "backlog"

    # 2) Cross-origin JSON POST must also be rejected with 403
    r_evil_json = client.post(
        "/api/actions/update-task",
        headers={"Origin": "https://evil.attacker.example"},
        json={"task_id": "T-CSRF-1", "status": "in_progress"},
    )
    assert r_evil_json.status_code == 403
    assert store.get("T-CSRF-1").status == "backlog"

    # 3) text/plain POST even without Origin header (e.g. Referrer-Policy: no-referrer) must return 403
    r_no_origin_text = client.post(
        "/api/actions/update-task",
        headers={"Content-Type": "text/plain"},
        content='{"task_id":"T-CSRF-1","status":"in_progress"}',
    )
    assert r_no_origin_text.status_code == 403
    assert store.get("T-CSRF-1").status == "backlog"

    # 4) Legitimate same-origin application/json POST succeeds for non-terminal status
    r_legit = client.post(
        "/api/actions/update-task",
        headers={"Origin": "http://testserver"},
        json={"task_id": "T-CSRF-1", "status": "in_progress"},
    )
    assert r_legit.status_code == 200
    assert store.get("T-CSRF-1").status == "in_progress"

    # 5) Passcode session unlock sets SameSite=strict cookie
    monkeypatch.delenv("ZF_WEB_TRUSTED_SESSION", raising=False)
    monkeypatch.setenv("ZF_WEB_PASSCODE", "pass-12345")
    unlock_resp = client.post("/api/web-session/unlock", json={"passcode": "pass-12345"})
    assert unlock_resp.status_code == 200
    set_cookie = unlock_resp.headers.get("set-cookie", "").lower()
    assert "samesite=strict" in set_cookie


def test_t05_update_task_blocks_terminal_done_without_gate_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "ws-home"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "secret-tok")

    state = _init_state(tmp_path)
    store = TaskStore(state / "kanban.json")
    store.add(Task(id="T-GATE-1", title="Needs verification", status="in_progress"))

    client = TestClient(create_app(state, project_root=tmp_path))

    # Without gate evidence (even if caller self-supplies inline evidence), status=done is rejected
    denied = client.post(
        "/api/actions/update-task",
        headers={"X-Zf-Web-Token": "secret-tok"},
        json={
            "task_id": "T-GATE-1",
            "status": "done",
            "evidence": {"commit": "self-declared"},
        },
    )
    assert denied.status_code == 409
    assert store.get("T-GATE-1").status == "in_progress"

    # Once a verification gate completion event is recorded in the ledger, status=done is permitted
    EventWriter(EventLog(state / "events.jsonl")).emit(
        "verify.passed",
        actor="verifier",
        task_id="T-GATE-1",
        payload={"summary": "focused pytest green"},
    )
    allowed = client.post(
        "/api/actions/update-task",
        headers={"X-Zf-Web-Token": "secret-tok"},
        json={"task_id": "T-GATE-1", "status": "done"},
    )
    assert allowed.status_code == 200
    assert store.get("T-GATE-1").status == "done"


def test_t05_profile_routes_guard_probing_permission_errors_and_bootstrap_xss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "ws-home"))

    # 1) detector.detect() tolerates unreadable subdirectories without raising PermissionError
    repo = tmp_path / "repo"
    repo.mkdir()
    locked_sub = repo / "credstore"
    locked_sub.mkdir()
    (locked_sub / "pyproject.toml").write_text("[project]\nname='secret'\n", encoding="utf-8")
    locked_sub.chmod(0o000)
    try:
        if os.geteuid() != 0:
            profile = detect(repo)
            assert profile.confidence in {"low", "high"}
    finally:
        locked_sub.chmod(0o700)

    state = _init_state(tmp_path)

    # 2) Sensitive host paths like /etc are blocked with 403 (never 500 or 200)
    local_client = TestClient(create_app(state, project_root=tmp_path))
    etc_resp = local_client.get("/api/profile/detect", params={"path": "/etc"})
    assert etc_resp.status_code == 403

    # 3) read_only=True or configured ZF_WEB_ACTION_TOKEN blocks unauthenticated filesystem probing
    ro_client = TestClient(create_app(state, project_root=tmp_path, read_only=True))
    assert ro_client.get("/api/profile/detect", params={"path": str(repo)}).status_code == 403

    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "probe-tok")
    tok_client = TestClient(create_app(state, project_root=tmp_path))
    assert tok_client.get("/api/profile/detect", params={"path": str(repo)}).status_code == 403
    ok_probe = tok_client.get(
        "/api/profile/detect",
        params={"path": str(repo)},
        headers={"X-Zf-Web-Token": "probe-tok"},
    )
    assert ok_probe.status_code == 200

    # 4) /profile-bootstrap escapes dynamic HTML interpolations and fixes duplicate body.reason
    html = local_client.get("/profile-bootstrap").text
    assert "const esc =" in html
    assert "body.reason || body.reason" not in html
    assert "${u.root}" not in html


def test_t05_webchat_runtime_preserves_older_pending_interactions_beyond_160_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "ws-home"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")

    state = _init_state(tmp_path)
    store = AgentTurnStore(state)
    t0, _ = store.submit(
        project_id="default",
        conversation_id="c1",
        thread_id="main",
        backend="codex-headless",
        permission_profile="read_only",
        idempotency_key="turn-q0",
    )
    store.request_interaction(
        turn_id=t0["turn_id"],
        kind="ask_user",
        interaction_id="q-oldest-pending",
        request={"question": "Still waiting?", "options": ["yes", "no"]},
    )

    for idx in range(1, 161):
        turn_i, _ = store.submit(
            project_id="default",
            conversation_id="c1",
            thread_id="main",
            backend="codex-headless",
            permission_profile="read_only",
            idempotency_key=f"turn-q-{idx}",
        )
        q_i, _ = store.request_interaction(
            turn_id=turn_i["turn_id"],
            kind="ask_user",
            interaction_id=f"q-answered-{idx}",
            request={"question": f"Q{idx}?", "options": ["ok", "skip"]},
        )
        store.answer_interaction(
            q_i["interaction_id"],
            revision=q_i["revision"],
            response={"answer": "ok"},
            resume=False,
        )

    client = TestClient(create_app(state, project_root=tmp_path))
    data = client.get(
        "/api/projects/default/webchat/runtime?conversation_id=c1&thread_id=main"
    ).json()
    pending_ids = [
        item["interaction_id"]
        for item in data["interactions"]
        if item["status"] == "pending"
    ]
    assert "q-oldest-pending" in pending_ids
    assert data["pending_interaction_count"] == 1


def test_t05_webchat_interrupted_answer_resumes_on_retry_and_startup_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "ws-home"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")

    # Part A: Retry POST /answer when store.answer_interaction succeeded (state='resume_queued')
    # before resume_turn could execute.
    state_a = _init_state(tmp_path / "case_a")
    store_a = AgentTurnStore(state_a)
    turn_a, _ = store_a.submit(
        project_id="default",
        conversation_id="c1",
        thread_id="main",
        backend="codex-headless",
        permission_profile="workspace_writer",
        idempotency_key="turn-interrupted-a",
        request={"message": "build feature", "payload": {"message": "build feature"}},
    )
    claim_a = store_a.claim(turn_a["turn_id"], owner="web:1")
    assert claim_a.attempt_no == 1
    q_a, _ = store_a.request_interaction(
        turn_id=turn_a["turn_id"],
        attempt_id=claim_a.attempt_id,
        kind="ask_user",
        interaction_id="q-interrupted-a",
        request={"question": "Confirm?", "options": ["yes", "no"]},
    )

    from zf.web import server

    resumed_calls: list[tuple[str, str]] = []

    def fake_resume(context, turn, interaction, **_kwargs):
        resumed_calls.append((str(turn["turn_id"]), str(interaction["interaction_id"])))
        # Claim the turn just like real resume_durable_webchat_turn -> prepare_durable_webchat_run
        AgentTurnStore(context.state_dir).claim(str(turn["turn_id"]), owner="web:resumed")
        return {"ok": True, "status": "accepted"}

    monkeypatch.setattr(server, "resume_durable_webchat_turn", fake_resume)
    # Disable startup recovery for Part A so we specifically exercise the /answer retry path
    monkeypatch.setattr(server, "schedule_durable_webchat_recovery", lambda **_kw: 0)

    store_a.answer_interaction(
        "q-interrupted-a",
        revision=q_a["revision"],
        response={"answer": "yes"},
        resume=True,
    )
    assert store_a.get(turn_a["turn_id"])["state"] == "resume_queued"

    client_a = TestClient(create_app(state_a, project_root=tmp_path / "case_a"))
    retry_resp = client_a.post(
        "/api/projects/default/webchat/interactions/q-interrupted-a/answer",
        headers={"X-Zf-Web-Token": "test-token"},
        json={"revision": q_a["revision"], "response": {"answer": "yes"}},
    )
    assert retry_resp.status_code == 200
    body_a = retry_resp.json()
    assert body_a["consumed"] is False
    assert body_a["resume"] == {"ok": True, "status": "accepted"}
    assert resumed_calls == [(turn_a["turn_id"], "q-interrupted-a")]

    # Second duplicate retry after turn was claimed does NOT trigger a duplicate resume
    retry_again = client_a.post(
        "/api/projects/default/webchat/interactions/q-interrupted-a/answer",
        headers={"X-Zf-Web-Token": "test-token"},
        json={"revision": q_a["revision"], "response": {"answer": "yes"}},
    )
    assert retry_again.status_code == 200
    assert len(resumed_calls) == 1

    # A different interaction on the next attempt must not be woken by the old answer.
    next_question, _ = store_a.request_interaction(
        turn_id=turn_a["turn_id"], kind="ask_user", interaction_id="q-later",
        request={"question": "Continue?", "options": ["yes", "no"]})
    store_a.answer_interaction("q-later", revision=next_question["revision"], response={"answer": "no"})
    old_retry = client_a.post(
        "/api/projects/default/webchat/interactions/q-interrupted-a/answer",
        headers={"X-Zf-Web-Token": "test-token"},
        json={"revision": q_a["revision"], "response": {"answer": "yes"}},
    )
    assert old_retry.status_code == 200 and old_retry.json()["resume"] is None
    assert len(resumed_calls) == 1 and store_a.get(turn_a["turn_id"])["state"] == "resume_queued"

    # Part B: Startup schedule_durable_webchat_recovery also picks up stranded answered resume_queued turns
    state_b = _init_state(tmp_path / "case_b")
    store_b = AgentTurnStore(state_b)
    turn_b, _ = store_b.submit(
        project_id="default",
        conversation_id="c1",
        thread_id="main",
        backend="codex-headless",
        permission_profile="workspace_writer",
        idempotency_key="turn-interrupted-b",
        request={"message": "ship fix", "payload": {"message": "ship fix"}},
    )
    claim_b = store_b.claim(turn_b["turn_id"], owner="web:1")
    q_b, _ = store_b.request_interaction(
        turn_id=turn_b["turn_id"],
        attempt_id=claim_b.attempt_id,
        kind="ask_user",
        interaction_id="q-interrupted-b",
        request={"question": "Proceed?", "options": ["yes", "no"]},
    )
    store_b.settle(claim_b, state="waiting_input", reason="pending_interaction",
                   pending_interaction_id="q-interrupted-b")
    store_b.answer_interaction(
        "q-interrupted-b",
        revision=q_b["revision"],
        response={"answer": "yes"},
        resume=True,
    )
    assert store_b.get(turn_b["turn_id"])["state"] == "resume_queued"

    chat_handler = Mock(return_value={"ok": True, "status": "accepted"})
    scheduled = bridge.schedule_durable_webchat_recovery(
        state_dir=state_b,
        project_root=tmp_path / "case_b",
        config=None,
        chat_handler=chat_handler,
    )
    assert scheduled == 1
    chat_handler.assert_called_once()
    assert chat_handler.call_args.kwargs["requested_action"] == "webchat-interaction-resume"
