"""Rebuild product-milestone progress from the Plan, admitted integrations and independent reviews."""

import re

from zf.core.workflow.run_program_schema import digest
from zf.runtime.product_acceptance import product_acceptance_binding_from_package
from zf.runtime.product_milestones import milestones, acceptance_signature
from zf.runtime.product_milestone_review import prior_reviews, schedule
from zf.runtime.product_milestone_retry import retry_request
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_pipeline_contexts import task_pipeline_generation_contexts
from zf.runtime.workflow_operation import reduce_workflow_operations


def integrated_members(state, events, run):
    contexts = task_pipeline_generation_contexts(events)
    result = {}
    for i, event in enumerate(events):
        if (
            event.type != "integration.queue.integrated"
            or event.origin != "kernel"
            or event.payload.get("workflow_run_id") != run
        ):
            continue
        task = event.task_id
        context = contexts.get(task, {})
        desc = event.payload.get("receipt_ref") or {}
        if (
            context.get("workflow_run_id") != run
            or desc.get("kind") != "task_integration_receipt"
            or not desc.get("sha256")
            or event.payload.get("task_map_generation")
            != context.get("task_map_generation")
        ):
            continue
        receipt = hydrate_sidecar_ref(state, desc).payload
        if (
            receipt.get("task_id") != task
            or receipt.get("workflow_run_id") != run
            or receipt.get("status") != "integrated"
            or receipt.get("task_map_generation") != context["task_map_generation"]
            or not re.fullmatch(
                r"(?:[0-9a-f]{40}|[0-9a-f]{64})",
                receipt.get("new_candidate_head") or "",
            )
        ):
            continue
        raw = []
        for ref in receipt.get("rolling_smoke_receipt_refs", []):
            body = hydrate_sidecar_ref(state, ref).payload
            if (
                ref.get("kind") == "rolling_smoke_command_receipt"
                and receipt.get("command_registry_digest")
                and body.get("target_commit") == receipt["new_candidate_head"]
                and body.get("exit_code") == 0
                and body.get("command_registry_digest")
                == receipt.get("command_registry_digest")
            ):
                raw.append(ref)
        if raw and receipt.get("candidate_branch"):
            result[task] = {
                "order": i,
                "event": event.id,
                "receipt": desc,
                "target": receipt["new_candidate_head"],
                "branch": receipt["candidate_branch"],
                "raw": raw,
            }
    return result


def handoff(runtime, source, events, generation, *, dispatch=True, supplemental=None):
    from zf.runtime.software_program_wait import _emit

    state = runtime.state_dir
    binding = product_acceptance_binding_from_package(
        state, generation["plan_package_ref"]
    )
    spec = binding.get("spec") or {}
    rows = milestones(spec)
    if supplemental:
        name = supplemental["milestone_id"]
        if name not in rows:
            raise ValueError(
                "The active Plan no longer covers a required supplemental milestone"
            )
        rows = {name: rows[name]}
    if not rows:
        return {}
    run = generation["workflow_run_id"]
    admitted = integrated_members(state, events, run)
    reviewed = prior_reviews(state, events, run)
    pdd = source.payload.get("pdd_id") or source.payload.get("task_id") or run
    spec_ref = {
        "kind": "product_acceptance_spec",
        "ref": binding["spec_ref"],
        "sha256": binding["spec_digest"],
    }
    states = []
    pending = {}
    for name, row in rows.items():
        tasks = set(row["task_ids"])
        missing = sorted(tasks - admitted.keys())
        result = {
            "milestone_id": name,
            "journey_ids": row["journey_ids"],
            "task_ids": row["task_ids"],
            "remaining_tasks": missing,
            "signature": acceptance_signature(spec, row),
            "reviews": {},
            "status": "in_progress",
            "next_owner": "wrc",
        }
        states.append(result)
        if missing:
            continue
        members = sorted((admitted[t] for t in tasks), key=lambda m: m["order"])
        last = members[-1]
        if len({m["branch"] for m in members}) != 1:
            raise ValueError(
                "Milestone integrations belong to different candidate branches"
            )
        raw = {d["ref"]: d for m in members for d in [m["receipt"], *m["raw"]]}
        result.update(
            target_commit=last["target"],
            integration_refs=[m["receipt"] for m in members],
        )
        for slot in spec.get("candidate_reader_assignments", []):
            ids = sorted(set(slot["journey_ids"]) & set(row["journey_ids"]))
            if not ids:
                continue
            role = slot["role_instance"]
            key = digest(
                [
                    run,
                    name,
                    result["signature"],
                    role,
                    ids,
                    [m["receipt"]["sha256"] for m in members],
                    *([supplemental] if supplemental else []),
                ]
            )
            review = reviewed.get(key)
            retry = retry_request(events, run, key, review)
            if retry:
                result.setdefault("retried_reviews", {})[role] = review
                key = digest([key, retry.id])
                review = reviewed.get(key)
            if review:
                result["reviews"][role] = review
            else:
                result["reviews"][role] = {"status": "awaiting_reader"}
                scope = {
                    "schema_version": "product-milestone-scope.v1",
                    "workflow_run_id": run,
                    "pdd_id": pdd,
                    "milestone_id": name,
                    "review_key": key,
                    **({"retry_of": retry.causation_id, "retry_request": retry.id} if retry else {}),
                    **({"supplemental_check": supplemental} if supplemental else {}),
                    "role": role,
                    "journey_ids": ids,
                    "source_event_id": last["event"],
                    "spec_ref": spec_ref,
                    "task_map_generation": generation["task_map_generation"],
                    "plan_package_ref": generation["plan_package_ref"],
                    "candidate_ref": "refs/heads/" + last["branch"],
                    "target_commit": last["target"],
                    "raw_evidence": list(raw.values()),
                    "target_evidence": last["raw"],
                    "product_acceptance_spec_ref": binding["spec_ref"],
                    "product_acceptance_spec_digest": binding["spec_digest"],
                }
                pending.setdefault(role, scope)
        statuses = {v["status"] for v in result["reviews"].values()}
        if not statuses:
            raise ValueError("A product milestone has no independent Reader assignment")
        if statuses == {"passed"}:
            result.update(status="verified", next_owner="wrc")
        elif "rejected" in statuses:
            result.update(status="rework_required", next_owner="planner")
        elif "blocked" in statuses:
            result.update(status="blocked", next_owner="run_manager")
        else:
            owners = [
                k
                for k, v in result["reviews"].items()
                if v["status"] == "awaiting_reader"
            ]
            result.update(status="awaiting_reader", next_owner=",".join(owners))
    active = reduce_workflow_operations(events, workflow_run_id=run)
    pending_ops = [
        o["operation_id"]
        for o in active.values()
        if o.get("status") in {"running", "reserved", "requested"}
    ]
    summary = {
        **({"supplemental_check": supplemental} if supplemental else {}),
        "generation_ref": generation,
        "milestones": states,
        "in_flight": sorted(pending_ops),
        "next_owner": next(
            (s["next_owner"] for s in states if s["status"] != "verified"),
            "candidate_verify",
        ),
        "status": "ready"
        if all(s["status"] == "verified" for s in states)
        else "waiting",
    }
    from zf.runtime.call_result_envelope import write_immutable_json_sidecar
    from zf.runtime.run_scope import run_aliases
    from zf.runtime.workflow_budget_guard import (
        _effective_run_limits,
        _event_epoch,
        _measurement,
        usage_meter_snapshot,
    )
    from zf.runtime.workflow_budget_status import budget_headroom
    from time import time

    admission = next(
        e
        for e in reversed(events)
        if e.type == "run.admission.admitted"
        and e.origin == "kernel"
        and e.payload.get("workflow_run_id") == run
    )
    limits, budget_revision = _effective_run_limits(
        events,
        admitted_event=admission,
        workflow_run_id=run,
        configured_run_limits={},
        aliases=run_aliases(events),
    )
    progress_id = digest([run, summary, budget_revision, limits])
    prior = next(
        (
            e
            for e in reversed(events)
            if e.type == "workflow.program.milestones.updated"
            and e.actor == "wrc"
            and e.origin == "kernel"
            and e.payload.get("progress_id") == progress_id
        ),
        None,
    )
    if prior:
        descriptor = prior.payload["handoff_ref"]
        hydrate_sidecar_ref(state, descriptor)
    else:
        measured = _measurement(
            baseline=admission.payload.get("budget_snapshot"),
            current=usage_meter_snapshot(runtime),
            elapsed_seconds=max(0, time() - _event_epoch(admission)),
        )
        descriptor = write_immutable_json_sidecar(
            state,
            {
                "schema_version": "product-milestone-handoff.v1",
                "workflow_run_id": run,
                "requirement_revision": hydrate_sidecar_ref(
                    state, source.payload["software_program_ref"]
                ).payload["request_revision"],
                "run_contract_ref": source.payload["run_contract_ref"],
                "budget_limits": limits,
                "remaining_budget": budget_headroom(limits, measured),
                **summary,
            },
            root="workflow/program/milestones/handoffs",
            kind="product_milestone_handoff",
            schema_version="product-milestone-handoff.v1",
            created_by="wrc",
        )
        _emit(
            runtime,
            events,
            source,
            "workflow.program.milestones.updated",
            {
                "handoff_ref": descriptor,
                "progress_id": progress_id,
                **({"step_id": supplemental["step_id"]} if supplemental else {}),
                "next_owner": summary["next_owner"],
                "status": summary["status"],
                "milestones": [
                    {"id": s["milestone_id"], "status": s["status"]} for s in states
                ],
            },
        )
    for row in states:
        if dispatch and not supplemental and row["status"] == "blocked":
            from zf.runtime.product_milestone_retry import request_retry
            for role, review in row["reviews"].items():
                if not review.get("execution_failure") or role in row.get("retried_reviews", {}):
                    continue
                op = next((o for o in active.values()
                           if o.get("call_result_admitted_event_id") == review["source_event_id"]
                           and o.get("status") == "settled"), None)
                if op:
                    # A concurrent newer generation or terminal may have retired this handoff.
                    try:
                        request_retry(state, runtime.event_log, runtime.event_writer, op["operation_id"],
                                      apply=True, runtime=runtime)
                    except ValueError as exc:
                        if str(exc) not in {"The failed milestone review is no longer the active handoff",
                                            "The original Run must be active"}:
                            raise
        if row["status"] in {"rework_required", "blocked"}:
            _emit(
                runtime,
                events,
                source,
                "workflow.program.blocked",
                {
                    "reason": "product milestone "
                    + row["status"]
                    + ": "
                    + row["milestone_id"],
                    "next_owner": row["next_owner"],
                    "milestone_id": row["milestone_id"],
                    "target_commit": row["target_commit"],
                    "generation_ref": generation,
                    "reviews": row["reviews"],
                },
            )
    if dispatch:
        for scope in pending.values():
            schedule(runtime, runtime.event_log.read_all(), scope)
    return {**summary, "handoff_ref": descriptor}
