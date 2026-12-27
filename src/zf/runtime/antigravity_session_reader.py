"""Disk session usage reader for Antigravity CLI (`agy`) workers."""

from __future__ import annotations

import json
from pathlib import Path

from zf.runtime.antigravity_session_observer import ANTIGRAVITY_CLI_HOME
from zf.runtime.backend_session_reader import (
    BackendSessionReader,
    UsageReport,
    _window_for_model,
)

# Tail window scanned when reading active Antigravity transcripts.
_TAIL_READ_BYTES = 256 * 1024
_DEFAULT_ANTIGRAVITY_WINDOW = 1_000_000


def _session_id_from_transcript_path(path: Path) -> str:
    """Extract `<conversation_id>` from `.../brain/<id>/.system_generated/logs/transcript.jsonl`."""
    parts = path.parts
    for idx in range(len(parts) - 1, -1, -1):
        if parts[idx] == "brain" and idx + 1 < len(parts):
            candidate = parts[idx + 1].strip()
            if candidate:
                return candidate
    if path.parent.name and path.parent.name not in {"logs", ".system_generated"}:
        return path.parent.name
    return ""


def _resolve_transcript_file(candidate: Path) -> Path | None:
    if candidate.is_file():
        if candidate.name == "transcript.jsonl" or candidate.suffix == ".jsonl":
            return candidate
        return None
    if candidate.is_dir():
        direct = candidate / ".system_generated" / "logs" / "transcript.jsonl"
        if direct.is_file():
            return direct
    return None


class AntigravitySessionReader(BackendSessionReader):
    """Read per-turn token usage from Antigravity CLI `transcript.jsonl`."""

    def __init__(self, cli_home: Path | None = None) -> None:
        self._cli_home = cli_home

    @property
    def cli_home(self) -> Path:
        return self._cli_home or ANTIGRAVITY_CLI_HOME

    def session_path(
        self,
        project_root: str,
        session_id: str,
        *,
        cached_path: Path | None = None,
    ) -> Path | None:
        if cached_path is not None:
            resolved = _resolve_transcript_file(cached_path)
            if resolved is not None:
                return resolved
        sid = str(session_id or "").strip()
        if not sid or "/" in sid or "\\" in sid or ".." in sid:
            return None
        candidate = self.cli_home / "brain" / sid / ".system_generated" / "logs" / "transcript.jsonl"
        return candidate if candidate.is_file() else None

    def read_latest_usage(
        self,
        session_path: Path,
        *,
        fallback_window: int | None = None,
    ) -> UsageReport | None:
        transcript = _resolve_transcript_file(session_path)
        if transcript is None:
            return None
        try:
            size = transcript.stat().st_size
            if size <= 0:
                return None
            with transcript.open("rb") as handle:
                if size > _TAIL_READ_BYTES:
                    handle.seek(max(0, size - _TAIL_READ_BYTES))
                    handle.readline()  # discard partial leading line
                raw_lines = handle.read().splitlines()
        except OSError:
            return None

        session_id = _session_id_from_transcript_path(transcript)
        for raw in reversed(raw_lines):
            if not raw.strip():
                continue
            try:
                entry = json.loads(raw.decode("utf-8", errors="replace"))
            except (ValueError, TypeError):
                continue
            if not isinstance(entry, dict) or entry.get("type") != "PLANNER_RESPONSE":
                continue
            raw_input = entry.get("input_tokens")
            raw_output = entry.get("output_tokens")
            raw_cache = entry.get("cache_read_tokens", 0)
            if not isinstance(raw_input, int) or isinstance(raw_input, bool):
                continue
            if not isinstance(raw_output, int) or isinstance(raw_output, bool):
                continue
            cache_read = (
                raw_cache
                if isinstance(raw_cache, int) and not isinstance(raw_cache, bool) and raw_cache >= 0
                else 0
            )
            fresh_input = max(0, raw_input)
            output_tokens = max(0, raw_output)
            effective_input = fresh_input + cache_read
            if effective_input <= 0 and output_tokens <= 0:
                continue
            model = str(entry.get("model") or "").strip()
            default_win = (
                fallback_window
                if fallback_window and fallback_window > 0
                else _DEFAULT_ANTIGRAVITY_WINDOW
            )
            window = _window_for_model(model, default_win)
            ratio = min(effective_input / window, 10.0) if window > 0 else 0.0
            ts = str(entry.get("created_at") or "").strip()
            step_index = entry.get("step_index")
            source_req = (
                f"agy:{session_id}:step:{step_index}"
                if session_id and step_index is not None
                else ""
            )
            return UsageReport(
                effective_input_tokens=effective_input,
                output_tokens=output_tokens,
                model_context_window=window,
                ratio=ratio,
                timestamp=ts,
                raw={
                    "input_tokens": fresh_input,
                    "output_tokens": output_tokens,
                    "cache_read_input_tokens": cache_read,
                    "cached_input_tokens": cache_read,
                },
                model=model,
                usage_semantics="incremental",
                usage_series_id=session_id,
                provider="antigravity",
                accounting_mode="unknown",
                input_semantics="fresh_only",
                source_request_id=source_req,
                provider_session_id=session_id,
            )
        return None


def antigravity_transcript_mtime_age_s(
    session_id: str,
    *,
    cached_path: Path | None = None,
    cli_home: Path | None = None,
    now_epoch: float | None = None,
) -> float | None:
    """Return age in seconds of the Antigravity transcript file, or None if absent."""
    reader = AntigravitySessionReader(cli_home=cli_home)
    transcript = reader.session_path("", session_id, cached_path=cached_path)
    if transcript is None:
        return None
    try:
        mtime = transcript.stat().st_mtime
    except OSError:
        return None
    if now_epoch is None:
        import time

        now_ts = time.time()
    else:
        now_ts = now_epoch
    return max(0.0, now_ts - mtime)


__all__ = [
    "AntigravitySessionReader",
    "antigravity_transcript_mtime_age_s",
]
