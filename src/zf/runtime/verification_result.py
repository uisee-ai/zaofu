"""Typed verifier output and legacy child-report adapter."""

from __future__ import annotations

from typing import Any, Mapping

from zf.runtime.verification_commands import acceptance_required_for_stage


SCHEMA_VERSION = "verification-result.v1"
COMPLETED_VERDICTS = frozenset({"passed", "rejected", "blocked"})
EXECUTION_STATUSES = frozenset({"completed", "failed"})
REQUIREMENT_STATUSES = frozenset({
    "passed",
    "failed",
    "blocked",
    "waived",
    "not_applicable",
})


class VerificationResultError(ValueError):
    """A verifier report cannot be used as a product verdict."""


def normalize_verification_result(
    payload: Mapping[str, Any],
    *,
    contract_snapshot: Mapping[str, Any],
    target_snapshot: Mapping[str, Any],
    default_owner: str = "task_verify",
    default_tier: str = "runtime",
    strict: bool = True,
    require_rework_items: bool = False,
) -> dict[str, Any]:
    """Normalize v1 output or adapt a legacy fanout child report.

    A verifier process failure is represented as ``failed + abstained`` and is
    never converted into a product rejection.
    """

    raw = payload.get("verification_result")
    if isinstance(raw, Mapping):
        result = dict(raw)
    else:
        result = _legacy_result(
            payload,
            contract_snapshot=contract_snapshot,
            default_owner=default_owner,
            default_tier=default_tier,
        )
    result.setdefault("schema_version", SCHEMA_VERSION)
    for key in (
        "workflow_run_id",
        "task_id",
        "contract_authority_revision",
        "execution_owner",
        "workflow_request_id",
        "workflow_request_revision",
        "origin_binding_digest",
        "contract_revision",
        "task_map_generation",
        "base_commit",
        "task_ref",
    ):
        result.setdefault(key, str(contract_snapshot.get(key) or ""))
    for key in (
        "contract_snapshot_ref",
        "contract_snapshot_digest",
        "target_snapshot_ref",
        "target_commit",
        "target_snapshot_digest",
    ):
        result.setdefault(key, str(target_snapshot.get(key) or ""))
    result.setdefault("verification_owner", default_owner)
    if result["verification_owner"] != default_owner:
        raise VerificationResultError("verification stage mismatch with runtime caller")
    result.setdefault("verification_tier", default_tier)
    result.setdefault("summary", str(payload.get("summary") or ""))
    result.setdefault("findings", _list(payload.get("findings")))
    result.setdefault("evidence_refs", _string_list(payload.get("evidence_refs")))
    result.setdefault("reproduction_commands", _string_list(
        payload.get("reproduction_commands") or payload.get("verification_commands")
    ))
    result.setdefault("failure_class", _default_failure_class(result))
    result["reused_command_receipt_ids"] = _string_list(
        result.get("reused_command_receipt_ids")
    )
    result["probe_receipts"] = _list(result.get("probe_receipts"))
    _validate_candidate_scopes(result)
    result["rework_items"] = _normalize_rework_items(result.get("rework_items"))
    result["requirement_results"] = _normalize_requirement_results(
        result.get("requirement_results"),
        contract_snapshot=contract_snapshot,
        default_owner=str(result.get("verification_owner") or default_owner),
        default_tier=str(result.get("verification_tier") or default_tier),
    )
    _aggregate_requirement_evidence(result)
    validate_verification_acceptance(result, contract_snapshot)
    validate_verification_result(
        result,
        strict=strict,
        require_rework_items=require_rework_items,
    )
    return result


def normalize_candidate_blocker(result: dict[str, Any]) -> None:
    """Bind candidate Plan-port handoffs to explicit blocked acceptance rows."""
    if result.get("output_profile_id") != "candidate-verify":
        return
    blocked = result.get("execution_status") == "completed" and result.get("verdict") == "blocked"
    if blocked:
        result.setdefault("failure_class", _default_failure_class(result))
    if result.get("failure_class") == "dependency_blocked" and not blocked:
        raise VerificationResultError("candidate dependency_blocked requires a completed blocked verdict")
    candidate_plan_ports(result)


def candidate_plan_ports(result: Mapping[str, Any], *, require_named_port: bool = False) -> set[str]:
    """Only an explicit blocked item tied to a blocked criterion can name a Plan port."""
    if result.get("output_profile_id") != "candidate-verify":
        return set()
    blocked_ids = {str(row.get("acceptance_id") or "") for row in _list(result.get("requirement_results"))
                   if isinstance(row, Mapping) and row.get("status") == "blocked"}
    ports = set()
    for item in _list(result.get("rework_items")):
        if not isinstance(item, Mapping):
            continue
        for scope in _string_list(item.get("allowed_scope")):
            kind, separator, name = scope.partition(":")
            if kind != "plan_ports" or (not separator and not require_named_port):
                continue
            port = name.strip()
            if not port:
                raise VerificationResultError(
                    "allowed_scope must name a port from the bound Plan package, "
                    "for example plan_ports:task_map; use the actual implicated port"
                )
            if (result.get("execution_status") != "completed" or result.get("verdict") != "blocked"
                    or result.get("failure_class") != "dependency_blocked" or item.get("status") != "blocked"
                    or not item.get("acceptance_id") or str(item["acceptance_id"]) not in blocked_ids):
                raise VerificationResultError("Plan-port recovery requires a blocked item and matching blocked AC")
            ports.add(port)
    return ports


def _validate_candidate_scopes(result: Mapping[str, Any]) -> None:
    if result.get("verification_owner") != "candidate_verify" and result.get("output_profile_id") != "candidate-verify":
        return
    for index, item in enumerate(_list(result.get("rework_items"))):
        if not isinstance(item, Mapping) or "allowed_scope" not in item:
            continue
        paths = item["allowed_scope"]
        if not isinstance(paths, list) or any(not isinstance(path, str) or not path or path != path.strip()
                                              for path in paths):
            raise VerificationResultError(
                f"rework_items[{index}].allowed_scope must be a JSON array of individual nonempty paths "
                "or named plan_ports entries. Resubmit the same findings without changing scope.")


def validate_verification_result(
    result: Mapping[str, Any],
    *,
    strict: bool = True,
    require_rework_items: bool = False,
) -> None:
    if str(result.get("schema_version") or "") != SCHEMA_VERSION:
        raise VerificationResultError("unsupported verification result schema")
    if strict:
        _validate_candidate_scopes(result)
    identity = (
        "workflow_run_id",
        "task_id",
        "contract_revision",
        "task_map_generation",
        "base_commit",
        "task_ref",
        "contract_snapshot_ref",
        "contract_snapshot_digest",
        "target_snapshot_ref",
        "target_commit",
        "target_snapshot_digest",
        "verification_owner",
        "verification_tier",
    )
    if str(result.get("contract_authority_revision") or ""):
        identity = (
            *identity,
            "contract_authority_revision",
        )
    missing = [key for key in identity if not str(result.get(key) or "").strip()]
    if missing:
        raise VerificationResultError("verification result missing: " + ", ".join(missing))
    execution_status = str(result.get("execution_status") or "")
    verdict = str(result.get("verdict") or "")
    if execution_status not in EXECUTION_STATUSES:
        raise VerificationResultError(
            f"invalid execution_status {execution_status!r}; allowed: completed, failed; "
            "environment failure uses failed with verdict=abstained"
        )
    host_ids = result.get("host_execution_receipt_ids", [])
    if (not isinstance(host_ids, list)
            or any(not isinstance(item, str) or not item.strip() for item in host_ids)
            or len(set(host_ids)) != len(host_ids)):
        raise VerificationResultError("host_execution_receipt_ids must be unique nonempty strings")
    if execution_status == "failed":
        if verdict != "abstained":
            raise VerificationResultError(
                'failed verifier execution must abstain: use execution_status="failed", '
                'verdict="abstained"; do not use blocked or inconclusive as execution_status/verdict'
            )
        return
    if verdict not in COMPLETED_VERDICTS:
        raise VerificationResultError("completed verifier must pass, reject, or block")
    if strict:
        _validate_concrete_evidence_refs(result)
    if strict and verdict == "passed":
        if not _string_list(result.get("evidence_refs")):
            raise VerificationResultError(
                "passed verdict requires top-level report evidence_refs"
            )
        reused = _string_list(result.get("reused_command_receipt_ids"))
        probes = result.get("probe_receipts")
        probes = probes if isinstance(probes, list) else []
        if not reused and not probes and not host_ids:
            raise VerificationResultError(
                "passed verdict requires a reused command or probe receipt"
            )
        seen_probe_ids: set[str] = set()
        for index, probe in enumerate(probes):
            if not isinstance(probe, Mapping):
                raise VerificationResultError(
                    f"probe_receipts[{index}] must be an object"
                )
            probe_id = str(
                probe.get("probe_id") or probe.get("command_id") or ""
            ).strip()
            if not probe_id or probe_id in seen_probe_ids:
                raise VerificationResultError(
                    f"probe_receipts[{index}] id is missing or duplicated"
                )
            seen_probe_ids.add(probe_id)
            status = str(probe.get("status") or "").strip()
            if status not in {"passed", "failed", "blocked"}:
                raise VerificationResultError(
                    f"probe_receipts[{index}] has invalid status"
                )
            if not _string_list(probe.get("evidence_refs")):
                raise VerificationResultError(
                    f"probe_receipts[{index}] requires evidence_refs"
                )
    matrix = result.get("requirement_results")
    if not isinstance(matrix, list) or not matrix:
        raise VerificationResultError("completed verdict requires a requirement matrix")
    for index, item in enumerate(matrix):
        if not isinstance(item, Mapping):
            raise VerificationResultError(f"requirement_results[{index}] must be an object")
        required = (
            "acceptance_id",
            "status",
            "verification_owner",
            "verification_tier",
        )
        missing_item = [key for key in required if not str(item.get(key) or "").strip()]
        if missing_item:
            raise VerificationResultError(
                f"requirement_results[{index}] missing: {', '.join(missing_item)}"
            )
        status = str(item.get("status") or "")
        if status not in REQUIREMENT_STATUSES:
            raise VerificationResultError(
                f"requirement_results[{index}] has invalid status"
            )
        if strict and status == "passed" and not _string_list(item.get("evidence_refs")):
            raise VerificationResultError(
                f"requirement_results[{index}] passed without evidence"
            )
        if strict and status in {"failed", "blocked"}:
            if not _list(item.get("findings")):
                raise VerificationResultError(
                    f"requirement_results[{index}] {status} without findings"
                )
            if not _string_list(item.get("evidence_refs")):
                raise VerificationResultError(
                    f"requirement_results[{index}] {status} without evidence"
                )
    statuses = {str(item.get("status") or "") for item in matrix if isinstance(item, Mapping)}
    if verdict == "passed" and statuses & {"failed", "blocked"}:
        raise VerificationResultError("passed verdict contains failed or blocked requirements")
    if verdict == "rejected" and "failed" not in statuses:
        raise VerificationResultError("rejected verdict requires a failed requirement")
    if verdict == "blocked" and "blocked" not in statuses:
        raise VerificationResultError("blocked verdict requires a blocked requirement")
    if require_rework_items and verdict in {"rejected", "blocked"}:
        if not result.get("rework_items"):
            raise VerificationResultError(
                f"{verdict} verdict requires structured rework_items"
            )


def _validate_concrete_evidence_refs(value: Any, path: str = "result") -> None:
    """Angle-bracket template slots are not durable evidence references."""
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key == "evidence_refs":
                if any("<" in ref or ">" in ref for ref in _string_list(child)):
                    raise VerificationResultError(
                        f"{path}.evidence_refs contains an unresolved placeholder"
                    )
            elif isinstance(child, (Mapping, list)):
                _validate_concrete_evidence_refs(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _validate_concrete_evidence_refs(child, f"{path}[{index}]")


def recovery_owner(result: Mapping[str, Any]) -> str:
    if str(result.get("execution_status") or "") == "failed":
        return "run_manager"
    verdict = str(result.get("verdict") or "")
    if verdict == "rejected":
        return "implementation_owner"
    if verdict == "blocked":
        return "dependency_owner"
    return "none"


def _default_failure_class(result: Mapping[str, Any]) -> str:
    if str(result.get("execution_status") or "") == "failed":
        return "verifier_execution_failure"
    verdict = str(result.get("verdict") or "")
    if verdict == "rejected":
        return "product_rejection"
    if verdict == "blocked":
        return "dependency_blocked"
    return "none"


def failed_acceptance_ids(result: Mapping[str, Any]) -> list[str]:
    matrix = result.get("requirement_results")
    if not isinstance(matrix, list):
        return []
    return [
        str(item.get("acceptance_id") or "")
        for item in matrix
        if isinstance(item, Mapping)
        and str(item.get("status") or "") in {"failed", "blocked"}
        and str(item.get("acceptance_id") or "")
    ]


def verification_result_from_payload(
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Return an admitted verification result embedded in an event payload."""

    for key in ("verification_result", "report"):
        raw = payload.get(key)
        if (
            isinstance(raw, Mapping)
            and str(raw.get("schema_version") or "") == SCHEMA_VERSION
        ):
            return dict(raw)
    return {}


def verification_findings_from_payload(
    payload: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Flatten requirement findings without discarding acceptance context."""

    result = verification_result_from_payload(payload)
    if not result:
        return []
    out: list[dict[str, Any]] = []
    top_level = result.get("findings")
    if isinstance(top_level, list):
        out.extend(dict(item) for item in top_level if isinstance(item, Mapping))
    if out:
        return out
    matrix = result.get("requirement_results")
    if not isinstance(matrix, list):
        return []
    for requirement in matrix:
        if not isinstance(requirement, Mapping):
            continue
        acceptance_id = str(requirement.get("acceptance_id") or "").strip()
        evidence_refs = _string_list(requirement.get("evidence_refs"))
        commands = _string_list(requirement.get("reproduction_commands"))
        for raw in _list(requirement.get("findings")):
            if not isinstance(raw, Mapping):
                continue
            finding = dict(raw)
            if acceptance_id:
                finding.setdefault("acceptance_id", acceptance_id)
            if evidence_refs:
                finding.setdefault("evidence_refs", evidence_refs)
            if commands:
                finding.setdefault("verification_command", "; ".join(commands))
            finding.setdefault("category", "verification")
            out.append(finding)
    return out


def verification_rework_items_from_payload(
    payload: Mapping[str, Any],
) -> list[dict[str, Any]]:
    result = verification_result_from_payload(payload)
    raw_items = result.get("rework_items") if result else None
    if not isinstance(raw_items, list):
        return []
    requirements = {
        str(item.get("acceptance_id") or ""): item
        for item in result.get("requirement_results") or []
        if isinstance(item, Mapping) and str(item.get("acceptance_id") or "")
    }
    control_ref = payload.get("control_result_ref")
    control_ref_value = (
        str(control_ref.get("ref") or "").strip()
        if isinstance(control_ref, Mapping)
        else ""
    )
    out: list[dict[str, Any]] = []
    for raw in raw_items:
        if not isinstance(raw, Mapping):
            continue
        item = dict(raw)
        requirement = requirements.get(str(item.get("acceptance_id") or ""), {})
        if isinstance(requirement, Mapping):
            commands = _string_list(requirement.get("reproduction_commands"))
            evidence = _string_list(requirement.get("evidence_refs"))
            if commands:
                item.setdefault("verification_commands", commands)
            if evidence:
                item.setdefault("evidence_refs", evidence)
        source_refs = _string_list(item.get("source_refs"))
        if control_ref_value and control_ref_value not in source_refs:
            source_refs.append(control_ref_value)
        source_refs.extend(
            ref
            for ref in _string_list(item.get("evidence_refs"))
            if ref not in source_refs
        )
        if source_refs:
            item["source_refs"] = source_refs
        out.append(item)
    return out


def verification_rework_paths_from_payload(
    payload: Mapping[str, Any],
) -> list[str]:
    paths = [
        str(item.get("path") or "").strip()
        for item in verification_findings_from_payload(payload)
        if str(item.get("path") or "").strip()
    ]
    for item in verification_rework_items_from_payload(payload):
        paths.extend(_string_list(item.get("allowed_scope")))
    return list(dict.fromkeys(paths))


def _legacy_result(
    payload: Mapping[str, Any],
    *,
    contract_snapshot: Mapping[str, Any],
    default_owner: str,
    default_tier: str,
) -> dict[str, Any]:
    report = payload.get("report") if isinstance(payload.get("report"), Mapping) else {}
    matrix = report.get("requirement_coverage_matrix")
    if not isinstance(matrix, list):
        matrix = payload.get("requirement_coverage_matrix")
    recommendation = str(
        report.get("recommendation")
        or report.get("verdict")
        or payload.get("verdict")
        or ""
    ).strip().lower()
    report_status = str(report.get("status") or payload.get("status") or "").strip().lower()
    has_product_report = bool(isinstance(matrix, list) and matrix) or recommendation in {
        "approve", "approved", "pass", "passed", "reject", "rejected", "block", "blocked",
    }
    if not has_product_report and report_status in {"failed", "error"}:
        execution_status = "failed"
        verdict = "abstained"
    else:
        execution_status = "completed"
        if recommendation in {"reject", "rejected"} or report_status in {"rejected"}:
            verdict = "rejected"
        elif recommendation in {"block", "blocked"} or report_status == "blocked":
            verdict = "blocked"
        elif report_status in {"failed", "error"}:
            verdict = "rejected"
        else:
            verdict = "passed"
    return {
        "schema_version": SCHEMA_VERSION,
        "execution_status": execution_status,
        "verdict": verdict,
        "verification_owner": str(report.get("verification_owner") or default_owner),
        "verification_tier": str(report.get("verification_tier") or default_tier),
        "summary": str(report.get("summary") or payload.get("summary") or payload.get("reason") or ""),
        "findings": _list(report.get("findings") or payload.get("findings")),
        "evidence_refs": _string_list(report.get("evidence_refs") or payload.get("evidence_refs")),
        "reproduction_commands": _string_list(
            report.get("reproduction_commands")
            or payload.get("reproduction_commands")
            or payload.get("verification_commands")
        ),
        "requirement_results": matrix if isinstance(matrix, list) else [],
    }


def _normalize_requirement_results(
    raw: Any,
    *,
    contract_snapshot: Mapping[str, Any],
    default_owner: str,
    default_tier: str,
) -> list[dict[str, Any]]:
    source = raw if isinstance(raw, list) else []
    criteria = contract_snapshot.get("acceptance_criteria")
    criteria = criteria if isinstance(criteria, list) else []
    by_id = {
        str(item.get("acceptance_id") or ""): item
        for item in criteria
        if isinstance(item, Mapping) and str(item.get("acceptance_id") or "")
    }
    out: list[dict[str, Any]] = []
    for index, item in enumerate(source):
        if not isinstance(item, Mapping):
            continue
        record = dict(item)
        acceptance_id = str(
            record.get("acceptance_id")
            or record.get("criterion_id")
            or record.get("id")
            or ""
        ).strip()
        if not acceptance_id and index < len(criteria) and isinstance(criteria[index], Mapping):
            acceptance_id = str(criteria[index].get("acceptance_id") or "")
        criterion = by_id.get(acceptance_id, {})
        raw_status = str(record.get("status") or record.get("verdict") or "").lower()
        status = {
            "pass": "passed",
            "approve": "passed",
            "approved": "passed",
            "fail": "failed",
            "reject": "failed",
            "rejected": "failed",
            "block": "blocked",
        }.get(raw_status, raw_status)
        out.append({
            "acceptance_id": acceptance_id,
            "status": status,
            "verification_owner": str(
                record.get("verification_owner")
                or criterion.get("verification_owner")
                or default_owner
            ),
            "verification_tier": str(
                record.get("verification_tier")
                or criterion.get("verification_tier")
                or default_tier
            ),
            "evidence_refs": _string_list(record.get("evidence_refs")),
            "findings": _list(record.get("findings")),
            "reproduction_commands": _string_list(
                record.get("reproduction_commands") or record.get("commands")
            ),
        })
    return out


def _normalize_rework_items(raw: Any) -> list[dict[str, Any]]:
    source = raw if isinstance(raw, list) else []
    out: list[dict[str, Any]] = []
    for index, item in enumerate(source):
        if not isinstance(item, Mapping):
            raise VerificationResultError(f"rework_items[{index}] must be an object")
        record = dict(item)
        status = str(record.get("status") or "").strip()
        if status not in {"missing", "incomplete", "incorrect", "unverified", "blocked"}:
            raise VerificationResultError(f"rework_items[{index}] has invalid status")
        required = (
            "rework_item_id",
            "acceptance_id",
            "expected",
            "observed",
            "required_delta",
            "done_when",
            "next_gate",
            "owner",
        )
        missing = [key for key in required if not str(record.get(key) or "").strip()]
        if missing:
            raise VerificationResultError(
                f"rework_items[{index}] missing: {', '.join(missing)}"
            )
        record["reproduction_command_ids"] = _string_list(
            record.get("reproduction_command_ids")
        )
        record["allowed_scope"] = _string_list(record.get("allowed_scope"))
        out.append(record)
    return out


def validate_verification_acceptance(
    result: Mapping[str, Any],
    contract_snapshot: Mapping[str, Any],
) -> None:
    """Bind row ownership and required outcomes to a caller-validated stage."""
    from zf.runtime.candidate_finding_partition import validate_obligation_results

    validate_obligation_results(result, contract_snapshot)
    if str(result.get("execution_status") or "") == "failed":
        return
    criteria = contract_snapshot.get("acceptance_criteria")
    criteria = criteria if isinstance(criteria, list) else []
    mandatory = {
        str(item.get("acceptance_id") or "")
        for item in criteria
        if isinstance(item, Mapping)
        and bool(item.get("mandatory", True))
        and str(item.get("acceptance_id") or "")
        and acceptance_required_for_stage(
            item, verification_owner=str(result.get("verification_owner") or "task_verify"),
        )
    }
    matrix = result.get("requirement_results")
    matrix = matrix if isinstance(matrix, list) else []
    by_id = {
        str(item.get("acceptance_id") or ""): item
        for item in criteria if isinstance(item, Mapping)
    }
    for row in matrix:
        if not isinstance(row, Mapping):
            continue
        acceptance_id = str(row.get("acceptance_id") or "")
        criterion = by_id.get(acceptance_id)
        if criterion is None:
            continue
        if row.get("verification_owner") != criterion.get("verification_owner", "task_verify"):
            raise VerificationResultError(f"{acceptance_id} verification owner mismatch")
        if row.get("status") in {"passed", "waived"} and not acceptance_required_for_stage(
            criterion, verification_owner=str(result.get("verification_owner") or "task_verify"),
        ):
            raise VerificationResultError(f"{acceptance_id} belongs to later verification; cannot declare {row['status']}")
    ids = [
        str(item.get("acceptance_id") or "")
        for item in matrix
        if isinstance(item, Mapping)
    ]
    duplicates = sorted({item for item in ids if item and ids.count(item) > 1})
    if duplicates:
        raise VerificationResultError(
            "requirement matrix contains duplicate acceptance ids: "
            + ", ".join(duplicates)
        )
    missing = sorted(mandatory - set(ids))
    unknown = sorted(set(ids) - {
        str(item.get("acceptance_id") or "")
        for item in criteria
        if isinstance(item, Mapping)
    })
    if missing:
        raise VerificationResultError(
            "requirement matrix misses mandatory acceptance ids: "
            + ", ".join(missing)
        )
    if unknown:
        raise VerificationResultError(
            "requirement matrix has unknown acceptance ids: "
            + ", ".join(unknown)
        )
    if result.get("verdict") == "passed":
        incomplete = sorted(
            str(row.get("acceptance_id")) for row in matrix
            if row.get("acceptance_id") in mandatory and row.get("status") != "passed"
        )
        if incomplete:
            raise VerificationResultError("mandatory acceptance did not pass: " + ", ".join(incomplete))


def _aggregate_requirement_evidence(result: dict[str, Any]) -> None:
    """Promote row evidence into the report envelope without losing detail."""

    matrix = result.get("requirement_results")
    if not isinstance(matrix, list):
        return
    for key in ("evidence_refs", "reproduction_commands"):
        if _string_list(result.get(key)):
            continue
        values: list[str] = []
        for item in matrix:
            if not isinstance(item, Mapping):
                continue
            for value in _string_list(item.get(key)):
                if value not in values:
                    values.append(value)
        result[key] = values
    if _list(result.get("findings")):
        return
    findings: list[Any] = []
    for item in matrix:
        if not isinstance(item, Mapping):
            continue
        findings.extend(_list(item.get("findings")))
    result["findings"] = findings


def _list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return list(value)
    if value in (None, ""):
        return []
    return [value]


def _string_list(value: Any) -> list[str]:
    return [str(item).strip() for item in _list(value) if str(item).strip()]


__all__ = [
    "COMPLETED_VERDICTS",
    "EXECUTION_STATUSES",
    "REQUIREMENT_STATUSES",
    "SCHEMA_VERSION",
    "VerificationResultError",
    "failed_acceptance_ids",
    "normalize_verification_result",
    "recovery_owner",
    "validate_verification_result",
    "validate_verification_acceptance",
    "verification_findings_from_payload",
    "verification_result_from_payload",
    "verification_rework_items_from_payload",
    "verification_rework_paths_from_payload",
]
