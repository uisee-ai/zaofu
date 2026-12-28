"""Bind a cancelled Task stage to the owner's amendment of its Run budget."""
from typing import Any, Mapping

from zf.core.events.model import ZfEvent
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.run_scope import run_aliases
from zf.runtime.task_pipeline_contexts import task_pipeline_generation_contexts


def run_budget_amendment(events: list[ZfEvent], op: Mapping[str, Any]) -> ZfEvent | None:
    """A Run amendment may restore only the stages cancelled by that exact stop."""
    from zf.runtime.workflow_budget_guard import _effective_run_limits, _exceeded_dimensions
    from zf.runtime.workflow_operation_task_pipeline import _budget_patch_covers_exceeded_dimensions

    run, task = op.get("workflow_run_id"), op.get("task_id")
    if (not run or not task or op.get("operation_type") != "task-stage"
            or not op.get("task_pipeline_stage") or not op.get("task_map_generation")
            or not op.get("started_event_id") or not op.get("active_attempt_id")
            or not str(op.get("reason") or "").startswith("workflow_budget_exceeded:")):
        return None

    entry = build_run_admission_projection(events).runs.get(run)
    if not entry or entry.status != "running" or not entry.admitted_event_id:
        return None
    scoped = [e for e in events if e.payload.get("workflow_run_id") == run]
    index = {e.id: i for i, e in enumerate(scoped)}
    if any(key not in index for key in (entry.admitted_event_id, op["last_event_id"], op["started_event_id"])):
        return None
    admission = scoped[index[entry.admitted_event_id]]
    stop = scoped[index[op["last_event_id"]]]
    if (stop.type != "workflow.operation.cancelled" or stop.origin != "kernel"
            or stop.causation_id not in index or admission.origin != "kernel"
            or any(not op.get(k) or stop.payload.get(k) != op[k]
                   for k in ("operation_id", "task_id", "request_hash", "reason"))):
        return None
    budget = scoped[index[stop.causation_id]]
    if (budget.type != "workflow.budget.exceeded" or budget.origin != "kernel"
            or budget.payload.get("scope") != "run" or budget.payload.get("scope_id") != run
            or not (index[admission.id] < index[op["started_event_id"]] < index[budget.id] < index[stop.id])):
        return None

    # Use the guard's validated revision, including limits not touched by the owner.
    limits, revision = _effective_run_limits(
        events, admitted_event=admission, workflow_run_id=run, configured_run_limits={}, aliases=run_aliases(events),
    )
    if revision not in index or index[revision] <= index[stop.id]:
        return None
    decision = scoped[index[revision]]
    body = decision.payload
    if (decision.actor != "operator" or decision.origin not in {"", "kernel"}
            or body.get("run_id") != run or body.get("source") != "zf_goal_cli"
            or body.get("status") != "active" or not str(body.get("reason") or "").strip()
            or body.get("operation_limits_patch")):
        return None
    measurement = budget.payload.get("measurement")
    if (not isinstance(measurement, dict)
            or not _budget_patch_covers_exceeded_dimensions(body["run_limits_patch"], budget.payload)
            or _exceeded_dimensions(limits, measurement)):
        return None
    blocks = [e for e in scoped[index[stop.id] + 1:] if e.type == "run.goal.blocked"]
    if (not blocks or blocks[-1].origin != "kernel" or blocks[-1].causation_id != budget.id
            or index[blocks[-1].id] >= index[revision]):
        return None

    # A partial replan for another Task is independent. Never revive a retired
    # Task or an attempt superseded by a new dispatch in the same slot.
    context = task_pipeline_generation_contexts(e for e in scoped if e.origin == "kernel").get(task, {})
    if (context.get("task_map_generation") != op["task_map_generation"] or context.get("completion_reuse_ref")
            or index[context["generation_admitted_event_id"]] >= index[op["started_event_id"]]):
        return None
    for event in scoped[index[stop.id] + 1:]:
        if event.origin != "kernel" or (event.task_id or event.payload.get("task_id")) != task:
            continue
        if event.type in {"task.done", "task.cancelled", "task.superseded",
                          "task.pipeline.stage.dispatched", "workflow.operation.requested",
                          "workflow.operation.started", "workflow.operation.redrive_admitted"}:
            return None
    return decision
