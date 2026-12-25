"""Bind a Light Judge gap to its single existing implementation task."""

from __future__ import annotations

from zf.core.events import ZfEvent


def light_gap_tasks(events: list[ZfEvent], config: object) -> dict[str, str]:
    """A Light controller has no plan synthesis stage. Only an admitted gap can reopen its task."""
    workflow = getattr(config, "workflow", None)
    metadata = getattr(workflow, "flow_metadata", {}) or {}
    if (metadata.get("topology") != "light" or metadata.get("flow_kind") not in {"issue", "prd"}
            or getattr(getattr(workflow, "admission_replan", None), "enabled", False)):
        return {}
    from zf.runtime.goal_task_verify_evidence import light_review_candidate

    closed = {}
    synthesized = {}
    gaps = {}
    current = {}
    for i, event in enumerate(events):
        if getattr(event, "origin", "") != "kernel" or not isinstance(event.payload, dict):
            continue
        p = event.payload
        run = p.get("workflow_run_id")
        if not isinstance(run, str) or not run or p.get("flow_kind") != metadata["flow_kind"]:
            continue
        if event.type in {"flow.goal.closed", "goal.closure.synthesized", "goal.closure.blocked", "goal.closure.superseded"}:
            gaps.pop(current.pop(run, ""), None)
        if event.type == "flow.goal.closed":
            synthesized.pop(run, None)
            closed[run] = p
        elif event.type == "goal.closure.synthesized":
            synthesized[run] = event
        elif event.type == "goal.closure.rejected" and run in closed and run in synthesized:
            source = synthesized[run]
            result = p.get("goal_closure_result")
            if (source.id != event.causation_id or source.id != p.get("source_event_id")
                    or not isinstance(result, dict) or result != source.payload.get("goal_closure_result")
                    or result.get("verdict") != "rejected" or result.get("recommended_action") != "gap_plan"
                    or not result.get("open_gap_refs") or not result.get("summary")
                    or not p.get("admitted_call_result_ref")
                    or p["admitted_call_result_ref"] != source.payload.get("admitted_call_result_ref")
                    or any(not p.get(k) or p[k] != result.get(k) or p[k] != closed[run].get(k) for k in (
                        "workflow_run_id", "target_commit", "candidate_ref", "task_map_generation",
                        "goal_claim_set_digest", "closure_fact_digest"))):
                continue
            candidate = light_review_candidate(events[:i], closed[run].get("judge_batch_admissions") or {},
                                               run, p["task_map_generation"], p["target_commit"])
            if not candidate or not p.get("pdd_id") or p["pdd_id"] != candidate.payload.get("pdd_id"):
                continue
            tasks = candidate.payload.get("completed_task_ids")
            if isinstance(tasks, list) and len(tasks) == 1 and isinstance(tasks[0], str) and tasks[0]:
                current[run] = event.id
                gaps[event.id] = tasks[0]
    return gaps
