"""Check a Light PRD against the writer policy before offering a single task."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from zf.core.workflow.flow_metadata import flow_metadata_for


def light_prd_limits(config: Any) -> dict[str, int]:
    metadata = flow_metadata_for(config, "prd") if config else {}
    if metadata.get("flow_kind") != "prd" or metadata.get("topology") != "light":
        return {}
    return blocking_writer_limits(config)


def blocking_writer_limits(config: Any) -> dict[str, int]:
    units = getattr(config.workflow, "work_units", None)
    split = getattr(units, "split_quality", None)
    if not getattr(units, "enabled", False) or getattr(split, "mode", "") != "blocking":
        return {}
    return {key: int(getattr(split, key)) for key in ("max_acceptance_criteria", "max_scope_files")
            if getattr(split, key, 0)}


def light_prd_conflict(limits: dict[str, int], criteria: list, scope: list) -> dict[str, Any]:
    """Use the same mechanical check as admission, including strict greater-than limits."""
    if not limits:
        return {}
    from zf.runtime.writer_fanout_admission import writer_task_map_policy_errors

    errors = writer_task_map_policy_errors(
        [{"task_id": "Light PRD", "acceptance_criteria": criteria, "allowed_paths": scope}],
        work_units_config={"enabled": True, "split_quality": {"mode": "blocking", **limits}},
    )
    if not errors:
        return {}
    return {
        "code": "light_prd_split_required",
        "message": "; ".join(errors) + ". Review a full PRD workflow to split the work.",
        "criteria_count": len(criteria), "scope_count": len(scope), **limits,
    }


def task_light_conflict(limits: dict[str, int], task: Any) -> dict[str, Any]:
    if not task or not limits:
        return {}
    return light_prd_conflict(limits, task.contract.acceptance_criteria or [], task.contract.scope or [])


def check_preview_task(config: Any, state_dir: Path, task_id: str) -> dict[str, Any]:
    """Bind the policy to the selected candidate and the current Task, including direct previews."""
    from zf.core.task.store import TaskStore

    limits = light_prd_limits(config)
    if not limits or not task_id:
        return {}
    conflict = task_light_conflict(limits, TaskStore(state_dir / "kanban.json").get(task_id))
    if conflict:
        return {"severity": "STOP", "kind": conflict["code"], "message": conflict["message"],
                "safe_auto_fix": False}
    return {}
