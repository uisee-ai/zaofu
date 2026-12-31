"""Restart-safe Task Map materialization journal over canonical stores."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable

from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.task_doc import task_doc_contract_metadata, write_task_doc
from zf.runtime.task_contract_authority import TaskContractAuthorityService


MATERIALIZATION_PLAN_SCHEMA = "task-map-materialization-plan.v1"


def prepare_task_map_materialization(
    *,
    state_dir: Path,
    tasks: Iterable[Task],
    task_map_ref: str,
    source_index_ref: str = "",
    package_id: str = "",
    package_ref: str = "",
    package_digest: str = "",
    parent_task_id: str = "",
    workflow_run_id: str = "",
    writer: EventWriter | None = None,
    causation_id: str = "",
    correlation_id: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    task_list = list(tasks)
    anchor_id = str(parent_task_id or "").strip()
    run_id = str(workflow_run_id or "").strip()
    for task in task_list:
        if anchor_id and task.id != anchor_id and not str(task.contract.parent_task_id or "").strip():
            task.contract.parent_task_id = anchor_id
        if run_id and not str(task.execution_binding.workflow_run_id or "").strip():
            task.execution_binding.workflow_run_id = run_id
    plan = {
        "schema_version": MATERIALIZATION_PLAN_SCHEMA,
        "task_map_ref": task_map_ref,
        "source_index_ref": source_index_ref,
        "plan_artifact_package_id": package_id,
        "plan_artifact_package_ref": package_ref,
        "plan_artifact_package_digest": package_digest,
        "parent_task_id": anchor_id,
        "workflow_run_id": run_id,
        "tasks": [asdict(task) for task in task_list],
    }
    descriptor = write_immutable_json_sidecar(
        state_dir,
        plan,
        root="task-map-materialization",
        kind="task_map_materialization_plan",
        schema_version=MATERIALIZATION_PLAN_SCHEMA,
        created_by="task-map-materializer",
        source_event_id=causation_id,
    )
    if writer is not None and not _journal_event_exists(
        writer,
        "task_map.materialization.prepared",
        descriptor["sha256"],
    ):
        writer.append(ZfEvent(
            type="task_map.materialization.prepared",
            actor="zf-cli",
            causation_id=causation_id or None,
            correlation_id=correlation_id or None,
            payload={
                "status": "prepared",
                "materialization_plan_ref": descriptor["ref"],
                "materialization_plan_digest": descriptor["sha256"],
                "task_map_ref": task_map_ref,
                "plan_artifact_package_id": package_id,
                "plan_artifact_package_ref": package_ref,
                "plan_artifact_package_digest": package_digest,
                "task_ids": [task.id for task in task_list],
            },
        ))
    return plan, descriptor


def commit_task_map_materialization(
    *,
    state_dir: Path,
    plan: dict[str, Any],
    descriptor: dict[str, Any],
    writer: EventWriter | None = None,
    actor: str = "zf-cli",
    causation_id: str = "",
    correlation_id: str = "",
    project_root: Path | None = None,
    fail_after_store_write: bool = False,
) -> dict[str, Any]:
    digest = str(descriptor.get("sha256") or "")
    if writer is not None:
        committed = _journal_payload(
            writer,
            "task_map.materialization.committed",
            digest,
        )
        if committed:
            return dict(committed)
    store = TaskStore(state_dir / "kanban.json")
    tasks = [store._to_task(row) for row in plan["tasks"]]
    plan_parent_id = str(plan.get("parent_task_id") or "").strip()
    plan_run_id = str(plan.get("workflow_run_id") or "").strip()
    for task in tasks:
        if plan_parent_id and task.id != plan_parent_id and not str(task.contract.parent_task_id or "").strip():
            task.contract.parent_task_id = plan_parent_id
        if plan_run_id and not str(task.execution_binding.workflow_run_id or "").strip():
            task.execution_binding.workflow_run_id = plan_run_id
    # A revised dependency graph must not silently retain the old graph.
    # Running and terminal tasks need a separate lifecycle decision; changing
    # their prerequisites while an attempt may exist is not safe here.
    for task in tasks:
        current = store.get(task.id)
        if (
            current is not None
            and current.status != "backlog"
            and current.blocked_by != task.blocked_by
        ):
            raise ValueError(
                f"cannot change dependencies of non-backlog task {task.id}: "
                f"status={current.status}"
            )
    created, skipped = store.add_many(tasks)
    if fail_after_store_write:
        if writer is not None:
            writer.append(ZfEvent(
                type="task_map.materialization.failed",
                actor=actor,
                causation_id=causation_id or None,
                correlation_id=correlation_id or None,
                payload={
                    "status": "failed",
                    "materialization_plan_ref": str(descriptor.get("ref") or ""),
                    "materialization_plan_digest": digest,
                    "task_map_ref": str(plan.get("task_map_ref") or ""),
                    "reason": "injected fault after TaskStore write",
                    "roll_forward_required": True,
                },
            ))
        raise RuntimeError("injected materialization fault after TaskStore write")
    existing_created_events = _created_task_event_ids(writer) if writer is not None else set()
    authority = TaskContractAuthorityService(
        task_store=store,
        event_writer=writer,
        state_dir=state_dir,
    )
    task_doc_failures: list[str] = []
    for task in tasks:
        created_event = None
        if writer is not None and task.id not in existing_created_events:
            created_event = writer.append(ZfEvent(
                type="task.created",
                actor=actor,
                task_id=task.id,
                causation_id=causation_id or None,
                correlation_id=correlation_id or None,
                payload={
                    "source": "task_map_materialization",
                    "task_map_ref": str(plan.get("task_map_ref") or ""),
                    "source_index_ref": str(plan.get("source_index_ref") or ""),
                    "plan_artifact_package_ref": str(
                        plan.get("plan_artifact_package_ref") or ""
                    ),
                    "plan_artifact_package_digest": str(
                        plan.get("plan_artifact_package_digest") or ""
                    ),
                    "task": asdict(task),
                },
            ))
        current = store.get(task.id)
        if current is not None:
            mutation = authority.replace(
                current,
                contract=task.contract,
                source="task_map_materialization",
                actor=actor,
                task_updates={"blocked_by": list(task.blocked_by)},
                expected_task_status=(
                    "backlog" if current.blocked_by != task.blocked_by else None
                ),
                expected_blocked_by=(
                    list(current.blocked_by)
                    if current.blocked_by != task.blocked_by else None
                ),
                causation_id=(created_event.id if created_event else causation_id),
                correlation_id=correlation_id,
                audit_payload={
                    "task_map_ref": str(plan.get("task_map_ref") or ""),
                },
            )
            task = mutation.task
        try:
            task_doc = write_task_doc(
                state_dir,
                task,
                source_event="task_map_materialization",
                project_root=project_root or state_dir.parent,
            )
            store.patch_contract_fields(
                task.id,
                task_doc_contract_metadata(task_doc),
            )
        except Exception as exc:
            task_doc_failures.append(f"{task.id}: {exc}")
    result = {
        "status": "committed",
        "materialization_plan_ref": str(descriptor.get("ref") or ""),
        "materialization_plan_digest": digest,
        "task_map_ref": str(plan.get("task_map_ref") or ""),
        "plan_artifact_package_id": str(
            plan.get("plan_artifact_package_id") or ""
        ),
        "plan_artifact_package_ref": str(
            plan.get("plan_artifact_package_ref") or ""
        ),
        "plan_artifact_package_digest": str(
            plan.get("plan_artifact_package_digest") or ""
        ),
        "created_task_ids": created,
        "skipped_task_ids": skipped,
        "task_ids": [task.id for task in tasks],
        "task_doc_failures": task_doc_failures,
    }
    if writer is not None:
        writer.append(ZfEvent(
            type="task_map.materialization.committed",
            actor=actor,
            causation_id=causation_id or None,
            correlation_id=correlation_id or None,
            payload=result,
        ))
    return result


def _journal_event_exists(
    writer: EventWriter,
    event_type: str,
    digest: str,
) -> bool:
    return bool(_journal_payload(writer, event_type, digest))


def _journal_payload(
    writer: EventWriter,
    event_type: str,
    digest: str,
) -> dict[str, Any]:
    for event in reversed(writer.event_log.read_all()):
        payload = event.payload if isinstance(event.payload, dict) else {}
        if (
            event.type == event_type
            and str(payload.get("materialization_plan_digest") or "") == digest
        ):
            return payload
    return {}


def _created_task_event_ids(writer: EventWriter) -> set[str]:
    return {
        str(event.task_id or (event.payload or {}).get("task_id") or "")
        for event in writer.event_log.read_all()
        if event.type == "task.created"
    }


__all__ = [
    "MATERIALIZATION_PLAN_SCHEMA",
    "commit_task_map_materialization",
    "prepare_task_map_materialization",
]
