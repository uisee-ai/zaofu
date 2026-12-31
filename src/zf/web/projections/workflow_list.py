"""Independent workflow list and historical bindings, without a dashboard build."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from zf.core.security.redaction import redact_obj
from zf.core.task.store import TaskStore
from zf.runtime.workflow_clarification import review_questions
from zf.runtime.workflow_git_readiness import preparation_git_diagnostics
from zf.runtime.workflow_preparation_view import preparation_view, proposal_failure
from zf.runtime.workflow_task_binding import project_request_task_id
from zf.web.projections.page_sync import page_events
from zf.web.projections.workflow_request_state import workflow_request_state


def workflow_archive(context, project_id: str) -> dict:
    """Serve only the historical root bindings used by the workflow index."""
    from zf.web.projections.source_cache import read_source_projection, task_paths

    state = context.state_dir
    # Active tasks can change fanout membership independently of the ledger.
    # Only terminal history has a closed set of file and event dependencies.
    if TaskStore(state / "kanban.json").list_all():
        return _build_workflow_archive(context, project_id)
    monthly = state / "kanban" / "archive"
    paths = [*task_paths(state), monthly, *monthly.glob("*.json")]
    return read_source_projection(
        state, f"workflow-archive.v1:{project_id}", paths,
        lambda: _build_workflow_archive(context, project_id), config=context.config,
    )


def _build_workflow_archive(context, project_id: str) -> dict:
    from zf.runtime.run_scope import run_aliases
    from zf.web.projections.board_execution import board_executions
    from zf.web.projections.tasks import _latest_task_fanout_runtimes

    state = context.state_dir
    store = TaskStore(state / "kanban.json")
    records = store.list_all_with_archive()
    active = {task.id for task in store.list_all()}
    roots = [task for task in records if not task.contract.parent_task_id
             and (task.id in active or task.status in {"done", "cancelled"})]
    events = page_events(context) if roots else ()
    rows = list(enumerate(events, 1))
    children = _latest_task_fanout_runtimes(state, active, include_report=False, rows=rows) if roots and active else {}
    roots = [task for task in roots if not children.get(task.id, {}).get("child_id")]
    tasks, archive = [], []
    if roots:
        executions = board_executions(state, context.project_root, context.config, roots, rows, run_aliases(events))
        for task in roots:
            execution = executions[task.id]
            binding = {key: execution.get(key, "") for key in ("workflow_run_id", "request_id")}
            target = tasks if task.id in active else archive
            target.append({"id": task.id, "title": task.title, "status": task.status,
                           "task_card": {"execution": binding}})
    return redact_obj({"project": {"project_id": project_id}, "tasks": tasks, "archive_tasks": archive})


def _stored_requests(state_dir: Path):
    for path in (state_dir / "workflow-requests").glob("*.json"):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(value, dict) and value.get("request_id"):
            yield value


def workflow_titles(context) -> dict:
    """Bound the first visible page. It never supplies approval or run status."""
    from heapq import nlargest

    requests = nlargest(50, _stored_requests(context.state_dir),
                        key=lambda row: str(row.get("updated_at") or row.get("created_at") or ""))
    tasks = TaskStore(context.state_dir / "kanban.json")
    titles = {task.id: task.title for task in tasks.list_all_with_archive()} if requests else {}
    items = []
    for row in requests:
        requirement = _bounded_json_body(context.state_dir, str(row.get("requirement_spec_ref") or ""))
        task = str(row.get("task_id") or "")
        items.append({
            "request_id": row["request_id"], "task_id": task, "kind": row.get("kind"),
            "created_at": row.get("created_at"), "updated_at": row.get("updated_at"),
            "objective": requirement.get("objective") or titles.get(task) or row["request_id"],
        })
    return redact_obj({"items": items, "derived_state": "pending"})


def workflow_list(context, observations: bool) -> dict:
    events = page_events(context)
    from zf.runtime.run_admission import request_admission_view

    state = workflow_request_state(context.state_dir, events)
    phases: dict[str, str] = {}
    git_blockers = None
    items: list[dict[str, Any]] = []
    for value in _stored_requests(context.state_dir):
        admission = request_admission_view(
            events,
            request_id=str(value.get("request_id") or ""),
            run_id=str(value.get("run_id") or ""),
            projection=state.admission,
        )
        requirement = _bounded_json_body(
            context.state_dir,
            str(value.get("requirement_spec_ref") or ""),
        )
        operation = _workflow_synthesis_operation(
            context.state_dir,
            str(value.get("synthesis_operation_id") or ""),
            config=context.config,
            events=events,
        )
        projected = {**value, "status": _request_status(value, admission, operation),
                     "run_id": str(admission.get("run_id") or value.get("run_id") or "")}
        if git_blockers is None and not projected["run_id"] and projected["status"] == "ready":
            git_blockers = preparation_git_diagnostics(context.project_root)
        preparation = preparation_view(
            projected, operation, failure=proposal_failure(events, projected, operation), git_blockers=git_blockers,
        )
        if preparation["status"] == "clarifying" and value.get("open_questions"):
            value = {**value, "open_questions": review_questions(value)}
        run = projected["run_id"]
        if run and admission.get("status") == "running" and run not in phases:
            phases[run], _ = state.activity(events, run)
        items.append({
            **value,
            **({"activity_phase": phases[run]} if run in phases else {}),
            "task_id": project_request_task_id(context.state_dir, value),
            "status": preparation["status"],
            "preparation": preparation,
            "run_id": str(
                admission.get("run_id")
                or value.get("run_id")
                or ""
            ),
            "queue_position": int(
                admission.get("queue_position") or 0
            ),
            "run_admission": admission,
            "operation": operation,
            "objective": str(requirement.get("objective") or ""),
            "acceptance_count": len(
                requirement.get("acceptance")
                if isinstance(requirement.get("acceptance"), list)
                else []
            ),
        })
    if observations:
        from zf.web.projections.workflow_index import workflow_observations

        runs = {item["run_id"] for item in items if item["run_id"]}
        observed = workflow_observations(context.state_dir, events, runs)
        for item in items:
            item["observations"] = observed.get(item["run_id"], {})
    items.sort(
        key=lambda item: str(
            item.get("updated_at") or item.get("created_at") or ""
        ),
        reverse=True,
    )
    return redact_obj({"ok": True, "items": items, "count": len(items)})


def _request_status(request: dict, admission: dict, operation: dict) -> str:
    status = str(admission.get("status") or request.get("status") or "")
    if (
        not (admission.get("run_id") or request.get("run_id"))
        and status in {"draft", "ready", "clarifying"}
        and operation.get("queue_status") == "cancelled"
        and request.get("synthesis_operation_revision") == request.get("revision")
    ):
        return "cancelled"
    return status


def _workflow_synthesis_operation(
    state_dir: Path,
    operation_id: str,
    *,
    config: Any,
    events=None,
) -> dict[str, Any]:
    if not operation_id:
        return {}
    from zf.web.projections.operations import workflow_operation

    projection = workflow_operation(
        state_dir,
        operation_id,
        config=config,
        events=events,
    )
    status = str(projection.get("status") or "unknown")
    return {
        **projection,
        "queue_status": {
            "requested": "queued",
            "reserved": "queued",
            "running": "running",
            "settled": "settled",
            "failed": "failed",
            "blocked": "failed",
            "superseded": "obsolete",
            "cancelled": "cancelled",
        }.get(status, status),
        "query_ref": f"workflow-operations/{operation_id}",
    }


def _bounded_json_body(state_dir: Path, raw_ref: str) -> dict[str, Any]:
    if not raw_ref:
        return {}
    try:
        root = Path(state_dir).resolve()
        path = Path(raw_ref).expanduser().resolve(strict=True)
        path.relative_to(root)
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}
