"""Bind the execution graph and delivery card to a rejected discovery amendment."""

from zf.core.events import ZfEvent
from zf.runtime.stage_replan_generation import completed_owner_replans


def _rejected_maps(events: list[ZfEvent], run: str) -> dict[str, ZfEvent]:
    ready, rejected = {}, {}
    for event in events:
        data = event.payload
        if event.origin != "kernel" or not run or data.get("workflow_run_id") != run:
            continue
        if (event.type == "task_map.ready" and data.get("source") == "gap_plan_bridge"
                and data.get("gap_event_type") == "flow.gap_plan.ready"
                and data.get("resume_scope") == "gap_tasks_only" and data.get("task_map_generation")):
            ready[event.id] = event
        elif event.type == "plan.artifact_package.rejected" and data.get("mode") == "blocking":
            draft = ready.get(str(data.get("source_event_id") or ""))
            if (draft and event.causation_id == draft.id
                    and data.get("task_map_generation") == draft.payload["task_map_generation"]):
                rejected[draft.id] = draft
    return rejected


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


def owner_discovery_retries(events: list[ZfEvent], run: str) -> dict[str, tuple[ZfEvent, ZfEvent]]:
    """Resolve an authorized admission retry back to its original discovery reader."""
    if not any(e.type == "runtime.action.completed" and e.payload.get("action") == "stage-replan-new-generation"
               for e in events):
        return {}
    rejected = _rejected_maps(events, run)
    if not rejected:
        return {}
    by_id = {event.id: event for event in events}
    matches = {}
    for receipt in completed_owner_replans(events, run):
        data = receipt.payload
        request = by_id.get(str(receipt.causation_id))
        failure = by_id.get(str(data.get("source_failure_event_id")))
        if (not request or request.type != "flow.discovery.requested" or not failure
                or failure.type != "flow.discovery.failed" or failure.origin != "kernel"
                or failure.payload.get("failure_scope") != "plan_admission"):
            continue
        draft = rejected.get(str(failure.causation_id))
        if (not draft or draft.id != failure.payload.get("trigger_event_id")
                or draft.id != request.payload.get("rework_of")
                or type(request.payload.get("rework_attempt")) is not int or request.payload["rework_attempt"] < 1):
            continue
        gap = by_id.get(str(draft.payload.get("source_event_id")))
        finding = by_id.get(str(gap.causation_id)) if gap else None
        if (not gap or gap.type != "flow.gap_plan.ready" or gap.origin != "kernel"
                or gap.id != request.payload.get("source_event_id") or gap.payload.get("source") != "flow_discovery_bridge"
                or not finding or finding.type != "flow.discovery.failed" or finding.origin != "kernel"
                or finding.id != gap.payload.get("source_event_id") or not finding.payload.get("fanout_id")
                or not finding.payload.get("stage_id") or finding.payload["stage_id"] != failure.payload.get("stage_id")):
            continue
        if (all(e.payload.get("workflow_run_id") == run for e in (request, gap, finding))
                and draft.payload.get("supersedes_task_map_generation") == gap.payload.get("task_map_generation")
                == request.payload.get("task_map_generation")
                and draft.payload.get("candidate_head_commit") == gap.payload.get("candidate_head_commit")
                == request.payload.get("candidate_head_commit")):
            matches[request.id] = (request, finding)
    return matches
