"""Main Agent visibility rules at the last boundary before provider dispatch."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

from zf.core.events import ZfEvent
from zf.web.provider_context_bridge import build_cross_provider_context_prelude


def is_main_chat(context: dict[str, Any], task_id: str) -> bool:
    return bool(
        context.get("main_agent")
        and not task_id and not context.get("team_member") and not context.get("worker_report_id")
        and context.get("operation_kind") != "channel_turn"
    )


def newer_than(created_at: str, cutoff: str) -> bool:
    return not cutoff or datetime.fromisoformat(created_at) > datetime.fromisoformat(cutoff)


def visible_history(thread: dict[str, Any]) -> dict[str, Any]:
    """Never fall back to legacy assistant messages when the visible window is empty."""
    boundary = thread.get("main_context")
    if not boundary:
        return thread
    floor = boundary["after_seq"]
    turns = [t for t in thread.get("turns", []) if t["seq"] > floor]
    return dict(thread, turns=turns, messages=[])


def prompt_context(
    context: dict[str, Any], history: dict[str, Any], *, fresh: bool,
) -> dict[str, Any]:
    # The message and bridge already supply user prose. Keep event references for
    # selecting plan inputs. The kernel resolves the original immutable bodies.
    sources = context.get("requirement_source_messages") or []
    latest = sources[-1:] if sources else []
    refs = {t.get("source_event") for t in history.get("turns", []) if t.get("ok") and t.get("source_event")}
    refs.update(row["event_id"] for row in latest if row.get("event_id"))
    projected = dict(context, requirement_source_messages=[
        {"event_id": row["event_id"]} for row in sources if row.get("event_id") in refs
    ])
    boundary = history.get("main_context") or {}
    summary = context.get("conversation_summary") or {}
    if not fresh or (boundary and summary.get("summary_id") != boundary.get("summary_id")):
        projected["conversation_summary"] = {}
    return projected


class TurnPrompt:
    """Defer the final choice of resume vs full history until native admission."""

    def __init__(
        self, thread: dict[str, Any], backend: str, context: dict[str, Any],
        render: Callable[..., str], **options: Any,
    ) -> None:
        self.main = is_main_chat(context, options["task_id"])
        self.history = visible_history(thread) if self.main else thread
        self.backend = backend
        self.context = context
        self.render = render
        self.options = options
        self.bridge: dict[str, Any] = {}
        self.stats: dict[str, Any] = {}

    def build(self, *, fresh: bool, recovery: bool = False) -> str:
        prelude, self.bridge = build_cross_provider_context_prelude(
            self.history, target_backend=self.backend, force_full=fresh,
            active_workdir=self.options["active_workdir"],
        )
        context = prompt_context(self.context, self.history, fresh=fresh) if self.main else self.context
        prompt = self.render(context=context, context_prelude=prelude, **self.options)
        if self.main:
            self.stats = {
                "session": "recovered" if recovery else ("fresh" if fresh else "resumed"),
                "bridge": self.bridge["mode"],
                "turns": self.bridge["turn_count"] - self.bridge.get("omitted_turns", 0),
                "summary_chars": len((context.get("conversation_summary") or {}).get("summary", "")),
                "bridge_chars": len(prelude),
                "prompt_chars": len(prompt),
            }
        return prompt

    @property
    def recovered(self) -> bool:
        return self.stats.get("session") == "recovered"

    def recover(self) -> str:
        return self.build(fresh=True, recovery=True)


def context_diagnostics(turn: Mapping[str, Any], events: Sequence[ZfEvent]) -> dict[str, Any]:
    """Expose only counts and enums from the matching reply, never transcript text."""
    for event in reversed(events):
        p = event.payload
        if event.type != "kanban.agent.reply" or event.actor != "web" or not turn.get("turn_id"):
            continue
        if p.get("thread_key") != turn.get("thread_id") or any(
            p.get(k) != turn.get(k) for k in ("turn_id", "project_id", "conversation_id", "backend")
        ):
            continue
        data = (p.get("telemetry") or {}).get("main_agent_context")
        if not isinstance(data, dict) or data.get("session") not in ("resumed", "fresh", "recovered"):
            return {}
        if data.get("bridge") not in ("none", "handoff", "delta"):
            return {}
        keys = ("turns", "prompt_chars", "summary_chars", "bridge_chars")
        if all(type(data.get(k)) is int and data[k] >= 0 for k in keys):
            return {k: data[k] for k in ("session", "bridge", *keys)}
        return {}
    return {}
