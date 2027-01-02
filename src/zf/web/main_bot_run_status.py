"""Evidence for one conversation. Missing inputs never imply a successful delivery."""

from __future__ import annotations

from collections import defaultdict
from math import isfinite
from typing import Any

from zf.core.cost.tracker import CostTracker
from zf.core.security.redaction import redact_text
from zf.core.task.store import TaskStore
from zf.runtime.operator_workflow_approvals import pending_delivery_reviews
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_contract_snapshot import (
    TASK_CONTRACT_AUTHORITY_FIELDS,
    contract_snapshot_identity_fields,
    current_task_contract_identity,
    descriptor_from_payload,
    hydrate_task_contract_snapshot,
)
from zf.runtime.task_pipeline_contexts import task_pipeline_generation_contexts
from zf.runtime.workflow_activity import operation_failed, project_workflow_activity
from zf.runtime.thread_pipeline_retry import thread_retry, thread_runs
from zf.runtime.workflow_operation import operation_request_hash, reduce_workflow_operations
from zf.runtime.workflow_owner_wait import run_of
from zf.web.chat_checkout import resolve_checkout
from zf.web.main_bot_checkpoints import list_thread_checkpoints
from zf.web.main_bot_review import review_view
from zf.web.main_bot_review_checks import latest_verified_checks
from zf.web.main_bot_workers import _report_rows


def _costs(state_dir, events):
    """Attribute usage by source event. A reused worker name is never enough."""
    by_id = {e.id: e for e in events}
    totals = defaultdict(float)
    incomplete = set()
    for record in CostTracker(state_dir / "cost.jsonl").usage_records():
        event = by_id.get(record.get("source_event_id"))
        if not event:
            continue
        p = event.payload
        key = (p.get("workflow_run_id"), p.get("operation_id") or p.get("dispatch_id"),
               event.task_id or p.get("task_id") or "")
        if not key[1]:
            continue
        value = record.get("cost_usd")
        if (not isinstance(value, (int, float)) or not isfinite(value) or value < 0
                or record.get("cost_status") in {"unpriced", "partial", "unknown"}):
            incomplete.add(key)
            continue
        totals[key] += value
    return {key: round(total, 6) for key, total in totals.items() if key not in incomplete}


def _operation(ctx, log, project_id, thread_id, events, op, costs):
    oid = op["operation_id"]
    run_id = op["workflow_run_id"]
    stage = op.get("task_pipeline_stage") or op.get("operation_type")
    verdict = op["semantic_verdict"]
    fanout = stage in {"fanout_writer_child", "fanout_reader_child"}
    result = {}
    evidence = op.get("admitted_control_result_ref") or {}
    if evidence and op.get("call_result_admitted_event_id"):
        try:
            body = hydrate_sidecar_ref(ctx.state_dir, evidence).payload
            expected = {"operation_id": oid, "workflow_run_id": run_id}
            if fanout:
                expected.update({k: op[k] for k in ("task_id", "task_map_generation", "role_instance")})
                expected["attempt_id"] = op["active_attempt_id"]
            if isinstance(body, dict) and all(body.get(k) == v for k, v in expected.items()):
                result = body
        except (KeyError, OSError, ValueError):
            pass
    reason = result.get("reason") or result.get("failure_reason") or result.get("summary") or op.get("reason")
    changed = result.get("changed_files")
    gaps = result.get("known_gaps") or result.get("residual_risks")
    item = {
        "files": [redact_text(f) for f in changed[:25] if isinstance(f, str)] if isinstance(changed, list) else [],
        "gaps": [redact_text(g)[:300] for g in gaps[:10] if isinstance(g, str)] if isinstance(gaps, list) else [],
        "run_id": run_id, "operation_id": oid, "role": op.get("role_instance") or "",
        "stage": stage, "generation": op.get("operation_generation"), "status": op["status"],
        "task_id": op["task_id"], "verdict": verdict if result or not fanout else "",
        "event_id": op.get("last_event_id", ""), "result_schema": result.get("schema_version", ""),
        "reason": redact_text(str(reason or result.get("failure_class") or ""))[:350],
        "attempt_id": op["active_attempt_id"], "input_hash": op.get("request_hash", ""),
        "commit": result.get("target_commit") or result.get("source_commit") or "",
        "evidence_ref": evidence.get("ref", "") if result else "",
        "source_event_id": evidence.get("source_event_id", ""), "cost_usd": costs.get((run_id, oid, op["task_id"])),
        "failed": operation_failed(op),
    }
    if stage in {"impl", "verify"} and (item["failed"] or op["status"] == "superseded"):
        try:
            item["retry"] = thread_retry(
                ctx, log, project_id=project_id, thread_id=thread_id, operation_id=oid, snapshot=events,
            )
        except OSError:
            item["blocked"] = "The original evidence is unavailable. Check the task binding."
        except (ValueError, RuntimeError) as exc:
            item["blocked"] = redact_text(str(exc))[:400]
    return item


def _fanout_requirements(state_dir, operations, tasks, covered):
    """Fanout writers bind immutable task contracts without a task-pipeline generation."""
    rows = {}
    for op in operations:
        if op["operation_type"] != "fanout_writer_child":
            continue
        run, tid = op["workflow_run_id"], op["task_id"]
        if (run, tid) in covered:
            continue
        try:
            request = hydrate_sidecar_ref(state_dir, op["request_ref"]).payload
            if (not isinstance(request, dict) or operation_request_hash(request) != op["request_hash"]
                    or any(request[k] != op[k] for k in ("operation_id", "workflow_run_id", "task_id"))):
                continue
            identity = request["request"]["result_identity"]
            fields = ("workflow_run_id", "task_id", "task_map_generation")
            if not isinstance(identity, dict) or any(not identity[k] or identity[k] != op[k] for k in fields):
                continue
            expected = contract_snapshot_identity_fields(identity)
            if not expected.get("contract_revision"):
                continue
            descriptor = descriptor_from_payload(identity)
            snapshot = hydrate_task_contract_snapshot(state_dir, descriptor, expected=expected)
        except (KeyError, TypeError, ValueError, OSError):
            continue
        task = tasks.get(tid)
        pinned = contract_snapshot_identity_fields(snapshot)
        task_keys = (*fields, "contract_revision", *TASK_CONTRACT_AUTHORITY_FIELDS)
        current = task and current_task_contract_identity(task) == {k: pinned[k] for k in task_keys if k in pinned}
        rows[run, tid, descriptor["sha256"]] = {
            "run_id": run, "task_id": tid, "contract_ref": descriptor["ref"],
            "contract_revision": snapshot["contract_revision"],
            "title": redact_text(str(snapshot.get("title") or snapshot.get("behavior") or ""))[:300],
            "status": task.status if current else "unknown",
            "blocked": redact_text(task.blocked_reason or ", ".join(task.blocked_by)) if current else "",
            "event_id": op.get("started_event_id", ""), "files": [],
        }
    return list(rows.values())


def _dispatches(ctx, project, thread, events, runs, tasks, covered, costs):
    """Legacy worker dispatches can also belong directly to a chat thread."""
    terminal = {(row["task_id"], row["dispatch_id"]): row for row in _report_rows(ctx, project, events, history=True)}
    rows, approvals = {}, {}
    for event in events:
        p = event.payload
        if event.origin != "kernel" or p.get("project_id") not in (None, "", project):
            continue
        tid = event.task_id or p.get("task_id")
        if event.type == "main_bot.prd.approved":
            approvals[tid] = p.get("thread_id")
        dispatch = p.get("dispatch_id")
        if event.type != "task.dispatched" or not dispatch or p.get("operation_id") in covered:
            continue
        task = tasks.get(tid)
        if not task:
            continue
        run_id = p.get("workflow_run_id")
        owner = p.get("thread_key") or p.get("thread_id") or approvals.get(tid)
        if (run_id and run_id not in runs) or (owner and owner != thread) or (not run_id and not owner):
            continue
        completed = terminal.get((tid, dispatch))
        if not completed and task.active_dispatch_id != dispatch:
            continue
        rows[(tid, dispatch)] = {
            "task_id": tid, "role": p.get("assignee") or p.get("role_instance") or "",
            "run_id": run_id or "", "stage": p.get("role") or "worker",
            "operation_id": dispatch, "status": completed["status"] if completed else task.status,
            "event_id": completed["report_id"] if completed else event.id,
            "reason": completed["summary"] if completed else redact_text(task.blocked_reason),
            "failed": completed["status"] == "failed" if completed else task.status == "blocked",
            "commit": completed["source_commit"] if completed else "", "cost_usd": costs.get((run_id, dispatch, tid)),
            "files": [redact_text(f) for f in task.evidence.files_touched[:25]]
                     if completed and task.evidence and task.evidence.commit
                     and task.evidence.commit == completed["source_commit"] else [],
        }
    return list(rows.values())


def _thread_checkouts(ctx, project_id, thread_id, events, ci):
    ids = dict.fromkeys(row["checkout_id"] for row in list_thread_checkpoints(
        ctx.state_dir, project_id=project_id, thread_id=thread_id, limit=200,
    ) if row["checkout_id"])
    for e in events:
        p = e.payload
        if (e.type == "agent.review.checked" and e.origin in {"kernel", ""} and e.actor == "web"
                and p.get("project_id") == project_id and p.get("thread_id") == thread_id and p.get("checkout_id")):
            ids[p["checkout_id"]] = None
    ids.update({row["checkout_id"]: None for row in ci if row.get("checkout_id")})
    return ids


def _review(ctx, project_id, thread_id, events, ci, selected):
    rows = []
    ids = [selected] if selected else _thread_checkouts(ctx, project_id, thread_id, events, ci)
    for checkout_id in ids:
        try:
            cwd = resolve_checkout(ctx.project_root, checkout_id)
            review = review_view(ctx.state_dir, cwd, project_id=project_id, thread_id=thread_id, checkout_id=checkout_id)
            rows.append({
                **{k: review[k] for k in ("checkout_id", "branch", "head", "workspace_tree",
                                          "file_count", "additions", "deletions")},
                "paths": [redact_text(f["path"]) for f in review["files"][:25]],
                "checks": latest_verified_checks(ctx.state_dir, cwd, review, project_id=project_id, thread_id=thread_id),
            })
        except (OSError, RuntimeError, ValueError):
            rows.append({"checkout_id": checkout_id, "unavailable": True, "checks": []})
    return rows


def run_status(ctx: Any, log, events, project_id: str, thread_id: str, checkout_id: str = "") -> dict:
    from zf.web.main_bot_ci import ci_summary

    runs = thread_runs(events, project_id, thread_id)
    # Share Inbox eligibility, but expose only a link to the original thread's review.
    deliveries = pending_delivery_reviews(events)
    for event in events:
        item = deliveries.get(event.id)
        if not item:
            continue
        binding = runs.get(run_of(event))
        if binding and binding["request_id"] == item["request_id"]:
            binding["delivery_review"] = {
                "event_id": event.id,
                "summary": redact_text(item["summary"]),
                "action": ("approve_delivery" if event.payload["blockers"] == ["pre_delivery_human_approval"]
                           else "confirm_delivery"),
            }
    admission = build_run_admission_projection(events)
    for run, binding in runs.items():
        entry = admission.runs.get(run)
        binding["status"] = entry.status if entry else "unknown"
        binding["activity"], _ = project_workflow_activity(events, run, admission=admission)
    costs = _costs(ctx.state_dir, events)
    tasks = {t.id: t for t in reversed(TaskStore(ctx.state_dir / "kanban.json").list_all_with_archive())}
    contexts = task_pipeline_generation_contexts(events)
    ops = reduce_workflow_operations(events)
    linked = [op for op in ops.values() if op["workflow_run_id"] in runs]
    workers = [_operation(ctx, log, project_id, thread_id, events, op, costs) for op in linked]
    direct = _dispatches(ctx, project_id, thread_id, events, runs, tasks, set(ops), costs)
    task_ids = {tid for tid, c in contexts.items() if c.get("workflow_run_id") in runs}
    task_ids.update(row["task_id"] for row in direct if not row["run_id"])
    requirements = []
    for tid in sorted(task_ids):
        task = tasks.get(tid)
        run = contexts.get(tid, {}).get("workflow_run_id", "")
        if run and run not in runs:
            continue
        if not task or (task.execution_binding.workflow_run_id and task.execution_binding.workflow_run_id != run):
            requirements.append({"task_id": tid, "run_id": run, "status": "unknown", "files": []})
            continue
        evidence = task.evidence
        requirements.append({
            "task_id": tid, "run_id": run, "title": redact_text(task.title or task.contract.behavior)[:300],
            "status": task.status, "blocked": redact_text(task.blocked_reason or ", ".join(task.blocked_by)),
            "commit": evidence.commit if evidence else "",
            "files": [redact_text(path) for path in evidence.files_touched[:25]] if evidence else [],
            "event_id": contexts.get(tid, {}).get("generation_admitted_event_id", ""),
        })
    covered = {(row["run_id"], row["task_id"]) for row in requirements}
    requirements.extend(_fanout_requirements(ctx.state_dir, linked, tasks, covered))
    ci = ci_summary(ctx.state_dir, project_id, thread_id, limit=None)
    reviews = _review(ctx, project_id, thread_id, events, ci, checkout_id)
    heads = {row["checkout_id"]: row.get("head") for row in reviews}
    return {
        "runs": list(runs.values()), "workers": workers + direct, "requirements": requirements,
        "reviews": reviews, "ci": [{**row, "stale": heads.get(row["checkout_id"]) != row["head"]} for row in ci],
    }
