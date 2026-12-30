"""Read exact Request/Run inputs for the SDLC workbench; never discover by time."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from zf.core.events.factory import event_log_from_project
from zf.core.events.model import ZfEvent
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.candidate_result_binding import same_task_map_generation
from zf.runtime.operator_plan_preview import build_plan_preview
from zf.runtime.goal_claim_set import hydrate_pinned_goal_claim_set
from zf.runtime.plan_preview_artifacts import read_preview_artifact
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_activity import project_workflow_activity
from zf.runtime.task_pipeline_contexts import TASK_PIPELINE_GENERATION_SCHEMA, task_pipeline_generation_contexts
from zf.web.projections.discovery_recovery import execution_version


def execution_scope(scoped, run_id: str, *, ledger: list[ZfEvent], as_of: int, detail: dict) -> dict:
    """Both graph modes must display the same ledger prefix, including after a reload."""
    # Recovery actions have their own request IDs. Let the kernel scope the
    # cursor-bounded ledger by Run, keeping request filtering for graph nodes.
    activity, _ = project_workflow_activity(ledger, run_id)
    started = (any(e.type == "workflow.submit.accepted" for _, e in scoped)
               if as_of else bool(detail.get("lifecycle", {}).get("submitted")))
    return {"activity": activity, "execution_started": started or activity["admission"] in {
        "running", "paused", "blocked", "failed", "completed", "cancelled", "abandoned",
    }}


def scope_events(events, *, request_id: str, run_id: str, tasks, generations=None) -> list[tuple[int, ZfEvent]]:
    """Explicit ownership beats causal reachability, including foreign Task runs."""
    task_runs = {t.id: t.execution_binding.workflow_run_id for t in tasks}
    if generations is None:
        generations = task_pipeline_generation_contexts(events)
    owned_tasks = {key for key, value in task_runs.items() if run_id and value == run_id}
    owned_tasks.update(key for key, value in generations.items()
                       if run_id and value.get("workflow_run_id") == run_id)
    matched: dict[str, tuple[int, ZfEvent]] = {}
    owned_operations, owned_fanouts = set(), set()
    candidate_parents = set()
    for _ in range(len(events) + 1):
        before = len(matched)
        for seq, event in enumerate(events, 1):
            p = event.payload
            candidate = event.type.startswith("candidate.")
            requested = p.get("requested_tasks") if candidate else None
            receipts = [str(item.get("approval_event_id") or "") if isinstance(item, dict) else ""
                        for item in requested] if isinstance(requested, list) else []
            candidate_receipts_owned = bool(receipts) and all(ref and ref in matched for ref in receipts)
            explicit_run = str(p.get("workflow_run_id") or "")
            # Mailbox request IDs identify idempotent sends/reads, not workflow intake.
            explicit_request = "" if event.type.startswith("workflow.mailbox.") else str(p.get("request_id") or "")
            task_id = str(event.task_id or p.get("task_id") or "")
            if explicit_run and explicit_run != run_id:
                continue
            if explicit_request and explicit_request != request_id:
                continue
            if receipts and not candidate_receipts_owned:
                continue
            # A Task may be rebound later; its current Store binding cannot
            # erase an occurrence explicitly owned by this historical Run.
            if task_runs.get(task_id) and task_runs[task_id] != run_id and not (
                explicit_run and explicit_run == run_id or run_id and event.correlation_id == run_id
            ):
                continue
            if (explicit_run and explicit_run == run_id
                    or explicit_request == request_id
                    or run_id and event.correlation_id == run_id
                    or task_id in owned_tasks
                    or p.get("operation_id") in owned_operations
                    or p.get("fanout_id") in owned_fanouts
                    or candidate_receipts_owned
                    or candidate and event.id in candidate_parents
                    or event.causation_id in matched):
                matched[event.id] = (seq, event)
                if candidate and event.causation_id:
                    candidate_parents.add(event.causation_id)
                if p.get("operation_id"):
                    owned_operations.add(p["operation_id"])
                if p.get("fanout_id"):
                    owned_fanouts.add(p["fanout_id"])
        if len(matched) == before:
            break
    return sorted(matched.values(), key=lambda pair: pair[0])


def _integration_revisions(state: Path, scoped, run_id: str) -> dict[str, str]:
    """Resolve only kernel completions bound to a preceding, intact integration receipt."""
    integrations, revisions = {}, {}
    for _, event in scoped:
        p = event.payload
        if not run_id or event.origin != "kernel" or p.get("workflow_run_id") != run_id:
            continue
        if event.type == "integration.queue.integrated":
            integrations[event.id] = event
            continue
        if event.type != "task.done" or p.get("authority") != "task_integration_receipt":
            continue
        source = integrations.get(event.causation_id)
        ref = p.get("integration_receipt_ref")
        if (not source or source.id != p.get("integration_event_id") or not event.task_id
                or source.task_id != event.task_id or not isinstance(ref, dict)
                or ref.get("kind") != "task_integration_receipt" or not ref.get("sha256")):
            continue
        row = source.payload
        if (row.get("task_id") != event.task_id or row.get("status") != "integrated"
                or row.get("receipt_ref") != ref
                or not row.get("receipt_digest") == ref["sha256"] == p.get("integration_receipt_digest")
                or any(not p.get(k) or p[k] != row.get(k) for k in (
                    "task_map_generation", "candidate_generation", "candidate_head"))):
            continue
        try:
            receipt = hydrate_sidecar_ref(state, ref)
        except (ValueError, OSError, TypeError, KeyError):
            continue
        body = receipt.payload
        if (receipt.ok and isinstance(body, dict) and body.get("schema_version") == "task-integration-receipt.v1"
                and body.get("new_candidate_head") == p["candidate_head"] and body.get("contract_revision")
                and all(row.get(k) and row[k] == body.get(k) for k in (
                    "workflow_run_id", "task_id", "task_map_generation", "candidate_generation",
                    "task_commit", "status"))):
            revisions[event.id] = body["contract_revision"]
    return revisions


def _task_records(store: TaskStore, run_id: str) -> tuple[list[Task], dict[str, Task]]:
    """Scope implicit events by current ownership and preserve explicitly bound history."""
    records = store.list_all_with_archive()
    current = {task.id: task for task in records}
    # Reopening preserves terminal rows for audit. Only the Store can resolve
    # duplicates across active, daily and monthly records.
    if len(current) != len(records):
        for key, count in Counter(task.id for task in records).items():
            if count > 1 and (task := store.get(key)) is not None:
                current[key] = task
    visible = {task.id: task for task in records if run_id and task.execution_binding.workflow_run_id == run_id}
    visible.update({key: task for key, task in current.items()
                    if not task.execution_binding.workflow_run_id or task.execution_binding.workflow_run_id == run_id})
    return list(current.values()), visible


def read_workbench_sources(context, detail: dict, *, as_of: int = 0, all_events=None, studio: bool = False) -> dict[str, Any]:
    request = detail["result"]
    request_id = str(request["request_id"])
    run_id = str(request.get("run_id") or detail.get("links", {}).get("run_id") or "")
    if all_events is None:
        all_events = list(event_log_from_project(context.state_dir, config=context.config).read_all_readonly())
    source_seq = min(as_of, len(all_events)) if as_of else len(all_events)
    events = all_events[:source_seq]
    all_tasks, visible = _task_records(TaskStore(context.state_dir / "kanban.json"), run_id)
    generations = task_pipeline_generation_contexts(events)
    scoped = scope_events(events, request_id=request_id, run_id=run_id, tasks=all_tasks, generations=generations)
    task_ids = {str(e.task_id or e.payload.get("task_id") or "") for _, e in scoped}
    task_ids.update(key for key, value in generations.items()
                    if run_id and value.get("workflow_run_id") == run_id)
    tasks = {key: task for key, task in visible.items() if key in task_ids}
    diagnostics: list[str] = []
    plans, versions = [], []
    seen_plans, seen_maps = set(), set()
    admissions = {e.id for _, e in scoped if e.type == "task_map.admitted" and e.origin == "kernel"}
    for seq, event in scoped:
        p = event.payload
        if not studio and (event.type in {"plan.approval.requested", "replan.requested", "task_map.ready"}
                           or event.type == "approval.requested" and p.get("plan_preview")):
            plan_id = str(p.get("plan_id") or event.id)
            if plan_id not in seen_plans:
                preview = build_plan_preview(context.state_dir, [e for _, e in scoped],
                                             project_root=context.project_root, plan_id=plan_id)
                if preview.get("ok"):
                    plans.append(preview)
                    seen_plans.add(plan_id)
        ref = str(p.get("task_map_ref") or "")
        prior = next((v for v in reversed(versions) if v["ref"] == ref), {})
        digest = str(p.get("task_map_digest") or prior.get("digest") or "")
        admitted = event.type in {"task.pipeline.generation.admitted", "task_map.materialization.committed", "task_map.admitted"}
        if event.type not in {"task_map.ready", "plan.approval.requested", "approval.requested",
                              "task.pipeline.generation.admitted", "task_map.materialization.committed", "task_map.admitted", "replan.requested"}:
            continue
        identity = (ref, digest, admitted)
        if not ref:
            continue
        if identity in seen_maps:
            # The pipeline pins the generation after map admission. Keep one
            # version, but retain that exact kernel binding for goal receipts.
            if (event.type == "task.pipeline.generation.admitted" and event.origin == "kernel"
                    and p.get("schema_version") == TASK_PIPELINE_GENERATION_SCHEMA
                    and run_id and p.get("workflow_run_id") == run_id
                    and prior and prior is versions[-1] and prior["event_id"] in admissions
                    and p.get("task_map_admitted_event_id") == prior["event_id"]
                    and digest and p.get("task_map_digest") == prior["digest"]
                    and p.get("task_map_generation") and not prior["task_map_generation"]):
                prior["task_map_generation"] = p["task_map_generation"]
                prior["generation_event_id"] = event.id
            continue
        seen_maps.add(identity)
        try:
            value = json.loads(read_preview_artifact(ref, state_dir=context.state_dir,
                project_root=context.project_root, digest=digest))
            if not isinstance(value, dict):
                raise ValueError("task map must be an object")
            versions.append({"ref": ref, "digest": digest, "event_id": event.id,
                             "goal_id": p.get("goal_id") or prior.get("goal_id", ""),
                             "task_map_generation": p.get("task_map_generation") or prior.get("task_map_generation", ""),
                             "task_map_digest": digest,
                             "seq": seq, "body": value,
                             "admitted": admitted})
        except (OSError, ValueError) as exc:
            diagnostics.append(f"task map unavailable: {ref}: {exc}")
    snapshot = detail.get("artifacts", {}).get("effective_config", {})
    compiled = snapshot.get("compiled_graph", {})
    if not compiled:
        diagnostics.append("此配置快照尚未包含编译图；重新准备 Proposal 后可显示结构。")
    if as_of:
        diagnostics.append("历史回放使用事件游标；Task 当前态不作为历史状态。需求与配置取本 Proposal 快照，不重建旧准备修订。")
    goal_claim_set = None
    version = execution_version(versions, scoped, run_id, diagnostics) if versions else {}
    if version:
        pins = [e for _, e in scoped if e.type == "goal.claim_set.pinned" and e.origin == "kernel"]
        current_pin = next((e.payload for e in reversed(pins)
                            if run_id and e.payload.get("workflow_run_id") == run_id
                            and version.get("task_map_generation")
                            and same_task_map_generation(str(e.payload.get("task_map_generation") or ""),
                                                         version["task_map_generation"])), {})
        try:
            goal_claim_set = hydrate_pinned_goal_claim_set(state_dir=context.state_dir,
                events=pins, workflow_run_id=run_id,
                goal_id=str(current_pin.get("goal_id") or version.get("goal_id") or version["body"].get("goal_id") or ""),
                task_map_generation=str(version.get("task_map_generation") or ""))
        except (ValueError, OSError) as exc:
            diagnostics.append(f"Goal Claim Set 不可用：{exc}")
    return {"scope": {"project_id": request.get("project_id", ""), "request_id": request_id,
                       "revision": request.get("revision"), "run_id": run_id,
                       "proposal_digest": request.get("proposal_digest", ""),
                       "source_seq": source_seq, "head_seq": len(all_events), "historical": bool(as_of),
                       **({} if studio else execution_scope(scoped, run_id, ledger=events, as_of=as_of, detail=detail))},
            "request": request, "requirement": detail.get("requirement", {}),
            "compiled": compiled, "events": scoped, "tasks": tasks, "goal_claim_set": goal_claim_set,
            "integration_revisions": _integration_revisions(context.state_dir, scoped, run_id),
            "plans": plans, "versions": versions, "execution_version": version, "diagnostics": diagnostics}
