"""Project canonical semantic results for existing task consumers."""

from typing import Any, Mapping


def compatibility_projection(field: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    result = payload.get(field)
    result = result if isinstance(result, Mapping) else {}
    verdict = str(result.get("verdict") or "passed").lower()
    status = "passed" if verdict == "passed" else "failed"
    report = (
        dict(result)
        if field == "report"
        else {
            "status": status,
            "summary": str(result.get("summary") or ""),
            "findings": list(result.get("findings") or []),
            "fix_items": list(result.get("fix_items") or []),
            "evidence_refs": list(
                result.get("verification_evidence_refs")
                or result.get("evidence_refs")
                or []
            ),
            "recommendation": "approve" if verdict == "passed" else "reject",
        }
    )
    artifact_evidence = (
        [
            str(item.get("ref") or "")
            for item in result.get("artifacts") or []
            if isinstance(item, Mapping)
            and str(item.get("ref") or "").strip()
        ]
        if field == "artifact_delivery_result"
        else []
    )
    evidence_refs = list(
        result.get("verification_evidence_refs")
        or result.get("evidence_refs")
        or []
    )
    unique_evidence: list[Any] = []
    for ref in [*evidence_refs, *artifact_evidence]:
        if ref not in unique_evidence:
            unique_evidence.append(ref)
    evidence_refs = unique_evidence
    return {
        "status": "completed",
        "summary": str(result.get("summary") or ""),
        "report": {**report, "evidence_refs": evidence_refs},
        **(
            {
                "source_commit": str(result.get("target_commit") or ""),
                "changed_files": list(result.get("changed_files") or []),
                "files_touched": list(result.get("changed_files") or []),
                "evidence_refs": list(result.get("evidence_refs") or []),
                "impl_self_check": dict(result.get("self_check") or {}),
                "known_gaps": list(result.get("known_gaps") or []),
                "failure_class": str(result.get("failure_class") or ""),
                "blocker_kind": str(result.get("blocker_kind") or ""),
                "reason": str(result.get("summary") or ""),
            }
            if field == "implementation_result" else {}
        ),
    }
