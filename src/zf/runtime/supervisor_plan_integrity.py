"""Read-only Plan Integrity projection for Supervisor Inspection."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from zf.core.events.factory import event_log_from_project
from zf.core.events.model import ZfEvent
from zf.core.security.redaction import redact_obj
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.workflow_anchor import (
    is_workflow_dispatch_managed_task,
    is_workflow_fanout_anchor_task,
)
from zf.runtime.workflow_operation import reduce_workflow_operations


PLAN_INTEGRITY_SCHEMA_VERSION = "plan-integrity.v0"


def build_plan_integrity_projection(
    state_dir: Path,
    *,
    project_root: Path,
    tasks: list[Task] | None = None,
    events: list[ZfEvent] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    state_dir = Path(state_dir)
    tasks = tasks if tasks is not None else _read_tasks(state_dir)
    events = events if events is not None else _read_events(state_dir)
    now = now or datetime.now(timezone.utc)
    # Workflow fanout anchors, workflow-managed tasks, and tasks actively
    # igniting via workflow-start carry the intake/fanout contract rather than
    # a worker plan; inspecting them as active implementation tasks generates
    # a false startup plan-gap attention item.
    igniting_workflow_tasks = _tasks_with_workflow_start_ignition(events)
    active = [
        task
        for task in tasks
        if task.status not in {"done", "cancelled"}
        and not is_workflow_dispatch_managed_task(task)
        and task.id not in igniting_workflow_tasks
    ]
    findings: list[dict[str, Any]] = []
    for task in active:
        refs = task_plan_refs(task)
        if not refs:
            findings.append(_finding(
                "task-missing-plan-ref",
                "warn",
                task,
                "Active task has no plan/spec/design ref",
                "task contract lacks plan_ref/spec_ref/source_backlog_task_id",
            ))
        if (
            task.contract.acceptance_criteria
            and _acceptance_evidence_due(task, events)
            and not _has_acceptance_evidence(task, events)
        ):
            findings.append(_finding(
                "acceptance-without-evidence",
                "warn",
                task,
                "Acceptance criteria have no mapped evidence",
                "acceptance_criteria is set but acceptance_evidence is empty",
            ))
        if (
            _weak_acceptance(task.contract.acceptance)
            and not str(task.contract.verification or "").strip()
        ):
            findings.append(_finding(
                "weak-acceptance",
                "info",
                task,
                "Acceptance text lacks explicit verify step",
                "acceptance does not contain verify/check evidence wording",
            ))
    findings.extend(_scan_task_docs(project_root))
    return redact_obj({
        "schema_version": PLAN_INTEGRITY_SCHEMA_VERSION,
        "generated_at": now.isoformat(),
        "state_dir": str(state_dir),
        "project_root": str(project_root),
        "summary": {
            "active_tasks": len(active),
            "findings": len(findings),
            "missing_plan_refs": sum(
                1 for f in findings if f.get("kind") == "task-missing-plan-ref"
            ),
            "weak_acceptance": sum(
                1 for f in findings if f.get("kind") == "weak-acceptance"
            ),
            "doc_acceptance_without_verify": sum(
                1 for f in findings if f.get("kind") == "doc-acceptance-without-verify"
            ),
        },
        "findings": findings[:100],
    })


def _tasks_with_workflow_start_ignition(events: list[ZfEvent]) -> set[str]:
    """Return task IDs currently igniting via workflow-start proposal/submit/invoke."""
    igniting: set[str] = set()
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        proposal = payload.get("proposal") if isinstance(payload.get("proposal"), dict) else {}
        prop_payload = proposal.get("payload") if isinstance(proposal.get("payload"), dict) else {}
        task_id = str(
            event.task_id or payload.get("task_id") or prop_payload.get("task_id") or ""
        ).strip()
        if not task_id:
            continue
        if event.type in {"operator.action.proposed", "kanban.agent.action.proposed"}:
            action = str(payload.get("action") or proposal.get("action") or "").strip()
            if action in {"workflow-start", "task-workflow-start"}:
                igniting.add(task_id)
        elif event.type in {
            "workflow.submit.accepted",
            "workflow.invoke.requested",
            "workflow.invoke.accepted",
        }:
            igniting.add(task_id)
        elif event.type in {"operator.action.rejected", "workflow.submit.rejected"}:
            igniting.discard(task_id)
    return igniting


def task_plan_refs(task: Task) -> list[str]:
    contract = task.contract
    values = [
        contract.plan_ref,
        contract.spec_ref,
        contract.source_backlog_task_id,
        contract.tdd_ref,
        contract.critic_gate_ref,
        contract.source_ref,
        contract.source_index_ref,
        contract.product_contract_ref,
    ]
    values.extend(contract.handoff_artifacts or [])
    evidence_contract = (
        contract.evidence_contract
        if isinstance(contract.evidence_contract, dict)
        else {}
    )
    source_refs = evidence_contract.get("source_refs")
    if isinstance(source_refs, dict):
        values.extend(str(value) for value in source_refs.values())
    elif isinstance(source_refs, list):
        values.extend(str(value) for value in source_refs)
    return [str(value) for value in values if str(value or "").strip()]


def _has_acceptance_evidence(task: Task, events: list[ZfEvent]) -> bool:
    if task.contract.acceptance_evidence:
        return True
    task_id = str(task.id or "")
    if not task_id:
        return False
    evidence_events = {
        "impl.self_check.completed",
        "lane.stage.completed",
        "task.pipeline.verify.completed",
        "verify.child.completed",
        "verify.passed",
        "test.passed",
        "judge.passed",
        "task.done",
        "task.done.accepted",
    }
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        payload_task_id = str(payload.get("task_id") or "")
        completed_task_ids = {
            str(value) for value in payload.get("completed_task_ids") or []
            if str(value or "").strip()
        } if isinstance(payload.get("completed_task_ids"), list) else set()
        if task_id not in {str(event.task_id or ""), payload_task_id} | completed_task_ids:
            continue
        if event.type in evidence_events:
            return True
        if payload.get("acceptance_evidence_update"):
            return True
    return False


def _acceptance_evidence_due(task: Task, events: list[ZfEvent]) -> bool:
    if _has_active_task_verify(task, events) or _awaiting_verify_handoff(task, events):
        return False
    if _has_unresolved_task_failure(task, events):
        return False
    if str(task.status or "") in {
        "review",
        "testing",
        "verifying",
        "awaiting_review",
        "done",
    }:
        return True
    task_id = str(task.id or "")
    if not task_id:
        return False
    for event in events:
        if event.type not in {
            "dev.build.done",
            "workflow.child.completed",
            "task.ref.updated",
        }:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if task_id in {
            str(event.task_id or ""),
            str(payload.get("task_id") or ""),
        }:
            return True
    return False


def _awaiting_verify_handoff(task: Task, events: list[ZfEvent]) -> bool:
    """Defer the gap between a kernel TaskRef wait and the next operation."""
    run_id = task.execution_binding.workflow_run_id
    if not run_id or task.status != "in_progress":
        return False
    wait = None
    for event in reversed(events):
        payload = event.payload if isinstance(event.payload, dict) else {}
        if (event.task_id or payload.get("task_id")) != task.id:
            continue
        if event.type.startswith("workflow.operation.") or event.type in {
            "task.created", "task.pipeline.stage.dispatched", "workflow.child.completed",
        }:
            return False
        if event.type == "task.pipeline.stage.waiting" and wait is None:
            if not (
                event.origin == "kernel" and event.actor == "orchestrator"
                and payload.get("workflow_run_id") == run_id
                and payload.get("task_id") == task.id
                and payload.get("task_pipeline_stage") == "verify"
                and payload.get("reason") == "waiting_for_task_ref"
            ):
                return False
            wait = payload
        elif event.type == "dev.build.done":
            return (
                wait is not None
                and payload.get("task_pipeline_stage") == "impl"
                and all(wait.get(key) and wait[key] == payload.get(key) for key in (
                    "workflow_run_id", "task_id", "task_map_generation", "operation_generation",
                ))
            )
    return False


def _has_unresolved_task_failure(task: Task, events: list[ZfEvent]) -> bool:
    task_id = str(task.id or "")
    if not task_id:
        return False
    failure_types = {
        "dev.blocked",
        "dev.failed",
        "fanout.child.failed",
        "lane.stage.failed",
        "task.pipeline.acceptance.failed",
        "task.pipeline.verify.failed",
        "task.ref.rejected",
        "workflow.operation.blocked",
        "workflow.operation.failed",
    }
    recovery_types = {
        "dev.build.done",
        "fanout.child.dispatched",
        "task.ref.updated",
        "workflow.child.completed",
        "workflow.operation.redrive_admitted",
    }
    unresolved = False
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        if task_id not in {
            str(event.task_id or ""),
            str(payload.get("task_id") or ""),
        }:
            continue
        if event.type in failure_types:
            unresolved = True
        elif event.type in recovery_types:
            unresolved = False
    return unresolved


def _has_active_task_verify(task: Task, events: list[ZfEvent]) -> bool:
    task_id = str(task.id or "")
    if not task_id:
        return False
    operations = reduce_workflow_operations(events, task_id=task_id)
    return any(
        _is_verify_operation(operation)
        and str(operation.get("status") or "")
        in {"requested", "reserved", "running"}
        for operation in operations.values()
    )


def _is_verify_operation(operation: dict[str, Any]) -> bool:
    if str(operation.get("task_pipeline_stage") or "").strip().lower() == "verify":
        return True
    parent_stage = str(operation.get("parent_stage_id") or "").strip().lower()
    stage_tokens = parent_stage.replace("_", "-").split("-")
    if "verify" in stage_tokens:
        return True
    role_instance = str(operation.get("role_instance") or "").strip().lower()
    return role_instance == "verify" or role_instance.startswith("verify-")


def _read_events(state_dir: Path) -> list[ZfEvent]:
    try:
        return event_log_from_project(state_dir, config=None, warn=False).read_all()
    except Exception:
        return []


def _read_tasks(state_dir: Path) -> list[Task]:
    try:
        return TaskStore(state_dir / "kanban.json").list_all_with_archive(last_days=14)
    except Exception:
        return []


def _weak_acceptance(value: str) -> bool:
    text = str(value or "").lower()
    if not text or text == "exit_code=0":
        return False
    return "verify" not in text and "check" not in text and "evidence" not in text


def _finding(kind: str, severity: str, task: Task, title: str, summary: str) -> dict[str, Any]:
    fingerprint = f"{kind}:{task.id}"
    return {
        "finding_id": hashlib.sha1(fingerprint.encode("utf-8")).hexdigest()[:12],
        "kind": kind,
        "severity": severity,
        "title": title,
        "summary": summary,
        "task_id": task.id,
        "source_ref": f"task:{task.id}",
        "suggested_route": "plan_revision",
    }


def _scan_task_docs(project_root: Path) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for directory in ("tasks", "backlogs"):
        root = Path(project_root) / directory
        if not root.exists():
            continue
        for path in sorted(root.glob("*.md"))[-200:]:
            try:
                text = path.read_text(encoding="utf-8")
            except Exception:
                continue
            if "Acceptance" in text or "验收" in text:
                if "verify:" not in text and "-> verify" not in text:
                    rel = str(path.relative_to(project_root))
                    fid = hashlib.sha1(f"doc-acceptance:{rel}".encode("utf-8")).hexdigest()[:12]
                    findings.append({
                        "finding_id": fid,
                        "kind": "doc-acceptance-without-verify",
                        "severity": "info",
                        "title": "Backlog/task doc acceptance lacks verify",
                        "summary": "document mentions acceptance but lacks explicit verify step",
                        "task_id": "",
                        "source_ref": rel,
                        "suggested_route": "plan_revision",
                    })
    return findings


__all__ = [
    "PLAN_INTEGRITY_SCHEMA_VERSION",
    "build_plan_integrity_projection",
    "task_plan_refs",
]
