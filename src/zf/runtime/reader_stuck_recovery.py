"""Recover silence against a Reader operation, never its shared task's last lane."""
from typing import Any

from zf.core.events import ZfEvent
from zf.runtime.workflow_operation import reduce_workflow_operations
from zf.runtime.reader_respawn_continuation import reader_dispatch_call_identity


def reader_stuck_dispatch(runtime: Any, role: Any) -> ZfEvent | None:
    if role.role_kind != 'reader':
        return None
    child = runtime._active_fanout_child_for_instance(role.instance_id)
    if not child or not child.get('operation_id'):
        return None
    return _bound_dispatch(runtime.event_log.read_all(), child)


def _bound_dispatch(events: list[ZfEvent], child: dict[str, Any]) -> ZfEvent | None:
    dispatch = next((e for e in reversed(events) if e.id == child.get('event_id')), None)
    if (dispatch is None or dispatch.origin != 'kernel' or dispatch.actor != 'zf-cli'
            or dispatch.type not in {'fanout.child.dispatched','fanout.synth.dispatched'}
            or any(dispatch.payload.get(k) != child.get(k)
                   for k in ('operation_id','run_id','role_instance'))
            or (child.get('request_hash') and child['request_hash']
                != reader_dispatch_call_identity(dispatch.payload).get('request_hash'))):
        return None
    return dispatch


def reader_stuck_block_reason(runtime: Any, role: Any) -> str:
    """Recheck under the existing respawn lease before touching the provider."""
    dispatch = reader_stuck_dispatch(runtime, role)
    if dispatch is None:
        return 'reader dispatch no longer owned'
    return _operation_block_reason(runtime, role, dispatch, runtime.event_log.read_all())


def live_reader_dispatch(runtime: Any, role: Any, child: dict[str, Any]) -> ZfEvent | None:
    """Check the dispatched call and its live operation against one event snapshot."""
    events = runtime.event_log.read_all()
    dispatch = _bound_dispatch(events, child)
    if dispatch is None or _operation_block_reason(runtime, role, dispatch, events):
        return None
    return dispatch


def _operation_block_reason(
    runtime: Any, role: Any, dispatch: ZfEvent, events: list[ZfEvent],
) -> str:
    from zf.runtime.run_admission import run_dispatch_block_reason

    p = dispatch.payload
    identity = reader_dispatch_call_identity(p)
    manifest = runtime._fanout_manifest(str(p.get('fanout_id') or ''))
    terminal = {'completed', 'failed', 'timed_out', 'cancelled'}
    if (not manifest or manifest.get('status') in terminal
            or (manifest.get('aggregate') or {}).get('status') in terminal):
        return 'reader fanout is missing or terminal'
    operation = reduce_workflow_operations(events).get(p.get('operation_id'), {})
    if (operation.get('status') != 'running'
            or operation.get('operation_type') not in {'fanout_reader_child','fanout_synth'}
            or operation.get('role_instance') != role.instance_id
            or operation.get('request_hash') != identity.get('request_hash')
            or operation.get('active_attempt_id') != identity.get('attempt_id')
            or operation.get('workflow_run_id') != p.get('workflow_run_id')
            or runtime._fanout_dispatch_has_authoritative_result(events, dispatch)):
        return 'reader operation binding changed or already settled'
    return run_dispatch_block_reason(runtime, event=dispatch,
                                     run_id=str(operation['workflow_run_id']))
