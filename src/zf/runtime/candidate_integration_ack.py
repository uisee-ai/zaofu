"""Recover a candidate ref update and its native acknowledgement across process loss."""

from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.sidecar_refs import hydrate_sidecar_ref

PREPARED = "integration.queue.prepared"


def pending_acknowledgement(events, contexts, operations):
    active = {op["operation_id"]: op for op in operations if op.get("status") in {"running", "settled"}
              and op.get("role_instance") == "candidate-integrator"}
    if not active:
        return None
    pending = {}
    for event in events:
        payload = event.payload
        op = payload.get("operation_id")
        if op not in active or event.origin != "kernel" or event.actor != "zf-cli":
            continue
        if event.type == "candidate.updated":
            pending.pop(op, None)
        elif event.type == PREPARED and active[op].get("request_hash") == payload.get("request_hash"):
            context = contexts.get(event.task_id, {})
            if (context.get("workflow_run_id"), context.get("task_map_generation")) == (
                    payload["workflow_run_id"], payload["task_map_generation"]):
                pending[op] = {**payload, "request_ref": active[op]["request_ref"], "prepared_event_id": event.id}
    return next(iter(pending.values()), None)


def prepared_effect(rebuilder, operation_id, request_hash, source_event_id):
    """Only the native integrator's intent for this issued request can authorize a ref change."""
    for event in reversed(rebuilder.event_log.read_all()):
        p = event.payload
        if (event.type == PREPARED and event.origin == "kernel" and event.actor == "zf-cli"
                and p.get("operation_id") == operation_id and p.get("request_hash") == request_hash
                and event.causation_id == source_event_id):
            ref = p["intent_ref"]
            if ref.get("kind") != "candidate_ref_update_intent":
                raise ValueError("invalid candidate integration intent kind")
            return hydrate_sidecar_ref(rebuilder.state_dir, ref).payload
    return None


def prepare_effect(rebuilder, writer, receipt, request_hash, branch_exists, source_event_id):
    from zf.runtime.candidate_incremental import _emit_once

    body = {"schema_version": "candidate-ref-update-intent.v1", "request_hash": request_hash,
            "previous_branch_exists": branch_exists, "receipt": receipt}
    ref = write_immutable_json_sidecar(rebuilder.state_dir, body, root="candidate-ref-update-intents",
        kind="candidate_ref_update_intent", schema_version=body["schema_version"],
        created_by="candidate-integrator", source_event_id=source_event_id)
    op, task = receipt["integration_operation_id"], receipt["task_id"]
    _emit_once(rebuilder, writer, PREPARED, operation_id=op, task_id=task, causation_id=source_event_id,
               payload={"workflow_run_id": receipt["workflow_run_id"], "task_map_generation": receipt["task_map_generation"],
                        "task_id": task, "operation_id": op, "operation_generation": receipt["operation_generation"],
                        "request_hash": request_hash, "candidate_branch": receipt["candidate_branch"], "intent_ref": ref})
    return body


def check_current_head(rebuilder, receipt, live):
    from zf.runtime.candidate_incremental import CandidateIncrementalError, _candidate_advancement_receipt_refs

    if live == receipt["new_candidate_head"]:
        return
    chain = _candidate_advancement_receipt_refs(rebuilder, workflow_run_id=receipt["workflow_run_id"],
            task_map_generation=receipt["task_map_generation"], candidate_generation=receipt["candidate_generation"],
            branch=receipt["candidate_branch"], expected_head=receipt["new_candidate_head"], current_head=live)
    if not chain:
        raise CandidateIncrementalError("candidate_head_cas_mismatch")


def validate_replayed_receipt(rebuilder, descriptor, operation_id, branch):
    from zf.runtime.candidate_incremental import CandidateIncrementalError, _resolve_commit, hydrate_task_integration_receipt

    if descriptor.get("kind") != "task_integration_receipt":
        raise CandidateIncrementalError("invalid integration receipt kind")
    receipt = hydrate_task_integration_receipt(rebuilder, descriptor)
    if receipt["integration_operation_id"] != operation_id or receipt["candidate_branch"] != branch:
        raise CandidateIncrementalError("integration acknowledgement belongs to another operation or branch")
    check_current_head(rebuilder, receipt, _resolve_commit(rebuilder.project_root, f"refs/heads/{branch}"))
    return receipt


def apply_prepared(rebuilder, prepared, *, operation_id, request_hash, workflow_run_id,
                   task_id, branch, base_commit, source_event_id):
    from zf.runtime.candidate_incremental import CandidateIncrementalError, _candidate_head, _resolve_commit, _update_candidate_ref
    from zf.runtime.task_contract_snapshot import effective_contract_revision

    receipt = prepared["receipt"]
    task = rebuilder.task_store.get(task_id)
    ref = rebuilder._task_index().get(task_id) or {}
    if (prepared.get("schema_version") != "candidate-ref-update-intent.v1" or prepared["request_hash"] != request_hash
            or (receipt["workflow_run_id"], receipt["task_id"], receipt["integration_operation_id"], receipt["candidate_branch"])
            != (workflow_run_id, task_id, operation_id, branch) or not task
            or effective_contract_revision(task) != receipt["contract_revision"]
            or task.contract_authority_revision != receipt["contract_authority_revision"]
            or (ref.get("source_commit"), ref.get("task_ref")) != (receipt["task_commit"], receipt["task_ref"])):
        raise CandidateIncrementalError("prepared candidate integration authority changed")
    new, old = receipt["new_candidate_head"], receipt["previous_candidate_head"]
    if _resolve_commit(rebuilder.project_root, new) != new or not receipt["rolling_smoke_receipt_refs"]:
        raise CandidateIncrementalError("prepared candidate lacks its checked target")
    for desc in receipt["rolling_smoke_receipt_refs"]:
        body = hydrate_sidecar_ref(rebuilder.state_dir, desc).payload
        if (desc.get("kind") != "rolling_smoke_command_receipt" or body.get("target_commit") != new
                or body.get("exit_code") != 0 or body.get("command_registry_digest") != receipt["command_registry_digest"]):
            raise CandidateIncrementalError("prepared candidate rolling smoke differs from its checked target")
    live, exists = _candidate_head(rebuilder.project_root, branch=branch, base_commit=base_commit)
    if (not exists or live != new) and (live, exists) == (old, prepared["previous_branch_exists"]):
        _update_candidate_ref(rebuilder.project_root, branch=branch, new_head=new, expected_head=old, branch_exists=exists)
    else:
        if not exists:
            raise CandidateIncrementalError("prepared candidate branch disappeared")
        check_current_head(rebuilder, receipt, live)
    descriptor = write_immutable_json_sidecar(rebuilder.state_dir, receipt, root="task-integration-receipts",
        kind="task_integration_receipt", schema_version=receipt["schema_version"],
        created_by="candidate-integrator", source_event_id=source_event_id)
    validate_replayed_receipt(rebuilder, descriptor, operation_id, branch)
    return receipt, descriptor


def acknowledge(rebuilder, writer, receipt, descriptor, causation_id):
    from zf.runtime.candidate_incremental import _emit_once
    from zf.runtime.candidates import CandidateResult

    keys = ("schema_version", "workflow_run_id", "task_id", "task_map_generation", "pipeline_key",
            "operation_generation", "candidate_generation", "candidate_branch", "task_ref", "task_commit")
    op, task = receipt["integration_operation_id"], receipt["task_id"]
    payload = {**{k: receipt[k] for k in keys}, "operation_id": op, "queue_entry_id": op,
               "candidate_head": receipt["new_candidate_head"], "receipt_ref": descriptor,
               "receipt_digest": descriptor["sha256"], "status": "integrated"}
    integrated = _emit_once(rebuilder, writer, "integration.queue.integrated", operation_id=op, task_id=task,
                            payload=payload, causation_id=causation_id)
    _emit_once(rebuilder, writer, "candidate.updated", operation_id=op, task_id=task,
               payload={**payload, "incremental": True, "integrated_task_id": task}, causation_id=integrated.id)
    return CandidateResult(status="integrated", event_type="integration.queue.integrated", payload=payload)
