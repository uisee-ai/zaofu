"""Summarize checkpoints and native metering for an isolated software-qualification Run."""

import argparse
import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.workflow_budget_guard import usage_meter_snapshot
from zf.runtime.workflow_operation import reduce_workflow_operations


def summary(project, preview):
    config = load_config(project / "zf.yaml")
    state = project / config.project.state_dir
    request = preview["request_id"]
    log = EventLog(state / "events.jsonl")
    events = log.read_all()
    runs = build_run_admission_projection(events).runs
    if set(runs) != {request}:
        raise ValueError(
            "Project-wide cost can only be attributed to a single isolated Run"
        )
    admission = next(e for e in events if e.id == runs[request].admitted_event_id)
    transitions = [
        {
            "event": e.type,
            "id": e.id,
            "at": e.ts,
            "cause": e.causation_id,
            **(
                {
                    "task_count": len(e.payload["task_ids"]),
                    "frontier_owner": e.payload["frontier_owner"],
                }
                if e.type == "task.pipeline.generation.admitted"
                else {}
            ),
        }
        for e in events
        if (e.payload.get("workflow_run_id") == request or e.correlation_id == request)
        and e.type
        in {
            "run.admission.admitted",
            "run.paused",
            "run.resumed",
            "plan.artifact_package.admitted",
            "plan.approved",
            "task.pipeline.generation.admitted",
            "workflow.program.plan.bound",
            "workflow.program.candidate.bound",
            "candidate.ready",
            "judge.passed",
            "judge.failed",
            "run.goal.completed",
            "run.goal.blocked",
            "run.cancelled",
        }
    ]
    meter = usage_meter_snapshot(SimpleNamespace(state_dir=state))
    counts = {
        k: meter.get(k)
        for k in (
            "entries",
            "total_tokens",
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "unpriced_entries",
            "partial_entries",
            "billed_usd",
            "provider_reported_usd",
            "estimated_usd",
        )
    }
    unpriced = int(counts.get("unpriced_entries") or 0) > 0
    partial = int(counts.get("partial_entries") or 0) > 0
    from zf.runtime.run_scope import run_aliases
    from zf.runtime.workflow_budget_guard import _effective_run_limits

    limits, budget_revision = _effective_run_limits(
        events,
        admitted_event=admission,
        workflow_run_id=request,
        configured_run_limits={},
        aliases=run_aliases(events),
    )
    from zf.runtime.workflow_program_pipeline import plan_generation
    from zf.runtime.product_acceptance import product_acceptance_binding_from_package
    from zf.runtime.product_milestones import milestones

    plan = plan_generation(
        state, events, request, contract_digest=admission.payload["run_contract_digest"]
    )
    product = (
        product_acceptance_binding_from_package(state, plan["plan_package_ref"]).get(
            "spec"
        )
        or {}
        if plan
        else {}
    )
    named = milestones(product)
    ops = reduce_workflow_operations(events, workflow_run_id=request)
    return {
        "schema_version": "spec218-prd-trial.v1",
        "run_id": request,
        "status": runs[request].status,
        "program_sha256": (
            (preview["artifacts"].get("run_program") or {}).get("ir") or {}
        ).get("compiled_sha256"),
        "proposal_digest": preview["proposal"]["proposal_digest"],
        "oa": "gpt-6-astra",
        "workers": "gpt-6-luna",
        "snapshot_at": events[-1].ts,
        "checkpoints": transitions,
        "formal_product_plan": {
            "generation_id": plan["generation_id"] if plan else None,
            "journeys": len(product.get("user_journeys", [])),
            "named_milestones": len(named),
            "interim_review_eligible": bool(named),
        },
        "operations_by_status": dict(Counter(o["status"] for o in ops.values())),
        "dispatched_readers_by_stage": dict(
            Counter(
                e.payload["stage_id"]
                for e in events
                if e.type == "fanout.child.dispatched"
                and e.payload.get("workflow_run_id") == request
            )
        ),
        "workflow_limits": limits,
        "latest_budget_amendment": budget_revision or None,
        "fail_closed_on_missing_prices": config.budget_fail_closed,
        "runtime_meter": counts,
        "actual_cost_usd": None
        if unpriced or partial or not counts.get("billed_usd")
        else counts["billed_usd"],
        "pricing_status": "unpriced"
        if unpriced
        else "partial"
        if partial
        else "reported"
        if counts["entries"]
        else "unavailable",
        "terminal_success_receipts": sum(
            t["event"] == "run.goal.completed" for t in transitions
        ),
        "qualified_full_prds": None
        if any(t["event"] == "run.goal.completed" for t in transitions)
        else 0,
        "qualification_status": "product acceptance, clean installation and retained journeys require independent evaluation",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--preview", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = summary(args.project.resolve(), json.loads(args.preview.read_text()))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
