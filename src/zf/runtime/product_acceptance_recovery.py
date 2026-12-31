"""Operator-only reassessment of an abstaining independent product Reader."""
from pathlib import Path

from zf.core.config.product_acceptance_agent import PRODUCT_AGENT
from zf.core.events import ZfEvent
from zf.runtime.candidate_verification_authority import frozen_candidate_for_payload
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def blocked_product_retry(state: Path, events: list[ZfEvent], op: dict, failed: ZfEvent,
                          web_id: str, result: dict) -> bool:
    """Recheck the authenticated Web request and immutable evidence at admission and delivery."""
    data = failed.payload
    if (op.get("role_instance") != PRODUCT_AGENT or data.get("failure_class") != "reader_abstained"
            or data.get("semantic_verdict") != "abstained"):
        return False
    request = next((e for e in reversed(events) if e.id == web_id), None)
    if (not request or request.type != "web.action.requested" or request.actor != "web"
            or request.payload.get("action") != "child-rebuild" or not request.payload.get("idempotency_key")):
        return False
    scope = request.payload.get("request")
    expected = dict(source_event_id=failed.id, workflow_run_id=op["workflow_run_id"],
                    fanout_id=data["fanout_id"], fanout_child_id=data["child_id"],
                    target_operation_id=op["operation_id"], active_attempt_id=op["active_attempt_id"])
    if not isinstance(scope, dict) or any(not value or scope.get(k) != value for k, value in expected.items()):
        return False
    if (result.get("output_profile_id") != "workflow-read" or result.get("subject_verdict") != "abstained"
            or result.get("execution_status") != "completed" or result.get("verdict") != "abstained"
            or result.get("recommendation") != "abstain" or result.get("status") != "failed"
            or result.get("product_acceptance_required") is not True or result.get("product_acceptance_verdict") != "blocked"
            or type(result.get("open_p0_p1_gap_count")) is not int
            or result["open_p0_p1_gap_count"] != 0 or result.get("gap_tasks") != []
            or result.get("attempt_id") != op["active_attempt_id"]
            or any(not op.get(k) or op[k] != data.get(k) or op[k] != result.get(k)
                   for k in ("workflow_run_id", "task_id", "operation_id", "request_hash", "role_instance"))):
        return False
    call = hydrate_sidecar_ref(state, op["request_ref"]).payload["request"]
    frozen = frozen_candidate_for_payload(events, op["workflow_run_id"], payload={})
    if not frozen or call.get("canonical_success_event") != "flow.discovery.child.completed":
        return False
    report = hydrate_sidecar_ref(state, {"ref": result["product_acceptance_report_ref"],
                                         "sha256": result["product_acceptance_report_digest"]}).payload
    identity = call["result_identity"]
    if not isinstance(identity, dict) or not isinstance(report, dict):
        return False
    if any(e.type == "fanout.cancelled" and e.payload.get("fanout_id") == data["fanout_id"] for e in events):
        return False
    return (report.get("schema_version") == "product_acceptance_report.v1" and report.get("verdict") == "blocked"
            and all(result.get(k) and result[k] == report.get(k) == identity.get(k)
                    == frozen.payload.get(k)
                    for k in ("workflow_run_id", "candidate_ref", "target_commit", "task_map_generation"))
            and all(result.get(k) and result[k] == report.get(k)
                    for k in ("product_acceptance_spec_ref", "product_acceptance_spec_digest")))
