"""Pre-run context-slice builder and immutable sidecar binder for `zf workflow run`.

Supports injecting bounded, redacted context before a workflow starts via:
- `--context-file <path>`: JSON, Markdown, log, or plain-text failure/evidence file.
- `--context-from-events <run_id>`: structured failure/evidence slice extracted
  deterministically from `events.jsonl` for a prior workflow run or task.

Persisted atomically as a `workflow-context-slice.v1` immutable sidecar so workers
receive prior failure context on turn 1 without spending tokens re-reproducing it.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from zf.core.config.schema import ZfConfig
from zf.core.events.factory import event_log_from_project
from zf.core.events.model import ZfEvent
from zf.core.security.redaction import redact_obj, redact_text
from zf.runtime.call_result_envelope import write_immutable_json_sidecar


CONTEXT_SLICE_SCHEMA_VERSION = "workflow-context-slice.v1"
_MAX_FILE_BYTES = 65_536
_MAX_EXCERPT_CHARS = 2_000
_MAX_EVENT_ROWS = 25
_MAX_FAILURE_REASONS = 10
_MAX_EVIDENCE_REFS = 20

_SENSITIVE_FILENAMES = frozenset({".env", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"})
_SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx")

_PRIORITY_EVENT_TOKENS = (
    "failed",
    "blocked",
    "rejected",
    "escalate",
    "attention",
    "rework",
    "error",
    "denied",
    "timeout",
    "lost",
    "capped",
)


class WorkflowContextSliceError(ValueError):
    """Raised when a requested pre-run context slice cannot be loaded safely."""


@dataclass(frozen=True)
class PreparedContextSlice:
    """In-memory validated & redacted context slice ready for preview or persistence."""

    payload: dict[str, Any]
    summary_text: str
    excerpt_text: str
    byte_count: int
    truncated: bool

    def preview_metadata(self, *, sidecar_ref: dict[str, Any] | None = None) -> dict[str, Any]:
        sources = self.payload.get("sources") or []
        events_slice = self.payload.get("events_slice") or {}
        out: dict[str, Any] = {
            "schema_version": CONTEXT_SLICE_SCHEMA_VERSION,
            "sources": list(sources),
            "byte_count": self.byte_count,
            "truncated": self.truncated,
            "summary": self.summary_text,
        }
        if events_slice:
            out["from_run_id"] = events_slice.get("run_id", "")
            out["matched_event_count"] = events_slice.get("matched_event_count", 0)
            out["included_event_count"] = len(events_slice.get("events") or [])
            if events_slice.get("failure_reasons"):
                out["failure_reasons"] = list(events_slice["failure_reasons"])
        if sidecar_ref is not None:
            out["ref"] = sidecar_ref["ref"]
            out["sha256"] = sidecar_ref["sha256"]
        return out


def _assert_safe_context_file(path: Path) -> None:
    name = path.name
    if name in _SENSITIVE_FILENAMES or name.startswith(".env."):
        raise WorkflowContextSliceError(f"refusing to inject sensitive file as context: {name}")
    if any(name.lower().endswith(suffix) for suffix in _SENSITIVE_SUFFIXES):
        raise WorkflowContextSliceError(f"refusing to inject key/certificate file as context: {name}")


def _load_context_file_slice(raw_path: str, *, project_root: Path) -> tuple[dict[str, Any], bool]:
    spec = Path(str(raw_path or "").strip())
    resolved = spec.resolve() if spec.is_absolute() else (project_root / spec).resolve()
    if not resolved.exists() or not resolved.is_file():
        raise WorkflowContextSliceError(f"--context-file not found: {raw_path}")
    _assert_safe_context_file(resolved)
    try:
        raw_bytes = resolved.read_bytes()
    except OSError as exc:
        raise WorkflowContextSliceError(f"failed to read --context-file {raw_path}: {exc}") from exc

    truncated = len(raw_bytes) > _MAX_FILE_BYTES
    bounded_bytes = raw_bytes[:_MAX_FILE_BYTES]
    try:
        decoded = bounded_bytes.decode("utf-8", errors="replace")
    except Exception as exc:  # pragma: no cover - replace never raises
        raise WorkflowContextSliceError(f"failed to decode --context-file {raw_path}: {exc}") from exc

    root = project_root.resolve()
    try:
        display_ref = resolved.relative_to(root).as_posix()
        in_project = True
    except ValueError:
        display_ref = resolved.name
        in_project = False

    parsed_json: Any = None
    content_kind = "text"
    if not truncated and resolved.suffix.lower() == ".json":
        try:
            parsed_json = redact_obj(json.loads(decoded))
            content_kind = "json"
        except ValueError:
            parsed_json = None

    redacted_text = redact_text(decoded)
    section: dict[str, Any] = {
        "source_ref": display_ref,
        "in_project": in_project,
        "content_kind": content_kind,
        "byte_count": len(raw_bytes),
        "truncated": truncated,
    }
    if parsed_json is not None:
        section["json"] = parsed_json
    else:
        section["text"] = redacted_text
    return section, truncated


def _event_matches_identifier(event: ZfEvent, target_id: str) -> bool:
    needle = target_id.strip()
    if not needle:
        return False
    needle_lower = needle.lower()
    payload = event.payload if isinstance(event.payload, dict) else {}
    for candidate in (
        event.correlation_id,
        event.task_id,
        payload.get("workflow_run_id"),
        payload.get("run_id"),
        payload.get("request_id"),
        payload.get("task_id"),
        payload.get("pdd_id"),
    ):
        text = str(candidate or "").strip()
        if not text:
            continue
        if text == needle or text.lower() == needle_lower or text.lower().startswith(f"{needle_lower}-"):
            return True
    return False


def _is_priority_event(event: ZfEvent) -> bool:
    etype = str(event.type or "").lower()
    if any(tok in etype for tok in _PRIORITY_EVENT_TOKENS):
        return True
    payload = event.payload if isinstance(event.payload, dict) else {}
    status = str(payload.get("status") or payload.get("verdict") or "").lower()
    if status in {"failed", "blocked", "rejected", "error", "denied"}:
        return True
    return bool(payload.get("error") or payload.get("failing_command") or payload.get("findings"))


def _compact_event_row(event: ZfEvent) -> dict[str, Any]:
    payload = event.payload if isinstance(event.payload, dict) else {}
    row: dict[str, Any] = {
        "event_id": event.id,
        "type": event.type,
        "actor": event.actor,
        "ts": event.ts,
    }
    if event.task_id:
        row["task_id"] = event.task_id
    for key in (
        "stage_id",
        "status",
        "verdict",
        "reason",
        "primary_failure_reason",
        "diagnostic_summary",
        "summary",
        "error",
        "failing_command",
        "exit_code",
        "failure_class",
    ):
        val = payload.get(key)
        if val not in (None, "", [], {}):
            row[key] = redact_obj(val)
    findings = payload.get("findings")
    if isinstance(findings, list) and findings:
        row["findings"] = redact_obj(findings[:5])
    return row


def _collect_event_evidence_refs(events: list[ZfEvent]) -> list[str]:
    refs: list[str] = []
    seen: set[str] = set()
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        for key in ("diff_ref", "candidate_ref", "receipt_ref", "result_ref", "snapshot_ref", "log_ref"):
            val = payload.get(key)
            if isinstance(val, dict):
                val = val.get("ref")
            if isinstance(val, str) and val.strip() and val not in seen:
                seen.add(val)
                refs.append(redact_text(val.strip()))
        for key in ("evidence_refs", "artifact_refs", "changed_files"):
            vals = payload.get(key)
            if isinstance(vals, list):
                for item in vals:
                    if isinstance(item, str) and item.strip() and item not in seen:
                        seen.add(item)
                        refs.append(redact_text(item.strip()))
        if len(refs) >= _MAX_EVIDENCE_REFS:
            break
    return refs[:_MAX_EVIDENCE_REFS]


def _load_events_context_slice(
    run_id: str,
    *,
    state_dir: Path,
    config: ZfConfig | None = None,
) -> tuple[dict[str, Any], bool]:
    cleaned = str(run_id or "").strip()
    if not cleaned:
        raise WorkflowContextSliceError("--context-from-events requires a non-empty run or task id")
    events_path = state_dir / "events.jsonl"
    if not events_path.exists():
        raise WorkflowContextSliceError(
            f"--context-from-events cannot read events ledger (not initialized): {events_path}"
        )
    log = event_log_from_project(state_dir, config=config)
    try:
        all_events = log.read_all()
    finally:
        log.close()

    matched = [ev for ev in all_events if _event_matches_identifier(ev, cleaned)]
    if not matched:
        raise WorkflowContextSliceError(
            f"--context-from-events found no events matching {cleaned!r}"
        )

    priority = [ev for ev in matched if _is_priority_event(ev)]
    selected = priority[-_MAX_EVENT_ROWS:] if priority else matched[-min(10, _MAX_EVENT_ROWS):]
    truncated = len(priority) > _MAX_EVENT_ROWS or (not priority and len(matched) > len(selected))

    reasons: list[str] = []
    seen_reasons: set[str] = set()
    for ev in reversed(selected):
        p = ev.payload if isinstance(ev.payload, dict) else {}
        for key in ("primary_failure_reason", "reason", "diagnostic_summary", "error", "summary"):
            val = p.get(key)
            if isinstance(val, str) and val.strip():
                text = redact_text(val.strip())[:240]
                if text not in seen_reasons:
                    seen_reasons.add(text)
                    reasons.append(text)
                break
        if len(reasons) >= _MAX_FAILURE_REASONS:
            break
    reasons.reverse()

    section: dict[str, Any] = {
        "run_id": cleaned,
        "matched_event_count": len(matched),
        "priority_event_count": len(priority),
        "truncated": truncated,
        "failure_reasons": reasons,
        "evidence_refs": _collect_event_evidence_refs(selected),
        "events": [_compact_event_row(ev) for ev in selected],
    }
    return section, truncated


def prepare_workflow_context_slice(
    *,
    project_root: Path,
    state_dir: Path,
    config: ZfConfig | None = None,
    context_file: str = "",
    context_from_events: str = "",
) -> PreparedContextSlice | None:
    """Build a bounded, redacted pre-run context slice from CLI inputs."""
    file_arg = str(context_file or "").strip()
    events_arg = str(context_from_events or "").strip()
    if not file_arg and not events_arg:
        return None

    sources: list[str] = []
    payload: dict[str, Any] = {
        "schema_version": CONTEXT_SLICE_SCHEMA_VERSION,
        "sources": sources,
    }
    truncated = False
    summary_parts: list[str] = []
    excerpt_parts: list[str] = []

    if file_arg:
        file_section, file_trunc = _load_context_file_slice(file_arg, project_root=project_root)
        sources.append(f"file:{file_section['source_ref']}")
        payload["file_slice"] = file_section
        truncated = truncated or file_trunc
        summary_parts.append(
            f"file {file_section['source_ref']} ({file_section['byte_count']}B"
            + (", truncated" if file_trunc else "")
            + ")"
        )
        if "text" in file_section:
            excerpt_parts.append(f"[context-file: {file_section['source_ref']}]\n{file_section['text'][:1200]}")
        elif "json" in file_section:
            serialized = json.dumps(file_section["json"], ensure_ascii=False)[:1200]
            excerpt_parts.append(f"[context-file: {file_section['source_ref']}]\n{serialized}")

    if events_arg:
        events_section, events_trunc = _load_events_context_slice(
            events_arg,
            state_dir=state_dir,
            config=config,
        )
        sources.append(f"events:{events_section['run_id']}")
        payload["events_slice"] = events_section
        truncated = truncated or events_trunc
        reasons = events_section.get("failure_reasons") or []
        summary_parts.append(
            f"events from {events_section['run_id']} ({len(events_section['events'])}/"
            f"{events_section['matched_event_count']} events"
            + (f", {len(reasons)} failure reason(s)" if reasons else "")
            + ")"
        )
        lines = [f"[context-from-events: {events_section['run_id']}]"]
        for reason in reasons[:5]:
            lines.append(f"- {reason}")
        if events_section.get("evidence_refs"):
            lines.append("evidence_refs: " + ", ".join(events_section["evidence_refs"][:6]))
        excerpt_parts.append("\n".join(lines))

    encoded_bytes = len(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    summary_text = "; ".join(summary_parts)
    excerpt_text = "\n\n".join(excerpt_parts)[:_MAX_EXCERPT_CHARS]
    return PreparedContextSlice(
        payload=payload,
        summary_text=summary_text,
        excerpt_text=excerpt_text,
        byte_count=encoded_bytes,
        truncated=truncated,
    )


def persist_workflow_context_slice(
    state_dir: Path,
    prepared: PreparedContextSlice,
) -> dict[str, Any]:
    """Atomically write the prepared context slice as an immutable sidecar."""
    return write_immutable_json_sidecar(
        state_dir,
        prepared.payload,
        root="workflow/context-slices",
        kind="workflow_context_slice",
        schema_version=CONTEXT_SLICE_SCHEMA_VERSION,
        created_by="workflow-run-cli",
    )


__all__ = [
    "CONTEXT_SLICE_SCHEMA_VERSION",
    "PreparedContextSlice",
    "WorkflowContextSliceError",
    "persist_workflow_context_slice",
    "prepare_workflow_context_slice",
]
