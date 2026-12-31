"""Read admitted task evidence for the goal coverage projection."""

from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from zf.core.events.model import ZfEvent
from zf.runtime.sidecar_refs import SidecarRefError, hydrate_sidecar_ref
from zf.runtime.task_contract_snapshot import (
    TaskContractSnapshotError,
    descriptor_from_payload,
    hydrate_target_snapshot,
    hydrate_task_contract_snapshot,
    target_descriptor_from_payload,
)


def bind_objective_criteria(source: Mapping, claims: Mapping, tasks: dict) -> None:
    """Fill missing links only for unique, pinned IDs in this accepted task map."""
    if claims.get("source") != "objective.acceptance":
        return
    criteria = {
        str(row.get("task_id") or row.get("id") or ""): [
            str(item.get("acceptance_id") or item.get("id") or "")
            for item in row.get("acceptance_criteria") or [] if isinstance(item, Mapping)
        ] for row in source.get("tasks") or [] if isinstance(row, Mapping)
    }
    counts = Counter(key for ids in criteria.values() for key in ids if key)
    pinned = {item["goal_claim_id"] for item in claims["claims"]}
    for task_id, row in tasks.items():
        if not row["goal_claim_ids"]:
            row["goal_claim_ids"] = [
                key for key in criteria.get(task_id, ()) if key in pinned and counts[key] == 1
            ]


def task_verification_payload(
    state_dir: Path, event: ZfEvent, admission: Mapping, workflow_run_id: str,
) -> Mapping:
    """Only follow a kernel-admitted descriptor for this exact task and source."""
    ref = event.payload.get("control_result_ref")
    # Legacy profile admissions use the descriptor itself as the envelope.
    legacy = not admission.get("control_result_ref") and admission.get("envelope_ref") == ref
    if (not isinstance(ref, dict)
            or (not legacy and (not admission.get("_kernel") or ref != admission.get("control_result_ref")))
            or admission.get("control_result_schema") != "verification-result.v1"
            or ref.get("kind") != "call_control_result"
            or ref.get("schema_version") != "verification-result.v1"
            or ref.get("source_event_id") != event.id
            or admission.get("workflow_run_id", workflow_run_id if legacy else "") != workflow_run_id):
        raise ValueError("verification_ref_mismatch")
    try:
        raw = hydrate_sidecar_ref(state_dir, ref).payload
    except (SidecarRefError, OSError, ValueError) as exc:
        raise ValueError("verification_ref_unavailable") from exc
    if (not isinstance(raw, Mapping)
            or raw.get("task_id") != (event.task_id or event.payload.get("task_id"))):
        raise ValueError("verification_identity_mismatch")
    if raw.get("verification_owner") == "task_verify":
        return raw
    # A task with only assembled checks can use the candidate route. Its task
    # publication still describes a task commit, never the final Judge vote.
    if (legacy or raw.get("verification_owner") != "candidate_verify"
            or raw.get("task_pipeline_stage") != "verify"
            or raw.get("workflow_run_id") != workflow_run_id):
        raise ValueError("verification_identity_mismatch")
    keys = ("task_id", "workflow_run_id", "task_map_generation", "contract_revision")
    identity = {k: raw.get(k) for k in keys}
    if (not all(identity.values()) or not raw.get("target_commit")
            or any(event.payload.get(key) != value for key, value in identity.items())):
        raise ValueError("verification_identity_mismatch")
    try:
        contract = descriptor_from_payload(raw)
        target = target_descriptor_from_payload(raw)
        if (contract != descriptor_from_payload(event.payload)
                or target != target_descriptor_from_payload(event.payload)
                or raw["target_commit"] != event.payload.get("target_commit")):
            raise ValueError("verification_identity_mismatch")
        hydrate_task_contract_snapshot(state_dir, contract, expected={
            **identity, "verification_owner": "candidate_verify",
        })
        hydrate_target_snapshot(state_dir, target, expected={
            "contract_snapshot_ref": contract["ref"], "contract_snapshot_digest": contract["sha256"],
            "task_id": raw["task_id"], "target_commit": raw["target_commit"],
        })
    except TaskContractSnapshotError as exc:
        raise ValueError("verification_identity_mismatch") from exc
    return raw
