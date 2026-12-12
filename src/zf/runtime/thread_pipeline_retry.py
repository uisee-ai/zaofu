"""Bind operator retry intent to the accepted chat origin and the failed input."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from zf.core.events import EventWriter, ZfEvent
from zf.core.task.store import TaskStore
from zf.runtime.pause_lifecycle import is_dispatch_paused, is_run_dispatch_paused
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.task_contract_snapshot import current_task_contract_identity
from zf.runtime.task_pipeline_contexts import task_pipeline_generation_contexts
from zf.runtime.task_pipeline_failure_accounting import retry_budget_exhausted
from zf.runtime.task_pipeline_operator_retry import SOURCE, request_impl_retry
from zf.runtime.task_pipeline_reconciler import task_pipeline_policy_for_contexts
from zf.runtime.task_pipeline_verify_retry import REASON_PREFIX, request_verify_retry
from zf.runtime.workflow_operation import reduce_workflow_operations
from zf.runtime.workflow_origin import workflow_origin_from_request


def thread_runs(events: list[ZfEvent], project_id: str, thread_id: str) -> dict[str, dict]:
    """An operation cannot claim a thread. Only the kernel's accepted invocation can."""
    runs = {}
    ambiguous = set()
    for event in events:
        if event.type != "workflow.invoke.accepted" or event.origin != "kernel":
            continue
        payload = event.payload
        run = str(payload.get("workflow_run_id") or payload.get("run_id") or "")
        if not run:
            continue
        try:
            origin = workflow_origin_from_request(payload)
        except ValueError:
            ambiguous.add(run)
            continue
        if (origin["surface"] != "kanban_agent" or origin["project_id"] != project_id
                or origin["thread_key"] != thread_id
                or origin["conversation_id"] != f"kanban-agent:{project_id}"):
            ambiguous.add(run)
            continue
        binding = {
            "run_id": run, "request_id": payload.get("request_id", ""),
            "request_revision": payload.get("request_revision", 0),
            "workflow_generation": payload.get("workflow_generation", ""),
        }
        if run in runs and any(runs[run][k] != v for k, v in binding.items()):
            ambiguous.add(run)
        runs.setdefault(run, {**binding, "event_id": event.id})
    return {key: value for key, value in runs.items() if key not in ambiguous}


def _receipt(events, operation_id, stage):
    for event in events:
        p = event.payload
        if event.origin != "kernel" or p.get("operation_id") != operation_id:
            continue
        if (stage == "verify" and event.type == "workflow.operation.superseded"
                and str(p.get("reason") or "").startswith(REASON_PREFIX)) or (
            stage == "impl" and event.type == "task.rework.requested" and p.get("source") == SOURCE
        ):
            return event.id
    return ""


def thread_retry(
    ctx: Any, log: Any, *, project_id: str, thread_id: str, operation_id: str,
    confirmation: dict | None = None, snapshot: list[ZfEvent] | None = None,
) -> dict[str, Any]:
    """Preview and re-evaluate the same kernel command. Never manufacture a dispatch."""
    applying = confirmation is not None
    events = log.read_all() if applying or snapshot is None else snapshot
    runs = thread_runs(events, project_id, thread_id)
    operations = reduce_workflow_operations(events)
    op = operations.get(operation_id, {})
    run = op.get("workflow_run_id")
    if run not in runs or op.get("task_pipeline_stage") not in {"impl", "verify"} or op.get("divergent"):
        raise ValueError("This operation is not bound to the original run and thread.")
    stage = "verify" if (op["task_pipeline_stage"] == "verify"
                         and op["semantic_verdict"] == "abstained") else "impl"
    task_id = op["task_id"]
    source = (op.get("admitted_control_result_ref") or {}).get("source_event_id")
    identity = {key: op.get(key) for key in (
        "task_id", "task_map_generation", "operation_id", "operation_generation",
        "request_hash", "active_attempt_id", "call_result_admitted_event_id",
    )}
    binding = [project_id, thread_id, runs[run], identity, source, stage]
    version = hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()
    if applying and (confirmation.get("confirmed") is not True or confirmation.get("version") != version
                     or confirmation.get("next_stage") != stage or confirmation.get("run_id") != run):
        raise ValueError("Retry preview is stale. Review the original operation again.")
    receipt = _receipt(events, operation_id, stage)
    if receipt:
        return {"operation_id": operation_id, "run_id": run, "next_stage": stage,
                "status": "already_requested", "event_id": receipt}
    if is_dispatch_paused(ctx.state_dir, events=events) or is_run_dispatch_paused(events, run):
        raise ValueError("Dispatch is paused. Resume the run before retrying.")
    if any(e.origin == "kernel" and e.type == "workflow.budget.exceeded"
           and e.payload.get("workflow_run_id") == run and e.payload.get("scope_id") in {run, operation_id}
           for e in events):
        raise ValueError("Budget exhausted. Request an authorized budget amendment.")
    entry = build_run_admission_projection(events).runs.get(run)
    if not entry or entry.status != "running":
        raise ValueError("The original run is no longer running.")
    contexts = task_pipeline_generation_contexts(events)
    context = contexts.get(task_id, {})
    task = TaskStore(ctx.state_dir / "kanban.json").get(task_id)
    current = current_task_contract_identity(task) if task else {}
    if (not current or any(current.get(key) != op.get(key) or context.get(key) != op.get(key)
                           for key in ("workflow_run_id", "task_map_generation"))
            or (current.get("workflow_request_id") and current["workflow_request_id"] != runs[run]["request_id"])):
        raise ValueError("Task binding changed. Rebind the original inputs first.")
    if stage == "verify":
        policy = task_pipeline_policy_for_contexts(ctx.config, contexts, task_ids=[task_id])
        if policy and retry_budget_exhausted(ctx.state_dir, events, operations.values(), op, contexts, policy, ctx.config):
            raise ValueError("Retry budget exhausted. Request explicit authorization.")
    else:
        # An implementation retry also needs a current contract. Do not infer one
        # from task/status alone, especially after an operator has edited inputs.
        from zf.runtime.sidecar_refs import hydrate_sidecar_ref

        result = hydrate_sidecar_ref(ctx.state_dir, op["admitted_control_result_ref"]).payload
        if not isinstance(result, dict) or any(result.get(key) != current[key] for key in (
            "task_id", "workflow_run_id", "task_map_generation", "contract_revision",
        )) or result.get("operation_id") != operation_id:
            raise ValueError("Implementation inputs changed. Rebind the approved task first.")
        if op["task_pipeline_stage"] == "verify":
            index = json.loads((ctx.state_dir / "refs" / "task-index.json").read_text())
            if not result.get("target_commit") or index.get(task_id, {}).get("source_commit") != result["target_commit"]:
                raise ValueError("Verification target changed. Rebind the approved task first.")
    request = request_verify_retry if stage == "verify" else request_impl_retry
    reason = str((confirmation or {}).get("reason") or "").strip()
    if applying and (not reason or len(reason) > 500):
        raise ValueError("Provide a repair reason of up to 500 characters.")
    result = request(
        state_dir=ctx.state_dir, event_log=log, event_writer=EventWriter(log),
        operation_id=operation_id, reason=reason or "Preview operator retry", apply=applying,
        **({"config": ctx.config} if stage == "impl" else {}),
    )
    return {**result, "run_id": run, "version": version, "next_stage": stage}
