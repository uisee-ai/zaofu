"""Session-jsonl tailer — emit agent.* events from claude's local files.

Every interactive Claude CLI session writes its message stream to
``~/.claude/projects/<escaped-cwd>/<session-uuid>.jsonl`` — the same
shape that ``claude --output-format stream-json`` emits over stdout.
This tailer subscribes to those files and converts new lines into
ZfEvents, giving a tmux-hosted orchestrator / worker the same agent-
level telemetry as the stream-json transport used to provide, without
touching Anthropic's headless rate-limit quota.

Scope of Phase 2: Claude only. CodexSessionTailer is Phase 3.

Events emitted (actor = instance_id, resolved up-front via registry):
  - assistant / thinking   → agent.thinking
  - assistant / tool_use   → agent.tool.use
  - assistant / text       → agent.text
  - user     / tool_result → agent.tool.result
  - Codex task_complete    → provider.turn.closed

Messages we skip (CLI-internal bookkeeping):
  permission-mode, file-history-snapshot, attachment, last-prompt,
  system, ai-title, queue-operation, summary
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.runtime.ledger_slimming import DEFAULT_TAILER_INLINE_MAX_CHARS, head_tail_text


_POLL_INTERVAL_S = 0.5
_TAILER_MAX_CHARS = DEFAULT_TAILER_INLINE_MAX_CHARS


def _tailer_preview(value: object) -> str:
    if isinstance(value, str):
        return head_tail_text(value, max_chars=_TAILER_MAX_CHARS)
    try:
        serialized = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        serialized = str(value)
    return head_tail_text(serialized, max_chars=_TAILER_MAX_CHARS)
_SKIP_TYPES = {
    "permission-mode",
    "file-history-snapshot",
    "attachment",
    "last-prompt",
    "system",
    "ai-title",
    "queue-operation",
    "summary",
}


class _BaseSessionTailer:
    """Shared tail loop for claude / codex session JSONL files.

    Subclasses override ``_emit_from_line`` to parse their backend-
    specific schema. File discovery, EOF tracking, partial-line
    handling, and thread lifecycle are common.
    """

    def __init__(self, event_log: EventLog) -> None:
        self._event_log = event_log
        self._threads: dict[tuple[str, str], threading.Thread] = {}
        self._stopping = threading.Event()

    def tail(
        self,
        instance_id: str,
        session_path: Path,
        *,
        replay_existing: bool = False,
    ) -> None:
        """Start tailing session_path for the given role instance.

        If already tailing this exact path, no-op. If the file doesn't exist
        yet the thread waits (Claude writes the file only on first turn).
        Newly observed Codex rollouts may set ``replay_existing`` so a fast
        first turn cannot write ``task_complete`` before the observer attaches.
        """
        key = (instance_id, str(session_path))
        if key in self._threads:
            return
        initial_offset = 0
        if session_path.exists() and not replay_existing:
            try:
                initial_offset = session_path.stat().st_size
            except OSError:
                initial_offset = 0
        t = threading.Thread(
            target=self._tail_loop,
            args=(instance_id, session_path, initial_offset),
            name=f"SessionTailer-{instance_id}",
            daemon=True,
        )
        self._threads[key] = t
        t.start()

    def stop(self) -> None:
        self._stopping.set()
        for t in self._threads.values():
            t.join(timeout=1.0)

    def _tail_loop(
        self,
        instance_id: str,
        session_path: Path,
        initial_offset: int,
    ) -> None:
        """Main tail loop: open file when available, track offset, emit."""
        # If the file already exists when tail() is called, begin at EOF so
        # restart doesn't double-emit history. If it is created immediately
        # after tail() returns, start at 0; computing this inside the thread is
        # racy and can skip the first fresh line.
        offset = initial_offset
        while not self._stopping.is_set():
            try:
                if session_path.exists():
                    offset = self._drain(instance_id, session_path, offset)
            except Exception:
                # Never abort the tailer on a single-line parse error;
                # best-effort telemetry is the whole point.
                pass
            if self._stopping.wait(_POLL_INTERVAL_S):
                return

    def _drain(
        self, instance_id: str, path: Path, offset: int,
    ) -> int:
        """Read any new bytes since offset; emit events; return new offset."""
        try:
            size = path.stat().st_size
        except OSError:
            return offset
        if size < offset:
            # File was truncated / rotated; reset and skip current content.
            return size
        if size == offset:
            return offset
        try:
            with path.open("rb") as f:
                f.seek(offset)
                data = f.read(size - offset)
        except OSError:
            return offset
        # Process complete lines only; keep any trailing partial line
        # by pushing offset back to the start of it.
        lines = data.splitlines(keepends=True)
        consumed = 0
        for line in lines:
            if not line.endswith(b"\n"):
                # Partial trailing line — leave its bytes for the next poll.
                break
            consumed += len(line)
            try:
                decoded = line.rstrip(b"\r\n").decode("utf-8")
            except UnicodeDecodeError:
                decoded = line.rstrip(b"\r\n").decode("utf-8", errors="replace")
            self._emit_from_line(instance_id, decoded.strip())
        return offset + consumed

    def _emit_from_line(self, instance_id: str, raw: str) -> None:
        raise NotImplementedError

    def _append(self, event_type: str, actor: str, payload: dict) -> None:
        try:
            self._event_log.append(ZfEvent(
                type=event_type,
                actor=actor,
                payload=payload,
            ))
        except Exception:
            # Tailer events are telemetry; swallowing preserves main loop.
            pass


class ClaudeSessionTailer(_BaseSessionTailer):
    """Tail Claude Code session JSONL and emit agent.* events."""

    def _emit_from_line(self, instance_id: str, raw: str) -> None:
        if not raw:
            return
        try:
            m = json.loads(raw)
        except json.JSONDecodeError:
            return
        mtype = m.get("type")
        if mtype in _SKIP_TYPES or mtype is None:
            return

        msg = m.get("message")
        if not isinstance(msg, dict):
            return
        content = msg.get("content")
        if not isinstance(content, list):
            return

        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "thinking":
                text = block.get("thinking", "") or ""
                if text.strip():
                    self._append(
                        "agent.thinking", instance_id,
                        {"text": _tailer_preview(text)},
                    )
            elif btype == "text":
                text = block.get("text", "") or ""
                if text.strip():
                    self._append(
                        "agent.text", instance_id,
                        {"text": _tailer_preview(text),
                         "stop_reason": msg.get("stop_reason", "")},
                    )
            elif btype == "tool_use":
                self._append(
                    "agent.tool.use", instance_id,
                    {
                        "tool": block.get("name", ""),
                        "tool_use_id": block.get("id", ""),
                        "input": _truncate(block.get("input", {}), _TAILER_MAX_CHARS),
                    },
                )
            elif btype == "tool_result":
                self._append(
                    "agent.tool.result", instance_id,
                    {
                        "tool_use_id": block.get("tool_use_id", ""),
                        "is_error": bool(block.get("is_error", False)),
                        "content": _tailer_preview(block.get("content", "")),
                    },
                )


class CodexSessionTailer(_BaseSessionTailer):
    """Tail Codex rollout JSONL and emit agent.* events.

    Codex wraps its messages in ``response_item`` objects with a
    nested ``payload`` block whose ``type`` distinguishes the kind:

        payload.type == "reasoning"             → agent.thinking
        payload.type == "function_call"         → agent.tool.use
        payload.type == "function_call_output"  → agent.tool.result
        payload.type == "message" + role=assistant → agent.text

    User messages and non-terminal event_msg entries (token_count /
    task_started / turn_context) are CLI bookkeeping and get skipped.
    ``task_complete`` and ``turn_aborted`` close the provider turn even when
    Codex omits its Stop hook. Both project ``provider.turn.closed``; an
    interruption is cancelled, never successful task completion. Cost
    telemetry is handled by CodexSessionReader.
    """

    def _emit_from_line(self, instance_id: str, raw: str) -> None:
        if not raw:
            return
        try:
            m = json.loads(raw)
        except json.JSONDecodeError:
            return
        payload = m.get("payload")
        if not isinstance(payload, dict):
            return
        if m.get("type") == "event_msg":
            provider_event = str(payload.get("type") or "")
            if provider_event not in {"task_complete", "turn_complete", "turn_aborted"}:
                return
            turn_id = str(payload.get("turn_id") or "").strip()
            if not turn_id:
                return
            error_fields = {}
            if payload.get("error"):
                from zf.runtime.provider_stop import classify_provider_stop

                reason = classify_provider_stop({"error": payload["error"]})
                error_fields = {
                    "provider_status": "failed",
                    "provider_stop_reason": (
                        "transport_error" if reason == "completed_without_terminal_event" else reason
                    ),
                }
            self._append(
                "provider.turn.closed",
                instance_id,
                {
                    "schema_version": "provider.turn.closed.v1",
                    "backend": "codex",
                    "provider_event": provider_event,
                    "provider_status": (
                        "cancelled" if provider_event == "turn_aborted" else "completed"
                    ),
                    "turn_id": turn_id,
                    "completed_at": payload.get("completed_at"),
                    "duration_ms": payload.get("duration_ms"),
                    **error_fields,
                },
            )
            return
        if m.get("type") != "response_item":
            return  # skip session_meta / turn_context / ...
        ptype = payload.get("type")

        if ptype == "reasoning":
            # Codex puts reasoning text under summary[].text in some
            # versions and under content[].text in others.
            text = ""
            for candidate_key in ("summary", "content"):
                chunks = payload.get(candidate_key)
                if isinstance(chunks, list):
                    for c in chunks:
                        if isinstance(c, dict):
                            text += c.get("text", "") or c.get("reasoning", "") or ""
            if text.strip():
                self._append(
                    "agent.thinking", instance_id,
                    {"text": _tailer_preview(text)},
                )
        elif ptype == "function_call":
            self._append(
                "agent.tool.use", instance_id,
                {
                    "tool": payload.get("name", ""),
                    "tool_use_id": payload.get("call_id", ""),
                    "input": _truncate(payload.get("arguments", ""), _TAILER_MAX_CHARS),
                },
            )
        elif ptype == "function_call_output":
            output = payload.get("output", "")
            if isinstance(output, dict):
                is_err = bool(output.get("is_error") or output.get("error"))
                content = output.get("content") or output.get("text") or ""
            else:
                is_err = False
                content = output
            self._append(
                "agent.tool.result", instance_id,
                {
                    "tool_use_id": payload.get("call_id", ""),
                    "is_error": is_err,
                    "content": _tailer_preview(content),
                },
            )
        elif ptype == "message":
            # Assistant text only; skip user / developer / system
            role = payload.get("role", "")
            if role != "assistant":
                return
            text = ""
            content = payload.get("content")
            if isinstance(content, list):
                for c in content:
                    if isinstance(c, dict):
                        text += c.get("text", "") or c.get("output_text", "") or ""
            if text.strip():
                self._append(
                    "agent.text", instance_id,
                    {"text": _tailer_preview(text), "stop_reason": ""},
                )


def attach_codex_session_tailer(
    tailer: CodexSessionTailer | None,
    instance_id: str,
    session_path: Path | None,
    *,
    replay_existing: bool,
) -> None:
    if tailer is None or session_path is None:
        return
    tailer.tail(
        instance_id,
        session_path,
        replay_existing=replay_existing,
    )


def _truncate(obj: object, limit: int) -> str:
    s = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    return s[:limit]


def claude_session_path(project_root: str, session_uuid: str) -> Path:
    """Compute ~/.claude/projects/<escaped-cwd>/<session_uuid>.jsonl.

    Claude escapes the project_root path by replacing '/' and '.' with '-'
    and prepending '-'. Keep every Claude session consumer on this helper so
    hidden runtime directories such as ``.zf`` resolve to the file Claude
    actually writes.
    """
    escaped = "-" + project_root.lstrip("/").replace("/", "-").replace(".", "-")
    return Path.home() / ".claude" / "projects" / escaped / f"{session_uuid}.jsonl"


def codex_session_path(session_uuid: str) -> Path | None:
    """Find the codex rollout JSONL for the given uuid, or None.

    Codex writes to ``~/.codex/sessions/<Y>/<M>/<D>/rollout-<ISO>-<uuid>.jsonl``
    and the date folder is whichever day the session was spawned. We
    glob all dates and pick the newest file containing the uuid —
    matches how CodexSessionReader.session_path does lookup.
    """
    import glob as _glob
    pattern = str(Path.home() / ".codex" / "sessions" / "*" / "*" / "*"
                  / f"rollout-*-{session_uuid}.jsonl")
    matches = sorted(_glob.glob(pattern))
    if not matches:
        return None
    return Path(matches[-1])
