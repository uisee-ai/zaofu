"""Resolve writer admission's exact approved Plan and owner-granted rework generation."""
from zf.runtime.plan_synth_recovery_refs import bound_critic_candidate_refs
from zf.runtime.run_scope import event_run_id, run_aliases
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.stage_replan_generation import completed_generation_source


def diagnosis_admission_retry(index, failure, ready, run):
    """Restore only the diagnosis binding omitted by the rejected task map."""
    from zf.runtime.plan_candidate_owner_review import bound_candidate_diagnosis

    fanout = ready.payload.get("fanout_id")
    aggregate = index.by_id.get(ready.causation_id)
    starts = [e for _, e in index.rows("fanout.started") if e.payload.get("fanout_id") == fanout]
    if not run or not fanout or not aggregate or len(starts) != 1:
        raise ValueError("missing diagnosis fanout")
    start = starts[0]
    trigger = index.by_id.get(start.payload.get("trigger_event_id"))
    if (not trigger or trigger.id != start.causation_id or failure.causation_id != ready.id
            or aggregate.type != "fanout.aggregate.completed" or aggregate.payload.get("fanout_id") != fanout
            or aggregate.payload.get("status") != "completed"
            or not start.payload.get("stage_id") or start.payload["stage_id"] != aggregate.payload.get("stage_id")
            or start.payload["stage_id"] != failure.payload.get("stage_id")):
        raise ValueError("invalid diagnosis fanout lineage")
    chain = [trigger, start, aggregate, ready, failure]
    if (any(e.origin != "kernel" or e.actor != "zf-cli" or e.correlation_id != run
            or e.payload.get("workflow_run_id", run) != run for e in chain)
            or any(index.positions[a.id] >= index.positions[b.id] for a, b in zip(chain, chain[1:]))):
        raise ValueError("untrusted diagnosis admission chain")
    parent = trigger.payload
    keys = ("candidate_event_id", "orchestrator_decision_ref", "orchestration_delta_ref",
            "orchestration_delta_digest")
    identity = ("rework_of", "resume_scope", "replan_classification", "pdd_id", "target_ref",
                "source_commit", "task_map_generation", "plan_artifact_package_digest", "rework_summary")
    if (not bound_candidate_diagnosis({**parent, "workflow_run_id": run})
            or any(not parent.get(k) or ready.payload.get(k) != parent[k] for k in identity)
            or any(not parent.get(k) or ready.payload.get(k, parent[k]) != parent[k] for k in keys)
            or any(ready.payload.get(k) for k in ("task_ids", "downstream_task_ids", "failed_task_ids"))):
        raise ValueError("diagnosis admission does not match the frozen request")
    return {k: parent[k] for k in (*keys, "rework_of")}


def _applied_discovery_retry(index, request, start, scope):
    """Web resume can write an unmarked trigger. Bind it to the original kernel refusal."""
    if request.origin or request.actor != "zf-cli":
        return False
    prior = index.by_id.get(request.causation_id)
    ready = index.by_id.get(request.payload.get("rework_of"))
    if (not prior or prior.type != "flow.discovery.failed" or not ready or ready.type != "task_map.ready"
            or prior.payload.get("failure_scope") != "plan_admission"
            or prior.causation_id != ready.id or prior.payload.get("trigger_event_id") != ready.id
            or not prior.payload.get("plan_admission_incident_id")
            or prior.payload["plan_admission_incident_id"] != request.payload.get("plan_admission_incident_id")
            or ready.payload.get("supersedes_task_map_generation") != request.payload.get("task_map_generation")
            or any(e.origin != "kernel" or e.actor != "zf-cli" or index.run_id(e) != scope[0]
                   or index.task_scopes.get(e) != scope or e.correlation_id != request.correlation_id
                   or e.payload.get("target_ref") != request.payload.get("target_ref")
                   or e.payload.get("pdd_id") != request.payload.get("pdd_id") for e in (ready, prior))):
        return False
    receipts = [e for _, e in index.rows("workflow.resume.applied")
                if e.payload.get("replan_event_id") == request.id]
    if len(receipts) != 1:
        return False
    receipt = receipts[0]
    p = receipt.payload
    return (receipt.actor == "zf-cli" and receipt.origin in {"", "kernel"}
            and receipt.correlation_id == request.correlation_id and p.get("workflow_run_id") == scope[0]
            and receipt.causation_id == p.get("blocking_event_id") == prior.id
            and p.get("mode") == "stage_replan_trigger" and p.get("replan_event_type") == request.type
            and p.get("safe_resume_action") == "needs_stage_replan"
            and index.positions[ready.id] < index.positions[prior.id] < index.positions[request.id]
            < index.positions[receipt.id] < index.positions[start.id])


def task_discovery_admission_input(index, failure, ready):
    """Re-read the admitted task discovery request, never the rejected successors."""
    if (failure.type != "flow.discovery.failed" or not ready or ready.type != "task_map.ready"
            or ready.payload.get("source") != "gap_plan_bridge"
            or ready.payload.get("gap_event_type") != "flow.gap_plan.ready"):
        return None
    gap = index.by_id.get(ready.payload.get("source_event_id"))
    discovery = gap and index.by_id.get(gap.payload.get("source_event_id"))
    scope = index.task_scopes.get(ready)
    if not scope:
        return None
    run, task, _ = scope
    if (not gap or gap.type != "flow.gap_plan.ready" or not discovery
            or discovery.type != "flow.discovery.failed" or not discovery.payload.get("fanout_id")
            or failure.causation_id != ready.id or failure.payload.get("trigger_event_id") != ready.id
            or gap.causation_id != discovery.id
            or not ready.payload.get("task_map_ref")
            or failure.payload.get("task_map_ref") != ready.payload["task_map_ref"]):
        raise ValueError("unbound task discovery rejection")
    starts = [e for _, e in index.rows("fanout.started")
              if e.payload.get("fanout_id") == discovery.payload["fanout_id"]]
    if len(starts) != 1:
        raise ValueError("ambiguous task discovery fanout")
    start = starts[0]
    request = index.by_id.get(start.payload.get("trigger_event_id"))
    if (not request or request.type != "flow.discovery.requested" or request.id != start.causation_id
            or request.actor not in {"run-manager", "zf-cli"}
            or request.payload.get("task_id") != task or not request.payload.get("task_map_generation")
            or ready.payload.get("supersedes_task_map_generation") != request.payload["task_map_generation"]
            or any(e.payload.get("task_map_generation") != request.payload["task_map_generation"]
                   for e in (discovery, gap))
            or request.payload.get("candidate_head_commit") != ready.payload.get("target_ref")
            or not start.payload.get("stage_id") or any(e.payload.get("stage_id") != start.payload["stage_id"]
                                                        for e in (discovery, failure))):
        raise ValueError("unbound task discovery input")
    chain = [request, start, discovery, gap, ready, failure]
    if (any(e.actor != "zf-cli" or e.origin != "kernel" for e in chain[1:])
            or (request.origin != "kernel" and not _applied_discovery_retry(index, request, start, scope))
            or any(index.run_id(e) != run or index.task_scopes.get(e) != scope
            or e.correlation_id != ready.correlation_id for e in chain)
            or any(index.positions[a.id] >= index.positions[b.id] for a, b in zip(chain, chain[1:]))
            or any(not ready.payload.get(k) or any(e.payload.get(k) != ready.payload[k] for e in chain)
                   for k in ("target_ref", "pdd_id"))):
        raise ValueError("inconsistent task discovery admission lineage")
    return dict(request.payload)


def writer_failure_generation(state, index, events, failure, ready):
    """Legacy writer failures omit generation. Never infer it from the latest Run event."""
    p, r = failure.payload, ready.payload
    generation = r.get("stage_replan_generation")
    if not (generation or p.get("stage_replan_generation")):
        return {}
    aliases = run_aliases(events)
    run = event_run_id(ready, aliases=aliases)
    if (not generation or failure.origin != "kernel" or ready.origin != "kernel"
            or failure.causation_id != ready.id or p.get("trigger_event_id") != ready.id
            or not run or event_run_id(failure, aliases=aliases) != run or p.get("stage_id") != r.get("stage_id")
            or any(p.get(key) and p[key] != r.get(key) for key in
                   ("stage_replan_generation", "stage_replan_generation_source_event_id", "plan_artifact_package_id",
                    "plan_artifact_package_ref", "plan_artifact_package_digest", "task_map_ref", "task_map_digest"))):
        raise ValueError("writer failure differs from its approved Plan generation")
    receipts = [e for i, e in index.rows("runtime.action.completed") if i < index.positions[ready.id]
                and e.origin in {"", "kernel"} and not e.payload.get("replayed")
                and e.payload.get("stage_replan_generation") == generation
                and e.payload.get("run_id") == run and e.payload.get("action") == "stage-replan-new-generation"]
    if len(receipts) != 1 or not completed_generation_source(receipts[0], index.by_id, aliases):
        raise ValueError("writer failure has no applied owner generation")
    marker = index.by_id[receipts[0].payload["stage_trigger_event_id"]]
    keys = ("stage_replan_generation", "stage_replan_generation_source_event_id",
            "operator_authorized", "operator_authorization_ref")
    if any(r.get(key) != marker.payload.get(key) for key in keys):
        raise ValueError("approved Plan does not match its owner generation")
    result = {key: r[key] for key in keys}
    from zf.runtime.unissued_plan_critic_recovery import KIND

    if marker.payload.get("recovery_kind") != KIND or marker.payload.get("fanout_id") != r.get("fanout_id"):
        return result  # Other owner generations retain their established package-based admission rework.
    if (not state or any(i > index.positions[ready.id] and e.origin == "kernel"
                         and event_run_id(e, aliases=aliases) == run and e.payload.get("stage_id") == r.get("stage_id")
                         for i, e in index.ordered(("task_map.ready", "fanout.child.completed")))):
        raise ValueError("the approved Planner checkpoint is unavailable or superseded")
    synth = index.by_id.get(ready.causation_id)
    if (not synth or synth.type != "fanout.synth.completed" or event_run_id(synth, aliases=aliases) != run
            or index.positions[synth.id] <= index.positions[marker.id]
            or any(synth.payload.get(k) != r.get(k) for k in ("fanout_id", "stage_id"))):
        raise ValueError("writer admission has no bound independent Critic result")
    admissions = [e for _, e in index.rows("workflow.call.result.admitted") if e.origin == "kernel"
                  and event_run_id(e, aliases=aliases) == run and e.payload.get("source_event_id") == synth.id
                  and e.payload.get("admission_status") == "admitted" and e.payload.get("semantic_verdict") == "passed"
                  and all(e.payload.get(k) and e.payload[k] == synth.payload.get(k)
                          for k in ("operation_id", "request_hash", "control_result_ref"))]
    if len(admissions) != 1:
        raise ValueError("the current Critic approval was not uniquely admitted")
    control = hydrate_sidecar_ref(state, admissions[0].payload["control_result_ref"]).payload
    if control.get("verdict") != "passed" or control.get("execution_status") != "completed":
        raise ValueError("the current Critic has not approved the Plan")
    refs = bound_critic_candidate_refs(state, events, {**synth.payload, **control})
    checkpoint = hydrate_sidecar_ref(state, marker.payload["review_checkpoint_ref"]).payload
    identity = ("source_id", "ref", "sha256", "artifact_id")
    if not refs or [tuple(r[k] for k in identity) for r in refs] != [
            tuple(r[k] for k in identity) for r in checkpoint["candidate_inputs"]]:
        raise ValueError("the approved candidate differs from the owner's Planner checkpoint")
    return {**result, "previous_plan_candidate_refs": refs}
