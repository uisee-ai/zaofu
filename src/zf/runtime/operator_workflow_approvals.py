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
    body = data.get("payload")
    origin = data.get("origin", "")
    if not isinstance(body, dict) or origin not in ("", "kernel"):
        return True
    request_id = body.get("request_id")
    revision = body.get("revision")
    status = body.get("status")
    updated = event_type == "workflow.request.updated"
    if (not isinstance(request_id, str) or not request_id or type(revision) is not int or revision < 1
            or not data.get("id") or data.get("correlation_id") not in (None, "", request_id)
            or (updated and status not in ("draft", "clarifying", "ready"))):
        return True
    if not updated and (status not in ("proposed", "approved", "rejected", "submitted", "running")
                        or event_type != f"workflow.request.{status}"):
        return True
    key = f"approval:workflow:{request_id}:r{revision}"
    event_id, timestamp = str(data.get("id") or ""), str(data.get("ts") or "")
    if not updated and status != "proposed":
        item = items.get(key)
        if (not item or item.get("owner_route") != "workflow_proposal"
                or body.get("requirement_spec_digest") != item["requirement_spec_digest"]):
            return True
        # Earlier writers omitted the origin on both proposal and decision.
        # Progress reports still use that format and never establish approval.
        if status in ("approved", "rejected"):
            legacy = not item["source_origin"] and data.get("correlation_id") == request_id
            if item["status"] == "pending" and (origin == "kernel" or legacy):
                item.update(status=status, resolved_event_id=event_id, resolved_ts=timestamp,
                            resolution="Proposal rejected" if status == "rejected" else "Proposal approved")
        elif item["status"] == "approved" and item.get("execution_status") != "running":
            item["execution_status"] = status
        return True
    if event_type == "workflow.request.proposed":
        ref = body.get("proposal_ref")
        digest = str(body.get("proposal_digest") or "")
        if (key in items or not isinstance(ref, dict) or not digest
                or (not origin and data.get("correlation_id") != request_id)):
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
            or proposal.get("requirement_spec_digest") != body.get("requirement_spec_digest")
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
            "source_origin": origin, "requirement_spec_digest": proposal["requirement_spec_digest"],
            "source_role": "workflow", "source_actor": str(data.get("actor") or ""),
            "created_event_id": event_id, "created_ts": timestamp,
            "resolved_event_id": "", "resolved_ts": "",
            "deep_link": "?" + urlencode({"page": "workflows", "request": request_id}),
            "deep_link_label": "Review workflow", "actions": [],
        })
    for previous in items.values():
        if (previous.get("owner_route") == "workflow_proposal"
            and previous.get("request_id") == request_id
            and previous.get("revision", 0) < revision
            and previous.get("status") == "pending"):
            previous.update(status="superseded", resolved_event_id=event_id,
                            resolved_ts=timestamp, resolution=f"Replaced by revision {revision}")
    return True


def pending_delivery_reviews(events: list) -> dict[str, dict]:
    return delivery_reviews(events, include_history=False)


def delivery_reviews(events: list, *, include_history: bool = True) -> dict[str, dict]:
    """Link to the current delivery form. Only the controlled action can sign it."""
    from zf.runtime.delivery_review import DELIVERY_CHECKPOINTS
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
        request = requests.get(run)
        if not request:
            continue
        if include_history:
            for index, decision in enumerate(scoped):
                if (index and decision.type in {"run.delivery.approved", "run.delivery.reviewed"}
                        and decision.actor == "web" and decision.payload.get("evidence")
                        and scoped[index - 1].type == "run.goal.completion.blocked"):
                    _project_delivery(items, run, request, scoped[:index], decision)
        if aliases.get(run, run) not in terminal and scoped[-1].type == "run.goal.completion.blocked":
            _project_delivery(items, run, request, scoped)
    return items


def _project_delivery(items, run, request, scoped, decision=None) -> None:
    """Reconstruct the exact hold before showing a read-only decision receipt."""
    from zf.runtime.delivery_phase import APPROVAL_FIELDS
    from zf.runtime.delivery_review import delivery_checkpoint

    hold = scoped[-1]
    if hold.payload.get("blockers") == ["pre_delivery_human_approval"]:
        p = hold.payload
        claim = next((e for e in reversed(scoped) if e.type == "run.goal.completion.claimed"), None)
        if (not claim or hold.causation_id != claim.id or not p.get("branch")
                or not p.get("target_commit") or claim.payload.get("target_commit") != p["target_commit"]):
            return
        if decision and (decision.type != "run.delivery.approved" or decision.causation_id != hold.id
                         or any(not p.get(k) or p[k] != decision.payload.get(k) for k in APPROVAL_FIELDS)):
            return
        ref = f"delivery:{run}:{hold.id}"
        summary = " · ".join([p["branch"], p["target_commit"][:12]])
        title, link = "验收通过，待批准合并", "审批本地合并"
    elif hold.payload.get("blockers") == ["post_delivery_human_review"]:
        receipt, ship = delivery_checkpoint(scoped, hold)
        if not ship:
            return
        if decision and (decision.type != "run.delivery.reviewed"
                         or decision.causation_id != receipt["delivery_event_id"]
                         or decision.payload.get("reviewed_claim_ids") != sorted(receipt["checks"])
                         or decision.payload.get("target_commit") != hold.payload.get("target_commit")
                         or any(receipt[k] != decision.payload.get(k) for k in (
                             "delivery_event_id", "delivery_operation_id", "task_map_generation", "claim_id"))):
            return
        ref = f"delivery:{run}:{receipt['delivery_event_id']}"
        summary = " · ".join([receipt["branch"], receipt["delivered_commit"][:12], *sorted(receipt["checks"])])
        title, link = "已交付，待人工核验", "核验交付"
    else:
        return
    items[hold.id] = {
        "id": f"approval:{ref}", "kind": "approval", "owner_route": "delivery_review",
        "reviewable": True, "status": "pending", "approval_ref": ref, "request_id": request,
        "title": title, "summary": summary,
        "created_event_id": hold.id, "created_ts": hold.ts, "resolved_event_id": "", "resolved_ts": "",
        "source_role": "workflow", "source_actor": hold.actor,
        "deep_link": "?" + urlencode({"page": "workflows", "request": request, "expected_run": run}),
        "deep_link_label": link, "actions": [],
    }
    if decision:
        items[hold.id].update(
            status="approved", resolved_event_id=decision.id, resolved_ts=decision.ts,
            title="本地合并已批准" if decision.type == "run.delivery.approved" else "交付已核验",
            deep_link_label="查看工作流",
        )
