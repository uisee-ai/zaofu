"""Trace a Spec 218 OA team choice from the approved Plan to the actual signer's sealed reads."""

import argparse
import json
from pathlib import Path

from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.runtime.run_scope import events_for_run
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_operation import reduce_workflow_operations


def ledger_reads(state, event, *, source, digest, consumer):
    if not event or not event.payload.get("read_ledger_ref") or not digest:
        return []
    p = event.payload
    raw = hydrate_sidecar_ref(state, p["read_ledger_ref"]).payload
    rows = [json.loads(line) for line in raw.splitlines() if line]
    fields = ("source_id", "artifact_sha256", "json_path", "returned_bytes", "page_start", "page_end", "page_total",
              "consumer_actor", "consumer_purpose", "attempt_id", "provider_delivery_status")
    return [{k: row.get(k) for k in fields} for row in rows if
            row.get("source_id") == source and row.get("artifact_sha256") == digest
            and row.get("consumer_actor") == consumer and row.get("operation_id") == p["operation_id"]
            and row.get("attempt_id") == p["attempt_id"] and row.get("workflow_run_id") == p["workflow_run_id"]
            and row.get("status") == "read" and row.get("returned_bytes", 0) > 0
            and row.get("provider_delivery_status") == "observed_in_transcript"]


def checkpoint(state, requested, events, results):
    p = requested.payload
    op = p["operation_id"]
    decision = results.get(op)
    context = hydrate_sidecar_ref(state, p["checkpoint_input_ref"]).payload
    sources = {r["source_id"]: r for r in context["sources"]}
    scope_ref = sources.get("initial-task-verify-scope", {})
    scope = hydrate_sidecar_ref(state, scope_ref).payload if scope_ref else {}
    body = hydrate_sidecar_ref(state, decision.payload["control_result_ref"]).payload if decision else {}
    reads = ledger_reads(state, decision, source="initial-task-verify-scope", digest=scope_ref.get("sha256"),
                         consumer=body.get("role_instance"))
    admission = next((e for e in events if e.type == "orchestrator.run_plan.admitted"
                      and e.origin == "kernel" and e.payload.get("operation_id") == op), None)
    signed = next((e for e in events if e.type in {"orchestrator.semantic.decision.shadowed", "orchestrator.semantic.decision.applied"}
                   and e.origin == "kernel" and e.payload.get("operation_id") == op), None)
    plan_ref = admission.payload["execution_plan_ref"] if admission else {}
    execution = hydrate_sidecar_ref(state, plan_ref).payload if plan_ref else {}
    delegated = {d["work_unit_id"]: d.get("preferred_role_refs", []) for d in execution.get("delegation", [])}
    units = [{**{k: u.get(k) for k in ("work_unit_id", "task_ids", "verification_scope")}, "eligible_signers": delegated.get(u["work_unit_id"], []),
              "specialists": u.get("specialists", [])} for u in execution.get("work_units", [])
             if {"verify", "prd-lanes-verify"}.intersection(u.get("stage_ids") or [])]
    authored = (body.get("run_plan") or {}).get("graph", {}).get("work_units", [])
    package_ref = sources.get("plan-artifact-package", {})
    package = next((e for e in events if e.type == "plan.artifact_package.admitted" and e.origin == "kernel"
                    and e.payload.get("package_digest") == package_ref.get("sha256") and e.ts <= requested.ts), None)
    approval = next((e for e in events if e.type == "plan.approved" and e.origin == "kernel"
                     and e.payload.get("plan_artifact_package_digest") == package_ref.get("sha256")), None)
    review = next((e for e in results.values() if package and e.payload.get("control_result_schema") == "plan-synthesis-result.v1"
                   and e.payload.get("source_event_id") == package.payload.get("source_event_id") and e.ts <= requested.ts), None)
    scope_bound = bool(package and scope and admission and scope["workflow_run_id"] == p["workflow_run_id"]
                       and scope["plan_artifact_package_digest"] == package_ref["sha256"] == admission.payload["plan_artifact_package_digest"]
                       and scope["task_map_generation"] == admission.payload["task_map_generation"])
    return {
        "operation": op, "checkpoint_request": requested.id, "policy": p.get("checkpoint_policy"),
        "evidence_package_event": package.id if package else None, "package_sha256": package_ref.get("sha256"),
        "package_admitted_at": package.ts if package else None, "plan_review_result": review.id if review else None,
        "plan_review_verdict": review.payload.get("semantic_verdict") if review else None,
        "formal_plan_approval": approval.id if approval else None,
        "plan_approval_at": approval.ts if approval else None, "plan_approved_before_oa_result": bool(approval and decision and approval.ts <= decision.ts),
        "task_map_sha256": scope.get("task_map_sha256"), "scope_sha256": scope_ref.get("sha256"), "scope_bound": scope_bound,
        "local_acceptance": {t: row.get("task_verify_acceptance_ids") for t, row in scope.get("tasks", {}).items()},
        "scope_reads": reads, "source_ledger_sha256": (decision.payload.get("read_ledger_ref") or {}).get("sha256") if decision else None,
        "offered_patterns": context["checkpoint_context"].get("verify_specialist_patterns", {}),
        "team_reason": context["checkpoint_context"].get("verify_team_reason"),
        "semantic_result": decision.id if decision else None, "decision": body.get("decision"),
        "reason": body.get("summary"), "authored_units": len(authored), "decision_event": signed.id if signed else None,
        "decision_at": decision.ts if decision else None, "execution_plan_admitted_at": admission.ts if admission else None,
        "applied": bool(signed and signed.payload.get("applied")), "plan_admission": admission.id if admission else None,
        "execution_plan_sha256": plan_ref.get("sha256"), "authored_units_match": bool(execution and authored == execution["work_units"]),
        "verify_units": units,
    }


def opinion(state, invocation, operations, events, results, plans, root_task):
    p = invocation.payload
    op = operations[p["workflow_operation_id"]]
    request = hydrate_sidecar_ref(state, op["request_ref"]).payload["request"]
    unit = request["verify_specialist_obligation"]
    plan = plans.get(unit["execution_plan_ref"]["sha256"], {})
    role, task, obligation = unit["role"], unit["task_id"], unit["obligation_id"]
    selected = next((m for u in plan.get("verify_units", []) if u["work_unit_id"] == unit["work_unit_id"] and task in u["task_ids"]
                     for m in u["specialists"] if m["role"] == role and m["obligation_id"] == obligation), {})
    children = [e for e in events if e.type == "fanout.child.dispatched" and e.payload.get("parent_operation_id") == op["operation_id"]
                and e.payload.get("role_instance") == role and e.payload.get("stage_id") == request["pattern_id"]
                and e.payload.get("target_ref") == unit["target_commit"]
                and e.payload.get("task_id") == task and e.payload.get("parent_task_id") == root_task]
    generation = next((e for e in events if e.id == invocation.causation_id
                       and e.type == "task.pipeline.generation.admitted" and e.origin == "kernel"), None)
    expected = {"workflow_run_id": p["workflow_run_id"], "attempt_domain": "task", "task_id": task,
                "target_commit": unit["target_commit"], "task_map_generation": unit["task_map_generation"]}
    for key in ("plan_artifact_package_id", "plan_artifact_package_ref", "plan_artifact_package_digest"):
        expected[key] = generation.payload.get(key) if generation else None
    parent_result = results.get(op["operation_id"])
    parent = hydrate_sidecar_ref(state, parent_result.payload["envelope_ref"]).payload if parent_result else {}
    aggregate = hydrate_sidecar_ref(state, parent["control_result"]).payload if parent else {}
    parent_bound = bool(parent_result and op.get("admitted_call_result_ref") == parent_result.payload["envelope_ref"]
                        and aggregate.get("operation_id") == op["operation_id"] and aggregate.get("verdict") == "passed"
                        and all(value and parent["identity"].get(key) == value for key, value in expected.items()))
    returned = {(ref["ref"], ref["sha256"]) for ref in aggregate.get("child_call_result_refs", [])}
    children_admitted, transfers = [], []
    for child in children:
        child_op = operations.get(child.payload["operation_id"], {})
        result = results.get(child.payload["operation_id"])
        if (not result or result.payload.get("control_result_schema") != "workflow-read-result.v1"
                or result.payload.get("semantic_verdict") not in {"passed", "approved", "rejected"}
                or child_op.get("status") != "settled" or child_op.get("parent_operation_id") != op["operation_id"]
                or child_op.get("request_hash") != result.payload.get("request_hash")
                or result.payload.get("envelope_ref") != child_op.get("admitted_call_result_ref")):
            continue
        evidence = result.payload["control_result_ref"]
        opinion_body = hydrate_sidecar_ref(state, evidence).payload
        contract_reads = ledger_reads(state, result, source="specialist-contract", digest=request["contract_ref"]["sha256"], consumer=role)
        ref = result.payload["envelope_ref"]
        child_envelope = hydrate_sidecar_ref(state, ref).payload
        identity_bound = bool(child_envelope["execution"]["status"] == "completed"
                              and all(value and child_envelope["identity"].get(key) == value for key, value in expected.items()))
        returned_by_parent = (ref["ref"], ref["sha256"]) in returned
        children_admitted.append({"dispatch": child.id, "result": result.id, "operation": child_op["operation_id"],
                                  "opinion_sha256": evidence["sha256"], "opinion_summary": opinion_body.get("summary"),
                                  "evidence_refs": opinion_body.get("evidence_refs", []), "contract_reads": contract_reads,
                                  "identity_bound": identity_bound, "returned_by_parent": returned_by_parent})
        target = unit["target_commit"]
        source = "specialist-" + obligation
        for signer in events:
            s = signer.payload
            if (signer.type != "task.pipeline.stage.dispatched" or s.get("task_pipeline_stage") != "verify"
                    or s.get("task_id") != task or s.get("target_commit") != target or s.get("role_instance") == role):
                continue
            assignment = s.get("orchestration_assignment", {})
            if (assignment.get("work_unit_id") != unit["work_unit_id"] or assignment.get("execution_plan_ref") != unit["execution_plan_ref"]
                    or assignment.get("contract_revision") != unit["contract_revision"] or s.get("task_map_generation") != unit["task_map_generation"]):
                continue
            if not any(r.get("source_id") == source and r.get("artifact_sha256") == evidence["sha256"] for r in s.get("required_reads", [])):
                continue
            verdict = results.get(s["operation_id"])
            reads = ledger_reads(state, verdict, source=source, digest=evidence["sha256"], consumer=s["role_instance"])
            signer_body = hydrate_sidecar_ref(state, verdict.payload["control_result_ref"]).payload if verdict else {}
            transfers.append({"child_dispatch": child.id, "child_dispatched_at": child.ts, "child_operation": child_op["operation_id"],
                              "child_task": child.payload["task_id"], "child_parent_task": child.payload["parent_task_id"],
                              "opinion_result": result.id, "opinion_admitted_at": result.ts,
                              "contract_reads": contract_reads, "opinion_verdict": result.payload["semantic_verdict"],
                              "child_identity_bound": identity_bound, "returned_by_parent": returned_by_parent,
                              "opinion_summary": opinion_body.get("summary") or (opinion_body.get("report") or {}).get("summary"),
                              "opinion_sha256": evidence["sha256"],
                              "signer": s["role_instance"], "signer_dispatch": signer.id, "signer_dispatched_at": signer.ts,
                              "signer_result": verdict.id if verdict else None, "signer_result_at": verdict.ts if verdict else None,
                              "signer_verdict": verdict.payload["semantic_verdict"] if verdict else None,
                              "signer_summary": signer_body.get("summary"), "signer_result_sha256": (verdict.payload.get("control_result_ref") or {}).get("sha256") if verdict else None,
                              "signer_ledger_sha256": (verdict.payload.get("read_ledger_ref") or {}).get("sha256") if verdict else None,
                              "sealed_reads": reads, "ordered": bool(verdict and invocation.ts <= child.ts <= result.ts <= signer.ts <= verdict.ts)})
    from zf.runtime.task_verify_specialists import _cancelled_dispatch
    cancelled = _cancelled_dispatch(events, invocation, op)
    grant_bound = (op["request_hash"] == p["workflow_operation_request_hash"] and p["verify_specialist_obligation"] == unit
                   and p["artifact_refs"] == [request["contract_ref"]] and p["target_ref"] == unit["target_commit"]
                   and all(unit.get(k) == v for k, v in selected.items()))
    return {"task": task, "unit": unit["work_unit_id"], "obligation": obligation, "reader": role,
            "question": unit["question"], "selection_reason": unit.get("selection_reason"), "expected_output": unit["expected_output"],
            "contract_input_sha256": request["contract_ref"]["sha256"], "target": unit["target_commit"], "task_map_generation": unit["task_map_generation"],
            "contract_revision": unit["contract_revision"], "grant": invocation.id, "operation": op["operation_id"],
            "pattern": request["pattern_id"], "execution_plan_sha256": unit["execution_plan_ref"]["sha256"],
            "grant_bound": bool(selected and grant_bound), "parent_status": op.get("status"),
            "dispatch_failure": ({"event": cancelled.id, "handoff": cancelled.causation_id, "reason": cancelled.payload["reason"],
                                  "error": cancelled.payload.get("error")} if cancelled else None),
            "generation_admission": generation.id if generation else None, "plan_package_digest": expected["plan_artifact_package_digest"],
            "aggregate_result": parent_result.id if parent_result else None, "aggregate_verdict": aggregate.get("verdict"),
            "aggregate_identity_bound": parent_bound,
            "aggregate_rejections": [{"event": e.id, "reason": e.payload.get("reason"), "issues": e.payload.get("issues")}
                                     for e in events if e.type == "workflow.call.result.invalid" and e.origin == "kernel"
                                     and e.payload.get("operation_id") == op["operation_id"] and e.payload.get("request_hash") == op["request_hash"]],
            "child_dispatches": [child.id for child in children], "child_results": children_admitted, "transfers": transfers}


def approved_team(state, preview, events, admission):
    proposal = hydrate_sidecar_ref(state, preview["request"]["proposal_ref"]).payload
    digest = proposal["target_config"]["sha256"]
    apply = next((e for e in events if e.type == "workflow.config.change.applied"
                  and e.payload.get("proposal_digest") == proposal["proposal_digest"]
                  and e.payload.get("target_config_digest") == digest and e.ts <= admission.ts), None)
    ref = proposal["effective_config_ref"]
    if not apply or ref["sha256"] != admission.payload["effective_config_digest"]:
        raise ValueError("The approved source config or its Run binding cannot be verified")
    snapshot = hydrate_sidecar_ref(state, ref).payload
    team = snapshot["compiled_graph"].get("stage_teams", {}).get("task_verify", {})
    return {"proposal_digest": proposal["proposal_digest"], "config_sha256": digest, "config_applied": apply.id,
            "effective_config_sha256": admission.payload["effective_config_digest"], "team": team,
            "open_assignment": bool(team.get("mode") == "oa_run_plan" and team.get("specialist_roles")
                                    and set(team) == {"mode", "specialist_roles", "reason"})}


def complete_root_read(pages):
    if not pages or any(not all(isinstance(x, int) for x in page) for page in pages):
        return False
    total = pages[0][2]
    covered = 0
    for start, end, size in sorted(pages):
        if size != total or not 0 <= start < end <= total or start > covered:
            return False
        covered = max(covered, end)
    return covered == total


def judge_team_receipt(state, events, results, plans, opinions, run):
    judges = [e for e in results.values() if e.payload["control_result_schema"] == "goal-closure-result.v1"]
    if not judges:
        return {"verdict": None, "originals": [], "all_originals_read": False, "all_originals_read_in_full": False}
    event = judges[-1]
    p = event.payload
    body = hydrate_sidecar_ref(state, p["control_result_ref"]).payload
    fact = hydrate_sidecar_ref(state, {"ref": body["closure_fact_ref"], "sha256": body["closure_fact_digest"]}).payload
    team = fact.get("task_verify_team_evidence", {})
    originals = team.get("read_sources", [])
    before = events[:events.index(event)]
    freeze = next((e for e in reversed(before) if e.type == "candidate.ready" and e.origin == "kernel"), None)
    target = body.get("target_commit")
    bound = bool(freeze and target and target == fact["candidate_head_commit"] == freeze.payload.get("candidate_head_commit")
                 and run == body["workflow_run_id"] == fact["workflow_run_id"] == freeze.payload["workflow_run_id"]
                 and all(body.get(k) and body[k] == fact.get(k) == freeze.payload.get(k)
                         for k in ("task_map_generation", "plan_artifact_package_digest"))
                 and all(body.get(k) == p.get(k) for k in ("operation_id", "attempt_id", "request_hash")))
    required = {}
    tasks = set()
    eligible = set(freeze.payload["completed_task_ids"]) if freeze else set()
    for plan in plans.values():
        if not plan["applied"] or plan["package_sha256"] != body.get("plan_artifact_package_digest"):
            continue
        required["verify-team-decision-" + plan["semantic_result"]] = results[plan["operation"]].payload["control_result_ref"]["sha256"]
        required["verify-team-plan-" + plan["plan_admission"]] = plan["execution_plan_sha256"]
        required["verify-team-scope-" + plan["checkpoint_request"]] = plan["scope_sha256"]
        tasks.update(t for unit in plan["verify_units"] for t in unit["task_ids"] if t in eligible)
    signed_tasks = {r["task_id"]: r for r in fact.get("task_verify_evidence", [])}
    for task in tasks:
        row = signed_tasks.get(task, {})
        signer = results.get(row.get("operation_id"))
        required["task-verify-" + task] = (signer.payload["control_result_ref"]["sha256"]
                if signer and signer.id == row["admitted_event_id"] and signer.payload["control_result_schema"] == "verification-result.v1" else None)
    current_signers = True
    for op in opinions:
        for transfer in op["transfers"]:
            if (op["task"] in tasks and transfer["child_identity_bound"] and transfer["returned_by_parent"] and transfer["sealed_reads"]):
                if transfer["signer_result"] != signed_tasks.get(op["task"], {}).get("admitted_event_id"):
                    current_signers = False
                required["verify-team-opinion-" + transfer["opinion_result"]] = transfer["opinion_sha256"]
    provided = {s["source_id"]: s["sha256"] for s in originals}
    reads = []
    for source, digest in sorted(required.items()):
        observed = ledger_reads(state, event, source=source, digest=digest, consumer=body["role_instance"]) if provided.get(source) == digest else []
        rows = [r for r in observed if r["consumer_purpose"] == "thin-judge-goal-closure" and r["json_path"] == "$"]
        pages = [[r["page_start"], r["page_end"], r["page_total"]] for r in rows]
        reads.append({"source": source, "sha256": digest, "granted": bool(digest and provided.get(source) == digest),
                      "provider_observations": len(rows), "returned_bytes": sum(r["returned_bytes"] for r in rows),
                      "root_pages": pages, "complete_root": complete_root_read(pages)})
    complete = bool(bound and tasks and current_signers and any(k.startswith("verify-team-opinion-") for k in required)
                    and provided == required and len(provided) == len(originals)
                    and all(r["granted"] and r["provider_observations"] for r in reads))
    return {"admission": event.id, "role": body["role_instance"], "verdict": body["verdict"], "summary": body["summary"],
            "target": target, "frozen_target_bound": bound, "fact_sha256": body["closure_fact_digest"],
            "read_ledger_sha256": (p.get("read_ledger_ref") or {}).get("sha256"),
            "originals": reads, "granted_originals": len(originals), "all_originals_read": complete,
            "all_originals_read_in_full": complete and all(r["complete_root"] for r in reads)}


def audit(home):
    project = home / "project"
    state = project / load_config(project / "zf.yaml").project.state_dir
    all_events = EventLog(state / "events.jsonl").read_all()
    preview = json.loads((home / "preview.json").read_text())
    run = preview["request"]["request_id"]
    admissions = [e for e in all_events if e.type == "run.admission.admitted" and e.origin == "kernel"]
    if len(admissions) != 1 or admissions[0].payload.get("workflow_run_id", admissions[0].correlation_id) != run:
        raise ValueError("The audit requires one isolated, admitted Run")
    registered = approved_team(state, preview, all_events, admissions[0])
    events = events_for_run(all_events, run_id=run)
    results = {e.payload["operation_id"]: e for e in events if e.type == "workflow.call.result.admitted"
               and e.origin == "kernel" and e.payload.get("admission_status") == "admitted"}
    decisions = [checkpoint(state, e, events, results) for e in events if e.origin == "kernel"
                 and e.type == "orchestrator.semantic.checkpoint.requested" and e.payload.get("checkpoint") == "pre_impl"]
    plans = {row["execution_plan_sha256"]: row for row in decisions if row["execution_plan_sha256"]}
    operations = reduce_workflow_operations(events)
    root_task = admissions[0].task_id or admissions[0].payload["task_id"]
    opinions = [opinion(state, e, operations, events, results, plans, root_task) for e in events if e.origin == "kernel"
                and e.type == "workflow.invoke.requested" and e.payload.get("verify_specialist_obligation")]
    controls = [{"id": e.id, "action": e.payload.get("action")} for e in all_events
                if e.type == "control.action.requested" and e.ts > admissions[0].ts]
    dispatched = []
    expected = []
    for plan in plans.values():
        for u in plan["verify_units"]:
            for task in u["task_ids"]:
                for member in u["specialists"]:
                    expected.append([plan["execution_plan_sha256"], task, u["work_unit_id"], member["obligation_id"]])
    for op in opinions:
        plan = plans.get(op["execution_plan_sha256"], {})
        if (plan.get("policy") == "blocking" and plan.get("applied") and plan.get("scope_bound") and plan.get("scope_reads")
                and plan.get("plan_review_verdict") in {"passed", "approved"}
                and plan.get("authored_units_match") and op["grant_bound"] and op["parent_status"] == "settled"
                and op["aggregate_identity_bound"] and op["plan_package_digest"] == plan["package_sha256"]
                and plan.get("team_reason") == registered["team"].get("reason")
                and set(plan["offered_patterns"]) == set(registered["team"].get("specialist_roles", []))
                and op["pattern"] in plan["offered_patterns"].get(op["reader"], [])
                and any(t["ordered"] and t["contract_reads"] and t["child_identity_bound"] and t["returned_by_parent"]
                        and t["signer_verdict"] in {"passed", "approved", "rejected", "failed"}
                        and any(r["consumer_purpose"] == "task-verify" for r in t["sealed_reads"]) for t in op["transfers"])):
            dispatched.append([op["execution_plan_sha256"], op["task"], op["unit"], op["obligation"]])
    return {"schema": "spec218-oa-verify-team.v1", "run": run, "admission": admissions[0].id, "root_task": root_task, "approved": registered,
            "post_admission_controls": controls, "judge_team_evidence": judge_team_receipt(state, events, results, plans, opinions, run),
            "checkpoints": decisions, "opinions": opinions, "expected_obligations": expected, "verified_transfers": dispatched,
            "dynamic_team_proven": bool(registered["open_assignment"] and expected and sorted(expected) == sorted(dispatched) and not controls),
            "settlements": [e.id for e in events if e.type == "run.delivery.settled" and e.origin == "kernel"],
            "completions": [e.id for e in events if e.type == "run.goal.completed" and e.origin == "kernel"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.trial.resolve()), ensure_ascii=False, indent=2))
