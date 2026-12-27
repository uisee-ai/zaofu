"""Explicit infrastructure repair retries for configured reader stages."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from zf.core.config.schema import ZfConfig
from zf.core.events.model import ZfEvent
from zf.runtime.failure_kind import FAILURE_KIND_INFRA
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.stage_failure_replan import (
    _event_run_id, plan_reader_stage_replan, reader_stage_for_failure,
)


SUPERSEDED_FANOUT_REASON = "reader failure has been superseded or has no causal fanout"


def _candidate_fanout_is_current(
    events: list[ZfEvent], run_id: str, start: ZfEvent, positions: dict[str, int],
) -> bool | None:
    """None means the causal freeze is unknown and cannot release a blocked retry."""
    from zf.runtime.candidate_freeze_recovery_identity import native_freeze_for_recovery, superseding_reader_freeze
    from zf.runtime.candidate_verification_authority import frozen_candidate_for_payload

    at = positions.get(start.payload.get("trigger_event_id"))
    if start.origin != "kernel" or at is None or at >= positions[start.id]:
        return None
    source = events[at]
    body = source.payload
    freeze = body.get("freeze_id")
    head = body.get("candidate_head_commit")
    if (source.type != "candidate.ready" or source.origin != "kernel" or _event_run_id(source) != run_id
            or not freeze or not head):
        return None
    try:
        # A stale repair wrapper may still identify the older native receipt it actually dispatched.
        # Never infer that receipt by matching only its mutable branch name or target SHA.
        if source.actor == "zf-stall-redispatch":
            native = native_freeze_for_recovery(events[:at + 1], source)
        else:
            parent = body.get("candidate_snapshot_event_id") or body.get("candidate_event_id") or source.id
            native = frozen_candidate_for_payload(
                events[:at + 1], run_id, authority_events=events,
                payload={"candidate_event_id": parent, "freeze_id": freeze},
            )
    except ValueError:
        return None
    if (not native or native.origin != "kernel" or native.payload.get("freeze_id") != freeze
            or native.payload.get("candidate_head_commit") != head):
        return None
    return superseding_reader_freeze(reversed(events), run_id, freeze, head) is None


def _discovery_publication(scoped, by_id, invalid):
    """Trace a failed Discovery to its exact, completed verification publication."""
    fanout = invalid.payload.get("fanout_id")
    aggregate = by_id.get(invalid.causation_id)
    starts = [e for e in scoped if e.type == "fanout.started" and e.payload.get("fanout_id") == fanout]
    if (invalid.type != "flow.discovery.failed" or not fanout or len(starts) != 1
            or not aggregate or aggregate.type != "fanout.aggregate.completed"
            or aggregate.payload.get("status") != "failed" or aggregate.payload.get("fanout_id") != fanout
            or not invalid.payload.get("stage_id")
            or any(e.payload.get("stage_id") != invalid.payload["stage_id"] for e in (aggregate, starts[0]))):
        raise ValueError("unbound Discovery failure")
    start = starts[0]
    request = by_id.get(start.payload.get("trigger_event_id"))
    if not request or request.type != "flow.discovery.requested" or start.causation_id != request.id:
        raise ValueError("missing original Discovery request")
    passed = by_id.get(request.causation_id)
    head = invalid.payload.get("candidate_head_commit")
    chain = (passed, request, start, aggregate, invalid)
    if (not head or any(not e or e.origin != "kernel" or e not in scoped for e in chain)
            or any(scoped.index(a) >= scoped.index(b) for a, b in zip(chain, chain[1:]))
            or request.payload.get("source_event_id") != passed.id
            or request.payload.get("verification_event_id", passed.id) != passed.id
            or any(e.payload.get("candidate_head_commit") != head for e in (passed, request, aggregate))):
        raise ValueError("Discovery failure does not match its verification publication")
    return passed, request


def _unsigned_retry_source(events, invalid, *, unsigned_candidate_id=None):
    """Re-verify a native freeze after a legacy Web retry lost its origin.

    The old result never becomes trusted. Only a new operator-authorized
    dispatch of the original failed batch can produce a new verdict.
    """
    by_id = {e.id: e for e in events}
    run = _event_run_id(invalid)
    scoped = [e for e in events if _event_run_id(e) == run]
    discovery = None
    if unsigned_candidate_id:
        passed, discovery = _discovery_publication(scoped, by_id, invalid)
    else:
        passed = by_id.get(invalid.causation_id)
        if (not passed or invalid.payload.get("source_event_id") != passed.id
                or invalid.payload.get("source_event_type") != passed.type
                or invalid.payload.get("reason") != "current Candidate Reader batch is incomplete or ambiguous"
                or invalid.payload.get("fanout_id") != passed.payload.get("fanout_id")):
            raise ValueError("unbound verification closure failure")
    if (not run or invalid.origin != "kernel" or passed.origin != "kernel"
            or passed.type not in {"test.passed", "verify.passed"} or _event_run_id(passed) != run
            or not passed.payload.get("fanout_id")):
        raise ValueError("unbound verification closure failure")
    starts = [e for e in scoped if e.type == "fanout.started"
              and e.payload.get("fanout_id") == passed.payload["fanout_id"]]
    if len(starts) != 1 or starts[0].origin != "kernel":
        raise ValueError("ambiguous verification closure fanout")
    start = starts[0]
    retry = by_id.get(start.causation_id)
    if (not retry or (unsigned_candidate_id and retry.id != unsigned_candidate_id)
            or retry.type != "candidate.ready" or retry.origin or retry.actor != "zf-cli"
            or _event_run_id(retry) != run or start.payload.get("trigger_event_id") != retry.id
            or retry.payload.get("schema_version") or not retry.payload.get("candidate_snapshot_event_id")
            or retry.payload.get("operator_authorized") is not True
            or not retry.causation_id or not retry.payload.get("operator_authorization_ref")
            or any(not retry.payload.get(k) or retry.payload[k] != passed.payload.get(k) for k in (
                "stage_replan_generation", "candidate_snapshot_event_id", "candidate_head_commit", "candidate_ref",
                "task_map_generation", "plan_artifact_package_digest"))
            or retry.payload.get("stage_replan_generation") != "repair-" + str(retry.causation_id)):
        raise ValueError("not a legacy unsigned Candidate retry")
    failure = by_id.get(retry.payload.get("repaired_failure_event_id"))
    if (not failure or failure.origin != "kernel" or _event_run_id(failure) != run
            or not failure.payload.get("stage_id") or failure.payload["stage_id"] != start.payload.get("stage_id")
            or not scoped.index(failure) < scoped.index(retry) < scoped.index(start)
            < scoped.index(passed) < scoped.index(invalid)
            or any(e.type in {"candidate.ready", "flow.goal.closed", "goal.closure.synthesized",
                              "flow.discovery.requested", "task_map.ready", "plan.artifact_package.admitted"}
                   for e in scoped[scoped.index(retry) + 1:] if e is not discovery)):
        raise ValueError("stale or unbound Candidate closure failure")
    return failure, retry


def _replay_legacy_discovery(
    state_dir: Path, config: ZfConfig, events: list[ZfEvent], by_id: dict[str, ZfEvent],
    retry: ZfEvent, start: ZfEvent, failure: ZfEvent,
) -> ZfEvent:
    """Reconstruct one failed Web dispatch from its native inputs without trusting its outcome."""
    action = by_id.get(retry.causation_id)
    kind = "stage-replan-new-generation"
    prior = by_id.get(retry.payload.get("repaired_failure_event_id"))
    if (retry.origin or retry.actor != "zf-cli" or not action or action.type != "web.action.requested"
            or action.actor != "web" or action.payload.get("action") != kind
            or not prior or prior.type != "flow.discovery.failed" or prior.origin != "kernel"
            or prior.payload.get("stage_id") != start.payload.get("stage_id")
            or _event_run_id(prior) != _event_run_id(failure)):
        raise ValueError("unbound legacy Discovery retry")
    inputs = action.payload.get("request")
    if (not isinstance(inputs, dict) or inputs.get("repaired_failure_event_id") != prior.id
            or inputs.get("orchestrator_decision_event_id") or "unsigned_candidate_event_id" in inputs
            or failure.payload.get("stage_replan_generation") != "repair-" + action.id):
        raise ValueError("unbound legacy Discovery approval")
    receipts = [e for e in events if e.type == "runtime.action.completed" and e.causation_id == retry.id]
    if (len(receipts) != 1 or receipts[0].actor != "web" or receipts[0].payload.get("action") != kind
            or receipts[0].payload.get("status") != "applied"
            or receipts[0].payload.get("stage_trigger_event_id") != retry.id
            or receipts[0].payload.get("repaired_failure_event_id") != prior.id
            or not events.index(prior) < events.index(action) < events.index(retry)
            < events.index(receipts[0]) < events.index(start)):
        raise ValueError("missing applied Web receipt for legacy Discovery")
    # Both failed fanouts must be kernel outcomes. The first must come directly
    # from a native request, which also bounds the replay below to one level.
    for failed in (prior, failure):
        aggregate = by_id.get(failed.causation_id)
        fanout = failed.payload.get("fanout_id")
        starts = [e for e in events if e.type == "fanout.started" and e.payload.get("fanout_id") == fanout]
        if (not fanout or len(starts) != 1 or not aggregate or aggregate.type != "fanout.aggregate.completed"
                or aggregate.payload.get("fanout_id") != fanout or aggregate.payload.get("status") != "failed"
                or any(e.origin != "kernel" or _event_run_id(e) != _event_run_id(failure)
                       or e.payload.get("stage_id") != start.payload.get("stage_id") for e in (starts[0], aggregate))
                or not events.index(starts[0]) < events.index(aggregate) < events.index(failed)):
            raise ValueError("unbound failed Discovery fanout")
        source = by_id.get(starts[0].payload.get("trigger_event_id"))
        if (not source or source.type != retry.type or starts[0].causation_id != source.id
                or (failed is prior and source.origin != "kernel")
                or (failed is failure and source is not retry)):
            raise ValueError("missing original kernel Discovery request")
    snapshot = start.payload.get("trigger_payload")
    if (not isinstance(snapshot, dict) or any(snapshot.get(k) != v for k, v in retry.payload.items())
            or set(snapshot) - set(retry.payload) - {"task_id", "parent_task_id"}):
        raise ValueError("legacy Discovery dispatch differs from its request")
    replay = repaired_reader_stage_trigger(state_dir, config, events[:events.index(retry)], inputs, action)
    if (replay.origin != "kernel" or replay.type != retry.type or replay.causation_id != retry.causation_id
            or replay.correlation_id != retry.correlation_id or replay.payload != retry.payload):
        raise ValueError("legacy Discovery differs from the authorized kernel replay")
    return replay


def repaired_reader_stage_trigger(
    state_dir: Path,
    config: ZfConfig,
    events: list[ZfEvent],
    payload: dict[str, Any],
    requested: ZfEvent,
) -> ZfEvent:
    failure_id = str(payload.get("repaired_failure_event_id") or "")
    approval_ref = str(payload.get("approval_ref") or "").strip()
    if not approval_ref or not str(payload.get("reason") or "").strip():
        raise ValueError("reader repair retry requires approval_ref and repair reason")
    failure = next((e for e in events if e.id == failure_id), None)
    from zf.runtime.reader_failure_repair import repaired_failure_kind
    semantic_recovery = payload.get("orchestrator_decision_event_id")
    legacy = None
    if "unsigned_candidate_event_id" in payload:
        retry_id = payload["unsigned_candidate_event_id"]
        if (not isinstance(retry_id, str) or not retry_id or semantic_recovery
                or requested.type != "web.action.requested" or requested.actor != "web"
                or not failure or repaired_failure_kind(state_dir, events, failure) != FAILURE_KIND_INFRA):
            raise ValueError("unsigned Candidate recovery requires an explicit Web infrastructure repair")
        failure, legacy = _unsigned_retry_source(events, failure, unsigned_candidate_id=retry_id)
    elif failure and failure.type == "goal.closure.identity.invalid" and not semantic_recovery:
        failure, legacy = _unsigned_retry_source(events, failure)
    if semantic_recovery:
        from zf.runtime.candidate_verification_recovery import validate_recovery

        validate_recovery(state_dir, config, events, payload)
    elif failure is None or repaired_failure_kind(state_dir, events, failure) != FAILURE_KIND_INFRA:
        raise ValueError("reader repair retry requires an infrastructure failure")
    if failure is None:
        raise ValueError("reader repair failure missing")
    stage, reason = reader_stage_for_failure(config, events, failure)
    if stage is None:
        raise ValueError(reason)
    run_id = _event_run_id(failure)
    entry = build_run_admission_projection(events).runs.get(run_id)
    if entry is None or entry.status != "running":
        raise ValueError("reader repair retry requires a running admitted Run")
    starts = [e for e in events if e.type == "fanout.started"
              and _event_run_id(e) == run_id and e.payload.get("stage_id") == stage.id]
    fanout_id = str(failure.payload.get("fanout_id") or "")
    index = events.index(failure)
    matches = [i for i, start in enumerate(starts) if fanout_id and start.payload.get("fanout_id") == fanout_id]
    if len(matches) != 1 or events.index(starts[matches[0]]) >= index:
        raise ValueError(SUPERSEDED_FANOUT_REASON)
    newer = starts[matches[0] + 1:]
    if legacy:
        if len(newer) != 1 or newer[0].payload.get("trigger_event_id") != legacy.id:
            raise ValueError(SUPERSEDED_FANOUT_REASON)
    elif newer:
        positions = {event.id: i for i, event in enumerate(events)}
        if (stage.trigger != "candidate.ready" or failure.origin != "kernel"
                or _candidate_fanout_is_current(events, run_id, starts[matches[0]], positions) is not True
                or any(_candidate_fanout_is_current(events, run_id, start, positions) is not False
                       for start in newer)):
            raise ValueError(SUPERSEDED_FANOUT_REASON)
    if any(e.payload.get("repaired_failure_event_id") == failure_id
           and e.type == stage.trigger for e in events):
        raise ValueError("reader failure has already been retried")
    if any(e.payload.get("fanout_id") == fanout_id and e.type in {
        "fanout.child.dispatched", "fanout.synth.dispatched", "fanout.aggregate.completed",
    } for e in events[index + 1:]):
        raise ValueError("reader failure has a newer dispatch or aggregate outcome")
    trigger, reason = plan_reader_stage_replan(
        config, events, failure, state_dir=state_dir, authorized_generation=f"repair-{requested.id}",
        generation_source_event_id=failure_id, authorization_event_id=requested.id,
        authorization_ref=approval_ref,
    )
    if trigger is None:
        raise ValueError(f"reader repair retry rejected: {reason}")
    from zf.runtime.plan_requirement_amendment import amendment_binding
    from zf.runtime.reader_replan_feedback import bind_operator_feedback, operator_feedback
    trigger.payload.update(amendment_binding(state_dir, run_id, events=events))
    bind_operator_feedback(trigger, operator_feedback(payload), request_id=requested.id)
    trigger.payload.update(repaired_failure_event_id=failure_id,
                           repair_reason=str(payload["reason"]))
    if semantic_recovery:
        trigger.payload['candidate_verification_recovery_key'] = payload['candidate_verification_recovery_key']
        trigger.payload['orchestrator_decision_event_id'] = semantic_recovery
    if trigger.type == "flow.discovery.requested" and trigger.payload.get("candidate_head_commit"):
        from zf.runtime.goal_candidate_batch import discovery_follows_publication

        by_id = {e.id: e for e in events}
        start = starts[matches[0]]
        original = by_id.get(start.payload.get("trigger_event_id"))
        publication = by_id.get(trigger.payload.get("source_event_id") or "")
        pins = ("candidate_ref", "candidate_head_commit", "task_map_generation", "plan_artifact_package_digest")
        if (not publication or publication.origin != "kernel" or publication.type not in {"test.passed", "verify.passed"}
                or _event_run_id(publication) != run_id or not original or _event_run_id(original) != run_id
                or original.type != trigger.type or original.payload.get("source_event_id") != publication.id
                or start.origin != "kernel" or failure.origin != "kernel"
                or (start.causation_id and start.causation_id != original.id)
                or not events.index(publication) < events.index(original) < events.index(start)
                or any(not publication.payload.get(k) or e.payload.get(k) != publication.payload[k]
                       for k in pins for e in (original, trigger))
                or any(k in failure.payload and failure.payload[k] != publication.payload[k] for k in pins)
                or any(e.type in {"candidate.ready", "task_map.ready", "plan.artifact_package.admitted",
                                  "test.passed", "test.failed", "verify.passed", "verify.failed",
                                  "flow.discovery.completed", "flow.goal.closed"}
                       and _event_run_id(e) == run_id for e in events[events.index(publication) + 1:])):
            raise ValueError("Discovery retry lacks the original successful Candidate Verify publication")
        if not original.origin and not semantic_recovery and requested.type == "web.action.requested" and requested.actor == "web":
            original = _replay_legacy_discovery(state_dir, config, events, by_id, original, start, failure)
        if not discovery_follows_publication(events, by_id, original, trigger.type, publication.id):
            raise ValueError("Discovery retry lacks the original successful Candidate Verify publication")
        trigger.payload["verification_event_id"] = publication.id
        trigger.origin = "kernel"
    if legacy and trigger.type != 'candidate.ready':
        raise ValueError('Candidate closure recovery cannot change stage')
    if trigger.type == 'candidate.ready':
        from zf.runtime.candidate_verification_authority import frozen_candidate_for_payload
        native = frozen_candidate_for_payload(events, run_id, payload=trigger.payload)
        if native is None:
            raise ValueError('Candidate Reader repair requires its exact frozen source')
        # Aggregate failures may omit candidate_event_id. Resolve the exact
        # kernel dispatch instead of relying on a writer's default origin.
        start = starts[matches[0]]
        positions = {e.id: i for i, e in enumerate(events)}
        pins = ('freeze_id', 'candidate_head_commit', 'candidate_ref', 'task_map_generation')
        source = events[positions[start.payload["trigger_event_id"]]] if start.payload.get("trigger_event_id") in positions else None
        direct = source is not None and source.id == native.id
        if not direct:
            # A repeat repair is triggered by the last authorized dispatch, not the native receipt.
            if (not source or source.origin != "kernel" or not source.causation_id
                    or source.payload.get("candidate_snapshot_event_id") != native.id
                    or source.payload.get("operator_authorized") is not True
                    or not source.payload.get("operator_authorization_ref")
                    or source.payload.get("stage_replan_generation") != "repair-" + source.causation_id
                    or failure.payload.get("stage_replan_generation") != source.payload["stage_replan_generation"]
                    or any(not native.payload.get(k) or source.payload.get(k) != native.payload[k]
                           for k in (*pins, "plan_artifact_package_digest"))):
                raise ValueError("Candidate retry does not match its authorized freeze")
        bound = (failure.origin == native.origin == 'kernel'
                and _candidate_fanout_is_current(events, run_id, start, positions) is True
                and all(native.payload.get(k) and trigger.payload.get(k) == native.payload[k] for k in pins)
                and failure.payload.get('candidate_event_id', native.id) == native.id)
        if not direct and not bound:
            raise ValueError("Candidate retry requires a current kernel dispatch")
        if bound:
            trigger.origin = 'kernel'
        if legacy and (not bound or native.id != legacy.payload['candidate_snapshot_event_id']
                       or native.payload.get('plan_artifact_package_digest') != legacy.payload['plan_artifact_package_digest']
                       or any(legacy.payload.get(k) != native.payload.get(k) for k in pins)):
            raise ValueError('Candidate repair requires its current kernel freeze')
        trigger.payload['candidate_snapshot_event_id'] = native.id
        trigger.payload.pop('schema_version', None)
    from zf.runtime.candidate_media_review import KEY, validate_owner_review
    trigger.payload.pop(KEY, None)
    if KEY in payload:
        if trigger.type != 'candidate.ready' or semantic_recovery:
            raise ValueError('Candidate media review requires an operator Candidate Reader recovery')
        trigger.payload[KEY] = validate_owner_review(state_dir, events, requested, payload, failure, native)
    return trigger
