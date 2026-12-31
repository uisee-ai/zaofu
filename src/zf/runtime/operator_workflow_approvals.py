"""Inbox projection of existing version-bound Workflow proposals."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from zf.runtime.operator_inbox_read import put_inbox_item
from zf.runtime.workflow_proposal import WorkflowProposalError, load_workflow_proposal
from zf.runtime.workflow_requests import WorkflowRequestError, hydrate_workflow_requirement


def project_workflow_approval_event(
    state_dir: Path, items: dict[str, dict[str, Any]], event: Any,
) -> bool:
    data = event if isinstance(event, dict) else vars(event)
    event_type = str(data.get("type") or "")
    if not event_type.startswith("workflow.request."):
        return False
    body = data.get("payload") or {}
    request_id = str(body.get("request_id") or "")
    revision = body.get("revision")
    if not request_id or not isinstance(revision, int) or revision < 1:
        return True
    key = f"approval:workflow:{request_id}:r{revision}"
    event_id, timestamp = str(data.get("id") or ""), str(data.get("ts") or "")
    for previous in items.values():
        if (previous.get("owner_route") == "workflow_proposal"
            and previous.get("request_id") == request_id
            and previous.get("revision", 0) < revision
            and previous.get("status") == "pending"):
            previous.update(status="superseded", resolved_event_id=event_id,
                            resolved_ts=timestamp, resolution=f"Replaced by revision {revision}")
    if event_type == "workflow.request.proposed":
        ref = body.get("proposal_ref")
        digest = str(body.get("proposal_digest") or "")
        if not isinstance(ref, dict) or not digest:
            return True
        try:
            proposal = load_workflow_proposal(state_dir, ref)
        except (WorkflowProposalError, OSError, ValueError):
            # No actionable proposal can be claimed from a missing/invalid sidecar.
            # The original Workflow page retains the preparation/error context.
            return True
        if (proposal.get("request_id") != request_id
            or proposal.get("request_revision") != revision
            or proposal.get("proposal_digest") != digest
            or proposal.get("approval_status") != "approvable"):
            return True
        try:
            requirement = hydrate_workflow_requirement(state_dir, body)
        except (WorkflowRequestError, OSError, ValueError):
            return True
        binding = requirement.get("task_input_binding")
        task_id = str(binding.get("task_id") or "") if isinstance(binding, dict) else ""
        summary = str(requirement.get("objective") or "Review the workflow before execution.")
        put_inbox_item(items, key, {
            "id": key, "kind": "approval", "reviewable": True,
            "owner_route": "workflow_proposal", "status": "pending",
            **({"task_id": task_id} if task_id else {}),
            "title": "Workflow approval", "summary": summary,
            "request_id": request_id, "revision": revision,
            "approval_ref": f"workflow:{request_id}:r{revision}",
            "workflow_proposal_ref": ref, "proposal_digest": digest,
            "source_role": "workflow", "source_actor": str(data.get("actor") or ""),
            "created_event_id": event_id, "created_ts": timestamp,
            "resolved_event_id": "", "resolved_ts": "",
            "deep_link": "?" + urlencode({"page": "workflows", "request": request_id}),
            "deep_link_label": "Review workflow", "actions": [],
        })
    elif key in items:
        item = items[key]
        status = str(body.get("status") or "")
        if status in {"approved", "submitted", "running", "rejected"}:
            item.update(status="rejected" if status == "rejected" else "approved",
                        resolved_event_id=event_id, resolved_ts=timestamp,
                        resolution="Proposal rejected" if status == "rejected" else "Proposal approved")
            if status in {"submitted", "running"}:
                item["execution_status"] = status
    return True


def pending_delivery_reviews(events: list) -> dict[str, dict]:
    """Link to the current delivery form. Only the controlled action can sign it."""
    from zf.runtime.delivery_review import DELIVERY_CHECKPOINTS, delivery_checkpoint
    from zf.runtime.run_admission import fold_terminal_run_scope

    by_run: dict[str, list] = {}
    requests: dict[str, str] = {}
    for event in events:
        if event.origin != "kernel":
            continue
        body = event.payload
        run = str(body.get("workflow_run_id") or body.get("run_id") or event.correlation_id or "")
        if not run:
            continue
        if event.type == "workflow.invoke.accepted":
            requests[run] = str(body.get("request_id") or "")
        elif event.type in DELIVERY_CHECKPOINTS:
            by_run.setdefault(run, []).append(event)
    if not by_run:
        return {}
    aliases, terminal = fold_terminal_run_scope(events)
    items = {}
    for run, scoped in by_run.items():
        hold = scoped[-1]
        request = requests.get(run)
        if not request or aliases.get(run, run) in terminal or hold.type != "run.goal.completion.blocked":
            continue
        if hold.payload.get("blockers") == ["pre_delivery_human_approval"]:
            p = hold.payload
            claim = next((e for e in reversed(scoped) if e.type == "run.goal.completion.claimed"), None)
            if (not claim or hold.causation_id != claim.id or not p.get("branch")
                    or not p.get("target_commit") or claim.payload.get("target_commit") != p["target_commit"]):
                continue
            ref = f"delivery:{run}:{hold.id}"
            summary = " · ".join([p["branch"], p["target_commit"][:12]])
            title, link = "验收通过，待批准合并", "审批本地合并"
        elif hold.payload.get("blockers") == ["post_delivery_human_review"]:
            receipt, ship = delivery_checkpoint(scoped, hold)
            if not ship:
                continue
            ref = f"delivery:{run}:{receipt['delivery_event_id']}"
            summary = " · ".join([receipt["branch"], receipt["delivered_commit"][:12], *sorted(receipt["checks"])])
            title, link = "已交付，待人工核验", "核验交付"
        else:
            continue
        items[hold.id] = {
            "id": f"approval:{ref}", "kind": "approval", "owner_route": "delivery_review",
            "reviewable": True, "status": "pending", "approval_ref": ref, "request_id": request,
            "title": title, "summary": summary,
            "created_event_id": hold.id, "created_ts": hold.ts, "resolved_event_id": "", "resolved_ts": "",
            "source_role": "workflow", "source_actor": hold.actor,
            "deep_link": "?" + urlencode({"page": "workflows", "request": request, "expected_run": run}),
            "deep_link_label": link, "actions": [],
        }
    return items
