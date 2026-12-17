"""Reconcile a timed-out Goal rebuild only against its original Goal and target lineage."""
from collections.abc import Sequence

from zf.core.events import ZfEvent


def late_goal_rebuild_closure(events: Sequence[ZfEvent], index: int, timeout: ZfEvent) -> ZfEvent | None:
    pending = events[index]
    action = pending.payload
    if (action.get('action') != 'fanout-aggregate-rebuild'
            or action.get('failure_class') != 'goal_closure_identity_invalid'
            or 'flow.goal.closed' not in (action.get('expected_event_types') or ())
            or timeout.payload.get('effect_pending_event_id') != pending.id
            or timeout.causation_id != pending.id
            or timeout.payload.get('source_event_id') != action.get('source_event_id')):
        return None
    failure = next((row for row in events[:index] if row.id == action.get('source_event_id')
                    and row.type == 'goal.closure.identity.invalid' and row.origin == 'kernel'), None)
    if failure is None:
        return None
    original = failure.payload
    run, generation = action.get('workflow_run_id'), action.get('task_map_generation')
    if not run or not generation or (run, generation) != (
            original.get('workflow_run_id'), original.get('task_map_generation')):
        return None
    source_commit = original.get('candidate_head_commit')
    if not source_commit or not original.get('goal_id') or not original.get('plan_artifact_package_digest'):
        return None
    # A cherry-picked Task SHA differs from the frozen candidate head. Match the
    # original integration receipt in the native freeze before accepting that head.
    integrations = {}
    targets = {source_commit}
    for position, event in enumerate(events):
        body = event.payload
        if event.origin != 'kernel' or (body.get('workflow_run_id'), body.get('task_map_generation')) != (run, generation):
            continue
        if (event.type == 'integration.queue.integrated' and body.get('status') == 'integrated'
                and body.get('task_commit') == source_commit and body.get('task_id')):
            ref = body.get('receipt_ref')
            if (isinstance(ref, dict) and ref.get('kind') == 'task_integration_receipt' and ref.get('ref')
                    and ref.get('sha256') and ref['sha256'] == body.get('receipt_digest')):
                integrations[ref['sha256']] = (ref, body['task_id'])
        elif (event.type == 'candidate.ready' and body.get('status') == 'frozen'
                and not body.get('repaired_failure_event_id') and body.get('candidate_head_commit')
                and body.get('plan_artifact_package_digest') == original['plan_artifact_package_digest']):
            for ref in body.get('task_integration_receipt_refs') or ():
                member = integrations.get(ref.get('sha256')) if isinstance(ref, dict) else None
                if member and member[0] == ref and member[1] in (body.get('completed_task_ids') or ()):
                    targets.add(body['candidate_head_commit'])
                    break
        elif (position > index and event.type == 'flow.goal.closed' and body.get('goal_id') == original['goal_id']
                and body.get('plan_artifact_package_digest') == original['plan_artifact_package_digest']
                and body.get('candidate_head_commit') in targets):
            return event
    return None


def is_parity_rebuild(events: Sequence[ZfEvent], index: int) -> bool:
    """Legacy parity actions named flow.goal.closed, so also check the source failure."""
    action = events[index].payload
    if "module.parity.closed" in (action.get("expected_event_types") or ()):
        return True
    if action.get("failure_class") != "goal_closure_identity_invalid":
        return False
    source_id = action.get("source_event_id")
    return any(
        row.id == source_id and row.type == "goal.closure.identity.invalid"
        and row.origin == "kernel" and row.payload.get("source_event_type") == "module.parity.scan.completed"
        for row in events[:index]
    )


def parity_rebuild_closure(
    events: Sequence[ZfEvent], index: int, previous: ZfEvent | None,
) -> ZfEvent | None:
    """Recognize only a kernel closure descended from this failed Refactor scan."""
    pending = events[index]
    action = pending.payload
    if (pending.origin != "kernel" or action.get("action") != "fanout-aggregate-rebuild"
            or action.get("failure_class") != "goal_closure_identity_invalid"):
        return None
    original = next((e for e in events[:index] if e.id == action.get("source_event_id")), None)
    if (not original or original.origin != "kernel" or original.type != "goal.closure.identity.invalid"
            or original.payload.get("source_event_type") != "module.parity.scan.completed"
            or original.causation_id != original.payload.get("source_event_id")):
        return None
    scope = ("workflow_run_id", "task_map_generation", "candidate_head_commit", "plan_artifact_package_digest")
    identity = original.payload
    if (not identity.get("goal_id") or not all(identity.get(k) for k in scope)
            or any(action.get(k) != identity[k] for k in scope[:2])):
        return None
    def matches(row: ZfEvent) -> bool:
        return row.origin == "kernel" and all(row.payload.get(k) == identity[k] for k in scope)

    scan = next((e for e in events[:events.index(original)] if e.id == original.causation_id), None)
    if not scan or not matches(scan) or scan.type != "module.parity.scan.completed" or not scan.payload.get("fanout_id"):
        return None
    observed = None
    if previous:
        body = previous.payload
        if (previous.origin != "kernel" or previous.type != "run.manager.action.effect.failed"
                or body.get("source_event_id") != original.id or body.get("effect_pending_event_id") != pending.id
                or body.get("request_id") != action.get("request_id")):
            return None
        if body.get("reason") == "recovery failed to make progress":
            observed = next((e for e in events[index + 1:events.index(previous)] if e.id == previous.causation_id), None)
            if (not observed or not matches(observed) or observed.type != "goal.closure.identity.invalid"
                    or body.get("observed_event_id") != observed.id or body.get("observed_event_type") != observed.type
                    or observed.payload.get("goal_id") != identity["goal_id"]
                    or observed.causation_id != observed.payload.get("source_event_id")):
                return None
        elif (body.get("reason") != "recovery effect timed out" or body.get("observed_event_id")
              or previous.causation_id != pending.id):
            return None
    # Legacy pending effects expected flow.goal.closed even for parity. Follow the
    # actual rebuild links and require a new closure after the failed observation.
    anchored = observed is None
    parent = scan
    for row in events[index + 1:]:
        if row is observed:
            if parent is scan or observed.causation_id != parent.id:
                return None
            anchored = True
        if not matches(row):
            continue
        if (row.type == scan.type and row.payload.get("rebuild_of") == parent.id
                and row.payload.get("fanout_id") == scan.payload["fanout_id"]
                and row.payload.get("status") == "completed"):
            parent = row
        elif (anchored and parent is not scan and row.type == "module.parity.closed"
              and row.causation_id == parent.id == row.payload.get("source_event_id")
              and row.payload.get("closure_identity") and row.payload.get("goal_id") == identity["goal_id"]
              and (not previous or events.index(previous) < events.index(parent))):
            return row
    return None
