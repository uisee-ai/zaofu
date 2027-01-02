"""Bound Plan preflight diagnostics for operator notices. This evidence never grants a retry."""

from __future__ import annotations

import re

from zf.core.events import ZfEvent
from zf.core.security.redaction import redact_text
from zf.runtime.worker_load_receipt import matches_worker_load

COVERAGE = "candidate_container_coverage"
CODE = "candidate_container_coverage_incomplete"
_IDENTIFIER = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}"


def coverage_rows(rows: object) -> list[dict]:
    """Keep only Reader and Task/check identifiers, never shell commands or authored messages."""
    if not isinstance(rows, list):
        return []
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        role, missing = row.get("reader"), row.get("missing_checks")
        if (not isinstance(role, str) or not re.fullmatch(f"{_IDENTIFIER}|full Candidate", role)
                or redact_text(role) != role or not isinstance(missing, list) or not missing
                or not all(isinstance(key, str) and re.fullmatch(f"{_IDENTIFIER}/{_IDENTIFIER}", key)
                           and redact_text(key) == key for key in missing)):
            continue
        result.append({"reader": role, "missing_checks": list(dict.fromkeys(missing))})
    return result


def preflight_coverage(outcome: dict) -> list[dict]:
    if outcome.get("schema_version") != "plan-candidate-preflight.v1" or outcome.get("status") != "failed":
        return []
    return coverage_rows([row for row in outcome.get("errors", []) if isinstance(row, dict) and row.get("code") == CODE])


def failed_reader_coverage(events: list[ZfEvent], manifest: dict, children: list[dict]) -> list[dict]:
    """Only the latest authorized Plan draft before the current failed attempt can explain the hold."""
    result = []
    for child in children:
        if (child.get("status") != "failed" or child.get("failure_class") != "reader_execution_failure"
                or child.get("semantic_verdict") != "abstained"):
            continue
        before = reversed(events)
        failed = next((e for e in before if e.id == child.get("last_event_id")), None)
        if (not failed or failed.type != "fanout.child.failed" or failed.origin != "kernel"
                or failed.payload.get("control_result_schema") != "workflow-read-result.v1"
                or any(not manifest.get(k) or failed.payload.get(k) != manifest[k]
                       for k in ("workflow_run_id", "fanout_id", "stage_id"))
                or any(not child.get(k) or failed.payload.get(k) != child[k]
                       for k in ("child_id", "operation_id", "attempt_id", "role_instance", "task_id",
                                 "failure_class", "semantic_verdict"))):
            continue
        attempt = child["attempt_id"]
        observed = next((e for e in before if e.payload.get("validation_digest") and matches_worker_load(
            e, run=manifest["workflow_run_id"], task=child["task_id"], operation=child["operation_id"],
            dispatch=attempt, actor=child["role_instance"], attempt=attempt)), None)
        if observed:
            result.extend(coverage_rows(observed.payload.get(COVERAGE)))
    return result


def coverage_reason(payload: dict) -> str:
    rows = coverage_rows(payload.get(COVERAGE))
    if not rows:
        return ""
    gaps = " · ".join(f"{row['reader']} ({len(row['missing_checks'])}) " + ", ".join(row["missing_checks"])
                      for row in rows)
    return (
        f"Plan preflight · missing host verification authorization for {gaps}. "
        "Keep every check. Assign local checks to a separate eligible Reader or ask the owner to authorize "
        "the exact missing commands in runtime.host_verification.commands before resubmitting."
    )
