"""Mechanical consistency for completed Tasks outside a writer refresh."""
from collections.abc import Mapping
from pathlib import Path

from zf.core.task.store import TaskStore


def _prior_writer_scope(state_dir: Path, previous: Mapping, trigger: Mapping, run_id: str) -> Mapping:
    """Resolve an authorized successor against the pinned parent for the preservation check."""
    if trigger.get("resume_scope") != "gap_tasks_only" or not trigger.get("rework_of"):
        return trigger
    from zf.core.events import EventLog
    from zf.runtime.canonical_gap_rows import canonical_gap_rows
    from zf.runtime.module_gap_replacement import select_successor_base_commit

    source = next((e for e in EventLog(state_dir / "events.jsonl").read_all()
                   if e.id == trigger["rework_of"] and e.origin == "kernel" and e.type == "task_map.ready"), None)
    if source is None:
        return trigger
    amendment = source.payload
    summary = amendment.get("rework_summary") or {}
    selected_ids = amendment.get("task_ids")
    if (amendment.get("workflow_run_id") != run_id or amendment.get("resume_scope") != "gap_tasks_only"
            or not trigger.get("task_map_generation")
            or amendment.get("supersedes_task_map_generation") != trigger["task_map_generation"]
            or not trigger.get("task_map_ref") or amendment.get("amend_of") != trigger["task_map_ref"]
            or not isinstance(summary, Mapping) or summary.get("preserve_task_rows") is not True
            or not isinstance(summary.get("gap_tasks"), list) or not isinstance(selected_ids, list)
            or not selected_ids or not all(isinstance(task, str) for task in selected_ids)
            or selected_ids != trigger.get("task_ids")):
        return trigger
    rows = canonical_gap_rows(previous, summary["gap_tasks"], target_commit=select_successor_base_commit(amendment))
    parents = {row["task_id"]: row["supersedes_task_ids"][0] for row in rows}
    if set(selected_ids) != set(parents) or len(selected_ids) != len(rows) or len(set(parents.values())) != len(rows):
        return trigger
    return {**trigger, "task_ids": [parents[task] for task in selected_ids]}


def preserved_task_errors(*, state_dir: Path, previous: Mapping, current: Mapping,
                          trigger: Mapping) -> list[dict[str, str]]:
    # A rejected candidate is not an authoritative preservation baseline. Nor
    # does an input/read scope grant permission to redispatch completed Tasks.
    run_id = str(trigger.get("workflow_run_id") or trigger.get("trace_id") or "")
    if not run_id or not all(trigger.get(key) for key in (
        "plan_artifact_package_ref", "plan_artifact_package_digest",
    )):
        return []
    from zf.runtime.writer_fanout_admission import select_writer_task_items, writer_task_items

    try:
        scope = _prior_writer_scope(state_dir, previous, trigger, run_id)
        selected, _, _, _ = select_writer_task_items(dict(previous), writer_task_items(dict(previous)), scope)
    except (RuntimeError, ValueError) as exc:
        return [{"code": "preserved_task_scope_unresolved", "field": "trigger_payload.task_ids",
                 "message": "Cannot bind preservation scope to the pinned Plan: " + str(exc)}]
    # Candidate-authored amend/resume_scope must not exempt a previously
    # retained Task. Successors of selected predecessors still follow normal
    # writer admission; this comparison does not grant them edit authority.
    selected_ids = {row["task_id"] for row in selected}
    rows = {str(row.get("task_id") or row.get("id") or ""): row
            for row in current.get("tasks", []) if isinstance(row, Mapping)}
    store = TaskStore(state_dir / "kanban.json")
    errors = []
    for row in previous.get("tasks", []):
        if not isinstance(row, Mapping):
            continue
        task_id = str(row.get("task_id") or row.get("id") or "")
        if not task_id or task_id in selected_ids:
            continue
        task = store.get(task_id)
        if task is None or task.status != "done" or task.contract is None:
            continue
        if task.contract.evidence_contract.get("workflow_run_id") != run_id:
            continue
        if rows.get(task_id) != row:
            errors.append({"code": "preserved_task_changed", "field": f"task_map.tasks[{task_id}]",
                "message": "Completed Task is outside the selected writer refresh but its bound Plan row "
                "changed or disappeared. Restore the pinned row, or have the decision owner explicitly "
                "include its replacement/revalidation in the recovery scope; prior completion is not "
                "evidence for a changed contract."})
    return errors
