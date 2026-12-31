"""Keep rejected discovery amendments out of the current execution graph."""

from zf.core.events import ZfEvent
from zf.runtime.discovery_recovery import _rejected_maps


def _rejected_same_map_retry(latest: dict, parent: dict, scoped, run: str) -> ZfEvent | None:
    """A failed child retry can echo the admitted map without replacing it."""
    if not run or not all(parent.get(k) and latest.get(k) == parent[k]
                          for k in ("ref", "digest", "task_map_generation")):
        return None
    admitted = ready = None
    for _, event in scoped:
        data = event.payload
        if event.origin != "kernel" or data.get("workflow_run_id") != run:
            continue
        if (event.id == parent["event_id"] and event.type == "task.pipeline.generation.admitted"
                and data.get("task_map_digest") == parent["digest"]):
            admitted = event
        elif (admitted and event.id == latest["event_id"] and event.type == "task_map.ready"
                and data.get("task_map_generation") == parent["task_map_generation"]
                and data.get("task_map_digest") == parent["digest"] and data.get("rework_of")
                and data.get("resume_scope") == "failed_children_only" and data.get("stage_id")):
            ready = event
        elif (ready and event.type == "prd.plan.failed" and data.get("failure_scope") == "plan_admission"
                and event.causation_id == ready.id == data.get("trigger_event_id")
                and data.get("stage_id") == ready.payload["stage_id"]
                and data.get("resume_scope") == ready.payload["resume_scope"]
                and data.get("task_map_ref") == parent["ref"]
                and (not data.get("task_map_digest") or data["task_map_digest"] == parent["digest"])):
            return event
    return None


def execution_version(versions, scoped, run, diagnostics):
    """Keep rejected drafts in history without replacing their admitted execution graph."""
    latest = versions[-1]
    if latest["admitted"]:
        return latest
    draft = _rejected_maps([event for _, event in scoped], run).get(latest["event_id"])
    parent = next((v for v in reversed(versions) if v["admitted"]), None)
    if parent and (failure := _rejected_same_map_retry(latest, parent, scoped, run)):
        diagnostics.append(f"重试计划未通过准入，当前显示已准入的任务图。记录 {failure.id}")
        return parent
    if (draft and parent and parent["task_map_generation"]
            and draft.payload.get("supersedes_task_map_generation") == parent["task_map_generation"]
            and draft.payload.get("amend_of") == parent["ref"]):
        diagnostics.append(f"返工计划未通过准入，当前显示上一版已准入的任务图。记录 {draft.id}")
        return parent
    return latest
