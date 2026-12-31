"""Prove a retained Task's dependency adoption on an admitted descendant Plan."""

from pathlib import Path

from zf.runtime.gap_plan_baseline import require_unchanged_gap_inputs
from zf.runtime.goal_retained_task_settlement import _task_map, _task_rows
from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
from zf.runtime.task_map_successor import task_map_supersedes_task_ids


def admitted_gap_dependencies(state: Path, events: list, parent: dict, admission, child: str) -> list[str]:
    """Check the actual adoption before trusting a later generation's integrations."""
    run = parent["workflow_run_id"]
    plan = admission.payload

    def load(binding):
        package = hydrate_plan_artifact_package(state, {
            "ref": binding["plan_artifact_package_ref"], "sha256": binding["plan_artifact_package_digest"],
        }, validate_ports=False)
        if (package["workflow_run_id"] != run or package["task_map_generation"] != binding["task_map_generation"]
                or sum(p["logical_name"] == "task_map" for p in [*package["produced"], *package["inherited"]]) != 1):
            raise ValueError("Candidate dependency has an ambiguous Plan identity")
        return package

    old, new = load(parent), load(plan)
    previous_port, before = _task_map(state, old)
    port, after = _task_map(state, new)
    amend = after.get("amend") or {}
    selected = set(plan.get("task_ids") or [])
    removed = set(amend.get("superseded_task_ids") or [])
    if (admission.type != "task.pipeline.generation.admitted" or admission.origin != "kernel"
            or plan.get("workflow_run_id") != run or child in selected or not selected or not removed
            or new.get("supersedes_package_digest") != parent["plan_artifact_package_digest"]
            or new.get("supersedes_package_ref") != parent["plan_artifact_package_ref"]
            or (port["ref"], port["sha256"]) != (plan["task_map_ref"], plan["task_map_digest"])
            or amend.get("supersedes_task_map_ref") != previous_port["ref"]
            or amend.get("kind") not in {"goal_gap", "module_parity_gap"}
            or selected != set(amend.get("gap_task_ids") or [])):
        raise ValueError("Candidate dependency lacks a direct admitted gap amendment")
    require_unchanged_gap_inputs(state, old, [new], {child})
    original, current = _task_rows(before), _task_rows(after)
    if (selected & original.keys() or not removed <= original.keys() or removed & current.keys()
            or not selected <= current.keys()
            or {p for tid in selected for p in task_map_supersedes_task_ids(current[tid])} != removed):
        raise ValueError("Candidate dependency replacement set differs from its amendment")
    prior = original[child].get("blocked_by", [])
    updated = current[child].get("blocked_by", [])
    if prior != updated:
        adopted = any(e.type == "task.updated" and e.origin == "kernel" and e.task_id == child
                      and e.correlation_id == run and e.payload.get("source") == "gap_task_map_dependency_adoption"
                      and e.payload.get("task_map_ref") == port["ref"]
                      and removed <= set(e.payload.get("superseded_task_ids") or [])
                      and e.payload.get("previous_blocked_by") == prior
                      and e.payload.get("updates") == {"blocked_by": updated} for e in events)
        cancelled = {e.task_id for e in events if e.type == "task.superseded" and e.origin == "kernel"
                     and e.payload.get("workflow_run_id") == run and e.payload.get("status") == "cancelled"
                     and e.payload.get("source") == "writer_task_map_adoption"
                     and e.payload.get("superseded_by_task_map_ref") == port["ref"]
                     and e.task_id in (e.payload.get("superseded_task_ids") or [])}
        if not adopted or not (set(prior) & removed) <= cancelled:
            raise ValueError("Candidate dependency change lacks kernel adoption: " + child)
    return updated
