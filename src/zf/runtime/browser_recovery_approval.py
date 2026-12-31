"""A one-time host approval does not change the digest of a running project's zf.yaml."""
from __future__ import annotations

import secrets

from zf.core.events.model import ZfEvent
from zf.core.state.locks import locked_path
from zf.runtime.browser_recovery import APPROVED, _candidate, _latest
from zf.runtime.browser_runner import probe_browser, runner_digest
from zf.runtime.task_host_manifest import digest
from zf.runtime.workflow_operation import reduce_workflow_operations


def _preview(service, events, escalation_id, command_id):
    from zf.runtime.run_manager import _pending_human_decisions

    if service.actor != "operator:cli" or service.surface != "cli":
        raise ValueError("browser recovery requires the operator CLI")
    escalation = next((e for e in events if e.id == escalation_id and e.type == "human.escalate"
                       and e.origin == "kernel" and e.actor == "run-manager"), None)
    if not escalation or not any(g["event_id"] == escalation_id for g in _pending_human_decisions(events)):
        raise ValueError("expected an open Run Manager escalation")
    p = escalation.payload
    if (not p.get("decision_token") or p.get("failure_class") != "verifier_execution_failure"
            or not p.get("fanout_id") or not p.get("workflow_run_id") or not p.get("candidate_head_commit")
            or p.get("mutating_resume_supported") is not False
            or p.get("action") != "agent-recommendation" or "dismissed" not in p.get("suggested_options", [])):
        raise ValueError("escalation does not identify a review-only candidate verification failure")
    if any(e.type == APPROVED and e.origin == "kernel" and e.causation_id == escalation_id for e in events):
        raise ValueError("already authorized for this incident")
    run = p["workflow_run_id"]
    operations = reduce_workflow_operations(events, workflow_run_id=run)
    targets = {}
    roles = []
    for (fanout, _), failed in _latest(events).items():
        if fanout != p["fanout_id"] or failed.payload.get("workflow_run_id") != run:
            continue
        if failed.type == "fanout.child.dispatched":
            raise ValueError("wait for in-flight siblings")
        operation = operations.get(failed.payload.get("operation_id"), {})
        target = _candidate(service.state_dir, events, failed, operation, service.config)
        if target and target["target_commit"] == p["candidate_head_commit"] and command_id in target["commands"]:
            targets[failed.id] = digest(target)
            roles.append(target["role"])
    if not targets:
        raise ValueError("no current browser execution failures match this frozen command")
    return escalation, {"workflow_run_id": run, "fanout_id": p["fanout_id"], "target_commit": p["candidate_head_commit"],
                        "command_id": command_id, "runner_sha256": runner_digest(), "targets": targets,
                        "roles": roles, "escalation_id": escalation.id}


def authorize(service, *, escalation_id: str, command_id: str, preview_digest: str = "", token: str = "") -> dict:
    """Record explicit authority only. The regular human-decision consumer still owns the gate."""
    with locked_path(service.state_dir / "locks" / "browser-recovery"):
        events = service.writer.event_log.read_all
        escalation, fields = _preview(service, events(), escalation_id, command_id)
        binding = digest(fields)
        if not preview_digest:
            return {"preview_digest": binding, **fields}
        if not secrets.compare_digest(preview_digest, binding) or not secrets.compare_digest(
                token, escalation.payload["decision_token"]):
            raise ValueError("approval does not match the current decision and preview")
        if not probe_browser(fields["runner_sha256"]):
            raise ValueError("isolated browser probe failed")
        if _preview(service, events(), escalation_id, command_id)[1] != fields:
            raise ValueError("browser recovery target changed during the probe")
        receipt = service.writer.append(ZfEvent(type=APPROVED, actor=service.actor, origin="kernel",
            correlation_id=fields["workflow_run_id"], causation_id=escalation_id, payload=fields))
        if receipt.type != APPROVED:
            raise ValueError("approval receipt was not admitted")
        return {"approved_event_id": receipt.id, "waiting_for_inbox_acknowledgment": True, **fields}
