"""Pinned Plan candidate validation shared by validate and submit."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from zf.core.events.model import ZfEvent
from zf.runtime.call_result_adapters import ControlResultAdapterRegistry


def _inline_plan_preflight_report(state_dir: Path, operation: Mapping[str, Any],
                                  report: Mapping[str, Any]) -> Mapping[str, Any]:
    """A legacy template seeded an output path before inline materialization."""
    from zf.runtime.task_map import resolve_artifact_file
    from zf.runtime.task_map_mechanical_gate import TASK_MAP_REF_PREFILL, uses_inline_task_map

    metadata = operation["plan_candidate_validation"].get("metadata") or {}
    if (report.get("task_map_ref") != TASK_MAP_REF_PREFILL or not uses_inline_task_map(metadata)
            or any(report.get(key) for key in ("task_map_digest", "task_map_sha256", "task_map_generation"))):
        return report
    maps = [p for p in report.get("plan_ports") or []
            if isinstance(p, Mapping) and p.get("logical_name") == "task_map"]
    if (len(maps) != 1 or not isinstance(maps[0].get("body"), Mapping) or not maps[0]["body"]
            or any(maps[0].get(key) for key in ("ref", "sha256", "digest"))):
        return report
    path = resolve_artifact_file(TASK_MAP_REF_PREFILL, state_dir=state_dir, project_root=operation["project_root"])
    if path.exists() or path.is_symlink():
        return report  # Existing producers must resolve and agree byte-for-byte after JSON normalization.
    return {key: value for key, value in report.items() if key != "task_map_ref"}


def legacy_plan_candidate_issues(
    state_dir: Path, operation: Mapping[str, Any], report: Mapping[str, Any],
) -> list[dict[str, str]]:
    """Check the signed Planner's map before aggregation, leaving other team reports alone."""
    from zf.runtime.plan_candidate_preflight import evaluate_plan_candidate_preflight

    if report.get("verdict") != "passed":
        return []
    ports = report.get("plan_ports")
    if not (report.get("task_map_ref") or "task_map" in report or (
        isinstance(ports, list) and any(isinstance(p, Mapping) and p.get("logical_name") == "task_map" for p in ports)
    )):
        return []
    context = operation["plan_candidate_validation"]
    try:
        report = _inline_plan_preflight_report(state_dir, operation, report)
        preflight = evaluate_plan_candidate_preflight(
            state_dir=state_dir, project_root=operation["project_root"], reports=[{"report": report}],
            manifest=context["manifest"], metadata=context.get("metadata"),
            writer_policy=context.get("writer_policy"), review_input_limits=context.get("review_input_limits"),
        )
        return preflight["errors"]
    except (KeyError, OSError, TypeError, ValueError) as exc:
        return [{"field": "task_map", "code": "task_map_invalid", "message": str(exc)}]


def validate_plan_candidate_semantic(
    *,
    state_dir: Path,
    request: Mapping[str, Any],
    semantic: Mapping[str, Any],
    profile_id: str,
    project_root: Path,
) -> dict[str, Any] | None:
    inline_review = "review_draft" in semantic and semantic.get("candidate_kind") in ("diagnosis_review", "owner_review")
    if semantic.get("candidate_kind") == "diagnosis_review" or inline_review:
        from zf.runtime.plan_candidate_owner_review import diagnosis_request_matches

        if not diagnosis_request_matches(request, profile_id) or semantic.get("execution_status") != "completed":
            return {"schema_version": "plan-candidate-preflight.v1", "status": "failed",
                    "candidate_kind": "diagnosis_review", "execution_ready": False,
                    "errors": [{"code": "diagnosis_review_candidate_invalid", "field": "candidate_kind",
                                "message": "requires a completed artifact on its signed zero-Writer Planner operation"}]}
    validation = request.get("plan_candidate_validation")
    if not isinstance(validation, Mapping):
        return None
    if profile_id != "workflow-read":
        _raise_submit_error(
            "plan_candidate_profile_invalid",
            "Plan candidate validation requires the workflow-read profile",
        )
    manifest = validation.get("manifest")
    if not isinstance(manifest, Mapping):
        _raise_submit_error(
            "plan_candidate_context_invalid",
            "operation has no pinned Plan candidate manifest",
        )
    metadata = validation.get("metadata")
    if metadata is not None and not isinstance(metadata, Mapping):
        _raise_submit_error(
            "plan_candidate_context_invalid",
            "operation Plan candidate metadata must be an object",
        )
    writer_policy = validation.get("writer_policy")
    if writer_policy is not None and not isinstance(writer_policy, Mapping):
        _raise_submit_error(
            "plan_candidate_context_invalid",
            "operation Plan candidate writer policy must be an object",
        )
    if str(semantic.get("execution_status") or "").lower() == "failed":
        from zf.runtime.workflow_read_result import normalize_workflow_read_result

        event_type = str(request.get("canonical_failure_event") or "")
        if not event_type:
            _raise_submit_error(
                "canonical_event_missing", "operation has no canonical_failure_event",
            )
        identity = dict(request.get("result_identity") or {})
        report, issues = normalize_workflow_read_result(ZfEvent(
            type=event_type, payload={"report": {**dict(semantic), **identity}},
        ))
        # A valid failure report is admissible without a successful Plan. It
        # still follows the signed failure event and normal typed-result gates.
        if report["execution_status"] == "failed":
            return {
                "schema_version": "semantic-result-preflight.v1",
                "status": "failed" if issues else "passed",
                "profile_id": profile_id,
                "execution_status": "failed",
                "errors": issues,
            }
    from zf.runtime.plan_candidate_preflight import evaluate_plan_candidate_preflight

    result = evaluate_plan_candidate_preflight(
        state_dir=Path(state_dir),
        project_root=Path(project_root),
        reports=[{"report": semantic}],
        inline_review=inline_review,
        manifest=dict(manifest),
        metadata=dict(metadata) if isinstance(metadata, Mapping) else None,
        writer_policy=(
            dict(writer_policy) if isinstance(writer_policy, Mapping) else None
        ),
        review_input_limits=validation.get("review_input_limits"),
    )
    if result.get("candidate_kind") in ("owner_review", "diagnosis_review"):
        return result  # A draft has no executable review package to estimate.
    from zf.runtime.plan_candidate_delivery_cost import candidate_delivery_cost

    result["input_cost"]["delivery_estimate"] = candidate_delivery_cost(
        state_dir=Path(state_dir), project_root=Path(project_root), request=request,
        semantic=semantic, execution_review=result["execution_review"],
        limits=validation.get("review_input_limits"),
    )
    return result


def validate_plan_synth_result(
    *,
    state_dir: Path,
    registry: ControlResultAdapterRegistry,
    event_type: str,
    operation: Mapping[str, Any],
    request: Mapping[str, Any],
    semantic: Mapping[str, Any],
    operation_id: str,
    role_instance: str,
    profile_id: str,
    revision: str,
) -> dict[str, Any]:
    """Run the Plan Synth typed-result checks without writing sidecars."""

    profile = registry.profile(profile_id, revision)
    identity = dict(request.get("result_identity") or {})
    identity.update({
        "workflow_run_id": str(operation.get("workflow_run_id") or ""),
        "operation_id": operation_id,
        "request_hash": str(operation.get("request_hash") or ""),
        "attempt_id": str(operation.get("active_attempt_id") or ""),
        "dispatch_id": str(operation.get("dispatch_id") or ""),
        "lease_id": str(operation.get("lease_id") or ""),
        "role_instance": role_instance,
        "output_profile_id": profile_id,
        "output_profile_revision": revision,
    })
    protected = {
        key: value for key, value in identity.items()
        if value not in (None, "")
    }
    event = ZfEvent(
        type=event_type,
        actor=role_instance,
        payload={
            **protected,
            profile.semantic_field: {**dict(semantic), **protected},
        },
    )
    adapter = registry.adapter_for(event)
    if adapter is None or adapter.adapter_id != profile.adapter_id:
        _raise_submit_error(
            "profile_adapter_invalid",
            f"no {profile.adapter_id!r} adapter for {event_type!r}",
        )
    _normalized, adapter_issues = adapter.normalize(event)
    errors = [dict(item) for item in adapter_issues]
    from zf.runtime.plan_synth_output_binding import plan_synth_output_binding_issues

    errors.extend(plan_synth_output_binding_issues(identity, semantic))
    from zf.runtime.plan_review_claims import review_claim_issues
    errors.extend(review_claim_issues(state_dir, request, semantic))

    execution_status = str(semantic.get("status") or "completed").lower()
    if execution_status not in {"completed", "failed", "failure"}:
        errors.append({
            "field": "status",
            "code": "plan_synth_status_invalid",
            "message": (
                "Plan Synth status must be completed or failed; "
                f"got {execution_status!r}"
            ),
        })
    recommendation = str(semantic.get("recommendation") or "").lower()
    if recommendation and recommendation not in {
        "approve", "reject", "needs_rework", "abstain",
    }:
        errors.append({
            "field": "recommendation",
            "code": "plan_synth_recommendation_invalid",
            "message": (
                "Plan Synth recommendation must be approve, reject, "
                "needs_rework, or abstain; "
                f"got {recommendation!r}"
            ),
        })

    report = semantic.get("report")
    if not isinstance(report, Mapping):
        errors.append({
            "field": "report",
            "code": "plan_synth_report_invalid",
            "message": "Plan Synth result requires a report object",
        })
    else:
        from zf.runtime.fanout import validate_fanout_report

        errors.extend(plan_synth_verdict_errors(semantic))
        report_validation = validate_fanout_report(
            dict(report),
            child_id="synth",
        )
        errors.extend({
            "field": "report",
            "code": "plan_synth_report_invalid",
            "message": diagnostic,
        } for diagnostic in report_validation.diagnostics)
        if semantic.get("findings") not in (None, []):
            top_level_report = dict(report)
            top_level_report["findings"] = semantic.get("findings")
            top_level_validation = validate_fanout_report(
                top_level_report,
                child_id="synth",
            )
            errors.extend({
                "field": "findings",
                "code": "plan_synth_report_invalid",
                "message": diagnostic,
            } for diagnostic in top_level_validation.diagnostics)

    return {
        "schema_version": "semantic-result-preflight.v1",
        "status": "failed" if errors else "passed",
        "profile_id": profile_id,
        "profile_revision": revision,
        "errors": errors,
    }


def plan_synth_verdict_errors(semantic: Mapping[str, Any]) -> list[dict[str, str]]:
    """Require authored review fields before normalization can apply defaults."""
    report = semantic.get("report")
    report = report if isinstance(report, Mapping) else {}
    return [
        {
            "field": f"report.{field}",
            "code": "plan_synth_verdict_required",
            "message": f"Plan Synth requires an explicit non-empty report.{field}",
        }
        for field in ("status", "recommendation", "summary")
        if not isinstance(report.get(field), str) or not report[field].strip()
    ]


def _raise_submit_error(code: str, message: str) -> None:
    # Imported lazily so result_submit can delegate here without import cycles.
    from zf.runtime.result_submit import ResultSubmitError

    raise ResultSubmitError(code, message)


__all__ = [
    "legacy_plan_candidate_issues",
    "plan_synth_verdict_errors",
    "validate_plan_candidate_semantic",
    "validate_plan_synth_result",
]
