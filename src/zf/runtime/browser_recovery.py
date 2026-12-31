"""Recover an admitted browser execution abstention on the same frozen candidate."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from zf.core.events.model import ZfEvent
from zf.core.state.locks import locked_path
from zf.runtime.browser_runner import probe_browser, runner_matches
from zf.runtime.candidate_plan_recovery import current_frozen_reader_inputs
from zf.runtime.reader_rebuild_admission import reader_rebuild_error, reader_rebuild_key
from zf.runtime.run_manager_action_admission import action_gate_reason
from zf.runtime.run_manager_router import decide_action_policy
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_host_manifest import digest
from zf.runtime.workflow_operation import reduce_workflow_operations


APPROVED = "browser.recovery.approved"
PROBED = "browser.recovery.probed"
TERMINALS = {"fanout.child.failed", "fanout.child.completed", "fanout.child.cancelled"}
BINDINGS = ("workflow_run_id", "fanout_id", "fanout_child_id", "source_event_id",
            "target_operation_id", "active_attempt_id")


def _candidate(state, events, failed, operation, config):
    """Use the admitted control result, not a worker's free-form request to restart."""
    p = failed.payload
    if (failed.origin != "kernel" or failed.type != "fanout.child.failed"
            or p.get("semantic_verdict") != "abstained" or p.get("failure_class") != "verifier_execution_failure"
            or operation.get("operation_type") != "fanout_reader_child"):
        return None
    action = {"checkpoint_id": failed.id, "workflow_run_id": p.get("workflow_run_id"), "fanout_id": p.get("fanout_id"),
              "fanout_child_id": p.get("child_id"), "source_event_id": failed.id,
              "target_operation_id": p.get("operation_id"), "active_attempt_id": operation.get("active_attempt_id")}
    if (not all(action.values()) or reader_rebuild_error(state, events, action, config=config)
            or not decide_action_policy(action="child-rebuild", payload=action)["executable"]):
        return None
    try:
        request = hydrate_sidecar_ref(state, operation["request_ref"]).payload["request"]
        result = hydrate_sidecar_ref(state, operation["admitted_control_result_ref"]).payload
        if (request.get("output_profile_id") != "candidate-verify" or result.get("verification_owner") != "candidate_verify"
                or result.get("failure_class") != "verifier_execution_failure" or not result.get("evidence_refs")
                or request.get("target_commit") != result.get("target_commit")
                or request.get("contract_snapshot_digest") != result.get("contract_snapshot_digest")):
            return None
        # A hint can select a probe, but never provides argv, authority or an acceptance result.
        text = str(result.get("summary", "")).lower()
        if "agent-browser" not in text or not any(word in text for word in (
            "libatk", "shared librar", "pid limit", "pids", "cannot fork", "os error 11", "missing_dependency",
        )):
            return None
        _, _, contract = current_frozen_reader_inputs(state, events, result)
        return {**action, "target_commit": result["target_commit"], "role": operation["role_instance"],
                "request_hash": operation["request_hash"], "contract_digest": result["contract_snapshot_digest"],
                "commands": {c["command_id"]: c["command"] for c in contract["verification_commands"]}}
    except (KeyError, TypeError, ValueError, OSError):
        return None


def _latest(events):
    return {(e.payload.get("fanout_id"), e.payload.get("child_id")): e for e in events
            if e.origin == "kernel" and e.type in TERMINALS | {"fanout.child.dispatched"}}


def _grants(events):
    approved = [e for e in events if e.type == APPROVED and e.actor == "operator:cli" and e.origin == "kernel"]
    if not approved:
        return []
    # An operator may stage the narrowly scoped grant before acknowledging the incident in the Inbox.
    released = {e.payload.get("source_escalation_event_id") for e in events
                if e.type == "run.manager.human_decision.applied" and e.origin == "kernel"
                and e.actor == "run-manager" and e.payload.get("decision") == "dismissed"}
    return [e for e in approved if e.causation_id in released]


def _authority(candidate, events, config):
    policy = config.runtime.browser_recovery
    for event in reversed(_grants(events)):
        body = event.payload
        if (body.get("workflow_run_id") == candidate["workflow_run_id"]
                and body.get("fanout_id") == candidate["fanout_id"]
                and body.get("target_commit") == candidate["target_commit"]
                and body.get("targets", {}).get(candidate["source_event_id"]) == digest(candidate)
                and body.get("command_id") in candidate["commands"]):
            return {"approval_ref": event.id, "runner_sha256": body["runner_sha256"],
                    "command_id": body["command_id"], "binding": digest(candidate)}
    if policy.enabled:
        for command_id, command in candidate["commands"].items():
            if command in policy.commands:
                return {"approval_ref": policy.approval_ref, "runner_sha256": policy.runner_sha256,
                        "command_id": command_id, "binding": digest(candidate), "policy": digest(asdict(policy))}
    return None


def _blocked(state, events, candidate):
    from zf.runtime.run_manager import _pending_human_decisions

    action = {"action": "child-rebuild", **{k: candidate[k] for k in BINDINGS}}
    if action_gate_reason(state, events, action, _pending_human_decisions(events)):
        return True
    # A frozen command may bind a fixed port. Serialize the cohort through the actual terminal event.
    if any(e.type == "fanout.child.dispatched" and e.payload.get("fanout_id") == candidate["fanout_id"]
           for e in _latest(events).values()):
        return True
    return False


def browser_retry_queued(state, config, events, proposal):
    """Defer only a matching proposed escalation while a preapproved sibling is running."""
    if (not config.runtime.browser_recovery.enabled or proposal.get("proposal_only") is not True
            or proposal.get("failure_class") != "verifier_execution_failure"):
        return False
    fanout = proposal.get("fanout_id")
    target = proposal.get("target_operation_id")
    siblings = [e for (fid, _), e in _latest(events).items() if fid == fanout]
    failed = next((e for e in siblings if e.payload.get("operation_id") == target), None)
    if not failed:
        return False
    if any(e.origin == "kernel" and e.type == PROBED and e.causation_id == failed.id
           and not e.payload.get("ok") for e in events):
        return False
    if not (any(e.type == "fanout.child.dispatched" for e in siblings) or any(
            e.origin == "kernel" and e.type == "repair.action.requested" and e.payload.get("browser_probe_id")
            and e.payload.get("fanout_id") == fanout and not any(
                t.causation_id == e.id and t.type in {"repair.action.applied", "repair.action.rejected"} for t in events)
            for e in events)):
        return False
    candidate = _candidate(state, events, failed, reduce_workflow_operations(events).get(target, {}), config)
    if (not candidate or candidate["workflow_run_id"] != proposal.get("workflow_run_id")
            or candidate["target_commit"] != proposal.get("candidate_head_commit")):
        return False
    authority = _authority(candidate, events, config)
    return bool(authority and runner_matches(authority["runner_sha256"]))


def _release_proof(state, events, config, candidate, authority):
    return (not _blocked(state, events, candidate)
            and _authority(candidate, events, config) == authority
            and runner_matches(authority["runner_sha256"]))


def _select(state, events, config):
    latest = _latest(events)
    scoped = {target for grant in _grants(events) for target in grant.payload.get("targets", {})}
    requested = set()
    inflight = set()
    for event in events:
        if event.origin != "kernel":
            continue
        p = event.payload
        if event.type == "repair.action.requested" and p.get("recovery_action") == "child-rebuild":
            requested.add(p.get("idempotency_key"))
            inflight.add(p.get("action_id"))
        if event.type in {"repair.action.applied", "repair.action.rejected"}:
            inflight.discard(p.get("action_id"))
    operations = None
    for failed in latest.values():
        p = failed.payload
        if failed.type != "fanout.child.failed" or p.get("failure_class") != "verifier_execution_failure":
            continue
        if not config.runtime.browser_recovery.enabled and failed.id not in scoped:
            continue
        if operations is None:
            operations = reduce_workflow_operations(events)
        candidate = _candidate(state, events, failed, operations.get(p.get("operation_id"), {}), config)
        if not candidate or reader_rebuild_key(events, candidate) in requested:
            continue
        authority = _authority(candidate, events, config)
        if not authority:
            continue
        if any(e.origin == "kernel" and e.type == "repair.action.requested"
               and e.payload.get("workflow_run_id") == candidate["workflow_run_id"]
               and (e.payload.get("action_id") in inflight or (
                   e.payload.get("browser_probe_id") and e.payload.get("fanout_id") == candidate["fanout_id"]
                   and e.payload.get("fanout_child_id") == candidate["fanout_child_id"])) for e in events):
            continue
        if _release_proof(state, events, config, candidate, authority):
            return candidate, authority
    return None


def _fresh(state, events, config, candidate, authority):
    failed = _latest(events).get((candidate["fanout_id"], candidate["fanout_child_id"]))
    if not failed or failed.id != candidate["source_event_id"]:
        return False
    operation = reduce_workflow_operations(events).get(candidate["target_operation_id"], {})
    return (_candidate(state, events, failed, operation, config) == candidate
            and _release_proof(state, events, config, candidate, authority))


def reconcile_browser_recovery(state: Path, root, writer, config, events) -> bool:
    """Persist probe receipts; replay an interrupted control handoff without double dispatch."""
    if not config.runtime.browser_recovery.enabled and not _grants(events):
        return False
    from zf.runtime.control_actions import ControlledActionService

    with locked_path(state / "locks" / "browser-recovery"):
        events = writer.event_log.read_all()
        selected = _select(state, events, config)
        if not selected:
            return False
        candidate, authority = selected
        payload = {k: candidate[k] for k in BINDINGS}
        cause = payload["source_event_id"]
        run = payload["workflow_run_id"]
        probe = next((e for e in reversed(events) if e.origin == "kernel" and e.actor == "run-manager"
                      and e.type == PROBED and e.causation_id == cause and e.payload.get("authority") == authority), None)
        if not probe:
            ok = probe_browser(authority["runner_sha256"])
            probe = writer.append(ZfEvent(type=PROBED, origin="kernel", actor="run-manager",
                correlation_id=run, causation_id=cause, payload={**payload, "authority": authority,
                "target_commit": candidate["target_commit"], "ok": ok, "sessions": 2}))
            if probe.type != PROBED or not ok:
                return True
        if not probe.payload.get("ok"):
            return False
        events = writer.event_log.read_all()
        if not _fresh(state, events, config, candidate, authority):
            return False
        payload.update(action="child-rebuild", checkpoint_id=cause, approval_ref=authority["approval_ref"],
                       browser_probe_id=probe.id, reason="Isolated browser preflight passed. Repeat the frozen verification.")
        prior = next((e for e in events if e.origin == "kernel" and e.actor == "run-manager"
                      and e.type == "control.action.requested" and e.payload.get("browser_probe_id") == probe.id), None)
        if prior and (any(prior.payload.get(k) != v for k, v in payload.items())
                      or any(e.causation_id == prior.id and e.type in {"runtime.action.completed", "runtime.action.failed",
                                                                       "repair.action.requested"} for e in events)):
            return False
        request = prior or writer.append(ZfEvent(type="control.action.requested", actor="run-manager",
            origin="kernel", correlation_id=run, causation_id=cause, payload=payload))
        if request.type != "control.action.requested":
            return False
        service = ControlledActionService(state, writer, config=config, project_root=root, actor="run-manager", surface="runtime")
        service.execute(action="child-rebuild", requested_action="child-rebuild", requested=request, payload=request.payload)
        return True


def browser_rebuild_role(state, events, config, request) -> str:
    """Recheck evidence, approval, executable and live gates immediately before transport."""
    p = request.payload
    by_id = {e.id: e for e in events}
    probe = by_id.get(p.get("browser_probe_id"))
    control = by_id.get(request.causation_id)
    if (not probe or not control or probe.type != PROBED or control.type != "control.action.requested"
            or control.payload.get("browser_probe_id") != probe.id or probe.payload.get("ok") is not True
            or any(e.origin != "kernel" or e.actor != "run-manager" for e in (probe, control, request))
            or any(p.get(k) != probe.payload.get(k) or p.get(k) != control.payload.get(k) for k in BINDINGS)):
        return ""
    failed = by_id.get(p.get("source_event_id"))
    if not failed:
        return ""
    op = reduce_workflow_operations(events).get(p["target_operation_id"], {})
    candidate = _candidate(state, events, failed, op, config)
    authority = probe.payload.get("authority")
    if not candidate or not authority or not _fresh(state, events, config, candidate, authority):
        return ""
    return candidate["role"]
