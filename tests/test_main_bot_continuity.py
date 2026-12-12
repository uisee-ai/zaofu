"""Main Agent goals and evidence survive provider rotation without crossing threads."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from zf.core.task.store import TaskStore
from zf.web.agent_turn_store import AgentTurnStore
from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.main_bot_continuity import thread_context_snapshot
from zf.web.main_bot_threads import MainBotThreadMetaStore
from zf.web.server import create_app
from zf.web.webchat_runtime import prepare_durable_webchat_run


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "home"))
    state_dir = tmp_path / "runtime"
    state_dir.mkdir()
    (state_dir / "kanban.json").write_text("[]", encoding="utf-8")
    (state_dir / "events.jsonl").touch()
    return state_dir


HEADERS = {"x-zf-web-token": "test-token"}
API = "/api/projects/default/main-bot/threads/cart"


@pytest.fixture
def provider(
    state: Path, monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[str], Callable[..., dict[str, Any]]]:
    prompts: list[str] = []

    class Backend:
        def __init__(self, name: str) -> None:
            self.backend_id = name

        def available(self) -> bool:
            return True

        def run_turn(self, *, prompt: str, thread_id: str, on_session_id: Any, **kwargs: Any) -> HeadlessTurnResult:
            prompts.append(prompt)
            sid = "session-" + self.backend_id
            on_session_id(sid)
            return HeadlessTurnResult(
                ok=True, status="completed", backend=self.backend_id, thread_id=thread_id,
                provider_session_id=sid, reply="Checked.", messages=[], usage={},
            )

    def create_agent(**kwargs: Any) -> KanbanHeadlessAgent:
        return KanbanHeadlessAgent(
            state_dir=state, project_root=state.parent,
            backends={name: Backend(name) for name in ("codex-headless", "claude-headless")},
        )

    monkeypatch.setattr("zf.web.observability.create_observed_headless_agent", create_agent)

    def send(client: TestClient, backend: str, thread: str = "cart") -> dict[str, Any]:
        turn_id = f"check-{len(prompts)}"
        response = client.post("/api/actions/chat-orchestrator", headers=HEADERS, json={
            "project_id": "default", "thread_key": thread, "turn_id": turn_id,
            "message": "Continue.", "backend": backend, "sync": True,
        })
        assert response.status_code == 200, response.text
        line = next(line for line in prompts[-1].splitlines() if line.startswith("context: "))
        context = json.loads(line.removeprefix("context: "))
        turn = AgentTurnStore(state).get(turn_id)
        assert context.get("thread_context") == turn["request"].get("thread_context")
        return context

    return prompts, send


def test_goal_only_in_metadata_reaches_provider_after_compact_restart_and_switch(
    state: Path, provider: tuple[list[str], Callable[..., dict[str, Any]]],
) -> None:
    prompts, send = provider
    goal = "For negative quantities throw RangeError (GOAL-9452)"
    with TestClient(create_app(state, project_root=state.parent)) as client:
        for _ in range(2):
            saved = client.patch(API, json={"goal_text": goal}, headers=HEADERS).json()["thread"]
            assert saved["goal_revision"] == 1
        expected = {"text": goal, "revision": 1}
        assert send(client, "codex-headless")["thread_context"]["goal"] == expected
        assert send(client, "claude-headless")["thread_context"]["goal"] == expected
        compact = client.post(f"{API}/compact", headers=HEADERS, json={"summary": "Cart summary"})
        assert compact.json()["covered_count"] == 4

    with TestClient(create_app(state, project_root=state.parent)) as client:
        resumed = send(client, "codex-headless")
        assert resumed["conversation_summary"]["summary"] == "Cart summary"
        assert resumed["thread_context"]["goal"] == expected
        assert send(client, "claude-headless")["thread_context"]["goal"] == expected
        assert all(prompt.count("GOAL-9452") == 1 for prompt in prompts)
        send(client, "claude-headless", thread="other")
        assert "GOAL-9452" not in prompts[-1]
        client.patch(API, json={"goal_text": ""}, headers=HEADERS).raise_for_status()
        cleared = send(client, "codex-headless")
        assert cleared["thread_context"]["goal"] == {"revision": 2, "cleared": True}
        assert "GOAL-9452" not in prompts[-1]
        client.patch(API, json={"goal": {"objective": "Check discounts"}}, headers=HEADERS).raise_for_status()
        changed = send(client, "claude-headless")["thread_context"]["goal"]
        assert changed == {"text": "Check discounts", "revision": 3}


def test_current_prd_and_only_outstanding_acceptance_reach_the_bound_thread(
    state: Path, provider: tuple[list[str], Callable[..., dict[str, Any]]],
) -> None:
    _, send = provider
    with TestClient(create_app(state, project_root=state.parent)) as client:
        published = client.post(f"{API}/prd/publish", headers=HEADERS, json={
            "markdown": "# Cart\n\n## Acceptance\n- Zero quantity must cost zero.",
        })
        assert published.status_code == 201, published.text
        prd = published.json()
        approved = client.post(f"{API}/prd/approve", headers=HEADERS, json={
            "revision": prd["revision"], "artifact_ref": prd["artifact_ref"],
            "artifact_digest": prd["artifact_digest"], "auto_match_workflow": False,
        })
        assert approved.status_code == 200, approved.text
        task_id = approved.json()["task_id"]
        active = send(client, "codex-headless")["thread_context"]
        assert active["approved_prd"]["artifact_digest"] == prd["artifact_digest"]
        assert active["approved_prd"]["approval_event_id"] == approved.json()["approval_event_id"]
        assert active["open_acceptance"]["task_id"] == task_id
        assert "Zero quantity" in active["open_acceptance"]["criteria"]
        assert send(client, "codex-headless", "other")["thread_context"] == {}
        TaskStore(state / "kanban.json").update(task_id, status="done")
        done = send(client, "claude-headless")["thread_context"]
        assert done["approved_prd"] == active["approved_prd"]
        assert "open_acceptance" not in done
        client.post(f"{API}/prd/publish", headers=HEADERS, json={"markdown": "# Next version"}).raise_for_status()
        assert "approved_prd" not in send(client, "codex-headless")["thread_context"]


def test_resume_pins_prior_goal_and_next_turn_gets_new_goal_and_decision(
    state: Path, provider: tuple[list[str], Callable[..., dict[str, Any]]],
) -> None:
    _, send = provider
    scope = dict(project_id="default", conversation_id="kanban-agent:default", thread_id="cart")
    meta = MainBotThreadMetaStore(state)
    meta.update_thread(**scope, patch={"goal_text": "initial"})
    args = dict(
        state_dir=state, project_root=state.parent, payload={**scope, "context_digest": "external"},
        message="continue", backend="codex-headless", permission_profile="read_only",
        turn_id="question-turn", user_message_id="question-msg",
    )
    run = prepare_durable_webchat_run(**args)
    turns = AgentTurnStore(state)
    turns.mark_running(run.claim)
    turns.request_interaction(
        turn_id=run.turn_id, kind="ask_user", interaction_id="question",
        request={"question": "Include zero quantities?"},
    )
    answer, _ = turns.answer_interaction("question", revision=1, response={"answer": "Yes"})
    meta.update_thread(**scope, patch={"goal_text": "next"})
    resumed = prepare_durable_webchat_run(**args)
    assert resumed.claim.attempt_no == 2
    first = turns.get(run.turn_id)
    assert first["request"]["thread_context"] == {"goal": {"text": "initial", "revision": 1}}
    assert first["context_digest"] != "external"
    turns.settle(resumed.claim, state="completed")
    with TestClient(create_app(state, project_root=state.parent)) as client:
        followup = send(client, "claude-headless")["thread_context"]
        assert followup["goal"] == {"text": "next", "revision": 2}
        assert followup["recent_decisions"] == [{
            "interaction_id": "question", "revision": 1,
            "response_digest": answer["response_digest"],
            "questions": ["Include zero quantities?"], "answers": ["Yes"],
        }]
        assert send(client, "claude-headless", "other")["thread_context"] == {}


def test_prior_decision_revisions_and_unrelated_scopes_do_not_leak(state: Path) -> None:
    scope = dict(project_id="default", conversation_id="kanban-agent:default", thread_id="cart")
    turns = AgentTurnStore(state)
    turns.submit(
        **scope, backend="codex-headless", permission_profile="read_only",
        turn_id="clarify", idempotency_key="clarify",
    )
    meta = MainBotThreadMetaStore(state)
    meta.update_thread(**scope, patch={"goal": {"objective": "Check cart", "_zf_revision": 99}})
    for revision in (1, 2):
        turns.request_interaction(
            turn_id="clarify", kind="ask_user", interaction_id="quantity", revision=revision,
            request={"questions": [{"question": "Minimum?"}, {"question": "Maximum?"}]},
        )
        if revision == 2:
            pending = thread_context_snapshot(state, **scope, task_id="", events=[])
            assert "recent_decisions" not in pending
        turns.answer_interaction("quantity", revision=revision, response={
            "answers": [{"option_id": str(revision)}, {"answer": "100"}],
        })
    current = thread_context_snapshot(state, **scope, task_id="", events=[])
    assert current["goal"]["revision"] == 1
    assert len(current["recent_decisions"]) == 1
    assert current["recent_decisions"][0]["answers"] == ["2", "100"]
    for key in scope:
        assert thread_context_snapshot(state, **{**scope, key: "other"}, task_id="", events=[]) == {}
