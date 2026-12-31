"""Reopen a failed reader projection only for its admitted fresh dispatch."""
from zf.core.events.model import ZfEvent


def _first_delivery(manifest: dict, child: dict, event: ZfEvent, incoming: dict) -> bool:
    """A pre-preparation wait has a failed attempt but no parent operation."""
    payload = event.payload
    if (event.origin != "kernel" or not event.causation_id or event.causation_id != child.get("last_event_id")
            or child.get("failure_class") != "reader_environment_wait_exhausted"
            or incoming.get("retry_of_operation_id") or not incoming.get("request_hash")
            or incoming.get("attempt_id") != payload.get("run_id")):
        return False
    return all(value and payload.get(key) == value and incoming.get(key) == value for key, value in (
        ("fanout_id", manifest.get("fanout_id")), ("workflow_run_id", manifest.get("trace_id")),
        ("stage_id", manifest.get("stage_id")), ("child_id", child.get("child_id")),
        ("role_instance", child.get("role_instance")), ("target_ref", child.get("target_ref")),
        ("retry_of_run_id", child.get("run_id")), ("operation_id", payload.get("operation_id")),
    ))


def project_reader_retry(manifest: dict, child: dict, event: ZfEvent) -> None:
    payload = event.payload
    aggregate = manifest.get("aggregate") or {}
    incoming = payload.get("payload")
    incoming = incoming if isinstance(incoming, dict) else {}
    previous = child.get("payload")
    previous = previous if isinstance(previous, dict) else {}
    old_operation = str(child.get("operation_id") or previous.get("operation_id") or "")
    new_operation = str(payload.get("operation_id") or incoming.get("operation_id") or "")
    if not (
        manifest.get("topology") == "fanout_reader"
        and aggregate.get("status") in {"failed", "timed_out"}
        and child.get("status") == "failed"
        and new_operation and new_operation != old_operation
        and child.get("run_id") and payload.get("run_id")
        and payload.get("retry_of_run_id") == child.get("run_id")
        and payload.get("run_id") != child.get("run_id")
    ):
        return
    if old_operation:
        if incoming.get("retry_of_operation_id") != old_operation:
            return
    elif not _first_delivery(manifest, child, event, incoming):
        return
    # The Kernel-controlled retry already passed run/currentness/identity gates.
    # Its dispatch is durable evidence of new work; the old aggregate remains
    # in the ledger and cannot hide this attempt from recovery or the barrier.
    manifest["status"] = "started"
    manifest["aggregate"] = {
        "status": "pending", "last_event_id": event.id,
        "recovered_from_event_id": aggregate.get("last_event_id", ""),
        "recovered_from_aggregate_status": aggregate["status"],
    }
    child.update(reason="", evidence={})
    if not old_operation:
        child.pop("failure_class", None)
        child.pop("failure_kind", None)


def reader_result_dispatch_id(child: dict, payload: dict) -> str | None:
    """Resolve the dispatch that may consume this result, including signed replacements."""
    request = child.get("payload")
    if not (isinstance(request, dict) and request.get("retry_of_operation_id")
            and request.get("operation_id")):
        return str(payload.get("run_id") or child.get("run_id") or "")
    dispatch_id = child.get("run_id")
    current = {
        "operation_id": request["operation_id"],
        "request_hash": request.get("request_hash"),
        "attempt_id": request.get("attempt_id"),
        "active_attempt_id": request.get("attempt_id"),
    }
    supplied = {key: payload[key] for key in current if payload.get(key)}
    if supplied:
        # Signed results and provider-stop projections report WRC identity. The
        # child owns the dispatch ID used for releasing the worker and closing the barrier.
        return dispatch_id if all(current[key] == value for key, value in supplied.items()) else None
    run_id = payload.get("run_id")
    if not run_id and request.get("result_protocol_mode") != "blocking":
        return dispatch_id  # Legacy non-blocking reports can omit per-attempt identity.
    return dispatch_id if dispatch_id and run_id == dispatch_id else None
