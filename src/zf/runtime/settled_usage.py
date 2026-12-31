"""Read-only attribution of cumulative Codex deltas after operation settlement."""
from __future__ import annotations

import re
from collections.abc import Iterable

from zf.core.events.model import ZfEvent

_BINDING = ("workflow_run_id", "operation_id", "task_id", "attempt_id", "dispatch_id", "lease_id")


def _identity(payload: dict) -> tuple[str, ...]:
    fields = tuple(payload.get(name) for name in _BINDING)
    if not all(isinstance(value, str) and value.strip() for value in fields):
        return ()
    if payload.get("run_id", fields[0]) != fields[0] or payload.get("active_attempt_id", fields[3]) != fields[3]:
        return ()
    return fields


def settled_usage_identities(events: Iterable[ZfEvent]) -> dict[str, dict]:
    """Join only an ordered send → bound sample → settlement → unbound tail.

    Never populate the original event. Only cost projections use this result.
    A changed dispatch, ambiguous anchor or incomplete history fails closed.
    """
    sent: dict[str, tuple[str, ...]] = {}
    settled = set()
    anchors: dict[str, tuple[str, ...]] = {}
    identities = {}
    for event in events:
        if event.origin != "kernel":
            continue
        p = event.payload
        if event.type == "task.attempt.sent" and event.actor == "orchestrator":
            role = p.get("role_instance")
            if isinstance(role, str):
                sent[role] = _identity(p)
            continue
        if event.type == "workflow.operation.settled":
            operation = tuple(p.get(name) for name in _BINDING[:3])
            if all(isinstance(value, str) and value for value in operation):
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
        binding = sent.get(event.actor)
        if event.task_id or event.correlation_id or any(
            p.get(name) for name in (*_BINDING, "run_id", "active_attempt_id", "stage_id")
        ):
            anchor = _identity(p)
            if (not anchor or anchor != binding or anchor[:3] in settled
                    or event.task_id != anchor[2] or event.correlation_id != anchor[0]
                    or p.get("usage_binding_status") == "unattributed"
                    or anchors.setdefault(turn, stream + anchor) != stream + anchor):
                anchors[turn] = ()
            continue
        if (binding and p.get("usage_binding_status") == "unattributed"
                and binding[:3] in settled and anchors.get(turn) == stream + binding):
            identities[event.id] = dict(zip(_BINDING, binding))
    return identities
