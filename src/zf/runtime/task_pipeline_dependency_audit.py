"""Bind unpinned read-only audits to proven dependency integrations."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from zf.runtime.task_pipeline_contexts import task_pipeline_generation_contexts


def dependency_audit_target(
    runtime: Any, *, task: Any, context: Mapping[str, Any], baseline: str,
) -> str:
    """Select the newest required integration, independent of unrelated later work."""
    from zf.runtime.task_contract_snapshot import effective_contract_revision
    from zf.runtime.task_pipeline_freeze_receipts import collect_freeze_receipts
    from zf.runtime.task_pipeline_runtime import TaskPipelineWaiting
    from zf.runtime.task_pipeline_terminal import _commit_is_ancestor

    deps = sorted(set(task.blocked_by))
    events = runtime.event_log.read_all()
    run_id = str(context.get("workflow_run_id") or "")
    contexts = task_pipeline_generation_contexts(events)
    if not run_id or any(contexts.get(key, {}).get("workflow_run_id") != run_id for key in deps):
        raise TaskPipelineWaiting(
            "waiting_for_dependency_integration", "Dependency outside the admitted workflow run",
        )
    # Use the same TaskRef, rolling smoke and candidate ancestry checks as freeze.
    collected = collect_freeze_receipts(
        runtime, events=events, workflow_run_id=run_id, task_ids=deps, task_contexts=contexts,
    )
    if not collected or set(collected[1]) != set(deps):
        raise TaskPipelineWaiting(
            "waiting_for_dependency_integration", "Missing or stale integration receipt for " + ", ".join(deps),
        )
    root = Path(runtime.project_root)
    target = baseline
    for _, receipt, _ in collected[0]:
        upstream = runtime.task_store.get(receipt["task_id"])
        if upstream is None or receipt["contract_revision"] != effective_contract_revision(upstream):
            raise TaskPipelineWaiting(
                "waiting_for_dependency_integration", "Dependency contract changed after integration",
            )
        head = str(receipt["new_candidate_head"])
        if _commit_is_ancestor(root, ancestor=target, descendant=head):
            target = head
        elif not _commit_is_ancestor(root, ancestor=head, descendant=target):
            raise TaskPipelineWaiting(
                "waiting_for_dependency_integration", "Audit base and dependency commits do not share a linear history",
            )
    return target


REBIND_REASON = "verify_only_dependency_target_changed: "


def supersede_baseline_audit(
    runtime: Any, *, task: Any, context: Mapping[str, Any],
    operations: list[dict[str, Any]],
) -> None:
    """Recover a settled legacy baseline audit only when the target was wrong."""
    from zf.runtime.sidecar_refs import SidecarRefError, hydrate_sidecar_ref
    from zf.runtime.task_contract_snapshot import effective_contract_revision
    from zf.runtime.task_pipeline_entry import task_pipeline_entry_target
    from zf.runtime.task_pipeline_runtime import TaskPipelineWaiting
    from zf.runtime.workflow_operation import WorkflowOperationService

    if not getattr(task, "blocked_by", None) or getattr(task, "active_dispatch_id", ""):
        return
    rows = [op for op in operations if op.get("task_id") == task.id]
    if not rows or any(op.get("task_pipeline_stage") != "verify"
                       or op.get("status") not in {"settled", "superseded"} for op in rows):
        return
    op = max(rows, key=lambda row: int(row.get("operation_generation") or 1))
    if (op.get("status") != "settled" or not op.get("call_result_admitted_event_id")
            or op.get("semantic_verdict") not in {"passed", "rejected"}):
        return
    base = context.get("dispatch_base_commit")
    descriptor = op.get("admitted_control_result_ref")
    if not base or not isinstance(descriptor, Mapping) or not descriptor.get("sha256"):
        return
    try:
        body = hydrate_sidecar_ref(runtime.state_dir, dict(descriptor)).payload
    except (SidecarRefError, OSError, ValueError):
        return
    if (not isinstance(body, Mapping) or body.get("schema_version") != "verification-result.v1"
            or body.get("target_commit") != base or body.get("verdict") != op["semantic_verdict"]
            or body.get("contract_revision") != effective_contract_revision(task)
            or not body.get("attempt_id") or body["attempt_id"] != op.get("active_attempt_id")
            or any(not body.get(k) or body[k] != op.get(k) for k in (
                "workflow_run_id", "task_id", "task_map_generation", "operation_id",
                "operation_generation", "request_hash"))):
        return
    entry = runtime._task_ref_entry(task.id)
    if not entry or entry.get("source_commit") != base:
        return
    try:
        expected = task_pipeline_entry_target(
            task, context, project_root=Path(runtime.project_root), runtime=runtime,
        )
    except (ValueError, TaskPipelineWaiting):
        return
    if expected == base:
        return
    WorkflowOperationService(
        state_dir=runtime.state_dir, event_log=runtime.event_log, event_writer=runtime.event_writer,
    ).supersede(
        task_id=task.id, operation_id=op["operation_id"], request_hash=op["request_hash"],
        workflow_run_id=op["workflow_run_id"], correlation_id=op["workflow_run_id"],
        reason=f"{REBIND_REASON}{base} -> {expected}", causation_id=op["call_result_admitted_event_id"],
    )
