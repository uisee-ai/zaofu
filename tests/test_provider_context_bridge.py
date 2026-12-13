"""Tests for ZaoFu Agent cross-provider seamless context bridge (Codex <-> Claude <-> ACP)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from zf.web.headless_agent import HeadlessMessage, HeadlessTurnResult, KanbanHeadlessAgent
from zf.web.provider_context_bridge import (
    build_cross_provider_context_prelude,
    record_bridged_turn,
)


class _RecordingAdapter:
    def __init__(self, backend_name: str, *, fail_resume_once: bool = False) -> None:
        self.backend = backend_name
        self.prompts: list[str] = []
        self.resumed_ids: list[str] = []
        self._fail_resume_once = fail_resume_once
        self._seq = 0

    def available(self) -> bool:
        return True

    def run_turn(
        self,
        *,
        prompt: str,
        cwd: Path,
        system_prompt: str,
        thread_id: str,
        provider_session_id: str,
        on_session_id=None,
        on_message=None,
        **kwargs: Any,
    ) -> HeadlessTurnResult:
        self.prompts.append(prompt)
        self.resumed_ids.append(provider_session_id)
        if self._fail_resume_once and provider_session_id:
            self._fail_resume_once = False
            return HeadlessTurnResult(
                ok=False,
                backend=self.backend,
                thread_id=thread_id,
                provider_session_id="",
                reply="",
                messages=[],
                usage={},
                status="error",
                error="expired native session",
                fallback_reason="expired native session",
            )
        self._seq += 1
        sid = provider_session_id or f"{self.backend}-sid-{self._seq}"
        if on_session_id:
            on_session_id(sid)
        reply = f"[{self.backend} reply #{self._seq}]"
        return HeadlessTurnResult(
            ok=True,
            backend=self.backend,
            thread_id=thread_id,
            provider_session_id=sid,
            reply=reply,
            messages=[
                HeadlessMessage(type="tool_use", tool="read_file", content="src/db/importer.py"),
                HeadlessMessage(type="text", content=reply),
            ],
            usage={},
            status="ok",
        )


def test_cross_provider_round_trip_handoff_delta_and_fresh_retry_recovery(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    state_dir = repo / ".zf"
    state_dir.mkdir(parents=True)

    codex = _RecordingAdapter("codex-headless")
    claude = _RecordingAdapter("claude-headless")
    dsh = _RecordingAdapter("dsh-headless")

    svc = KanbanHeadlessAgent(
        state_dir=state_dir,
        project_root=repo,
        backends={
            "codex-headless": codex,
            "claude-headless": claude,
            "dsh-headless": dsh,
        },
    )

    # Turn 1 on Codex: no prior history -> zero bridge prelude
    r1 = svc.run_turn(message="Why is DB import slow?", backend="codex-headless", task_id="T17", thread_key="task:T17")
    assert r1.ok is True
    assert "[Cross-Provider Context" not in codex.prompts[0]
    assert "cross_provider_bridge" not in r1.telemetry

    # Turn 2 on Codex (same provider): synced_up_to_seq == 1 -> ZERO extra context injected!
    r2 = svc.run_turn(message="How should we batch it?", backend="codex-headless", task_id="T17", thread_key="task:T17")
    assert r2.ok is True
    assert "[Cross-Provider Context" not in codex.prompts[1]
    assert codex.resumed_ids[1] == r1.provider_session_id

    # Turn 3 switches to Claude Code -> automatically receives Turn #1..#2 Handoff from Codex!
    r3 = svc.run_turn(message="Implement that batching plan.", backend="claude-headless", task_id="T17", thread_key="task:T17")
    assert r3.ok is True
    assert "[Cross-Provider Context Handoff | target=claude-headless | from=codex-headless | turns=1..2]" in claude.prompts[0]
    assert "Why is DB import slow?" in claude.prompts[0]
    assert "[codex-headless reply #2]" in claude.prompts[0]
    assert r3.telemetry["cross_provider_bridge"]["mode"] == "handoff"
    assert r3.telemetry["cross_provider_bridge"]["turn_count"] == 2

    # Turn 4 switches BACK to Codex -> resumes Codex native session + injects ONLY Turn #3 Delta from Claude!
    r4 = svc.run_turn(message="Review Claude's patch.", backend="codex-headless", task_id="T17", thread_key="task:T17")
    assert r4.ok is True
    assert codex.resumed_ids[2] == r1.provider_session_id
    assert "[Cross-Provider Context Delta | target=codex-headless | from=claude-headless | turns=3..3]" in codex.prompts[2]
    assert "Implement that batching plan." in codex.prompts[2]
    assert "[claude-headless reply #1]" in codex.prompts[2]
    assert "Why is DB import slow?" not in codex.prompts[2]  # No redundant replay!
    assert r4.telemetry["cross_provider_bridge"]["mode"] == "delta"

    # Turn 5 switches to a 3rd provider (DSH ACP) -> receives turns 1..4 across both Codex and Claude!
    r5 = svc.run_turn(message="Summarize full history.", backend="dsh-headless", task_id="T17", thread_key="task:T17")
    assert r5.ok is True
    assert "turns=1..4" in dsh.prompts[0]
    assert "claude-headless" in dsh.prompts[0] and "codex-headless" in dsh.prompts[0]

    # Turn 6: simulate Codex native resume failure -> fresh retry MUST inherit full thread history!
    codex._fail_resume_once = True
    r6 = svc.run_turn(message="Final check after native expiry.", backend="codex-headless", task_id="T17", thread_key="task:T17")
    assert r6.ok is True
    assert "[Cross-Provider Context Handoff" in codex.prompts[-1]
    assert "turns=1..5" in codex.prompts[-1]


def test_cross_provider_context_budget_preserves_anchor_and_recent_turns() -> None:
    thread: dict[str, Any] = {"providers": {}, "turns": []}
    for i in range(1, 15):
        record_bridged_turn(
            thread,
            user_message=f"Question {i}: " + ("x" * 900),
            backend="codex-headless",
            reply=f"Answer {i}: " + ("y" * 900),
            ok=True,
        )
    prelude, meta = build_cross_provider_context_prelude(
        thread,
        target_backend="claude-headless",
        max_chars=4000,
    )
    assert meta["injected"] is True
    assert len(prelude) <= 4100
    assert "Turn #1" in prelude  # Anchor goal turn preserved
    assert "Turn #14" in prelude  # Latest turn preserved
    assert meta["omitted_turns"] > 0
