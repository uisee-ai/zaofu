"""Fast deterministic incident triage from verified RunManager diagnostic evidence.

Instead of blindly spawning a full nested E2E cluster (``tests.e2e.run_mixed``)
for every ``incident-reproduction`` request, this module hydrates and verifies
the bound read-only source evidence (sidecar digests and active/archived ledger
events), classifies only explicitly structured known failure classes, preserves
unknown causes with an explicit diagnosis owner, and emits standard autoresearch
loop artifacts in sub-second wall-clock time without mutating source state.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from zf.autoresearch.loop_types import LoopConfig, ReflectionResult
from zf.core.events.log import EventLog
from zf.core.state.atomic_io import atomic_write_text
from zf.runtime.sidecar_refs import SidecarRefError, hydrate_sidecar_ref

TRIAGE_SCHEMA_VERSION = "autoresearch-incident-triage.v1"

# Explicit, structured runtime failure classes mapped to narrow candidate scopes.
# Free-text keyword heuristics are intentionally excluded; unrecognized classes
# remain status="unknown" with an explicit Agent/RunManager diagnosis owner.
_STRUCTURED_FAILURE_ROUTES: dict[str, dict[str, Any]] = {
    "worktree_bootstrap_failed": {
        "classification": "structured_runtime_fault",
        "diagnosis_owner": "self_repair_candidate",
        "recommended_scope": [
            "src/zf/runtime/worktree_env.py",
            "src/zf/runtime/workdirs.py",
        ],
        "recommended_action": "propose_bounded_self_repair",
    },
    "worktree_add_failed": {
        "classification": "structured_runtime_fault",
        "diagnosis_owner": "self_repair_candidate",
        "recommended_scope": [
            "src/zf/runtime/workdirs.py",
            "src/zf/runtime/self_repair_runner.py",
        ],
        "recommended_action": "propose_bounded_self_repair",
    },
    "writer_continuation_blocked": {
        "classification": "structured_runtime_fault",
        "diagnosis_owner": "self_repair_candidate",
        "recommended_scope": [
            "src/zf/runtime/writer_failure_continuation.py",
            "src/zf/runtime/durable_call_fanout.py",
        ],
        "recommended_action": "propose_bounded_self_repair",
    },
    "workflow_budget_exceeded": {
        "classification": "budget_guard_trip",
        "diagnosis_owner": "run_manager_or_operator",
        "recommended_scope": [],
        "recommended_action": "review_run_budget_or_rework_loop",
    },
    "no_progress_breaker": {
        "classification": "recovery_circuit_breaker",
        "diagnosis_owner": "run_manager_agent",
        "recommended_scope": [],
        "recommended_action": "agent_semantic_triage_before_resume",
    },
    "hook_loop_breaker": {
        "classification": "recovery_circuit_breaker",
        "diagnosis_owner": "run_manager_agent",
        "recommended_scope": [],
        "recommended_action": "agent_semantic_triage_before_resume",
    },
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_seed_context(seed_text: str) -> dict[str, Any]:
    raw = str(seed_text or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _read_source_events_by_id(
    state_dir: Path,
    event_ids: list[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Query active and archived JSONL event ledgers read-only by exact ID."""
    wanted = [str(item).strip() for item in event_ids if str(item).strip()]
    if not wanted:
        return [], []
    wanted_set = set(wanted)
    found: dict[str, dict[str, Any]] = {}
    candidate_logs: list[Path] = []
    active = state_dir / "events.jsonl"
    if active.is_file():
        candidate_logs.append(active)
    archive_dir = state_dir / "events"
    if archive_dir.is_dir():
        candidate_logs.extend(sorted(archive_dir.glob("*.jsonl")))
    for log_path in candidate_logs:
        log = EventLog(log_path)
        try:
            for event in log.read_all():
                if event.id in wanted_set and event.id not in found:
                    found[event.id] = {
                        "id": event.id,
                        "ts": event.ts,
                        "type": event.type,
                        "actor": event.actor,
                        "origin": event.origin,
                        "task_id": event.task_id,
                        "payload": event.payload if isinstance(event.payload, dict) else {},
                    }
        finally:
            log.close()
        if len(found) == len(wanted_set):
            break
    ordered = [found[eid] for eid in wanted if eid in found]
    missing = [eid for eid in wanted if eid not in found]
    return ordered, missing


def _structured_failure_class(
    seed: dict[str, Any],
    hydrated_context: dict[str, Any],
    events: list[dict[str, Any]],
) -> str:
    candidates: list[str] = [
        str(seed.get("failure_class") or "").strip(),
        str(hydrated_context.get("failure_class") or "").strip(),
    ]
    for event in events:
        payload = event.get("payload") or {}
        if isinstance(payload, dict):
            candidates.append(str(payload.get("failure_class") or "").strip())
            if event.get("type") == "workflow.budget.exceeded":
                candidates.append("workflow_budget_exceeded")
    for candidate in candidates:
        if candidate and candidate in _STRUCTURED_FAILURE_ROUTES:
            return candidate
    for candidate in candidates:
        if candidate:
            return candidate
    return ""


def _render_triage_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Autoresearch Fast Incident Triage Report",
        "",
        f"- **Schema**: `{report['schema_version']}`",
        f"- **Run ID**: `{report['run_id']}`",
        f"- **Diagnostic Request ID**: `{report.get('diagnostic_request_id') or '(none)'}`",
        f"- **Status**: `{report['status']}`",
        f"- **Classification**: `{report['classification']}`",
        f"- **Failure Class**: `{report.get('failure_class') or 'unknown'}`",
        f"- **Diagnosis Owner**: `{report['diagnosis_owner']}`",
        f"- **Recommended Action**: `{report['recommended_action']}`",
        f"- **Elapsed Seconds**: `{report['elapsed_seconds']}`",
        "",
        "## Verified Evidence",
        "",
        f"- Source state dir (read-only): `{report['source_state_dir']}`",
        f"- Verified sidecars: `{', '.join(report['verified_sidecars']) or '(none)'}`",
        f"- Matched source events: `{len(report['matched_events'])}`",
    ]
    if report["missing_evidence"]:
        lines.extend(["", "## Missing or Unverified Evidence", ""])
        for item in report["missing_evidence"]:
            lines.append(f"- {item}")
    if report["recommended_scope"]:
        lines.extend(["", "## Recommended Repair Scope", ""])
        for path in report["recommended_scope"]:
            lines.append(f"- `{path}`")
    if report["matched_events"]:
        lines.extend(["", "## Source Event Excerpts", ""])
        for event in report["matched_events"]:
            payload = event.get("payload") or {}
            reason = str(payload.get("reason") or payload.get("error") or "").strip()
            lines.append(
                f"- `{event['id']}` (`{event['type']}`, actor=`{event['actor']}`)"
                + (f": {reason[:240]}" if reason else "")
            )
    lines.extend([
        "",
        "## Boundary Note",
        "",
        "Source runtime state was inspected read-only. This fast triage does not "
        "mutate production state or declare the original run recovered.",
        "",
    ])
    return "\n".join(lines)


def run_fast_incident_triage(
    *,
    scenario: str,
    run_id: str,
    cfg: LoopConfig,
) -> dict[str, Any]:
    """Execute bounded deterministic incident triage without nested E2E runs."""
    started = time.monotonic()
    seed = _parse_seed_context(cfg.seed_text)
    raw_source = str(seed.get("source_state_dir") or "").strip()
    source_state_dir = (
        Path(raw_source).resolve()
        if raw_source
        else (cfg.parent_state_dir.resolve() if cfg.parent_state_dir is not None else Path.cwd())
    )
    output_base = cfg.output_dir or (source_state_dir / "autoresearch" / "loop")
    run_dir = output_base / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    missing_evidence: list[str] = []
    verified_sidecars: list[str] = []
    hydrated_context: dict[str, Any] = {}
    hydrated_read_set: dict[str, Any] = {}

    if not seed:
        missing_evidence.append("seed_text is missing or not valid JSON diagnostic context")
    if not source_state_dir.is_dir():
        missing_evidence.append(f"source_state_dir does not exist: {source_state_dir}")

    for ref_key, target in (("context_ref", hydrated_context), ("read_set_ref", hydrated_read_set)):
        descriptor = seed.get(ref_key)
        if not descriptor:
            continue
        if not isinstance(descriptor, dict):
            missing_evidence.append(f"{ref_key} is not a valid sidecar descriptor")
            continue
        try:
            hydrated = hydrate_sidecar_ref(source_state_dir, descriptor)
            if isinstance(hydrated.payload, dict):
                target.update(hydrated.payload)
            verified_sidecars.append(f"{ref_key}:{descriptor.get('ref', '')}@{descriptor.get('sha256', '')[:12]}")
        except (SidecarRefError, OSError, ValueError) as exc:
            missing_evidence.append(f"{ref_key} verification failed: {exc}")

    event_ids: list[str] = []
    for raw_id in [seed.get("source_event_id"), *(seed.get("source_event_ids") or [])]:
        clean = str(raw_id or "").strip()
        if clean and clean not in event_ids:
            event_ids.append(clean)
    matched_events, missing_events = _read_source_events_by_id(source_state_dir, event_ids)
    for missing_id in missing_events:
        missing_evidence.append(f"source event not found in active or archived ledger: {missing_id}")

    evidence_failed = any(
        "verification failed" in item
        or "not a valid sidecar" in item
        or "does not exist" in item
        or "seed_text is missing" in item
        for item in missing_evidence
    )
    failure_class = _structured_failure_class(seed, hydrated_context, matched_events)
    route = _STRUCTURED_FAILURE_ROUTES.get(failure_class)

    if evidence_failed:
        triage_status = "incomplete"
        classification = "missing_evidence"
        diagnosis_owner = "operator_or_run_manager"
        recommended_scope: list[str] = []
        recommended_action = "capture_verified_incident_evidence"
    elif route is not None:
        triage_status = "triaged"
        classification = str(route["classification"])
        diagnosis_owner = str(route["diagnosis_owner"])
        recommended_scope = list(route["recommended_scope"])
        recommended_action = str(route["recommended_action"])
    else:
        # Preserve unknown outcomes explicitly; never invent a root cause.
        triage_status = "unknown"
        classification = "unknown"
        diagnosis_owner = "run_manager_agent"
        recommended_scope = []
        recommended_action = "escalate_to_bounded_agent_diagnosis"

    elapsed_seconds = round(max(0.0, time.monotonic() - started), 4)
    report: dict[str, Any] = {
        "schema_version": TRIAGE_SCHEMA_VERSION,
        "generated_at": _now_iso(),
        "scenario": scenario,
        "run_id": run_id,
        "diagnostic_request_id": str(seed.get("diagnostic_request_id") or ""),
        "workflow_run_id": str(seed.get("workflow_run_id") or seed.get("run_id") or ""),
        "task_id": str(seed.get("task_id") or ""),
        "recovery_case_id": str(seed.get("recovery_case_id") or ""),
        "fingerprint": str(seed.get("fingerprint") or ""),
        "source_state_dir": str(source_state_dir),
        "status": triage_status,
        "classification": classification,
        "failure_class": failure_class or "unknown",
        "diagnosis_owner": diagnosis_owner,
        "recommended_action": recommended_action,
        "recommended_scope": recommended_scope,
        "verified_sidecars": verified_sidecars,
        "matched_events": matched_events,
        "missing_evidence": missing_evidence,
        "context_keys": sorted(hydrated_context.keys()),
        "read_set_keys": sorted(hydrated_read_set.keys()),
        "elapsed_seconds": elapsed_seconds,
    }

    triage_path = run_dir / "triage.json"
    report_path = run_dir / "report.md"
    atomic_write_text(
        triage_path,
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    atomic_write_text(report_path, _render_triage_markdown(report))

    return {
        "state_dir": str(source_state_dir),
        "status": "failed" if evidence_failed else "passed",
        "tasks_done": 0 if evidence_failed else 1,
        "expected_done": 1,
        "fatal_event": (
            {"type": "autoresearch.incident_triage.incomplete", "reason": "; ".join(missing_evidence)}
            if evidence_failed
            else None
        ),
        "report_path": str(report_path),
        "triage_path": str(triage_path),
        "triage_summary": report,
        "review_gate": {},
    }


def deterministic_triage_reflection(*_args: Any, **_kwargs: Any) -> ReflectionResult:
    """Fast non-LLM reflection stub when fast deterministic triage runs."""
    return ReflectionResult(
        verdict="best_so_far",
        alternatives=[],
        risk="low",
        rec_for_next_iter=(
            "Fast deterministic incident triage completed; inspect triage.json "
            "and route to the recorded diagnosis_owner before mutating code."
        ),
        raw_response="deterministic_fast_incident_triage",
    )


def resolve_fast_triage_runners(
    cfg: LoopConfig,
    *,
    bypass_autoresearch: bool,
    default_inner_fn: Any,
    default_reflect_fn: Any,
) -> tuple[Any, Any]:
    """Return fast triage runners when enabled for ``incident-reproduction``."""
    if (
        cfg.fast_incident_triage
        and not bypass_autoresearch
        and cfg.scenarios == ["incident-reproduction"]
    ):
        return run_fast_incident_triage, deterministic_triage_reflection
    return default_inner_fn, default_reflect_fn


__all__ = [
    "TRIAGE_SCHEMA_VERSION",
    "deterministic_triage_reflection",
    "resolve_fast_triage_runners",
    "run_fast_incident_triage",
]
