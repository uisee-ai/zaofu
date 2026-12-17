"""Managed interactive terminal responsibility lasts until its native process stops."""

from functools import wraps
import threading
import time

from zf.integrations.controller.binding import ManagedDenied, project_binding
from zf.integrations.controller.execution import Execution
from zf.integrations.controller.native import delta, observed_snapshot


def managed_terminal(function):
    @wraps(function)
    def invoke(service, *args, **kwargs):
        binding = project_binding(service.project_root)
        if binding is None:
            return function(service, *args, **kwargs)
        from zf.core.state.locks import locked_path
        from zf.integrations.controller.model_catalog import ModelAccessError, controller_error
        from zf.web.terminal_backend import TerminalRuntimeError
        import httpx2

        try:
            with locked_path(service.state_dir / 'managed-terminal-create', timeout_seconds=30):
                return create(service, binding, args, kwargs)
        except ModelAccessError as exc:
            raise TerminalRuntimeError(exc.code, str(exc), status_code=exc.status) from exc
        except ManagedDenied as exc:
            raise TerminalRuntimeError('terminal_access_denied', str(exc), status_code=403) from exc
        except httpx2.HTTPError as exc:
            error = controller_error(exc)
            raise TerminalRuntimeError(error.code, str(error), status_code=error.status) from exc

    def create(service, binding, args, kwargs):
        from zf.integrations.controller.model_catalog import ModelAccessError, resolve

        client = kwargs['provider']
        policy = binding[0].cpa_model_policy
        strict = policy is not None and client in policy.defaults
        requested = kwargs.get('model')
        if requested and not strict:
            raise ModelAccessError('model_policy_not_configured', 422)
        records = service.registry.read()['sessions']
        active = next((row for row in records if row.get('slot') == kwargs['slot'] and row.get('state') == 'active'), None)
        if active:
            if active['provider'] != client or (requested and requested != active.get('model')):
                raise ModelAccessError('terminal_slot_conflict', 409)
            from zf.integrations.controller.ledger import Ledger
            held = [row for row in Ledger(binding[0].state_dir).rows('execution')
                    if row['status'] == 'running' and row['body'].get('session_id') == active['session_id']]
            if held and held[0]['body'].get('cpa_access_path') == 'direct':
                from zf.integrations.controller.workspace_transport import WorkspaceTransport
                body = held[0]['body']
                with WorkspaceTransport(binding[0], binding[1]) as transport:
                    renewed = transport.request('POST', '/internal/v1/me/execution-leases/' + body['lease']['id'], {
                        'action': 'renew', 'policy_version': body['policy_version'], 'seconds': binding[0].lease_seconds})
                if renewed.get('status') != 'held' or renewed.get('execution_id') != body['operation_id']:
                    raise ManagedDenied('existing terminal has no current execution lease')
            elif not held or held[0]['body']['budget']['expires_at'] <= time.time():
                raise ManagedDenied('existing terminal has no current managed grant')
            return function(service, *args, **kwargs)
        holder = {}
        def cancel():
            if holder.get('record'):
                service.stop_session(holder['record'].session_id)
        model = resolve(binding, client, requested) if strict else ''
        execution = Execution(binding, operation_id='', provider=client, model=model, source='terminal').begin(cancel)
        if strict:
            kwargs.update(model=model, model_grant=execution.grant_id, direct_cpa=policy.direct)
        try:
            record = function(service, *args, **kwargs)
            holder['record'] = record
            execution.session_id = record.session_id
            execution.body['session_id'] = record.session_id
            execution.body['native_session_id'] = record.provider_session_id
            execution.ledger.put(execution.id, 'running', execution.body)
            if execution.revoked:
                cancel()
            threading.Thread(target=observe, args=(service, record, execution), daemon=True,
                             name='ControllerTerminalReceipt-' + execution.id).start()
            return record
        except BaseException:
            cancel()
            execution.finish({}, status='unknown')
            raise
    return invoke


def observe(service, record, execution):
    while True:
        current = service.get_session(record.session_id)
        counters = service.usage.snapshot(current)
        if (execution.grant_id and counters.get('total_tokens') is not None
                and counters['total_tokens'] >= execution.config.request_tokens):
            current = service.stop_session(record.session_id)
        if current.state != 'active':
            from zf.runtime.codex_turn_boundary import completed_session
            native = observed_snapshot(service.usage, current.provider, current.provider_session_id, service.project_root)
            final = native if native.get('status') == 'observed' else counters
            execution.finish(delta({}, final, fresh=True), status=current.state,
                native_session=current.provider_session_id, accounting_mode=final.get('accounting_mode', 'unknown'),
                fresh_input=True, subscription_windows=native.get('subscription_windows'), usage_complete=current.provider == 'codex'
                and completed_session(native, session_id=current.provider_session_id))
            return
        time.sleep(1)
