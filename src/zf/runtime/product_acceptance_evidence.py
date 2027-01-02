"""Carry authenticated observations into independent product acceptance."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from zf.core.events.model import ZfEvent
from zf.runtime.artifact_access import artifact_access_allowed
from zf.runtime.candidate_host_consumption import BOUND_FIELDS, PREFIX, admitted_host_commands
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_contract_snapshot import descriptor_from_payload, hydrate_task_contract_snapshot


_CALL = ("workflow_run_id", "operation_id", "attempt_id", "request_hash", "dispatch_id")


def _admitted(body: dict, admission: dict) -> bool:
    return (
        body.get("status") == "completed"
        and admission.get("control_result_schema") == "verification-result.v1"
        and admission.get("admission_status") == "admitted"
        and admission.get("semantic_verdict") == "passed"
        and all(body.get(k) and body[k] == admission.get(k) for k in (*_CALL, "control_result_ref"))
    )


def _module_refs(state_dir: Path, events: Sequence[ZfEvent], result: dict, modules: dict, admissions: dict):
    snapshot = hydrate_task_contract_snapshot(
        state_dir, descriptor_from_payload(result), expected={k: result[k] for k in BOUND_FIELDS[:3]},
    )
    # A replan may retain an older module, but its admitted reuse must still
    # match the current freeze, TaskStore authority and original Verify event.
    pins = snapshot.get("child_authorities", [])
    retained = [pin for pin in pins if pin.get("completion_reuse_ref") or pin.get("retained_task_evidence")]
    if retained:
        from zf.runtime.candidate_currentness import candidate_currentness_issues

        if candidate_currentness_issues(
            state_dir, events, identity=result, contract_ref=result["contract_snapshot_ref"],
            contract_digest=result["contract_snapshot_digest"],
        ):
            return
    for pin in pins:
        event_id = pin["verification_event_id"]
        child = modules.get(event_id, {})
        if not _admitted(child, admissions.get(event_id, {})):
            continue
        if any(child.get(k) != pin.get(k) or not pin.get(k) for k in BOUND_FIELDS):
            continue
        if pin["workflow_run_id"] != result["workflow_run_id"]:
            continue
        if pin["task_map_generation"] != result["task_map_generation"] and pin not in retained:
            continue
        ref = child["control_result_ref"]
        if (ref["ref"] == pin["verification_result_ref"]
                and ref["sha256"] == pin["verification_result_digest"]):
            yield {**ref, "source_id": "verified-module-" + event_id}


def _host_refs(state_dir: Path, events: Sequence[ZfEvent], result: dict):
    ids = result.get("host_execution_receipt_ids")
    if not ids:
        return
    operation = next((e.payload for e in events if e.type == "workflow.operation.requested"
                      and e.origin == "kernel" and e.payload.get("operation_id") == result["operation_id"]
                      and e.payload.get("request_hash") == result["request_hash"]), None)
    if not operation or not admitted_host_commands(state_dir, result, operation=operation, events=list(events)):
        return
    request = hydrate_sidecar_ref(state_dir, operation["request_ref"]).payload["request"]
    binding = hydrate_sidecar_ref(state_dir, request["candidate_host_evidence_ref"]).payload
    for source in binding["input_refs"]:
        # Carry the scoped media index and individual files, not the duplicate base64 archive.
        key = source["source_id"]
        if not key.startswith(PREFIX) or source["kind"] == "container_evidence":
            continue
        suffix = key.removeprefix(PREFIX)
        if any(suffix in {f"original-receipt-{i}", f"original-output-{i}"}
               or suffix.startswith((f"media-{i}-", f"file-{i}-")) for i in ids):
            yield {**source, "source_id": "verified-host-" + suffix}


def product_evidence_refs(
    state_dir: Path, events: Sequence[ZfEvent], request: dict, fanout_id: str,
) -> list[dict]:
    """Only follow the frozen bindings of this fanout's admitted results."""
    admissions = {e.payload.get("source_event_id"): e.payload for e in events
                  if e.type == "workflow.call.result.admitted" and e.origin == "kernel"}
    modules = {e.id: e.payload for e in events if e.type == "task.pipeline.verify.completed"}
    refs = {}
    for e in events:
        body = e.payload
        if (e.type != "verify.child.completed" or body.get("fanout_id") != fanout_id
                or body.get("output_profile_id") != "candidate-verify"
                or not _admitted(body, admissions.get(e.id, {}))
                or body["control_result_ref"] not in request["result_refs"]):
            continue
        try:
            result = hydrate_sidecar_ref(state_dir, body["control_result_ref"]).payload
            if (not isinstance(result, dict) or result.get("verdict") != "passed"
                    or any(not body.get(k) or result.get(k) != body[k] for k in (*BOUND_FIELDS, *_CALL))):
                continue
            for source in (*_module_refs(state_dir, events, result, modules, admissions),
                           *_host_refs(state_dir, events, result)):
                if artifact_access_allowed(source.get("access_scope")):
                    refs.setdefault((source["ref"], source["sha256"]), source)
        except (OSError, ValueError, KeyError, TypeError):
            # Missing or changed evidence is not authority. Acceptance must still judge coverage.
            continue
    return list(refs.values())
