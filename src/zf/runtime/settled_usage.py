"""Read-only attribution of cumulative Codex deltas after operation settlement."""
from __future__ import annotations

import re
from collections.abc import Iterable

from zf.core.events.model import ZfEvent

_BINDING = ("workflow_run_id", "operation_id", "task_id", "attempt_id", "dispatch_id", "lease_id")


def _identity(payload: dict, *, checkpoint: bool = False) -> tuple[str, ...]:
    fields = tuple(payload.get(name) for name in _BINDING)
    if checkpoint and fields[2] != "":
        return ()
    required = fields[:2] + fields[3:] if checkpoint else fields
    if not all(isinstance(value, str) and value.strip() for value in required):
        return ()
    if payload.get("run_id", fields[0]) != fields[0] or payload.get("active_attempt_id", fields[3]) != fields[3]:
        return ()
    return fields


def _resident_start(start: ZfEvent, request: ZfEvent | None, trigger: ZfEvent | None) -> tuple[str, ...]:
    """Resolve the logical operation lease for a resident agent, before settlement."""
    if not request or start.type != "workflow.operation.started":
        return ()
    p, r = start.payload, request.payload
    checkpoint = p.get("task_id") == ""
    kind = "orchestrator_agent_semantic" if checkpoint else "fanout_reader_child"
    digest = r.get("request_hash")
    if (r.get("operation_type") != kind or not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)
            or any((x.task_id or "") != p.get("task_id") or x.correlation_id != p.get("workflow_run_id")
                   for x in (request, start))
            or any(r.get(k) != p.get(k) for k in ("workflow_run_id", "operation_id", "request_hash", "task_id",
                                                   "role_instance", "active_attempt_id", "lease_id"))
            or p.get("attempt_id", p.get("active_attempt_id")) != p.get("active_attempt_id")):
        return ()
    if checkpoint:
        # A semantic checkpoint dispatch is the trigger itself, with no task send.
        if (not trigger or trigger.id != p.get("dispatch_id") or trigger.task_id
                or trigger.correlation_id != p.get("workflow_run_id")
                or trigger.payload.get("attempt_id") != p.get("active_attempt_id")
                or any(trigger.payload.get(k) != p.get(k) for k in ("workflow_run_id", "operation_id", "request_hash"))):
            return ()
    return _identity({**p, "attempt_id": p.get("active_attempt_id")}, checkpoint=checkpoint)


def _delivered_lease(event: ZfEvent, started: tuple[str, ...], sent: tuple[str, ...], digest: str) -> bool:
    """A fanout receipt joins a logical attempt to the lease of its physical send."""
    p = event.payload
    return bool(started and sent and started[:3] == sent[:3]
                and started[3] == started[4] == started[5] == sent[4]
                and event.correlation_id == started[0] and event.task_id == started[2]
                and p.get("request_hash") == digest and p.get("lease_id") == sent[5]
                and p.get("run_id") == started[4]
                and all(p.get(name) == value for name, value in zip(_BINDING[:5], started)))


def settled_usage_identities(events: Iterable[ZfEvent]) -> dict[str, dict]:
    """Join a proven send or checkpoint → bound sample → settlement → unbound tail.

    Never populate the original event. Only cost projections use this result.
    A changed dispatch, ambiguous anchor or incomplete history fails closed.
    """
    sent: dict[str, tuple[str, ...]] = {}
    checkpoints: dict[str, tuple[str, ...]] = {}
    logical: dict[str, tuple[str, ...]] = {}
    requests: dict[str, ZfEvent] = {}
    triggers: dict[str, ZfEvent] = {}
    starts: dict[str, tuple[str, ...]] = {}
    settled = set()
    anchors: dict[str, tuple[str, ...]] = {}
    identities = {}
    for event in events:
        if event.origin != "kernel":
            continue
        p = event.payload
        role = p.get("role_instance")
        op = p.get("operation_id")
        if event.type == "task.attempt.sent" and event.actor == "orchestrator":
            if isinstance(role, str):
                sent[role] = _identity(p)
                starts.pop(role, None)
                logical.pop(role, None)
                checkpoints.pop(role, None)
            continue
        if event.type == "workflow.operation.requested" and isinstance(op, str):
            if p.get("operation_type") in ("orchestrator_agent_semantic", "fanout_reader_child"):
                requests[op] = event
            continue
        if event.type == "orchestrator.semantic.checkpoint.requested":
            triggers[event.id] = event
            continue
        if event.type in {"workflow.operation.started", "workflow.operation.retry_started"}:
            if isinstance(role, str) and role:
                lease = _resident_start(event, requests.get(str(op)), triggers.get(str(event.causation_id)))
                if not p.get("task_id"):
                    # Starting a checkpoint cannot authorize another task sample.
                    # Retain only an already settled Plan lease for its exact turn.
                    prior = logical.get(role)
                    sent.pop(role, None)
                    starts.pop(role, None)
                    if (not lease or not prior or lease[0] != prior[0] or prior[:3] not in settled
                            or role in checkpoints):
                        logical.pop(role, None)
                    checkpoints[role] = lease
                elif isinstance(op, str) and op in requests:
                    starts[role] = lease
                    logical.pop(role, None)
            continue
        if event.type == "fanout.child.dispatched" and isinstance(role, str) and isinstance(op, str):
            logical.pop(role, None)
            lease = starts.pop(role, ())
            if op in requests and _delivered_lease(
                event, lease, sent.get(role, ()), requests[op].payload.get("request_hash")
            ):
                logical[role] = lease
            continue
        if event.type == "workflow.operation.settled":
            operation = tuple(p.get(name) for name in _BINDING[:3])
            if not all(isinstance(value, str) and value for value in operation[:2]):
                continue
            request = requests.get(op)
            if request and (p.get("request_hash") != request.payload.get("request_hash")
                            or event.correlation_id != operation[0] or (event.task_id or "") != operation[2]):
                continue
            if isinstance(operation[2], str) and (operation[2] or request):
                settled.add(operation)
            continue
        if (event.type != "agent.usage" or p.get("backend") != "codex"
                or p.get("source") != "disk_reader" or p.get("usage_semantics") != "cumulative"):
            continue
        turn = p.get("accounting_turn_sha256")
        if not isinstance(turn, str) or not re.fullmatch(r"[0-9a-f]{64}", turn):
            continue
        stream = (event.actor, p.get("provider_session_id"), p.get("usage_series_id"), p.get("model"))
        if not all(isinstance(value, str) and value for value in stream):
            continue
        leases = sent.get(event.actor), logical.get(event.actor), checkpoints.get(event.actor)
        if event.task_id or event.correlation_id or any(
            p.get(name) for name in (*_BINDING, "run_id", "active_attempt_id", "stage_id")
        ):
            if p.get("task_id") == "":
                logical.pop(event.actor, None)
            anchor = _identity(p, checkpoint=p.get("task_id") == "")
            if (not anchor or anchor not in leases or anchor[:3] in settled
                    or (event.task_id or "") != anchor[2] or event.correlation_id != anchor[0]
                    or p.get("usage_binding_status") == "unattributed"
                    or anchors.setdefault(turn, stream + anchor) != stream + anchor):
                anchors[turn] = ()
            continue
        proof = anchors.get(turn)
        if not proof or proof[:len(stream)] != stream:
            continue
        binding = proof[len(stream):]
        if (binding in leases and p.get("usage_binding_status") == "unattributed"
                and binding[:3] in settled):
            identities[event.id] = dict(zip(_BINDING, binding))
    return identities
