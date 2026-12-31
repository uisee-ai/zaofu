"""Run-scoped event views for shared workflow state directories.

The runtime can host more than one request/run in one ``state_dir``.  This
module intentionally derives scope from canonical event identity instead of
creating another mutable run registry.  A legacy unscoped event is included
only when exactly one run is known, which preserves older single-run logs while
failing closed for concurrent runs.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from zf.core.events.model import ZfEvent


_CORRELATION_RUN_ANCHOR_EVENTS = frozenset({
    "loop.started",
    "run.started",
    "run.completed",
    "run.failed",
    "run.goal.started",
    "run.goal.updated",
    "run.goal.completed",
    "run.goal.blocked",
    "ship.completed",
    "ship.done",
    "workflow.invoke.requested",
})

_CANONICAL_RUN_ANCHOR_EVENTS = frozenset({
    "run.started",
    "run.goal.started",
    "workflow.invoke.requested",
})


def run_aliases(events: Iterable[ZfEvent]) -> dict[str, str]:
    """Return every known run/workflow alias mapped to its canonical run id."""

    rows = list(events)
    canonical_roots: dict[str, int] = {}
    for event in rows:
        if event.type not in _CANONICAL_RUN_ANCHOR_EVENTS:
            continue
        payload = _payload(event)
        root = str(
            payload.get("run_id")
            or payload.get("workflow_run_id")
            or getattr(event, "correlation_id", "")
            or ""
        ).strip()
        if not root:
            continue
        priority = 0 if event.type in {"run.started", "run.goal.started"} else 1
        canonical_roots[root] = min(priority, canonical_roots.get(root, priority))
    aliases: dict[str, str] = {}

    def root_for(alias: str) -> str:
        # Merging a trace into a run redirects its root. Compress visited
        # paths instead of rewriting every unrelated alias on every merge.
        while aliases[alias] != alias:
            aliases[alias] = aliases[aliases[alias]]
            alias = aliases[alias]
        return alias

    for event in rows:
        payload = _payload(event)
        correlation_id = str(getattr(event, "correlation_id", "") or "").strip()
        if not (payload.get("run_id") or payload.get("workflow_run_id") or payload.get("trace_id")):
            # Most ledger records have no explicit run identity. They can
            # contribute only an already-known correlation or an anchor.
            if not correlation_id or (
                correlation_id not in aliases
                and event.type not in _CORRELATION_RUN_ANCHOR_EVENTS
            ):
                continue
            identities = (correlation_id,)
        else:
            explicit = tuple(
                str(value or "").strip()
                for value in (
                    payload.get("run_id"),
                    payload.get("workflow_run_id"),
                    payload.get("trace_id"),
                )
                if str(value or "").strip()
            )
            correlation_is_run_alias = bool(
                correlation_id
                and (
                    explicit
                    or correlation_id in aliases
                    or event.type in _CORRELATION_RUN_ANCHOR_EVENTS
                )
            )
            identities = explicit + (
                (correlation_id,) if correlation_is_run_alias else ()
            )
        if not identities:
            continue
        # Repeated worker and heartbeat events usually carry only identities
        # already pointing to the same target. No join is needed in that case.
        target = aliases.get(identities[0])
        if target is not None and all(aliases.get(identity) == target for identity in identities):
            continue
        # An event may be malformed or stale and carry identities from two
        # already-established runs.  Such an event is evidence of a conflict,
        # not authority to union the two run namespaces.  Keep both canonical
        # roots intact so admission can reject the event in its original
        # identity domain.
        known = {identity: root_for(identity) for identity in identities if identity in aliases}
        established_roots = {
            (
                identity
                if identity in canonical_roots
                else known.get(identity, "")
            )
            for identity in identities
        }
        established_roots = {
            root for root in established_roots if root in canonical_roots
        }
        if len(established_roots) > 1:
            for root in established_roots:
                aliases[root] = root
            continue
        # An approved run anchor outranks a pre-run operation namespace. This
        # keeps request synthesis operations scoped to the eventual run without
        # letting an identity such as ``workflow-request:<id>:r<n>`` replace
        # the public run id merely because its event was appended first.
        root_candidates = [
            (canonical_roots[identity], index, identity)
            for index, identity in enumerate(identities)
            if identity in canonical_roots
        ]
        canonical = min(root_candidates, default=(0, 0, ""))[2]
        if not canonical:
            canonical = next(
                (
                    target for target in known.values() if target in canonical_roots
                ),
                "",
            )
        if not canonical:
            # Prefer an already-known alias so later events may enrich a run
            # with trace/correlation aliases without splitting it into another
            # run. Do not fall back to event ids: an unscoped legacy terminal
            # must not manufacture a second run in a shared state directory.
            canonical = next(iter(known.values()), identities[0])
        for target in known.values():
            aliases[target] = canonical
        for alias in identities:
            if alias:
                aliases[alias] = canonical
    # Export the same flat, insertion-ordered map to every consumer.
    for alias in aliases:
        aliases[alias] = root_for(alias)
    return aliases


def known_run_ids(events: Iterable[ZfEvent]) -> set[str]:
    return set(run_aliases(events).values())


def resolve_run_id(events: Iterable[ZfEvent], value: str) -> str:
    """Resolve a run/workflow alias to a canonical run id, or return empty."""

    candidate = str(value or "").strip()
    if not candidate:
        return ""
    return run_aliases(events).get(candidate, "")


def event_run_id(event: ZfEvent, *, aliases: dict[str, str]) -> str:
    """Resolve one event to a known run without guessing from arbitrary ids."""

    payload = _payload(event)
    for candidate in (
        payload.get("run_id"),
        getattr(event, "correlation_id", ""),
        payload.get("workflow_run_id"),
        payload.get("trace_id"),
    ):
        resolved = aliases.get(str(candidate or "").strip(), "")
        if resolved:
            return resolved
    return ""


def _dismissal_run(
    receipt: ZfEvent, previous: dict[str, tuple[int, ZfEvent]], aliases: dict[str, str],
) -> str:
    """Recover a missing run ID only from the kernel's exact review disposition."""
    body = _payload(receipt)
    if (receipt.origin != "kernel" or receipt.actor != "run-manager" or body.get("decision") != "dismissed"
            or not receipt.causation_id or receipt.causation_id != body.get("source_event_id")):
        return ""
    escalation = previous.get(str(body.get("source_escalation_event_id") or ""))
    ack = previous.get(receipt.causation_id)
    if not escalation or not ack or escalation[0] >= ack[0]:
        return ""
    source, answer = escalation[1], ack[1]
    token = body.get("decision_token")
    if (source.type != "human.escalate" or source.origin != "kernel"
            or answer.type != "human.escalation.acknowledged" or _payload(answer).get("decision") != "dismissed"
            or not token or any(_payload(row).get("decision_token") != token for row in (source, answer))):
        return ""
    run = event_run_id(source, aliases=aliases)
    for row in (answer, receipt):
        p = _payload(row)
        if any(value and aliases.get(str(value)) != run for value in
               (p.get("run_id"), p.get("workflow_run_id"), p.get("trace_id"), row.correlation_id)):
            return ""
    return run


def events_for_run(
    events: Iterable[ZfEvent],
    *,
    run_id: str,
    include_legacy_single_run: bool = True,
    _aliases: dict[str, str] | None = None,
) -> list[ZfEvent]:
    """Return a replay-stable run view, excluding ambiguous unscoped facts."""

    rows = list(events)
    aliases = _aliases if _aliases is not None else run_aliases(rows)
    canonical = aliases.get(str(run_id or "").strip(), "")
    if not canonical:
        return []
    singleton = len(set(aliases.values())) == 1
    scoped: list[ZfEvent] = []
    reviews: dict[str, tuple[int, ZfEvent]] = {}
    for index, event in enumerate(rows):
        event_run = event_run_id(event, aliases=aliases)
        if event.type in {"human.escalate", "human.escalation.acknowledged"}:
            reviews[event.id] = (index, event)
        elif not event_run and event.type == "run.manager.human_decision.applied":
            event_run = _dismissal_run(event, reviews, aliases)
        if event_run == canonical:
            scoped.append(event)
        elif not event_run and include_legacy_single_run and singleton:
            scoped.append(event)
    return scoped


def resolve_run_for_event(
    events: Iterable[ZfEvent], event: ZfEvent, *,
    _aliases: dict[str, str] | None = None,
) -> str:
    """Resolve an event's run; legacy fallback is safe only for one run."""

    aliases = _aliases if _aliases is not None else run_aliases(events)
    resolved = event_run_id(event, aliases=aliases)
    if resolved:
        return resolved
    canonical_ids = set(aliases.values())
    return next(iter(canonical_ids)) if len(canonical_ids) == 1 else ""


def resolve_run_for_completion_cause(
    events: Iterable[ZfEvent],
    event: ZfEvent,
) -> str:
    """Resolve completion evidence without singleton-guessing explicit ids."""

    rows = list(events)
    aliases = run_aliases(rows)
    payload = _payload(event)
    direct_values = [
        str(value or "").strip()
        for value in (
            payload.get("run_id"),
            payload.get("workflow_run_id"),
            _nested_run_id(payload.get("goal_closure_result")),
            _nested_run_id(payload.get("artifact_delivery_result")),
        )
        if str(value or "").strip()
    ]
    if direct_values:
        resolved = [aliases.get(value, "") for value in direct_values]
        if any(not value for value in resolved):
            return ""
        canonical = set(resolved)
        if len(canonical) != 1:
            return ""
        correlation_id = str(event.correlation_id or "").strip()
        correlation_run = aliases.get(correlation_id, "")
        if correlation_run and correlation_run not in canonical:
            return ""
        return next(iter(canonical))

    correlation_id = str(event.correlation_id or "").strip()
    if correlation_id:
        # A historical correlation that is no longer resolvable must not be
        # rebound to the only currently active run.
        return aliases.get(correlation_id, "")
    canonical_ids = set(aliases.values())
    return next(iter(canonical_ids)) if len(canonical_ids) == 1 else ""


def _nested_run_id(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    return str(value.get("run_id") or value.get("workflow_run_id") or "")


def _payload(event: ZfEvent) -> dict[str, Any]:
    return event.payload if isinstance(event.payload, dict) else {}


__all__ = [
    "event_run_id",
    "events_for_run",
    "known_run_ids",
    "resolve_run_for_event",
    "resolve_run_for_completion_cause",
    "resolve_run_id",
    "run_aliases",
]
