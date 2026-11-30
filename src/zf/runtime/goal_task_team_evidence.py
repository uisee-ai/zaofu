"""Present an applied Task Verify assignment and the signed inputs of its frozen verifier to Judge."""

from zf.runtime.artifact_read_ledger import validate_required_reads
from zf.runtime.call_result_envelope import hydrate_call_result_envelope
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_operation import reduce_workflow_operations


def _source(descriptor, kind, source_id):
    if (not isinstance(descriptor, dict) or descriptor.get("access_scope")
            or not descriptor.get("ref") or not descriptor.get("sha256")):
        raise ValueError("Task Verify team evidence must be a shareable typed reference")
    return {"ref": descriptor["ref"], "sha256": descriptor["sha256"], "kind": kind, "source_id": source_id}


def _checkpoint_evidence(state, before, admitted, decision, run, generation, package):
    req = next((e for e in before if e.type == "orchestrator.semantic.checkpoint.requested" and e.origin == "kernel"
                and e.payload.get("operation_id") == decision.payload["operation_id"]
                and e.payload.get("request_hash") == admitted.payload["request_hash"]), None)
    material = next((e for e in before if e.type == "plan.artifact_package.admitted" and e.origin == "kernel"
                     and e.payload.get("package_digest") == package and req and e.ts <= req.ts), None)
    approval = next((e for e in before if e.type == "plan.approved" and e.origin == "kernel"
                     and e.payload.get("plan_artifact_package_digest") == package), None)
    review = next((e for e in before if material and e.type == "workflow.call.result.admitted" and e.origin == "kernel"
                   and e.payload.get("source_event_id") == material.payload.get("source_event_id")
                   and e.payload.get("control_result_schema") == "plan-synthesis-result.v1"
                   and e.payload.get("semantic_verdict") in {"passed", "approved"}), None)
    timeline = {"plan_package_admission": material.id if material else None,
                "independent_plan_review": review.id if review else None, "reviewed_at": review.ts if review else None,
                "checkpoint_request": req.id if req else None, "formal_plan_approval": approval.id if approval else None,
                "formal_plan_approved_at": approval.ts if approval else None}
    if not req or not admitted.payload.get("read_ledger_ref"):
        return timeline, []
    context = hydrate_sidecar_ref(state, req.payload["checkpoint_input_ref"]).payload
    scope = next((s for s in context["sources"] if s["source_id"] == "initial-task-verify-scope"), None)
    if not scope:
        return timeline, []
    body = hydrate_sidecar_ref(state, scope).payload
    required = {"source_id": scope["source_id"], "artifact_id": scope["artifact_id"], "artifact_sha256": scope["sha256"],
                "json_path": "$", "min_returned_bytes": 1}
    if ((body.get("workflow_run_id"), body.get("task_map_generation"), body.get("plan_artifact_package_digest")) != (run, generation, package)
            or validate_required_reads(state, policy={"attempt_id": admitted.payload["attempt_id"], "required_reads": [required]},
                                       ledger_descriptor=admitted.payload["read_ledger_ref"])):
        return timeline, []
    source = _source(scope, "initial_task_verify_scope", "verify-team-scope-" + req.id)
    return {**timeline, "read_scope": source["source_id"], "scope_read_ledger_sha256": admitted.payload["read_ledger_ref"]["sha256"]}, [source]


def _decision(state, before, by_id, assignment, task, run, generation, package):
    applied = next((e for e in reversed(before) if e.type == "orchestrator.semantic.decision.applied"
                    and e.origin == "kernel" and e.payload.get("applied") is True
                    and e.payload.get("checkpoint_policy") == "blocking"
                    and e.payload.get("execution_plan_ref") == assignment["execution_plan_ref"]), None)
    if not applied:
        return None
    plan = by_id[applied.payload["run_plan_event_id"]]
    published = by_id[applied.payload["decision_event_id"]]
    admitted = by_id[published.payload["semantic_submit_admission_event_id"]]
    operation = applied.payload["operation_id"]
    ordered = {e.id: i for i, e in enumerate(before)}
    if (any(e.id not in ordered for e in (admitted, published, plan))
            or not ordered[admitted.id] <= ordered[published.id] <= ordered[plan.id] <= ordered[applied.id]):
        return None
    if (plan.type != "orchestrator.run_plan.admitted" or plan.origin != "kernel"
            or published.type != "orchestrator.semantic.decision.submitted"
            or admitted.type != "workflow.call.result.admitted" or admitted.origin != "kernel"
            or any(e.payload.get("workflow_run_id") != run or e.payload.get("operation_id") != operation
                   for e in (plan, published, admitted, applied))
            or plan.payload.get("task_map_generation") != generation or plan.payload.get("plan_artifact_package_digest") != package
            or plan.payload.get("decision_event_id") != published.id or admitted.payload.get("source_event_id") != published.id
            or plan.payload.get("execution_plan_ref") != assignment["execution_plan_ref"]
            or admitted.payload.get("admission_status") != "admitted" or applied.causation_id != published.id
            or applied.payload.get("decision_ref") != admitted.payload.get("control_result_ref")):
        return None
    plan_source = _source(assignment["execution_plan_ref"], "orchestrator_execution_plan", "verify-team-plan-" + plan.id)
    signed_source = _source(admitted.payload["control_result_ref"], "orchestration_decision", "verify-team-decision-" + admitted.id)
    execution = hydrate_sidecar_ref(state, assignment["execution_plan_ref"]).payload
    unit = next((u for u in execution.get("work_units", []) if u["work_unit_id"] == assignment["work_unit_id"]
                 and task in u["task_ids"]), None)
    if not unit or unit.get("specialists", []) != assignment.get("specialists", []):
        return None
    signed = hydrate_sidecar_ref(state, admitted.payload["control_result_ref"]).payload
    if (signed.get("run_plan") or {}).get("graph", {}).get("work_units") != execution["work_units"]:
        return None
    timeline, evidence = _checkpoint_evidence(state, before, admitted, applied, run, generation, package)
    return ({**timeline, "checkpoint": applied.payload["checkpoint"], "decision": applied.id, "decision_at": applied.ts,
             "signed_decision": admitted.id, "run_plan_admission": plan.id,
             "decision_source": signed_source["source_id"], "plan_source": plan_source["source_id"]},
            [signed_source, plan_source, *evidence])


def _opinion(state, before, operations, dispatch, signoff, member, assignment):
    p = dispatch.payload
    same = {k: p[k] for k in ("workflow_run_id", "task_id", "task_map_generation", "target_commit", "plan_artifact_package_digest")}
    name = "specialist-" + member["obligation_id"]
    src, = [s for s in p["input_refs"] if s.get("source_id") == name]
    requirement, = [r for r in p["required_reads"] if r["source_id"] == name and r["artifact_sha256"] == src["sha256"]]
    ledger = signoff.payload["read_ledger_ref"]
    if validate_required_reads(state, policy={"attempt_id": signoff.payload["attempt_id"], "required_reads": [requirement]}, ledger_descriptor=ledger):
        raise ValueError("The formal verifier has no sealed read for this specialist opinion")
    child, = [e for e in before if e.type == "workflow.call.result.admitted" and e.origin == "kernel"
              and e.task_id == p["task_id"] and e.payload.get("workflow_run_id") == same["workflow_run_id"]
              and e.payload.get("control_result_schema") == "workflow-read-result.v1"
              and e.payload.get("admission_status") == "admitted"
              and (e.payload.get("control_result_ref") or {}).get("sha256") == src["sha256"]
              and (e.payload.get("control_result_ref") or {}).get("ref") == src["ref"]]
    op = operations[child.payload["operation_id"]]
    parent = operations[op["parent_operation_id"]]
    envelope = hydrate_call_result_envelope(state, child.payload["envelope_ref"])
    aggregate = hydrate_call_result_envelope(state, parent["admitted_call_result_ref"])
    returned = hydrate_sidecar_ref(state, aggregate["control_result"]).payload
    grant = hydrate_sidecar_ref(state, parent["request_ref"]).payload["request"]["verify_specialist_obligation"]
    same_assignment = grant.get("execution_plan_ref") == assignment["execution_plan_ref"] and grant.get("work_unit_id") == assignment["work_unit_id"]
    if not same_assignment and member.get("reuse_operation_id") == parent["operation_id"]:
        same_assignment = any(e.type == "task.verify.specialist.reused" and e.origin == "kernel"
                              and e.payload.get("source_result_event_id") == child.id and e.task_id == p["task_id"]
                              and e.payload.get("execution_plan_ref") == assignment["execution_plan_ref"]
                              and e.payload.get("work_unit_id") == assignment["work_unit_id"] for e in before)
    if (not same_assignment or parent["operation_type"] != "task_verify_specialist" or parent["status"] != "settled"
            or op["status"] != "settled" or op["role_instance"] != member["role"] or member["role"] == p["role_instance"]
            or op["admitted_call_result_ref"] != child.payload["envelope_ref"] or op["request_hash"] != child.payload["request_hash"]
            or returned.get("schema_version") != "fanout-aggregate-result.v1"
            or returned.get("operation_id") != parent["operation_id"] or returned.get("verdict") != "passed"
            or child.payload["envelope_ref"] not in returned["child_call_result_refs"]
            or envelope["execution"]["status"] != "completed" or envelope["identity"]["producer_role"] != member["role"]
            or any(envelope["identity"].get(k) != v or aggregate["identity"].get(k) != v for k, v in same.items())
            or grant["obligation_id"] != member["obligation_id"] or grant["role"] != member["role"]
            or grant["contract_revision"] != assignment["contract_revision"]):
        raise ValueError("The specialist opinion is outside the formal verifier's signed assignment")
    source = _source(child.payload["control_result_ref"], "task_verify_specialist_opinion", "verify-team-opinion-" + child.id)
    if src.get("access_scope"):
        raise ValueError("The granted specialist input is restricted")
    return {"status": "read", "role": member["role"], "obligation_id": member["obligation_id"],
            "source": source["source_id"], "source_sha256": source["sha256"], "admitted_event": child.id,
            "operation": op["operation_id"], "parent_operation": parent["operation_id"], "signer_read_ledger_sha256": ledger["sha256"]}, source


def judge_task_team_evidence(state, events, task_results, *, run, generation, package):
    if not task_results or not all((run, generation, package)):
        return {}
    scoped = [e for e in events if (e.payload.get("workflow_run_id") or e.correlation_id) == run]
    by_id = {e.id: e for e in scoped}
    positions = {e.id: i for i, e in enumerate(scoped)}
    decisions, sources, tasks = {}, {}, []
    for row in task_results:
        signoff = by_id[row["admitted_event_id"]]
        dispatch = next((e for e in reversed(scoped[:positions[signoff.id]]) if e.type == "task.pipeline.stage.dispatched"
                         and e.origin == "kernel" and e.actor == "orchestrator" and e.task_id == row["task_id"]
                         and e.payload.get("task_pipeline_stage") == "verify" and e.payload.get("target_commit") == row["target_commit"]
                         and all(e.payload.get(k) == row[k] for k in ("operation_id", "request_hash", "attempt_id", "dispatch_id"))), None)
        if not dispatch or not (assignment := dispatch.payload.get("orchestration_assignment")):
            continue
        before = scoped[:positions[dispatch.id]]
        try:
            choice = _decision(state, before, by_id, assignment, row["task_id"], run, generation, package)
        except (KeyError, ValueError, TypeError, OSError):
            choice = None
        if not choice:
            continue
        decision, originals = choice
        decisions[decision["decision"]] = decision
        for descriptor in originals:
            sources[descriptor["source_id"]] = descriptor
        signed_source = _source(row["control_result"], "task_verification_result", row["source_id"])
        sources[signed_source["source_id"]] = signed_source
        opinions = []
        members = assignment.get("specialists", [])
        operations = reduce_workflow_operations(before, workflow_run_id=run) if members else {}
        for member in members:
            try:
                opinion, source = _opinion(state, before, operations, dispatch, signoff, member, assignment)
                sources[source["source_id"]] = source
            except (KeyError, ValueError, TypeError, OSError):
                opinion = {"status": "unavailable", "role": member["role"], "obligation_id": member["obligation_id"]}
            opinions.append(opinion)
        tasks.append({"task": row["task_id"], "target_commit": row["target_commit"], "decision": decision["decision"],
                      "work_unit": assignment["work_unit_id"], "signer": dispatch.payload["role_instance"],
                      "signer_dispatch": dispatch.id, "signer_admission": signoff.id,
                      "signer_source": signed_source["source_id"], "specialists": opinions})
    return {"decisions": list(decisions.values()), "tasks": tasks, "read_sources": list(sources.values()),
            "scope": "These originals document the applied OA team decision and each frozen task signer. "
                     "Use candidate-level admissions for final product claims."} if tasks else {}
