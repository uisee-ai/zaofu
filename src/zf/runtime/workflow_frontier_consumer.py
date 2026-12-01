"""Kernel/WRC consumer for the configured normal workflow frontier.

The frontier projection remains read-only and registered.  This module only
selects the existing continuation executor when ownership is explicitly
transferred to WRC; it does not create a second scheduler or state machine.
"""

from __future__ import annotations

from typing import Any

from zf.runtime.read_only_dynamic_continuation import (
    execute_read_only_continuation,
    pending_read_only_continuation_actions,
)
from zf.runtime.workflow_frontier_owner import normal_frontier_owner
from zf.runtime.workflow_runtime_types import WorkflowRuntimeDecision


def consume_wrc_normal_frontier(runtime: Any) -> list[WorkflowRuntimeDecision]:
    """Consume current registered frontier actions when WRC owns them."""

    from zf.core.workflow.flow_metadata import flow_metadata_for
    metadata = flow_metadata_for(runtime.config, "workflow")
    owner = normal_frontier_owner(runtime.config)
    if not metadata.get("program_control") and owner != "wrc":
        return []
    if runtime._dispatch_globally_paused():
        return []
    decisions: list[WorkflowRuntimeDecision] = []
    if metadata.get("program_control"):
        from zf.runtime.workflow_program_frontier import reconcile
        decisions.extend(reconcile(runtime,metadata))
    if owner != "wrc":
        return decisions
    from zf.runtime.software_program_wait import reconcile as reconcile_software_programs
    reconcile_software_programs(runtime, resume_readers=True)
    actions = pending_read_only_continuation_actions(
        runtime.state_dir,
        config=runtime.config,
        events=runtime.event_log.read_all(),
    )
    for action in actions:
        result = execute_read_only_continuation(
            runtime.state_dir,
            config=runtime.config,
            event_log=runtime.event_log,
            writer=runtime.event_writer,
            action=action,
            causation_id=str(action.get("source_event_id") or ""),
            project_root=getattr(runtime, "project_root", None),
            dispatch_actor="wrc",
        )
        if result.status in {"dispatched", "already_dispatched"}:
            decisions.append(WorkflowRuntimeDecision(
                action="dispatch",
                task_id=str(action.get("task_id") or ""),
                reason=(
                    "wrc normal frontier consumed: "
                    + (result.status or "dispatched")
                ),
            ))
        elif result.status in {"rejected", "superseded"}:
            decisions.append(WorkflowRuntimeDecision(
                action="blocked",
                task_id=str(action.get("task_id") or ""),
                reason=(
                    "wrc normal frontier "
                    + result.status
                    + (":" + result.reason if result.reason else "")
                ),
            ))
    return decisions


__all__ = ["consume_wrc_normal_frontier"]
