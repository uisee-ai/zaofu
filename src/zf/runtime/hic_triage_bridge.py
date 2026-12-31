"""Bridge between L0 fast incident triage, Brain A recommendations, and HIC bundles.

Keeps L0 fast-triage completions (`autoresearch-incident-triage.v1`) open as
`triaged` incident bundles instead of prematurely dismissing them, and merges
Brain A (`run.manager.agent.recommendation`) evidence and structured repair
scopes onto matching open `HIC-*` candidates without expanding authority.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from zf.autoresearch.self_repair import (
    HarnessImprovementCandidate,
    candidate_artifact_path,
    candidate_from_dict,
    candidate_with_diagnosis,
    write_candidate_artifact,
)
from zf.core.events.model import ZfEvent

_RESIDENT_REQ_RE = re.compile(r"autoresearch/resident/([^/]+)/")
_TERMINAL_CANDIDATE_EVENTS = frozenset({
    "autoresearch.bug_candidate.confirmed",
    "autoresearch.bug_candidate.dismissed",
    "autoresearch.bug_candidate.superseded",
})
_NON_REPRO_STATUSES = frozenset({
    "not_reproduced",
    "false_positive",
    "dismissed",
})


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, (list, tuple, set)):
        items: list[str] = []
        for item in value:
            text = str(item).strip()
            if text:
                items.append(text)
        return items
    return []


def is_fast_triage_diagnosis(diagnosis: Mapping[str, Any]) -> bool:
    """Return True when the diagnosis payload came from L0 fast incident triage."""
    if not isinstance(diagnosis, Mapping):
        return False
    if str(diagnosis.get("triage_mode") or "").strip().lower() == "fast":
        return True
    if str(diagnosis.get("schema_version") or "").strip() == "autoresearch-incident-triage.v1":
        return True
    if str(diagnosis.get("recommended_action") or "").strip() == "escalate_to_bounded_agent_diagnosis":
        return True
    return False


def classify_candidate_diagnosis(
    candidate: HarnessImprovementCandidate,
    *,
    status: str,
    diagnosis: Mapping[str, Any],
    evidence_paths: Sequence[str],
    repair_scope: Sequence[str],
) -> tuple[str, str]:
    """Classify post-loop candidate status while preserving unknown L0 outcomes."""
    reproduction = str(
        diagnosis.get("reproduction_status")
        or diagnosis.get("reproduction")
        or diagnosis.get("status")
        or ""
    ).strip().lower()

    if candidate.expected_fault or candidate.failure_scope == "plan_admission":
        return (
            "dismissed",
            "expected plan-admission fault is not a source-repair defect",
        )
    if status == "failed":
        return (
            "unverified",
            "diagnosis incomplete: "
            + str(diagnosis.get("failure_class") or "diagnosis_runner_failed")
            + "; "
            + str(
                diagnosis.get("reason")
                or "inspect the bound diagnostic evidence before bounded retry"
            ),
        )
    if reproduction in {"confirmed", "reproduced"} and evidence_paths and repair_scope:
        return (
            "confirmed",
            "diagnosis reproduced the defect with scoped repair evidence",
        )
    if is_fast_triage_diagnosis(diagnosis) and reproduction not in _NON_REPRO_STATUSES:
        classification = str(diagnosis.get("classification") or "unknown").strip() or "unknown"
        owner = str(diagnosis.get("diagnosis_owner") or "run_manager_agent").strip() or "run_manager_agent"
        recommended_action = str(
            diagnosis.get("recommended_action") or "escalate_to_bounded_agent_diagnosis"
        ).strip()
        return (
            "triaged",
            f"fast incident triage collected verified evidence ({classification}); "
            f"awaiting bounded diagnosis by {owner} ({recommended_action})",
        )
    return (
        "dismissed",
        "diagnosis completed without explicit reproduced status, evidence refs, "
        "and a narrow repair scope",
    )


def _referenced_loop_request_ids(payload: Mapping[str, Any]) -> set[str]:
    ids: set[str] = set()
    for key in ("parent_recovery_case_id", "loop_request_id", "diagnostic_request_id"):
        value = str(payload.get(key) or "").strip()
        if value:
            ids.add(value)
    report = payload.get("diagnosis_report")
    if isinstance(report, Mapping):
        bound_phase = report.get("bound_phase")
        if isinstance(bound_phase, Mapping):
            req = str(bound_phase.get("loop_request_id") or "").strip()
            if req:
                ids.add(req)
    for ref in _string_list(payload.get("evidence_refs")) + _string_list(payload.get("evidence_paths")):
        match = _RESIDENT_REQ_RE.search(ref)
        if match:
            ids.add(match.group(1))
    return ids


def extract_recommendation_enrichment(rec_event: ZfEvent) -> dict[str, Any]:
    """Extract structured evidence refs, repair scope, and linkage keys from Brain A."""
    payload = rec_event.payload if isinstance(rec_event.payload, Mapping) else {}
    evidence_paths = [f"events.jsonl#{rec_event.id}"]
    for key in ("evidence_refs", "evidence_paths"):
        evidence_paths.extend(_string_list(payload.get(key)))
    repair_scope: list[str] = []
    for key in ("repair_scope", "affected_paths", "proposed_files"):
        repair_scope.extend(_string_list(payload.get(key)))
    repair_task_payload = payload.get("repair_task_payload")
    if isinstance(repair_task_payload, Mapping):
        for key in ("allowed_paths", "scope", "repair_scope"):
            repair_scope.extend(_string_list(repair_task_payload.get(key)))
    report = payload.get("diagnosis_report")
    if isinstance(report, Mapping):
        for key in ("repair_scope", "affected_paths", "proposed_files"):
            repair_scope.extend(_string_list(report.get(key)))
    summary = str(payload.get("summary") or "").strip()
    return {
        "evidence_paths": list(dict.fromkeys(evidence_paths)),
        "repair_scope": list(dict.fromkeys(repair_scope)),
        "recovery_case_ids": {
            str(payload.get(k) or "").strip()
            for k in ("recovery_case_id", "parent_recovery_case_id")
            if str(payload.get(k) or "").strip()
        },
        "loop_request_ids": _referenced_loop_request_ids(payload),
        "fingerprint": str(payload.get("fingerprint") or "").strip(),
        "summary": summary[:400],
        "route": str(payload.get("recommended_route") or "").strip().lower(),
    }


def _recommendation_matches_candidate(
    enrichment: Mapping[str, Any],
    *,
    candidate: HarnessImprovementCandidate,
    request_id: str = "",
) -> bool:
    if candidate.recovery_case_id and candidate.recovery_case_id in enrichment["recovery_case_ids"]:
        return True
    req_ids = {rid for rid in (candidate.loop_request_id, request_id) if rid}
    if req_ids and req_ids.intersection(enrichment["loop_request_ids"]):
        return True
    if candidate.fingerprint and enrichment["fingerprint"] == candidate.fingerprint:
        return True
    return False


def merge_matching_recommendation_evidence(
    events: Sequence[ZfEvent],
    *,
    candidate: HarnessImprovementCandidate,
    request_id: str,
    evidence_paths: Sequence[str],
    repair_scope: Sequence[str],
) -> tuple[list[str], list[str]]:
    """Merge evidence and structured repair scope from matching Brain A recommendations."""
    merged_evidence = list(evidence_paths)
    merged_scope = list(repair_scope)
    for event in events:
        if event.type != "run.manager.agent.recommendation":
            continue
        enrichment = extract_recommendation_enrichment(event)
        if enrichment["route"] not in {"repair", "human", "controlled_action"}:
            continue
        if not _recommendation_matches_candidate(
            enrichment,
            candidate=candidate,
            request_id=request_id,
        ):
            continue
        merged_evidence.extend(enrichment["evidence_paths"])
        merged_scope.extend(enrichment["repair_scope"])
    return (
        list(dict.fromkeys(p for p in merged_evidence if str(p).strip())),
        list(dict.fromkeys(p for p in merged_scope if str(p).strip())),
    )


def enrich_candidates_from_recommendation(
    *,
    state_dir: Path,
    events: Sequence[ZfEvent],
    rec_event: ZfEvent,
) -> list[str]:
    """Attach Brain A evidence/scope onto matching open HIC-* candidate artifacts.

    Never promotes a candidate to `confirmed` without explicit reproduction;
    preserves `unverified`/`triaged` status while durably retaining Brain A's
    diagnosis evidence in the HIC incident bundle.
    """
    enrichment = extract_recommendation_enrichment(rec_event)
    if enrichment["route"] not in {"repair", "human", "controlled_action"}:
        return []
    if not (enrichment["evidence_paths"] or enrichment["repair_scope"] or enrichment["summary"]):
        return []

    terminal_ids: set[str] = set()
    latest_by_id: dict[str, HarnessImprovementCandidate] = {}
    for event in events:
        payload = event.payload if isinstance(event.payload, Mapping) else {}
        if event.type in _TERMINAL_CANDIDATE_EVENTS:
            cid = str(payload.get("candidate_id") or "")
            if cid:
                terminal_ids.add(cid)
        elif event.type in {
            "autoresearch.bug_candidate.created",
            "autoresearch.bug_candidate.triaged",
            "autoresearch.bug_candidate.diagnosis_failed",
        }:
            raw = payload.get("candidate")
            if isinstance(raw, Mapping) and raw.get("candidate_id"):
                cand = candidate_from_dict(dict(raw))
                latest_by_id[cand.candidate_id] = cand

    enriched_ids: list[str] = []
    for candidate_id, candidate in latest_by_id.items():
        if candidate_id in terminal_ids:
            continue
        if candidate.expected_fault or candidate.failure_scope == "plan_admission":
            continue
        if not _recommendation_matches_candidate(enrichment, candidate=candidate):
            continue
        # Preserve any prior on-disk enrichments if present.
        on_disk = candidate_artifact_path(state_dir, candidate_id)
        if on_disk.is_file():
            try:
                import json

                loaded = json.loads(on_disk.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded.get("candidate_id") == candidate_id:
                    candidate = candidate_from_dict(loaded)
                    if candidate.status in {"confirmed", "dismissed", "superseded"}:
                        continue
            except (OSError, ValueError, TypeError):
                pass
        merged_evidence = list(
            dict.fromkeys([*candidate.diagnosis_evidence_paths, *enrichment["evidence_paths"]])
        )
        merged_scope = list(
            dict.fromkeys([*candidate.repair_scope, *enrichment["repair_scope"]])
        )
        note = (
            f"Brain A recommendation {rec_event.id} ({enrichment['route']}): {enrichment['summary']}"
            if enrichment["summary"]
            else f"Brain A recommendation {rec_event.id} ({enrichment['route']}) attached evidence"
        )
        base_reason = candidate.resolution_reason.strip()
        if rec_event.id in base_reason:
            reason = base_reason
        elif base_reason:
            reason = f"{base_reason} | {note}"
        else:
            reason = note
        new_status = candidate.status if candidate.status == "triaged" else "triaged"
        updated = candidate_with_diagnosis(
            candidate,
            status=new_status,
            diagnosis_evidence_paths=merged_evidence,
            repair_scope=merged_scope,
            resolution_reason=reason,
        )
        write_candidate_artifact(state_dir, updated)
        enriched_ids.append(candidate_id)
    return enriched_ids


__all__ = [
    "classify_candidate_diagnosis",
    "enrich_candidates_from_recommendation",
    "extract_recommendation_enrichment",
    "is_fast_triage_diagnosis",
    "merge_matching_recommendation_evidence",
]
