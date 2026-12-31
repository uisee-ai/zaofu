"""Mechanical Plan approval waits shared by idle and recovery consumers."""

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.state.locks import locked_path


def has_pending_plan_approval(
    events: Iterable[ZfEvent], *, workflow_run_id: str = "",
) -> bool:
    from zf.runtime.plan_approval_replay import pending_plan_requests

    return any(
        not workflow_run_id or workflow_run_id in {
            str(event.payload.get(key) or '') for key in ('workflow_run_id', 'run_id', 'trace_id')
        } | {str(event.correlation_id or '')}
        for event in pending_plan_requests(events)
    )


def decide_pending_plan(
    writer: EventWriter,
    *,
    state_dir: Path,
    plan_id: str,
    event_type: str,
    payload: dict[str, Any],
    correlation_id: str | None = None,
    expected_request_id: str = "",
    project_root: Path | None = None,
) -> tuple[ZfEvent | None, str]:
    """Serialize operator decisions and bind them to an open Plan request."""
    if event_type not in {"plan.approved", "plan.rejected"}:
        raise ValueError("invalid plan decision event")
    with locked_path(Path(state_dir) / "locks" / "plan-approval-decisions"):
        from zf.runtime.plan_approval_replay import pending_plan_requests

        pending = next((event for event in pending_plan_requests(writer.event_log.read_all())
                        if str(event.payload.get("plan_id") or "") == plan_id), None)
        if pending is None:
            return None, "plan is not awaiting review"
        if expected_request_id and pending.id != expected_request_id:
            return None, "plan approval request has changed"
        request = pending.payload if isinstance(pending.payload, dict) else {}
        if event_type == "plan.approved" and request.get("plan_artifact_package_ref"):
            from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
            from zf.runtime.plan_preview_artifacts import read_preview_artifact, verify_review_task_map

            try:
                if not request.get("plan_artifact_package_digest"):
                    raise ValueError("plan package digest missing")
                package = hydrate_plan_artifact_package(state_dir, {
                    "ref": request["plan_artifact_package_ref"],
                    "sha256": request["plan_artifact_package_digest"],
                })
                plan_ref = request.get("plan_artifact_ref") or request.get("plan_ref")
                if plan_ref and not read_preview_artifact(
                    plan_ref, digest=request.get("plan_artifact_digest") or "",
                    state_dir=state_dir, project_root=project_root,
                ).strip():
                    raise ValueError("empty plan document")
                maps = [port for port in [*package["produced"], *package["inherited"]]
                        if port["logical_name"] == "task_map"]
                if request.get("task_map_ref"):
                    if len(maps) != 1:
                        raise ValueError("plan package task map missing")
                    verify_review_task_map(request, package, maps[0],
                                           state_dir=state_dir, project_root=project_root)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                return None, f"Plan approval evidence unavailable: {exc}"
        if "dispatch_task_ids" in payload:
            if event_type != "plan.rejected":
                return None, "dispatch scope changes require Plan rejection and a new review"
            from zf.runtime.plan_owner_dispatch_scope import dispatch_task_ids, validate_owner_dispatch_scope

            try:
                ids = dispatch_task_ids(payload["dispatch_task_ids"])
                validate_owner_dispatch_scope(state_dir, ids, request=request,
                                              events=writer.event_log.read_all())
            except ValueError as exc:
                return None, str(exc)
            payload = {**payload, "dispatch_task_ids": ids}
        if event_type == "plan.rejected" and "changed_task_ids" in payload:
            from zf.runtime.plan_revision_scope import validate_changed_task_ids

            try:
                payload = {**payload, "changed_task_ids": validate_changed_task_ids(
                    payload["changed_task_ids"], request=request, state_dir=state_dir,
                    project_root=project_root or state_dir.parent)}
            except (OSError, ValueError, KeyError, TypeError) as exc:
                return None, str(exc)
        if event_type == "plan.rejected" and payload.get("plan_review_ref"):
            from zf.runtime.plan_requirement_amendment import authorize_plan_review
            try:
                payload = {**payload, **authorize_plan_review(
                    state_dir, project_root or state_dir.parent, writer, pending, payload["plan_review_ref"])}
            except (OSError, ValueError) as exc:
                return None, str(exc)
        bound = {
            key: request[key]
            for key in ("stage_id", "trace_id", "pdd_id", "feature_id", "task_map_ref",
                        "digest_ref", "task_count", "workflow_run_id", "task_map_generation")
            if request.get(key) not in (None, "")
        }
        return writer.append(ZfEvent(
            type=event_type,
            origin="kernel",
            actor="operator",
            causation_id=plan_id,
            correlation_id=correlation_id,
            payload={**bound, **payload, "plan_id": plan_id, "request_event_id": pending.id},
        )), ""
