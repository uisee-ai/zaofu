"""Dispatch invariants for Main Agent only."""

from pathlib import Path

import pytest

from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.main_agent_history import is_main_chat, visible_history


@pytest.mark.parametrize("backend", ["codex-headless", "antigravity-headless"])
@pytest.mark.parametrize("case", ["lost", "unknown", "cancelled", "settled", "fresh_failed"])
def test_resume_before_submission_never_resubmits(tmp_path: Path, backend: str, case: str) -> None:
    attempts = []

    class Adapter:
        def available(self):
            return True

        def run_turn(self, *, prompt, provider_session_id, thread_id, on_session_id, **kwargs):
            attempts.append(prompt)
            if provider_session_id:
                assert "Decision-A" not in prompt
                if case in {"lost", "fresh_failed"}:
                    attempts[-1] = kwargs["on_fresh_prompt"]()
                if case != "lost":
                    return HeadlessTurnResult(
                        backend=backend, thread_id=thread_id, ok=False, provider_session_id="",
                        status="cancelled" if case == "cancelled" else "failed",
                        messages=[], usage={}, reply="", telemetry={
                            "input_delivery": case if case in {"unknown", "settled"} else "not_sent",
                        },
                    )
            sid = f"native-{len(attempts)}"
            on_session_id(sid)
            return HeadlessTurnResult(
                backend=backend, thread_id=thread_id, ok=True, provider_session_id=sid,
                status="completed", messages=[], usage={}, reply="Decision-A",
            )

    agent = KanbanHeadlessAgent(state_dir=tmp_path / "runtime", project_root=tmp_path, backends={backend: Adapter()})
    options = dict(backend=backend, thread_key="cart", context={"main_agent": True})
    assert agent.run_turn(message="Decide.", **options).ok
    result = agent.run_turn(message="Recall.", **options)
    assert len(attempts) == 2
    assert result.ok == (case == "lost")
    if case == "lost":
        assert attempts[1].count("Decision-A") == attempts[1].count("Recall.") == 1
        assert result.telemetry["main_agent_context"]["session"] == "recovered"


def test_scope_and_legacy_fallback() -> None:
    assert not is_main_chat({"main_agent": True}, "task")
    for context in ({"team_member": True}, {"worker_report_id": "report"}, {"operation_kind": "channel_turn"}):
        assert not is_main_chat({"main_agent": True, **context}, "")
    assert not is_main_chat({"workflow_context": {"step": 1}}, "")
    legacy = {"messages": ["old"], "main_context": {"after_seq": 0}}
    assert visible_history(legacy)["messages"] == []
    assert legacy["messages"] == ["old"]
