"""Bind a dispatched Candidate Reader replacement to the triage effect it displaces."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from zf.core.events.model import ZfEvent


def reader_triage_scope(body: Mapping) -> tuple[str, ...]:
    if body.get("action") != "orchestrator-rework-triage":
        return ()
    scope = tuple(body.get(k, "") for k in (
        "source_event_id", "workflow_run_id", "task_map_generation", "fanout_id",
    ))
    return scope if all(isinstance(v, str) and v for v in scope) else ()


def _legacy_host_results(ledger: Sequence[ZfEvent], scoped: Mapping[str, ZfEvent]) -> set[str]:
    """Recover only unscoped host receipts causally bound to a scoped repair trigger."""
    action = "stage-replan-new-generation"
    chain: dict[str, ZfEvent] = {}
    results = set()
    for event in ledger:
        body = event.payload
        if (event.origin != "kernel" or event.actor != "run-manager" or event.correlation_id
                or body.get("action") != action or any(body.get(k) for k in ("workflow_run_id", "run_id", "trace_id"))):
            continue
        if event.type in {"control.action.requested", "runtime.action.attempt.started"}:
            chain[event.id] = event
        elif event.type == "runtime.action.attempt.completed" and body.get("status") == "applied":
            trigger = scoped.get(body.get("result_event_id"))
            start = chain.get(event.causation_id)
            if (not trigger or trigger.type != "candidate.ready" or not start
                    or start.type != "runtime.action.attempt.started" or not body.get("attempt_id")
                    or start.payload.get("attempt_id") != body["attempt_id"]):
                continue
            request = chain.get(start.causation_id)
            if (request and request.type == "control.action.requested" and trigger.causation_id == request.id
                    and request.payload.get("repaired_failure_event_id") == trigger.payload.get("repaired_failure_event_id")):
                results.add(trigger.id)
    return results


def dispatched_reader_replacements(
    events: Sequence[ZfEvent], *, ledger: Sequence[ZfEvent] = (),
) -> set[tuple[str, ...]]:
    """Require the same frozen target, applied controlled action and actual new dispatch."""
    by_id = {e.id: e for e in events}
    # Dispatch can race publication of the control service's completion receipt.
    applied = {e.payload.get("result_event_id") for e in events
               if e.origin == "kernel" and e.type == "runtime.action.attempt.completed"
               and e.payload.get("action") == "stage-replan-new-generation"
               and e.payload.get("status") == "applied" and e.payload.get("result_event_id")}
    applied.update(_legacy_host_results(ledger, by_id))
    replaced = set()
    for child in events:
        if child.origin != "kernel" or child.type != "fanout.child.dispatched" or child.causation_id not in applied:
            continue
        trigger = by_id.get(child.causation_id)
        if not trigger or trigger.type != "candidate.ready" or trigger.origin != "kernel":
            continue
        body, dispatch = trigger.payload, child.payload
        failure = by_id.get(body.get("repaired_failure_event_id"))
        frozen = by_id.get(body.get("candidate_snapshot_event_id"))
        if (not failure or failure.type != "test.failed" or failure.origin != "kernel"
                or not frozen or frozen.type != "candidate.ready" or frozen.origin != "kernel"):
            continue
        source, snapshot = failure.payload, frozen.payload
        if not (body.get("operator_authorized") is True and trigger.causation_id
                and body.get("stage_replan_generation") == f"repair-{trigger.causation_id}"
                and source.get("candidate_event_id") == frozen.id and snapshot.get("status") == "frozen"
                and body.get("stage_replan_generation_source_event_id") == failure.id
                and dispatch.get("stage_replan_generation_source_event_id") == failure.id
                and dispatch.get("stage_replan_generation") == body["stage_replan_generation"]):
            continue
        run, generation = body.get("workflow_run_id"), body.get("task_map_generation")
        target = snapshot.get("candidate_head_commit")
        if (not run or not generation or any(
                (row.get("workflow_run_id"), row.get("task_map_generation")) != (run, generation)
                for row in (dispatch, source, snapshot))):
            continue
        if (target and body.get("candidate_head_commit") == dispatch.get("target_commit") == target
                and source.get("stage_id") and dispatch.get("stage_id") == source["stage_id"]
                and source.get("fanout_id") and dispatch.get("fanout_id")
                and dispatch["fanout_id"] != source["fanout_id"]):
            replaced.add((failure.id, run, generation, source["fanout_id"]))
    return replaced


def diagnosis_timeout_superseded(
    events: Sequence[ZfEvent],
    *,
    payload: Mapping,
    pending_index: int,
) -> bool:
    """Return True when a timed-out diagnosis reprompt was already recovered before timeout.

    A 30-minute ``resident-agent-reprompt`` diagnosis timer can fire long after
    an operator/controller recovery re-emitted ``candidate.ready`` and passed
    independent candidate verification (``test.passed``). That stale diagnosis
    timeout must not permanently block Goal completion.
    """
    if (
        payload.get("action") != "resident-agent-reprompt"
        or payload.get("request_kind") != "recovery_diagnosis"
        or payload.get("reason") != "recovery effect timed out"
        or payload.get("observed_event_id")
    ):
        return False
    run_id = str(payload.get("workflow_run_id") or payload.get("run_id") or "").strip()
    saw_candidate_ready = False
    for event in events[pending_index + 1:]:
        if event.origin != "kernel" or not isinstance(event.payload, Mapping):
            continue
        event_run = str(
            event.payload.get("workflow_run_id")
            or event.payload.get("run_id")
            or event.correlation_id
            or ""
        ).strip()
        if run_id and event_run and event_run != run_id:
            continue
        if event.type == "candidate.ready" and not event.payload.get("repaired_failure_event_id"):
            saw_candidate_ready = True
        elif saw_candidate_ready and event.type == "test.passed":
            return True
    return False
