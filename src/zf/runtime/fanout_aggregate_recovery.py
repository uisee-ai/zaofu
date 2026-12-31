"""Resume admitted aggregate rebuilds left pending by reversible Run blocking."""
from zf.core.events.model import ZfEvent
from zf.runtime.pause_lifecycle import is_dispatch_paused
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.run_scope import resolve_run_for_event


def candidate_binding_current(runtime, events, source, run):
    payload = source.payload
    if source.type == 'discriminator.failed':
        payload = payload.get('blocked_event_payload') or {}
    if not payload.get('candidate_head_commit'):
        return True  # Generic aggregates without a Candidate retain their normal fences.
    from zf.runtime.candidate_verification_authority import frozen_candidate_for_payload
    from zf.runtime.candidate_continuation import _git_commit

    current = frozen_candidate_for_payload(events, run, payload={})
    native = current is not None
    if native:
        position = next((index for index, event in enumerate(events) if event.id == source.id), None)
        if position is None:
            return False
        starts = [(index, event) for index, event in enumerate(events[:position + 1])
            if event.type == 'fanout.started' and event.origin == 'kernel'
            and event.payload.get('fanout_id') == payload.get('fanout_id')]
        boundary, start = starts[-1] if starts else (position, source)
        trigger = start.payload.get('trigger_payload') or payload
        bound = frozen_candidate_for_payload(events[:boundary + 1], run,
            payload=trigger, authority_events=events)
        if bound is None or bound.id != current.id:
            return False
        if trigger.get('source_event_id'):
            evidence = next(((index, event) for index, event in enumerate(events[:boundary])
                if event.id == trigger['source_event_id']), None)
            if evidence is None:
                return False
            evidence_index, evidence_event = evidence
            if evidence_event.origin != 'kernel' or resolve_run_for_event(events, evidence_event) != run:
                return False
            evidence_bound = frozen_candidate_for_payload(events[:evidence_index + 1], run,
                payload=evidence_event.payload, authority_events=events)
            if evidence_bound is None or evidence_bound.id != current.id:
                return False
    if current is None:
        current = next((event for event in reversed(events) if event.type == 'candidate.ready'
            and event.origin in {'', 'kernel'} and event.actor in {'zf-cli', 'orchestrator'}
            and (event.payload.get('workflow_run_id') or event.correlation_id) == run), None)
    if current is None:
        return False
    manifest = runtime._fanout_manifest(payload['fanout_id']) if payload.get('fanout_id') else {}
    trigger = manifest.get('trigger_payload') or {}
    if trigger.get('handoff_kind') == 'partial_task_continuation':
        return bool(trigger.get('candidate_event_id') == current.id
            and payload['candidate_head_commit'] == trigger.get('continuation_commit')
            and payload.get('candidate_ref') == trigger.get('continuation_ref')
            and _git_commit(runtime.project_root, trigger.get('continuation_ref', ''))
                == trigger['continuation_commit'])
    keys = ('candidate_head_commit', 'candidate_ref')
    if native:
        keys += ('task_map_generation', 'plan_artifact_package_ref', 'plan_artifact_package_digest')
    for key in keys:
        if payload.get(key) and payload[key] != current.payload.get(key):
            return False
    return _git_commit(runtime.project_root, current.payload.get('candidate_ref', '')) == payload['candidate_head_commit']


def reconcile_pending_aggregate_rebuilds(runtime, *, events: list[ZfEvent] | None = None) -> None:
    if events is None:
        events = runtime.event_log.read_all()
    if is_dispatch_paused(runtime.state_dir, events=events):
        return
    cancelled = {event.payload.get('fanout_id') for event in events
        if event.type == 'fanout.cancelled' and event.origin in {'', 'kernel'}}
    aggregates = {(event.payload.get('fanout_id'), event.payload.get('rebuild_of')): event
        for event in events if event.type == 'fanout.aggregate.completed' and event.origin == 'kernel'}
    by_id = {event.id: event for event in events}
    projection = build_run_admission_projection(events)
    for event in events:
        if event.type != 'fanout.aggregate.rebuild.requested' or event.origin != 'kernel':
            continue
        scope = (event.payload.get('fanout_id'), event.payload.get('source_event_id'))
        if not all(scope) or scope[0] in cancelled:
            continue
        run = resolve_run_for_event(events, event)
        entry = projection.runs.get(run)
        source = by_id.get(scope[1])
        if entry is None or entry.status != 'running' or source is None:
            continue
        if runtime._fanout_identity_stale_reason(scope[0])[0]:
            continue
        if not candidate_binding_current(runtime, events, source, run):
            continue
        aggregate = aggregates.get(scope)
        if aggregate is not None:
            if aggregate.payload.get('rebuild_publication_ref'):
                from zf.runtime.reader_aggregate_publication import publish_prepared

                publish_prepared(runtime, aggregate)
            # Legacy completed aggregates without an exact publication body
            # are not reconstructed by guessing semantic payload fields.
            continue
        # Reuse the original reducer's source/manifest and terminal-child gates.
        runtime._rebuild_reader_fanout_aggregate(event)


def direct_closure_source(events, invalid, source) -> bool:
    """Only retry the closure bridge of the current, uniquely admitted Reader batch."""
    if (not invalid or invalid.origin != "kernel" or invalid.type != "goal.closure.identity.invalid"
            or not source or source.origin != "kernel" or source.type not in {"test.passed", "verify.passed"}
            or invalid.causation_id != source.id or invalid.payload.get("source_event_id") != source.id
            or invalid.payload.get("source_event_type") != source.type
            or not invalid.payload.get("judge_batch_admissions")):
        return False
    from zf.runtime.goal_judge_admissions import current_judge_admissions

    p = source.payload
    run = p.get("workflow_run_id")
    if (not run or not p.get("candidate_ref") or not p.get("fanout_id") or p.get("flow_kind") not in {"prd", "issue"}
            or any(not p.get(k) or p[k] != invalid.payload.get(k) for k in (
                "workflow_run_id", "task_map_generation",
                "candidate_head_commit", "plan_artifact_package_digest"))
            or any(e.origin == "kernel" and e.type in {"flow.goal.closed", "flow.discovery.requested"}
                   and (e.causation_id == source.id or e.payload.get("source_event_id") == source.id)
                   for e in events)):
        return False
    try:
        batch = current_judge_admissions(events, source, run=run, candidate_ref=p["candidate_ref"],
                                         target=p["candidate_head_commit"], generation=p["task_map_generation"])
    except (KeyError, TypeError, ValueError):
        return False
    return bool(batch and batch == invalid.payload["judge_batch_admissions"]
                and batch["publication"] == source.id and batch["readers"] and not batch["discovery"])


def replay_current_aggregate(runtime, events, event, source, manifest) -> None:
    """Consume a checked manifest only while the original Candidate is current."""
    payload = event.payload
    fanout_id = payload["fanout_id"]
    source_event_id = source.id

    if any(item.type == "fanout.cancelled" and item.origin in {"", "kernel"}
           and item.payload.get("fanout_id") == fanout_id for item in events):
        return
    stale_reason, _superseded_by = runtime._fanout_identity_stale_reason(fanout_id)
    if stale_reason or not candidate_binding_current(runtime, events, source, resolve_run_for_event(events, event)):
        return
    if source.type in {"test.passed", "verify.passed"}:
        # Never duplicate the successful publication. Recheck eligibility
        # at consumption and replay just the downstream closure bridge.
        invalid = next((e for e in events if e.id == payload.get("identity_invalid_event_id")), None)
        if (event.origin == "kernel" and payload.get("rebuild_scope") == "verified_flow_closure"
                and direct_closure_source(events, invalid, source)):
            runtime._bridge_verify_passed_to_flow_discovery(source)
        return
    existing = next((item for item in events if item.type == "fanout.aggregate.completed"
        and item.payload.get("fanout_id") == fanout_id
        and item.payload.get("rebuild_of") == source_event_id), None)
    if existing is not None:
        if existing.payload.get("rebuild_publication_ref"):
            from zf.runtime.reader_aggregate_publication import publish_prepared

            publish_prepared(runtime, existing, events)
        return
    children = [
        child
        for child in manifest.get("children", []) or []
        if isinstance(child, dict)
    ]
    if not children or not all(
        str(child.get("status") or "") in {"completed", "failed"}
        for child in children
    ):
        return
    runtime._evaluate_reader_fanout(
        fanout_id,
        rebuild_request=event,
    )
