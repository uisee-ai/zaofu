"""Project schedules use existing reporting, proposal, and owner notification paths."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timezone
from zf.core.state.locks import FileLock
from zf.core.task.store import TaskStore
from zf.runtime.automation_projection import AUTOMATIONS
from zf.runtime.call_result_envelope import canonical_json_sha256 as digest
from zf.runtime.schedule_ledger import ACTOR, read_body, record
from zf.runtime.workflow_route_catalog import workflow_route_catalog
from zf.runtime.workflow_requests import load_workflow_request
from zf.runtime.workflow_start import WorkflowStartService
from zf.runtime.workflow_schedule import instant


def capabilities(service):
    policy = service.policy
    profiles = []
    catalog = policy.get("profiles", {})
    for name, p in catalog.items() if isinstance(catalog, dict) else []:
        if (
            isinstance(name, str)
            and isinstance(p, dict)
            and isinstance(p.get("assets", {}), dict)
        ):
            profiles.append(
                {
                    "id": name,
                    "assets": list(p.get("assets", {})),
                    **{
                        k: p.get(k)
                        for k in (
                            "provider",
                            "model",
                            "effort",
                            "timeout",
                            "max_tokens",
                            "expires_at",
                            "max_runs",
                            "cost_limit",
                            "cost_per_run",
                        )
                    },
                }
            )
    templates = [
        {"id": r, "version": "1", "kind": "report", "report": r} for r in AUTOMATIONS
    ]
    shared = policy.get("templates", [])
    for t in shared if isinstance(shared, list) else []:
        if (
            isinstance(t, dict)
            and t.get("kind") in ("report", "prompt", "workflow")
            and all(
                isinstance(t.get(k), str) and t[k] for k in ("id", "version", "name")
            )
            and not any(row["id"] == t["id"] for row in templates)
        ):
            # A subscription imports a portable description, never project execution context.
            templates.append(
                {
                    k: t[k]
                    for k in (
                        "id",
                        "version",
                        "name",
                        "kind",
                        "report",
                        "prompt",
                        "strategy",
                    )
                    if isinstance(t.get(k), str)
                }
            )
    routes = workflow_route_catalog(service.config)["routes"]
    return {
        "profiles": profiles,
        "templates": templates,
        "routes": [r["route_id"] for r in routes],
        "draft_profile": policy.get("draft_profile", ""),
        "feishu": policy.get("feishu") is True,
        "enabled": policy.get("enabled", True) is True,
    }


def check_profile(policy, job):
    from zf.runtime.schedule_prompts import resolve_profile

    return resolve_profile(policy, job)


def _start_input(service, task_id, route, request_id):
    payload = {"task_id": task_id, "route_id": route}
    if route.startswith("delivery:") and not request_id:
        # The operator approves the current project, never a browser-supplied working directory.
        payload["parameters"] = {"target_root": str(service.root.resolve())}
    return payload


def candidates(service, job):
    wf = WorkflowStartService(service.state, service.config, project_root=service.root)
    catalog = _approval_catalog(service)
    tasks = {t.id: t for t in TaskStore(service.state / "kanban.json").list_all()}
    result = []
    for task in tasks.values():
        if job["strategy"] == "direct" and job["target"] not in (task.id, task.key):
            continue
        route = job["route"]
        source = task.contract.source_mode
        binding = task.execution_binding
        status, reason = "matched", ""
        scope = ""
        if binding.workflow_run_id or task.active_dispatch_id:
            status, reason = "skipped", "active_or_bound"
        elif binding.request_id and load_workflow_request(service.state, binding.request_id).get("status") in {
            "submitted", "running"
        }:
            status, reason = "skipped", "active_or_bound"
        elif job["source"] and source != job["source"]:
            status, reason = "skipped", "source"
        elif task.status not in job["statuses"]:
            status, reason = "skipped", "status"
        elif (
            task.status in ("assigned", "blocked")
            or task.blocked_reason
            or any(
                dep not in tasks or tasks[dep].status != "done"
                for dep in task.blocked_by
            )
        ):
            status, reason = "waiting", "dependencies"
        else:
            if job["preferred"] and binding.request_id:
                info = wf.routes(task_id=task.id)
                request = load_workflow_request(service.state, binding.request_id)
                choices = [
                    r["route_id"]
                    for r in info.get("routes", [])
                    if r["kind"] == request.get("kind") and r.get("available")
                ]
                if len(choices) == 1:
                    route = choices[0]
            preview = wf.preview(
                _start_input(service, task.id, route, binding.request_id),
                require_bindings=False,
                origin="web",
            )
            if not preview.get("ok"):
                status, reason = (
                    "waiting",
                    preview.get("reason") or preview.get("status"),
                )
            else:
                scope = _approval_scope(service, preview, catalog)
        result.append(
            {
                "task_id": task.id,
                "title": task.title,
                "route": route,
                "status": status,
                "reason": reason,
                "source": source,
                "run_id": binding.workflow_run_id,
                "request_id": binding.request_id,
                "approval_scope": scope,
            }
        )
    if not result and job["strategy"] == "direct":
        result.append(
            {"task_id": job["target"], "status": "waiting", "reason": "missing_target"}
        )
    return result


def _approval_catalog(service):
    # Publishing the approval itself changes config_digest. Bind the grant to
    # every other effective policy input. The actual CAS proposal still uses
    # the full current digest and has to pass the normal launch preflight.
    cfg = service.config
    metadata = dict(cfg.workflow.flow_metadata)
    policy = dict(service.policy)
    policy.pop("approved_workflows", None)
    if policy:
        metadata["schedule_policy"] = policy
    else:
        metadata.pop("schedule_policy", None)
    scoped = replace(cfg, workflow=replace(cfg.workflow, flow_metadata=metadata))
    return workflow_route_catalog(scoped)["config_digest"]


def _approval_scope(service, proposal, catalog):
    return digest(
        [str(service.root.resolve()), {**proposal["payload"], "config_digest": catalog}]
    )


def _has_grant(service, job, scope):
    if job["permission"] != "approved":
        return False
    grants = service.policy.get("approved_workflows")
    expiry = grants.get(scope) if isinstance(grants, dict) else None
    try:
        return isinstance(expiry, str) and instant(expiry) > datetime.now(timezone.utc)
    except ValueError:
        return False


def _workflow(service, job, row, control, start):
    wf = WorkflowStartService(service.state, service.config, project_root=service.root)
    from zf.runtime.schedule_recovery import submit, workflow_result

    items = candidates(service, job)
    approval = read_body(service.state, row["approval_ref"]) if row.get("approval_ref") else None
    if approval:
        items = [i for i in items if i["task_id"] == approval["task_id"]]
        if not items or items[0]["status"] != "matched":
            return {"status": "cancelled", "reason": "candidate_changed"}
    catalog = _approval_catalog(service)
    launched = proposed = 0
    for item in items:
        if item["status"] != "matched":
            continue
        # Bound proposals separately so waiting on an owner never consumes a launch.
        if launched >= job["limit"] or (
            proposed >= job["limit"]
            and not _has_grant(service, job, item["approval_scope"])
        ):
            item.update(status="skipped", reason="limit")
            continue
        proposal = wf.propose(
            service.writer,
            _start_input(service, item["task_id"], item["route"], item["request_id"]),
            actor=ACTOR,
            origin="web",
            causation_id=start.id,
            correlation_id=row["occurrence"],
        )
        if not proposal.get("ok"):
            item.update(status="waiting", reason=proposal.get("reason"))
            continue
        scope = _approval_scope(service, proposal, catalog)
        item.update(
            status="waiting",
            reason="approval_required",
            proposal_event_id=proposal["proposal_event_id"],
            proposal_digest=proposal["proposal_digest"],
            approval_scope=scope,
        )
        if approval and (
            proposal["proposal_digest"] != approval["proposal_digest"]
            or proposal["proposal_event_id"] != approval["proposal_event_id"]
        ):
            return {"status": "cancelled", "reason": "proposal_changed"}
        if not approval and not _has_grant(service, job, scope):
            proposed += 1
            continue
        submit(service, control, start, items, item, proposal)
        launched += item["status"] == "dispatched"
    return workflow_result(service, items)


class AdmissionBusy(Exception):
    """Only a failed reservation before any side effect permits a retry."""


def execute(service, job, row, history, start):
    from zf.runtime.control_actions import ControlledActionService

    control = ControlledActionService(
        service.state,
        service.writer,
        config=service.config,
        project_root=service.root,
        actor=ACTOR,
        source="automation",
        surface="scheduler",
    )
    if job["kind"] == "workflow":
        return _workflow(service, job, row, control, start)
    if job["kind"] == "prompt":
        from zf.runtime.schedule_prompts import analyze

        with ExitStack() as locks:
            try:
                locks.enter_context(
                    FileLock(
                        service.locks / ("profile-" + digest(job["profile"])),
                        timeout_seconds=0,
                    )
                )
            except TimeoutError as exc:
                raise AdmissionBusy() from exc
            return analyze(service, job, row, history)
    result = control.execute(
        action="automation-run",
        requested_action="automation-run",
        requested=start,
        payload={
            "project_id": service.project_id,
            "automation_id": job["report"],
            "run_id": row["occurrence"],
            "trigger": "manual" if row["trigger"] == "manual" else "schedule",
            "source": "schedule",
        },
    )
    if not result["ok"]:
        return {
            "status": "failed",
            "reason": "report_failed",
            "receipt_id": result.get("automation_event_id"),
        }
    return {
        "status": "completed",
        "receipt_id": result["event_id"],
        "report": job["report"],
    }


def evidence(service, history, row):
    """Keep dispatch, later downstream changes and recovery ownership separate."""
    result = (
        read_body(service.state, row["result_ref"]) if row.get("result_ref") else {}
    )
    if receipt := history.receipts.get(row["occurrence"]):
        result = dict(receipt.payload)
        if ref := result.get("report_ref"):
            result.update(read_body(service.state, ref))
        if result.get("automation_id") == "project-monitor":
            from zf.runtime.run_manager import (
                build_no_progress_projection,
                build_repair_ledger,
            )

            events = service.log.read_all()
            result["current_supervision"] = {
                "owner": "Run Manager",
                "stalls": build_no_progress_projection(events),
                "repairs": build_repair_ledger(events),
            }
    from zf.runtime.schedule_recovery import approval_request, project_outcomes

    project_outcomes(history, [row])
    if row.get("review_ref"):
        result["owner_review"] = read_body(service.state, row["review_ref"])
    for item in result.get("candidates", []):
        if item.get("proposal_digest") and item.get("reason") == "approval_required":
            key = digest([row["id"], row["revision"], "approval", approval_request(item)])
            decision = history.runs.get(key)
            if decision and decision.get("approval_ref"):
                item["decision"] = decision["status"]
                item["decision_occurrence"] = decision["occurrence"]
        if item.get("request_id"):
            request = load_workflow_request(service.state, item["request_id"])
            item["downstream"] = request.get("status", "unknown")
            item["run_id"] = item.get("run_id") or request.get("workflow_run_id", "")
            if item.get("run_id"):
                item["worker_counts"] = {}
                for t in TaskStore(service.state / "kanban.json").list_all():
                    if t.execution_binding.workflow_run_id == item["run_id"]:
                        counts = item["worker_counts"]
                        counts[t.status] = counts.get(t.status, 0) + 1
        if item.get("run_id"):
            status, ref = history.outcomes.get(item["run_id"], ("submitted", ""))
            item.update(downstream=status, downstream_event_id=ref)
    return result


def notify(service, row):
    job = read_body(service.state, row["definition_ref"])
    channel, when = job["notify"], job["notify_on"]
    success = row["status"] == "completed"
    if channel == "none" or when not in (
        "always",
        row["status"],
        "success" if success else "attention",
    ):
        return
    redeliver(service, row["occurrence"], initial=True)


def redeliver(service, occurrence, *, initial=False):
    with FileLock(service.locks / ("notify-" + digest(occurrence)), timeout_seconds=0):
        row = service.ledger.read().runs.get(occurrence)
        if not row or not row.get("finished_at"):
            raise ValueError("completed occurrence required")
        if row.get("delivery") and (initial or row["delivery"] != "failed"):
            return {"delivery": row["delivery"]}
        if not initial and not row.get("delivery"):
            raise ValueError("no failed delivery to retry")
        job = read_body(service.state, row["definition_ref"])
        channel = job["notify"]
        if channel == "none":
            raise ValueError("notification disabled")
        attempt = row.get("delivery_attempt", 0) + 1
        common = {
            "occurrence": occurrence,
            "channel": channel,
            "delivery_attempt": attempt,
            "message_id": f"schedule-{occurrence}-{attempt}",
        }
        record(
            service,
            "delivery.requested",
            {**common, "delivery": "sending"},
            row["trace_id"],
        )
        if job["policy"] != service.grant or (
            channel == "feishu" and service.policy.get("feishu") is not True
        ):
            result = {"delivery": "failed", "delivery_error": "channel_not_authorized"}
        elif channel == "inbox" and (row.get("proposed") or row["status"] == "needs_owner"):
            from zf.runtime.schedule_inbox import publish

            messages = publish(service, row)
            result = {"delivery": "delivered", "delivery_event_id": messages[0], "delivery_event_ids": messages}
        else:
            # Never send freeform prompt, result, task title or raw evidence to an external channel.
            summary = f"{row['kind']} · {row['status']} · {occurrence[:12]}"
            if job["format"] == "summary":
                summary += " · " + row["scheduled_at"]
            event = service.writer.emit(
                "owner.visible_message.requested",
                actor=ACTOR,
                causation_id=row["trace_id"],
                correlation_id=occurrence,
                payload={
                    "message_id": common["message_id"],
                    "source": "project-scheduler",
                    "title": "ZaoFu · 定时任务",
                    "summary": summary,
                    "fingerprint": occurrence,
                    "notification_policy": "owner_terminal_delivery"
                    if channel == "feishu"
                    else "inbox",
                    "delivery_targets": [channel],
                    "human_action_required": False,
                },
            )
            result = {
                "delivery": "queued" if channel == "feishu" else "delivered",
                "delivery_event_id": event.id,
                "delivery_error": "",
            }
        record(service, "delivery.finished", {**common, **result}, row["trace_id"])
        return result
