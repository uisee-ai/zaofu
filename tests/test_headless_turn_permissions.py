"""Main Agent permission instructions survive native continuation and fresh retries."""
from pathlib import Path

import pytest

from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent


class CaptureBackend:
    def __init__(self):
        self.calls = []
        self.fail_resume = False
        self.fail_start = False

    def available(self):
        return True

    def run_turn(self, **kwargs):
        self.calls.append(kwargs)
        resumed = bool(kwargs["provider_session_id"])
        ok = not (self.fail_resume if resumed else self.fail_start)
        # Claude CLI uses --session-id on a fresh start, --resume otherwise.
        sid = (kwargs["provider_session_id"] or kwargs["thread_id"]) if ok else ""
        if ok:
            kwargs["on_session_id"](sid)
        return HeadlessTurnResult(
            ok=ok, status="completed" if ok else "failed", backend="claude-headless",
            thread_id=kwargs["thread_id"], provider_session_id=sid, resumed=resumed,
            reply="ok" if ok else "", messages=[], usage={},
        )


@pytest.mark.parametrize("requested,profile,restriction", [
    ("read_only", "read_only", "do not edit files"),
    ("unknown", "read_only", "do not edit files"),
    ("operator", "operator", "do not edit project source files"),
    ("artifact_writer", "artifact_writer", "only the artifact paths"),
    ("project_writer", "project_writer", "only the project documentation"),
    ("workspace_writer", "workspace_writer", "Do not commit, push, merge"),
    ("isolated_writer", "isolated_writer", "only in the current isolated worktree"),
    ("dangerous_full", "dangerous_full", "preserving ZaoFu state ownership"),
])
def test_turn_and_system_apply_same_permission_scope(tmp_path: Path, requested, profile, restriction):
    backend = CaptureBackend()
    agent = KanbanHeadlessAgent(state_dir=tmp_path/"state", project_root=tmp_path,
                                backends={"claude-headless": backend})
    if profile == "isolated_writer":
        (tmp_path / ".git").write_text("gitdir: ../linked-worktree-fixture")
    result = agent.run_turn(backend="claude-headless", message="Inspect", permission_profile=requested)
    assert result.ok, result.error
    call = backend.calls[0]
    assert call["permission_profile"] == result.permission_snapshot["permission_profile"] == profile
    assert f"Active permission profile: {profile}" in call["system_prompt"]
    assert f"active_permission_profile: {profile}" in call["prompt"]
    for text in (call["system_prompt"], call["prompt"]):
        assert restriction in text
        assert "authorizes direct code/file edits" not in text
        if profile in {"project_writer", "artifact_writer"}:
            for path in result.permission_snapshot["write_policy"]["allowed_write_paths"]:
                assert path in text


def test_permission_change_replaces_pinned_instructions_and_retry_keeps_approval(tmp_path: Path):
    backend = CaptureBackend()
    agent = KanbanHeadlessAgent(state_dir=tmp_path/"state", project_root=tmp_path,
                                backends={"claude-headless": backend})

    def turn(message, profile):
        return agent.run_turn(backend="claude-headless", message=message, thread_key="main",
                              permission_profile=profile, context={"turn_id": "durable"})

    first = turn("previous goal", "workspace_writer")
    assert first.ok
    restricted = turn("Inspect", "operator")
    assert restricted.ok and restricted.fallback_reason == "permission_profile_changed"
    assert restricted.thread_id == first.thread_id
    assert restricted.provider_session_id != first.provider_session_id
    assert backend.calls[1]["provider_session_id"] == ""
    assert "previous goal" in backend.calls[1]["prompt"]

    backend.fail_resume = True
    result = turn("Continue", "operator")
    assert result.ok and result.fallback_reason
    assert result.thread_id == first.thread_id
    assert result.provider_session_id not in {first.provider_session_id, restricted.provider_session_id}
    resume, retry = backend.calls[2:]
    assert resume["provider_session_id"] == restricted.provider_session_id
    assert retry["provider_session_id"] == ""
    assert "previous goal" in retry["prompt"]
    assert retry["on_permission_request"] is resume["on_permission_request"]
    for call in (resume, retry):
        assert "active_permission_profile: operator" in call["prompt"]
        assert "do not edit project source files" in call["prompt"]
        assert "do not edit project source files" in call["system_prompt"]


def test_failed_rotation_does_not_relabel_the_previous_provider_session(tmp_path: Path):
    backend = CaptureBackend()
    agent = KanbanHeadlessAgent(state_dir=tmp_path/"state", project_root=tmp_path,
                                backends={"claude-headless": backend})
    first = agent.run_turn(backend="claude-headless", message="write", permission_profile="workspace_writer")
    assert first.ok
    backend.fail_start = True
    assert not agent.run_turn(backend="claude-headless", message="read", permission_profile="read_only").ok
    backend.fail_start = False
    result = agent.run_turn(backend="claude-headless", message="try again", permission_profile="read_only")
    assert result.ok
    assert backend.calls[-1]["provider_session_id"] == ""
    assert result.provider_session_id != first.provider_session_id
