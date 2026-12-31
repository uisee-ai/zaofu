"""Indexed Web projections for task and workflow operations."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from zf.core.config.schema import ZfConfig
from zf.core.events.model import ZfEvent
from zf.runtime.operation_projection import (
    project_operation,
    project_task_operations,
    project_task_operations_batch,
    project_workflow_operation,
)
from zf.web.projections import read_model


def task_operations(
    state_dir: Path,
    task_id: str,
    *,
    config: ZfConfig | None = None,
    task_events: list[tuple[int, ZfEvent]] | None = None,
) -> dict[str, Any]:
    status = read_model.projection_status(state_dir) if task_events is not None else None
    if status and (status["projection_state"] != "ready" or status["tail_behind"]):
        # Match the event_index UNION event_ref query using the pinned task
        # candidates. Do not build the whole project index to open one task.
        from zf.core.security.redaction import public_event_metadata

        keys = [name for name, kind in read_model._PAYLOAD_EVENT_REF_KEYS if kind == "task"]
        rows = []
        for _, event in task_events:
            if event.task_id == task_id:
                rows.append(event)
            elif isinstance(event.payload, dict) and any(key in event.payload for key in keys):
                if ("task", task_id) in read_model._event_refs(public_event_metadata(event.type, event.payload)):
                    rows.append(event)
        return {**next(project_task_operations_batch(state_dir, [task_id], events=rows)),
                "source": "events.jsonl", "projection_state": "pinned"}
    return _project(
        state_dir,
        ref_kind="task",
        ref_id=task_id,
        config=config,
        projector=lambda events: next(project_task_operations_batch(state_dir, [task_id], events=events)),
        fallback=lambda: project_task_operations(state_dir, task_id),
    )


def dispatch_operation(
    state_dir: Path,
    dispatch_id: str,
    *,
    config: ZfConfig | None = None,
) -> dict[str, Any]:
    return _project(
        state_dir,
        ref_kind="dispatch_id",
        ref_id=dispatch_id,
        config=config,
        projector=lambda events: project_operation(
            state_dir,
            dispatch_id,
            events=events,
        ),
        fallback=lambda: project_operation(state_dir, dispatch_id),
    )


def workflow_operation(
    state_dir: Path,
    operation_id: str,
    *,
    config: ZfConfig | None = None,
    events: list[ZfEvent] | None = None,
) -> dict[str, Any]:
    if events is not None:
        # Request/Graph already holds a canonically decoded ledger snapshot.
        # Do not build and hydrate a second event index for the same read.
        return {**project_workflow_operation(state_dir, operation_id, events=events),
                "source": "events.jsonl", "projection_state": "ready", "projection_lag": 0}
    return _project(
        state_dir,
        ref_kind="operation_id",
        ref_id=operation_id,
        config=config,
        projector=lambda events: project_workflow_operation(
            state_dir,
            operation_id,
            events=events,
        ),
        fallback=lambda: project_workflow_operation(state_dir, operation_id),
    )


def _project(
    state_dir: Path,
    *,
    ref_kind: str,
    ref_id: str,
    config: ZfConfig | None,
    projector: Callable[[list[ZfEvent]], dict[str, Any]],
    fallback: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    events = read_model.hydrate_events_by_ref(
        state_dir,
        ref_kind=ref_kind,
        ref_id=ref_id,
        config=config,
    )
    if events is None:
        projection = fallback()
        projection["source"] = "events.jsonl"
        projection["projection_state"] = "fallback"
        return projection
    projection = projector(events)
    status = read_model.projection_status(state_dir)
    projection["source"] = "read_model.sqlite"
    projection["projection_state"] = status.get("projection_state", "unknown")
    projection["projection_lag"] = status.get("projection_lag")
    return projection


__all__ = [
    "dispatch_operation",
    "task_operations",
    "workflow_operation",
]
