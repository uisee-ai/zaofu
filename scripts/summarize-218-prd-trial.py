"""Summarize checkpoints and native metering for an isolated software-qualification Run."""

import argparse
import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.run_contract import hydrate_run_effective_config
from zf.runtime.workflow_budget_guard import usage_meter_snapshot
from zf.runtime.workflow_operation import reduce_workflow_operations


def codex_launches(state, events):
    launches = []
    for event in events:
        if event.type != "worker.launch_artifact.written":
            continue
        launch = event.payload
        if launch["backend"] != "codex":
            continue
        path = (
            Path(launch["artifact_ref"])
            .with_name(f"launch-attempt-{launch['launch_attempt']}.json")
            .resolve()
        )
        if not path.is_relative_to(state.resolve()) or not path.is_file():
            continue
        artifact = json.loads(path.read_text())
        if (artifact["instance_id"], artifact["attempt"]) != (
            launch["instance_id"],
            launch["launch_attempt"],
        ):
            continue
        argv = artifact["argv"]
        model = next(
            (v for flag, v in zip(argv, argv[1:]) if flag in {"--model", "-m"}), None
        )
        effort = next(
            (
                v.split("=", 1)[1].strip('"')
                for v in argv
                if v.startswith("model_reasoning_effort=")
            ),
            None,
        )
        launches.append(
            {
                "instance": launch["instance_id"],
                "model": model,
                "effort": effort,
                "event_id": event.id,
                "attempt": launch["launch_attempt"],
            }
        )
    return launches


def milestone_smoke_links(state, plan, milestones, assignments):
    """Describe declared coverage; the independent Reader determines sufficiency."""
    if not milestones:
        return {}
    from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    from zf.runtime.verification_commands import task_map_verification_commands

    package = hydrate_plan_artifact_package(state, plan["plan_package_ref"])
    task_port = next(
        port
        for port in [*package["produced"], *package["inherited"]]
        if port["logical_name"] == "task_map"
    )
    tasks = {
        (row.get("task_id") or row["id"]): row
        for row in hydrate_sidecar_ref(state, task_port).payload["tasks"]
    }
    links = {}
    for name, milestone in milestones.items():
        subjects = set(milestone["journey_ids"])
        assigned = {
            (ac["task_id"], ac["acceptance_id"])
            for reader in assignments
            if subjects.intersection(reader["journey_ids"])
            for ac in reader["acceptance"]
            if ac["task_id"] in milestone["task_ids"]
        }
        commands = [
            {
                "task_id": key,
                "command_id": c["id"],
                "command": c["command"],
                "acceptance_ids": c["acceptance_ids"],
            }
            for key in milestone["task_ids"]
            for c in task_map_verification_commands(tasks[key])
            if c.get("rolling_smoke") is True
        ]
        covered = {(c["task_id"], ac) for c in commands for ac in c["acceptance_ids"]}
        links[name] = {
            "rolling_commands": commands,
            "assigned_criteria_without_rolling_command": [
                {"task_id": key, "acceptance_id": ac}
                for key, ac in sorted(assigned - covered)
            ],
        }
    return links


def admitted_milestone_reviews(state, events, run_id):
    from zf.runtime.call_result_envelope import hydrate_call_result_envelope
    from zf.runtime.product_milestone_review import prior_reviews
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    results = []
    for review in prior_reviews(state, events, run_id).values():
        scope = hydrate_sidecar_ref(state, review["scope_ref"]).payload
        envelope = hydrate_call_result_envelope(state, review["envelope_ref"])
        consumption = envelope["input_consumption"]
        semantic = hydrate_sidecar_ref(state, envelope["control_result"]).payload
        report = (semantic.get("outputs") or {}).get("result") or {}
        results.append({
            "milestone": scope["milestone_id"],
            "task_map_generation": scope["task_map_generation"],
            "journeys": scope["journey_ids"],
            "assertions": [{"journey_id": journey["journey_id"], "assertion_id": a["assertion_id"], "status": a["status"]}
                           for journey in report.get("journey_results", []) for a in journey.get("assertion_results", [])],
            "role": scope["role"],
            "operation_id": envelope["identity"]["operation_id"],
            "target_commit": scope["target_commit"],
            "verdict": review["status"],
            "admission_event": review["source_event_id"],
            "result_sha256": review["envelope_ref"]["sha256"],
            "input_consumption": consumption["status"],
            "read_ledger_digest": consumption.get("read_ledger_digest"),
            "pinned_evidence": [
                {"kind": item["kind"], "sha256": item["sha256"]}
                for item in scope["raw_evidence"]
            ],
        })
    return results


def sibling_work_at_reader_pass(state, events, run, milestones, reviews):
    """Only an issued, running sibling attempt before its own Git effect proves this order."""
    from zf.runtime.product_milestone_frontier import integrated_members

    if not reviews:
        return []
    final = integrated_members(state, events, run)
    positions = {e.id: i for i, e in enumerate(events)}
    result = []
    for review in reviews:
        if review["verdict"] != "passed":
            continue
        cut = positions[review["admission_event"]]
        prefix = events[:cut + 1]
        before = integrated_members(state, prefix, run)
        running = [op for op in reduce_workflow_operations(prefix, workflow_run_id=run).values()
                   if op.get("status") == "running" and op.get("active_attempt_id")
                   and op.get("task_map_generation") == review["task_map_generation"]
                   and op.get("task_pipeline_stage") in {"impl", "verify", "integration"}]
        for sibling, row in milestones.items():
            if sibling == review["milestone"]:
                continue
            for op in running:
                task = op["task_id"]
                if task not in row["task_ids"] or task in before:
                    continue
                later = final.get(task) or {}
                later_event = None
                if later.get("order", -1) > cut:
                    effect = events[later["order"]]
                    if effect.payload.get("task_map_generation") == op["task_map_generation"]:
                        later_event = effect.id
                result.append({"passed_milestone": review["milestone"], "passing_event": review["admission_event"],
                               "sibling_milestone": sibling, "sibling_task": task, "operation": op["operation_id"],
                               "attempt": op["active_attempt_id"], "start_event": op.get("started_event_id"),
                               "later_integration": later_event})
    return result


def final_gate_operations(state, events, run_id, operations):
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    admitted = {
        e.payload["operation_id"]: e for e in events
        if e.type == "workflow.call.result.admitted" and e.origin == "kernel"
        and e.payload.get("workflow_run_id") == run_id and e.payload.get("admission_status") == "admitted"
    }
    gates = []
    for op in operations.values():
        if not op.get("role_instance") or not op.get("request_ref"):
            continue
        request = hydrate_sidecar_ref(state, op["request_ref"]).payload["request"]
        profile = request.get("output_profile_id")
        if (profile not in {"candidate-verify", "thin-judge-goal-closure"}
                and request.get("canonical_success_event") != "flow.discovery.child.completed"):
            continue
        event = admitted.get(op["operation_id"])
        gates.append({
            "stage": request.get("stage_id"), "profile": profile,
            "role": op["role_instance"], "status": op["status"],
            "operation_id": op["operation_id"], "target_commit": request.get("target_commit"),
            "journeys": (request.get("candidate_reader_scope") or {}).get("journey_ids", []),
            "semantic_verdict": op.get("semantic_verdict") or None,
            "admission_event": event.id if event else None,
            "envelope_sha256": event.payload["envelope_ref"]["sha256"] if event else None,
        })
    return gates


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
    effective = hydrate_run_effective_config(
        state,
        {
            "config": {
                "effective_snapshot_ref": preview["proposal"]["effective_config_ref"],
                "effective_snapshot_digest": admission.payload[
                    "effective_config_digest"
                ],
            }
        },
    )
    oa = effective["workflow"]["orchestration"]["oa_profile"]
    roles = {
        role["instance_id"]: {
            "model": role.get("model"),
            "effort": role.get("model_reasoning_effort"),
        }
        for role in effective["roles"]
    }
    runtime = effective.get("runtime") or {}
    manager = runtime.get("run_manager") or {}
    channel = effective.get("channel") or {}
    auxiliary = {
        name: {"model": item.get("model"), "effort": item.get("model_reasoning_effort")}
        for name, item in (("run_manager", manager.get("resident_agent")),
                           ("source_repair", manager.get("source_repair")), ("evolution", runtime.get("evolution")))
        if item and item.get("model")
    }
    if channel.get("codex_model"):
        auxiliary["channel"] = {"model": channel["codex_model"], "effort": channel.get("codex_reasoning_effort")}
    worker_models = {role: spec["model"] for role, spec in roles.items() if role != oa}
    model_names = set(worker_models.values())
    observed_models = {}
    unscoped_models = {}
    for event in events:
        if (
            event.type == "agent.usage"
            and not event.payload.get("workflow_run_id")
            and event.payload.get("model")
        ):
            unscoped_models.setdefault(event.actor, set()).add(event.payload["model"])
        if (
            event.type == "agent.usage"
            and event.payload.get("workflow_run_id") == request
            and event.payload.get("model")
        ):
            observed_models.setdefault(event.actor, set()).add(event.payload["model"])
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
            "workflow.program.milestone.review_requested",
            "workflow.program.milestones.updated",
            "integration.queue.integrated",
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
    reviews = admitted_milestone_reviews(state, events, request)
    ops = reduce_workflow_operations(events, workflow_run_id=request)
    return {
        "schema_version": "spec218-prd-trial.v1",
        "run_id": request,
        "status": runs[request].status,
        "program_sha256": (
            (preview["artifacts"].get("run_program") or {}).get("ir") or {}
        ).get("compiled_sha256"),
        "proposal_digest": preview["proposal"]["proposal_digest"],
        "oa": roles[oa]["model"],
        "workers": next(iter(model_names)) if len(model_names) == 1 else worker_models,
        "effective_config_digest": admission.payload["effective_config_digest"],
        "configured_role_models": roles,
        "configured_auxiliary_models": auxiliary,
        "isolated_project_codex_launches": codex_launches(state, events),
        "provider_usage_models": {
            role: sorted(models) for role, models in sorted(observed_models.items())
        },
        "isolated_project_usage_models_without_run_tag": {
            role: sorted(models) for role, models in sorted(unscoped_models.items())
        },
        "snapshot_at": events[-1].ts,
        "checkpoints": transitions,
        "formal_product_plan": {
            "generation_id": plan["generation_id"] if plan else None,
            "journeys": len(product.get("user_journeys", [])),
            "named_milestones": len(named),
            "milestones": list(named.values()),
            "reader_assignments": product.get("candidate_reader_assignments", []),
            "interim_review_eligible": bool(named),
            "milestone_smoke_links": milestone_smoke_links(
                state, plan, named, product.get("candidate_reader_assignments", [])
            ),
        },
        "operations_by_status": dict(Counter(o["status"] for o in ops.values())),
        "admitted_milestone_reviews": reviews,
        "sibling_work_at_reader_pass": sibling_work_at_reader_pass(state, events, request, named, reviews),
        "final_gate_operations": final_gate_operations(state, events, request, ops),
        "artifact_read_denials": [
            {"event_id": e.id, "at": e.ts, "attempt_id": e.payload.get("attempt_id"), "code": e.payload.get("denial_code")}
            for e in events if e.type == "artifact.read.denied" and e.payload.get("workflow_run_id") == request
        ],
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
