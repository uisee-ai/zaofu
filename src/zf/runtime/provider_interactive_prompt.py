"""Classify provider TUI screens that still require human input."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import re
from typing import Any


_ACTIVE_STATUS = re.compile(
    r"(?m)^\s*[◦•]\s+(?:working|compacting context)\s+\([^\n]*esc to interrupt[^\n]*\)"
)

# Codex resume renders old inline errors alongside later completed turns. This
# boundary only retires that exact historical error, never a login/quota modal.
_CODEX_COMPLETED_FOOTER = re.compile(
    r"(?m)^\s*worked for (?:\d+[hms]\s*)+•\s*\d{1,2}:\d{2}\s*$"
)
_CODEX_REFRESH_ERROR = re.compile(
    r"(?m)^\s*■\s+your\s+access\s+token\s+could\s+not\s+be\s+refreshed\s+because\s+"
    r"you\s+have\s+since\s+logged\s+out\s+or\s+signed\s+in\s+to\s+another\s+account\."
    r"\s+please\s+sign\s+in\s+again\.\s*$"
)

_VALIDATION_WARNING = re.compile(
    r"(?m)^\s*⚠\ufe0f?\s*verification required\s*\n\s*error id:\s*"
    r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}-\d+\s*$"
)

_INTERACTIVE_PROMPT_MARKERS: tuple[tuple[str, str], ...] = (
    ("login_required", "paste code here if prompted"),
    ("login_required", "oauth error:"),
    ("login_required", "please sign in"),
    ("login_required", "session expired"),
    ("login_required", "please log in"),
    ("trust_prompt", "do you trust the files"),
    ("trust_prompt", "do you trust the contents of this project"),
    ("trust_prompt", "yes, i trust this folder"),
)


def provider_interactive_prompt_marker(screen: str, *, backend: str = "") -> str:
    """Return the stable blocker class for a provider screen, if any."""

    text = (screen or "").lower()
    completed_at = max((m.start() for m in _CODEX_COMPLETED_FOOTER.finditer(text)), default=-1)
    if completed_at >= 0:
        text = _CODEX_REFRESH_ERROR.sub("", text[:completed_at]) + text[completed_at:]
    active_at = max((m.start() for m in _ACTIVE_STATUS.finditer(text)), default=-1)
    if active_at >= 0:
        text = text[active_at:]
    if "hit your usage limit" in text:
        return "usage_limit_reached"
    if (
        "approaching rate limits" in text
        and "switch to" in text
        and "keep current model" in text
    ):
        return "quota_model_switch"
    if (
        "contains shell syntax (" in text
        and "cannot be statically analyzed" in text
        and "do you want to proceed?" in text
    ):
        return "permission_confirmation"
    # Codex 0.177 uses the same chevron for its folder chooser and composer.
    # A narrow pane can wrap the question or scroll it above the viewport.
    if (re.search(r"trust\s+this\s+folder\?\s+codex\b", text)
            or re.search(r"(?m)^\s*[›>]?\s*1\.\s*trust\s+and\s+continue\s*$", text)):
        return "trust_prompt"
    if backend:
        from zf.runtime.provider_adapters_extra import tui_spec_for_backend

        for marker, needle in tui_spec_for_backend(backend).blocker_patterns:
            if needle in text:
                return marker
    for marker, needle in _INTERACTIVE_PROMPT_MARKERS:
        if needle in text:
            return marker
    if backend in {"", "antigravity"} and (warning := _VALIDATION_WARNING.search(text)):
        if not re.search(r"esc to (?:cancel|interrupt)|^\s*>[^\S\n]*\S", text[warning.end():], re.M):
            return "validation_required"
    return ""


def live_provider_interactive_prompt_marker(transport: Any, role_name: str) -> str:
    """Observe a live external gate; never substitute this for worker liveness.

    Watchdogs can defer destructive recovery while the existing Pane Probe
    surfaces the external action. Missing/dead panes retain normal recovery.
    """
    from zf.runtime.transport import CompositeTransport, TmuxTransport

    try:
        if not transport.is_alive(role_name):
            return ""
        adapter = transport.for_role(role_name) if isinstance(transport, CompositeTransport) else transport
        # tmux -S 0 captures the visible pane without already answered prompts in scrollback.
        screen = adapter.capture_log(role_name, lines=0 if isinstance(adapter, TmuxTransport) else 40)
    except Exception:
        return ""
    return provider_interactive_prompt_marker(str(screen))


__all__ = ["provider_interactive_prompt_marker", "live_provider_interactive_prompt_marker"]


def idle_prompt(screen: str, code: str) -> bool:
    """A completed error banner above an empty composer is distinct from an approval modal."""
    marker = provider_interactive_prompt_marker(screen, backend="antigravity")
    if marker and not (marker == code == "validation_required"):
        return False
    if re.search(r"esc to (?:cancel|interrupt)|\b(?:allow|deny|confirm|approve)\b", screen, re.I):
        return False
    return bool(re.search(r"(?m)^[ \t]*>[ \t]*\n(?:[─━ \t\n]*\n)?[ \t]*\? for shortcuts\b", screen))


_recheck: ContextVar[tuple[str, str] | None] = ContextVar("provider_recheck", default=None)


@contextmanager
def authorized_recheck(instance: str, screen: str):
    """Bind one kernel continuation to the exact idle screen it just inspected."""
    token = _recheck.set((instance, screen))
    try:
        yield
    finally:
        _recheck.reset(token)


def recheck_blocker(instance: str, screen: str, marker: str) -> str:
    expected = _recheck.get()
    if not expected:
        return marker
    if expected != (instance, screen) or not idle_prompt(screen, "validation_required"):
        return "provider_screen_changed"
    return "" if marker == "validation_required" else marker
