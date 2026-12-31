"""Authorize one repeat of a failed Reader execution on identical milestone evidence."""

from collections.abc import Mapping

from zf.core.events.model import ZfEvent
from zf.core.state.locks import locked_path
from zf.core.workflow.run_program_schema import digest
from zf.runtime.product_milestone_review import prior_reviews
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_operation import reduce_workflow_operations


REQUESTED = "workflow.program.milestone.retry_requested"


def _authorized_request(event, events, run):
    p = event.payload
    if not p.get("approval_ref"):
        return False
    if event.actor == "zf-cli":
        return True
    if event.actor != "wrc":
        return False
    from zf.runtime.workflow_program_run_binding import admitted_program_sources
    source = admitted_program_sources(events).get(run)
    proof = p.get("repair_evidence")
    if not isinstance(proof, Mapping) or not isinstance(proof.get("binding"), Mapping):
        return False
    binding = proof["binding"]
    return bool(source and p.get("program_ref") == source.payload.get("software_program_ref")
                and (p.get("program_ref") or {}).get("ref") == p["approval_ref"]
                and p.get("run_contract_digest") == source.payload["run_contract_digest"]
                and proof.get("denial_event") and proof.get("dispatch_event")
                and binding.get("workflow_run_id") == run and binding.get("operation_id") == p.get("operation_id"))


def retry_request(events, run, key, review):
    if not review or not review.get("execution_failure"):
        return None
    receipt = review["source_event_id"]
    identity = "evt-milestone-retry-" + digest([run, key, receipt])[:32]
    return next((e for e in events if e.id == identity and e.type == REQUESTED
                 and e.origin == "kernel" and e.causation_id == receipt
                 and e.payload.get("workflow_run_id") == run and e.payload.get("review_key") == key
                 and e.payload.get("envelope_ref") == review["envelope_ref"]
                 and e.payload.get("scope_ref") == review["scope_ref"] and _authorized_request(e, events, run)), None)


def request_retry(state, log, writer, operation_id, approval_ref="", *, apply=False, runtime=None):
    with locked_path(state / "locks" / "product-milestone-reader-retry"):
        events = log.read_all()
        op = reduce_workflow_operations(events).get(operation_id, {})
        if op.get("status") != "settled" or op.get("parent_stage_id") != "product-milestone-review":
            raise ValueError("A settled product milestone Reader operation is required")
        run = op["workflow_run_id"]
        admission = build_run_admission_projection(events).runs.get(run)
        if not admission or admission.status != "running":
            raise ValueError("The original Run must be active")
        request = hydrate_sidecar_ref(state, op["request_ref"]).payload["request"]
        scope = hydrate_sidecar_ref(state, request["product_milestone_scope_ref"]).payload
        key = scope["review_key"]
        review = prior_reviews(state, events, run).get(key)
        if (scope.get("retry_of") or not review or not review.get("execution_failure")
                or review["scope_ref"] != request["product_milestone_scope_ref"]
                or scope["role"] != op["role_instance"]):
            raise ValueError("Only an admitted blocked Reader execution failure can be retried once")
        failed = next((e for e in events if e.id == review["source_event_id"]), None)
        if not failed or failed.payload.get("operation_id") != operation_id:
            raise ValueError("The native failure receipt belongs to a different Reader operation")
        prior = retry_request(events, run, key, review)
        if prior:
            return {"status": "already_requested", "event_id": prior.id}
        latest = next((e for e in reversed(events) if e.type == "workflow.program.milestones.updated"
                       and e.actor == "wrc" and e.origin == "kernel" and e.payload.get("workflow_run_id") == run
                       and not e.payload.get("step_id")), None)
        handoff = hydrate_sidecar_ref(state, latest.payload["handoff_ref"]).payload if latest else {}
        current = next((m for m in handoff.get("milestones", []) if m["milestone_id"] == scope["milestone_id"]), {})
        if (handoff.get("generation_ref", {}).get("plan_package_ref") != scope["plan_package_ref"]
                or current.get("target_commit") != scope["target_commit"]
                or current.get("reviews", {}).get(scope["role"], {}).get("source_event_id") != review["source_event_id"]
                or any(e.type in {"candidate.ready", "workflow.program.candidate.bound", "run.goal.completed"} and e.origin == "kernel"
                       and e.payload.get("workflow_run_id") == run for e in events)):
            raise ValueError("The failed milestone review is no longer the active handoff")
        payload = {"workflow_run_id": run, "operation_id": operation_id, "review_key": key,
                   "envelope_ref": review["envelope_ref"], "scope_ref": review["scope_ref"]}
        if not apply:
            return {"status": "eligible", **payload}
        authority = {"approval_ref": approval_ref.strip()}
        actor = "zf-cli"
        if runtime is not None:
            from zf.runtime.product_milestone_recovery import retry_authority
            authority = retry_authority(runtime, events, op, request, review, admission)
            if not authority:
                return {"status": "awaiting_decision", **payload}
            actor = "wrc"
        elif not approval_ref.strip() or len(approval_ref) > 512:
            raise ValueError("An operator approval reference is required")
        receipt = review["source_event_id"]
        event = writer.append(ZfEvent(id="evt-milestone-retry-" + digest([run, key, receipt])[:32],
                              type=REQUESTED, origin="kernel", actor=actor, causation_id=receipt,
                              correlation_id=run, payload={**payload, **authority}))
        return {"status": "requested", "event_id": event.id, **payload}

