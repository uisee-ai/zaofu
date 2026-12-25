"""Project pending tracker launches and retry only the failed runtime handoff."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from zf.core.config.loader import load_config
from zf.core.events.factory import event_log_from_project
from zf.integrations.trackers import require
from zf.runtime.project_integrations import digest
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.workflow_config_consumer import approved_config_consumer_error
from zf.runtime.workflow_config_handoff import serialized_workflow_submit
from zf.runtime.workflow_delivery_replay import submitted_request_replay_result, workflow_invoke_visibility
from zf.runtime.workflow_requests import hydrate_workflow_requirement, load_workflow_request
from zf.runtime.workflow_route_catalog import resolve_workflow_route
from zf.runtime.workflow_runtime_start import ensure_submitted_workflow_runtime


def _events(service):
    with closing(event_log_from_project(service.state, config=service.config)) as log:
        return log.read_all()


def _failure(busy, event_id=""):
    # Only expose known operator-safe descriptions. Launcher errors can contain paths and config data.
    public = {
        "status": "failed",
        "failure_class": "environment_resource_busy" if busy else "runtime_start_failed",
        "reason": ("Project environment resource in use. Release the holder before retrying."
                   if busy else "Project runtime did not start. Check the project startup log."),
    }
    if event_id:
        public["failure_event_id"] = event_id
    return public


def _pending(events, links, actor):
    """Match kernel receipts by invocation, never by whichever failure happened last."""
    admission = build_run_admission_projection(events)
    invokes, starts = {}, {}
    for event in events:
        if event.type == "workflow.invoke.requested" and event.actor == actor:
            refs = event.payload.get("source_refs") or {}
            key = refs.get("source_key") if isinstance(refs, dict) else None
            link = links.get(key) if isinstance(key, str) else None
            if (link and event.payload.get("run_id") == link["run_id"]
                    and event.payload.get("request_id") == link["request_id"] == refs.get("integration_review")
                    and event.payload.get("request_revision") == link.get("request_revision")
                    and refs.get("integration_item_digest") == link.get("accepted")):
                invokes[key] = event
        elif event.actor == "kernel" and event.type in {"runtime.start.requested", "runtime.start.failed"}:
            starts[event.causation_id] = event
    for key, invoke in invokes.items():
        receipt = starts.get(invoke.id)
        entry = admission.runs.get(links[key]["run_id"])
        if entry and entry.status != "requested":
            continue
        if workflow_invoke_visibility(events, source_event_id=invoke.id)["status"] != "pending_consumer":
            continue
        attempt = links[key].get("startup_attempt", {})
        # Attaching to an already-starting process does not issue a new launch event.
        if receipt and receipt.id == attempt.get("retry_of"):
            receipt = None
        if receipt and receipt.type == "runtime.start.failed":
            busy = receipt.payload.get("failure_class") == "environment_resource_busy"
            yield key, invoke, _failure(busy, receipt.id)
        elif receipt or attempt.get("status") == "starting":
            yield key, invoke, {"status": "starting"}
        elif attempt.get("status") == "failed":
            # Without a linked kernel occurrence, report the problem but offer no retry.
            yield key, invoke, _failure(False)


def pending_starts(service, links):
    # Older links did not record startup readiness. Recover them from the event log as well.
    pending = {k: v for k, v in links.items() if v.get("request_id") and v.get("run_id")
               and v.get("startup_attempt", {}).get("status") != "running"}
    if not pending:
        return {}
    return {key: status for key, _, status in _pending(_events(service), pending, service.actor)}


def submission_receipt(service, key, link, result=None, *, retry_of=None):
    if result is not None:
        runtime = result.get("runtime_start") or {}
        link["startup_attempt"] = {"status": runtime.get("status", ""), "retry_of": retry_of}
    status = pending_starts(service, {key: link}).get(key)
    reply = {"run_id": link["run_id"], "status": "submitted"}
    if status:
        reply.update(runtime_start=status, status="runtime_start_failed" if status["status"] == "failed" else "starting")
    return reply


@serialized_workflow_submit
def retry_start(*, config_path: Path, service, key, link, failure_id):
    """Reuse the accepted invoke under the same serialization as a fresh submit."""
    from zf.runtime.integration_tasks import DeliveryTasks

    config = load_config(config_path)
    current = load_workflow_request(service.state, link["request_id"])
    require(
        current and current.get("confirmed") and current["status"] == "submitted"
        and current.get("run_id") == link["run_id"] and current.get("revision") == link["request_revision"]
        and (config_path.parent / config.project.state_dir).resolve() == service.state
        and digest(resolve_workflow_route(config, link["route"])) == link["route_digest"],
        "Workflow request changed. Refresh before retrying.", 409,
    )
    hydrate_workflow_requirement(service.state, current)
    scope = DeliveryTasks(service.state).resolve(key, link)
    require(not scope.tasks and not scope.conflict, "Execution has changed. Refresh before retrying.", 409)
    events = _events(service)
    pending = next(_pending(events, {key: link}, service.actor), None)
    require(pending and failure_id and pending[2].get("failure_event_id") == failure_id,
            "Startup failure changed. Refresh before retrying.", 409)
    invoke = pending[1]
    replay = submitted_request_replay_result(config=config, state_dir=service.state, projection=current, events=events)
    require(
        replay["status"] == "accepted" and replay["workflow_invoke_event_id"] == invoke.id
        and current["requirement_spec_digest"] == invoke.payload["requirement_spec_digest"]
        and not approved_config_consumer_error(service.state, config, invoke.payload),
        "Invocation or execution policy changed. Refresh before retrying.", 409,
    )
    return ensure_submitted_workflow_runtime(replay, config_path=config_path, config=config)
