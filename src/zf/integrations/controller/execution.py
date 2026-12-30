"""Managed provider-call admission. Shared rights live in Controller, facts in EventLog."""

from functools import wraps
import hashlib
import json
import os
import threading
import time
import uuid

from zf.integrations.controller.binding import ManagedDenied, project_binding
from zf.integrations.controller.collector import Collector
from zf.integrations.controller.ledger import Ledger
from zf.integrations.controller.workspace_transport import WorkspaceTransport


def current_policy(config, credentials, transport, project_id):
    from zf.integrations.controller.installation import Installation, private_read

    saved = json.loads(private_read(Installation(config).path / 'policy.json'))
    result = transport.request('GET', '/internal/v1/me/control')
    policy = result.get('policy', {})
    if (result.get('protocol') != 'zfc.control.v1'
            or result.get('deployment_id') != credentials['deployment_id']
            or result.get('generation') != credentials['generation']
            or policy.get('workspace_id') != config.workspace_id
            or policy.get('version') != saved.get('version')
            or policy.get('applied_version') != policy.get('version')
            or policy.get('applied_deployment') != credentials['deployment_id']
            or policy.get('limits', {}).get('management') != 'managed'
            or not {'budget', 'commands'}.issubset(policy.get('capabilities', []))
            or project_id not in policy.get('projects', [])
            or (config.hosting == 'external' and project_id not in config.projects)):
        raise ManagedDenied('current managed policy is not applied to this Project')
    if (Installation(config).path / 'draining.json').exists():
        raise ManagedDenied('installation is draining; new execution is closed')
    return policy


def check_project(root):
    binding = project_binding(root)
    if binding is not None:
        config, credentials, context = binding
        Collector(context.state_dir, context.config).outbox.admit()
        with WorkspaceTransport(config, credentials) as transport:
            project_id = context.config.observability.controller.project_id
            policy = current_policy(config, credentials, transport, project_id)
            result = transport.request('POST', '/internal/v1/me/execution-readiness', {
                'project_id': project_id, 'policy_version': policy['version'], 'mode': config.effective_mode,
                'price_version': config.price_version, 'tokens': config.request_tokens, 'money': config.request_money})
            if (result.get('protocol') != 'zfc.control.v1' or result.get('executable') is not True
                    or result.get('deployment_id') != credentials['deployment_id']
                    or result.get('generation') != credentials['generation']
                    or result.get('project_id') != project_id or result.get('policy_version') != policy['version']):
                raise ManagedDenied('current execution entitlement could not be proven')
    return binding


def stream_turn(call, *, root, context, role, session_id, cancel):
    binding = project_binding(root)
    if binding is None:
        return call()
    from zf.integrations.controller.cpa_client import STREAM_MODEL_GRANT
    from zf.integrations.controller.model_catalog import resolve

    strict = binding[0].cpa_model_policy and 'claude-code' in binding[0].cpa_model_policy.defaults
    model = getattr(role, 'model', '')
    if strict:
        model = resolve(binding, 'claude-code', '' if model == 'placeholder' else model)
    execution = Execution(binding, operation_id=context.operation_id or context.run_id or '',
                          provider='claude-code', model=model, session_id=session_id, source='workflow').begin(cancel)
    token = STREAM_MODEL_GRANT.set((model, execution.grant_id)) if strict else None
    result = None
    try:
        result = call()
        return result
    finally:
        if token is not None:
            STREAM_MODEL_GRANT.reset(token)
        messages = result[0] if result else []
        usage = next((getattr(message, 'usage') for message in reversed(messages)
                      if isinstance(getattr(message, 'usage', None), dict)), {})
        execution.finish(usage, status=result[1].value if result else 'unknown', native_session=session_id)


class Execution:
    def __init__(self, binding, *, operation_id, provider, model, session_id='', source='helper'):
        self.config, self.credentials, self.context = binding
        self.id = 'zfc-' + uuid.uuid4().hex
        self.operation_id = operation_id
        self.provider, self.model = provider, model or 'unknown'
        self.mode = self.config.mode_for(provider)
        self.billing_provider = provider
        if self.config.cpa_model_policy and self.mode == 'managed_cpa':
            from zf.core.config.backend_identity import catalog_backend_id
            self.billing_provider = {'claude': 'anthropic', 'codex': 'openai'}.get(catalog_backend_id(provider), provider)
        self.session_id, self.source = session_id, source
        self.ledger = Ledger(self.config.state_dir)
        self.collector = Collector(self.context.state_dir, self.context.config)
        self.stop = threading.Event()
        self.thread = None
        self.revoked = False
        self.body = {'operation_id': self.id, 'parent_operation_id': operation_id,
                     'project_id': self.collector.cloud.project_id, 'provider': provider,
                     'model': self.model, 'mode': self.mode, 'session_id': session_id, 'source': source,
                     'deployment_id': self.credentials['deployment_id'], 'generation': self.credentials['generation'],
                     'owner': process_identity(os.getpid())}

        from zf.integrations.controller.access import turn_subject, usage_initiator

        # A MainBot turn is scoped to one operation even inside a live Gateway request.
        actor = turn_subject.get()
        if actor is None:
            initiator = usage_initiator(self.config.workspace_id, self.credentials)
        else:
            initiator = actor[1] if actor[0] == self.operation_id else None
        if initiator:
            self.body['initiator_id'] = initiator
        if self.config.cpa_model_policy and self.config.cpa_model_policy.direct and self.mode == 'managed_cpa':
            self.body['cpa_access_path'] = 'direct'

    @property
    def grant_id(self):
        return self.body.get('budget', {}).get('id', '')

    def begin(self, cancel):
        try:
            from zf.core.state.locks import locked_path
            from zf.integrations.controller.installation import Installation
            from zf.integrations.controller.runtime_settings import applied
            with locked_path(Installation(self.config).path / 'admission', timeout_seconds=15):
                current = applied(self.config)
                if any(getattr(current, key) != getattr(self.config, key) for key in
                        ('effective_mode', 'provider_modes', 'mode_epoch', 'request_tokens', 'request_money', 'price_version', 'request_seconds')):
                    raise ManagedDenied('runtime model access changed; retry admission')
                return self._begin(cancel)
        except Exception:
            row = self.ledger.get(self.id)
            if row and 'started_at' not in self.body:
                self.body['result'] = 'not_started'
                self.ledger.put(self.id, row['status'], self.body)
            raise

    def _begin(self, cancel):
        self.check_fences()
        self.collector.outbox.admit()
        self.ledger.admit_execution(self.id, self.body)
        try:
            self.collector.outbox.reserve_capacity(self.id)
        except Exception:
            self.ledger.put(self.id, 'not_started', self.body)
            raise
        with WorkspaceTransport(self.config, self.credentials) as transport:
            policy = current_policy(self.config, self.credentials, transport, self.body['project_id'])
            self.body['policy_version'] = policy['version']
            self.body['lease_request'] = {
                'request_id': self.id, 'execution_id': self.id,
                'kind': 'agent', 'project_id': self.body['project_id'], 'policy_version': policy['version'],
                'seconds': self.config.lease_seconds}
            self.ledger.put(self.id, 'preparing', self.body)
            lease = transport.request('POST', '/internal/v1/me/execution-leases', self.body['lease_request'])
            if not lease.get('executable') or lease.get('execution_id') != self.id:
                raise ManagedDenied('execution lease is not executable')
            self.body['lease'] = lease
            self.ledger.put(self.id, 'preparing', self.body)
            if self.body.get('cpa_access_path') != 'direct':
                self._reserve_budget(transport)
            self.body['started_at'] = time.time()
            self.ledger.put(self.id, 'running', self.body)
        self.lifecycle('started')
        self.thread = threading.Thread(target=self.watch, args=(cancel,), daemon=True,
                                       name='ControllerLease-' + self.id)
        self.thread.start()
        return self

    def _reserve_budget(self, transport):
        try:
            self.body['budget_request'] = {
                'protocol': 'zfc.control.v1', 'request_id': self.id, 'operation_id': self.id,
                'project_id': self.body['project_id'], 'mode': self.mode,
                'provider': self.billing_provider, 'model': self.model, 'policy_version': self.body['policy_version'],
                'max_tokens': self.config.request_tokens, 'max_money': self.config.request_money,
                'price_version': self.config.price_version, 'expires_in': self.config.request_seconds}
            policy = self.config.cpa_model_policy
            if policy and self.mode == 'managed_cpa':
                self.body['budget_request']['model_policy_digest'] = policy.digest
            if key := self.body.get('agent_command_id'):
                self.body['budget_request']['agent_command_id'] = key
            self.ledger.put(self.id, 'preparing', self.body)
            budget = transport.request('POST', '/internal/v1/me/budgets/reservations', self.body['budget_request'])
            if not budget.get('executable') or budget.get('input', {}).get('operation_id') != self.id:
                raise ManagedDenied('budget reservation is not executable')
        except Exception as exc:
            # No provider has started, so freeing the execution slot is provable. A lost
            # reservation response remains an unknown financial liability on Controller.
            self.body['result'] = 'not_started'
            denied = getattr(getattr(exc, 'response', None), 'status_code', 0) in {400, 401, 403, 409, 422}
            self.ledger.put(self.id, 'not_started' if denied else 'preparing', self.body)
            if denied:
                self.collector.outbox.release_capacity(self.id)
            self.release(transport)
            raise
        self.body['budget'] = budget

    def watch(self, cancel):
        # Budget liability cannot be extended without a new reservation. Stop at its expiry;
        # execution lease renewal never turns an expired budget into an executable grant.
        budget_deadline = float('inf')
        if self.grant_id:
            budget_deadline = time.monotonic() + min(self.config.request_seconds, self.body['budget']['expires_at'] - time.time())
        deadline = min(time.monotonic() + min(self.config.lease_seconds, self.body['lease']['expires_at'] - time.time()), budget_deadline)
        while not self.stop.wait(min(5, max(0.05, deadline - time.monotonic()))):
            if time.monotonic() >= deadline:
                self.revoked = True
                cancel()
                return
            try:
                self.check_fences()
                with WorkspaceTransport(self.config, self.credentials) as transport:
                    current_policy(self.config, self.credentials, transport, self.body['project_id'])
                    updated = transport.request('POST', '/internal/v1/me/execution-leases/' + self.body['lease']['id'], {
                        'action': 'renew', 'policy_version': self.body['policy_version'],
                        'seconds': self.config.lease_seconds})
                    if updated.get('status') != 'held' or updated.get('execution_id') != self.id:
                        raise ManagedDenied('execution lease revoked')
                    deadline = min(time.monotonic() + min(self.config.lease_seconds, updated['expires_at'] - time.time()), budget_deadline)
            except Exception as exc:
                status = getattr(getattr(exc, 'response', None), 'status_code', None)
                if isinstance(exc, ManagedDenied) or status in {401, 403, 409}:
                    self.revoked = True
                    cancel()
                    return
                # Transport failure does not extend either signed-in-time server grant.

    def check_fences(self):
        project = self.ledger.get('project:' + self.body['project_id'])
        if project and project['status'] in {'draining', 'unloaded'}:
            raise ManagedDenied('Project is unloaded or draining')
        for row in self.ledger.rows('fence'):
            target = row['body']
            if (row['status'] == 'closed' and target['project_id'] == self.body['project_id']
                    and (not target.get('execution_id') or target['execution_id'] == self.id)
                    and ((target.get('session_id') and target['session_id'] == self.session_id)
                         or (target.get('operation_id') and target['operation_id'] in {self.id, self.operation_id}))):
                raise ManagedDenied('Session or Operation admission is closed')

    def finish(self, usage, *, status, native_session='', accounting_mode='unknown', fresh_input=False, provider_error=None,
               usage_complete=True, subscription_windows=None):
        from zf.core.events import EventWriter
        from zf.core.events.factory import event_log_from_project

        self.stop.set()
        if self.thread:
            self.thread.join(timeout=12)
        payload = {'operation_id': self.id, 'run_id': self.operation_id or None,
                   'session_id': self.session_id or native_session or None,
                   'provider_session_id': native_session or None,
                   'backend': self.provider, 'provider': self.billing_provider, 'model': self.model,
                   'usage': usage or {}, 'usage_sample_id': self.id, 'usage_scope': 'exclusive',
                   'usage_completeness': 'complete' if usage_complete else 'partial',
                   'accounting_mode': accounting_mode}
        if self.body.get('initiator_id') and not self.body.get('agent_command_id'):
            payload['initiator_id'] = self.body['initiator_id']
        if self.grant_id:
            payload['budget_reservation_id'] = self.grant_id
        if (self.body.get('cpa_access_path') == 'direct' and self.config.cpa_request_namespace
                and self.body.get('review_request_id') and self.body.get('agent_command_id')):
            payload.update(source_request_id=self.body['review_request_id'],
                           request_namespace=self.config.cpa_request_namespace)
        elif self.body.get('budget', {}).get('guard_source'):
            from zf.integrations.controller.model_receipts import request_proofs
            self.body['guard_proofs'] = request_proofs(self.body['budget']['id'])
        elif self.grant_id and self.config.cpa_model_policy and self.mode == 'managed_cpa' and self.config.cpa_request_namespace:
            from zf.integrations.controller.model_receipts import single_request
            request_id = single_request(self.body['budget']['id'])
            if request_id:
                payload.update(source_request_id=request_id, request_namespace=self.config.cpa_request_namespace)
        if fresh_input:
            payload['input_semantics'] = 'fresh_plus_cache'
        payload['price_version'] = self.config.price_version
        from zf.integrations.controller.pricing import cost_fields
        payload.update(cost_fields(self.context, self.config, self.provider, self.model, usage, accounting_mode, fresh_input))
        self.body.update(result=status, receipt=payload, finished_at=time.time(), native_session_id=native_session,
                         record_id=hashlib.sha256(
            (self.body['project_id'] + ':' + self.id).encode()).hexdigest())
        from zf.integrations.controller.health import capture
        capture(self.config.state_dir, self.credentials['deployment_id'], self.body['project_id'],
                self.mode, self.provider, status=status, error=provider_error,
                observed_at=self.body['finished_at'], sample_id=self.id)
        for window in (subscription_windows or {}).values():
            capture(self.config.state_dir, self.credentials['deployment_id'], self.body['project_id'],
                    self.mode, self.provider, status='unknown', native_session=native_session,
                    observed_at=window['observed_at'], sample_id=str(window['observed_at']), window=window)
        # Save receipt before EventLog append so recovery can finish a crash in between.
        self.ledger.put(self.id, 'receipt_pending', self.body)
        log = event_log_from_project(self.context.state_dir, config=self.context.config)
        try:
            EventWriter(log).emit('controller.usage.receipt', actor='controller-connector', payload=payload)
        finally:
            log.close()
        self.lifecycle('finished', status=status, native_session=native_session)
        self.collector.outbox.release_capacity(self.id)
        self.ledger.put(self.id, 'settlement_pending', self.body)
        try:
            with WorkspaceTransport(self.config, self.credentials) as transport:
                self.release(transport)
        except Exception:
            pass  # Durable obligation, never report a remote release that was not acknowledged.

    def lifecycle(self, phase, *, status='', native_session=''):
        from zf.core.events import EventWriter
        from zf.core.events.factory import event_log_from_project
        log = event_log_from_project(self.context.state_dir, config=self.context.config)
        try:
            EventWriter(log).emit('controller.execution.' + phase, actor='controller-connector', payload={
                'operation_id': self.id, 'run_id': self.operation_id or None,
                'thread_id': self.session_id or native_session or None, 'provider_session_id': native_session or None,
                'backend': self.provider, 'model': self.model, 'source': self.source,
                'status': status, 'usage': {'_controller_accounted': True}})
        finally:
            log.close()

    def release(self, transport):
        proof = self.body.setdefault('release_digest', hashlib.sha256(
            json.dumps(self.body, sort_keys=True).encode()).hexdigest())
        self.ledger.put(self.id, self.ledger.get(self.id)['status'], self.body)
        result = transport.request('POST', '/internal/v1/me/execution-leases/' + self.body['lease']['id'], {
            'action': 'release', 'policy_version': self.body['policy_version'],
            'result_ref': 'connector:' + self.id, 'digest': proof})
        self.body['release'] = result
        self.ledger.put(self.id, self.ledger.get(self.id)['status'], self.body)


def managed_turn(function):
    """Runs at the backend call boundary, including continuations and resumed Sessions."""
    @wraps(function)
    def invoke(self, *args, **kwargs):
        binding = project_binding(kwargs['cwd'])
        if binding is None:
            return function(self, *args, **kwargs)
        from zf.web.agent_session_runtime import cancel_agent_session_run, run_key

        values = dict(kwargs)
        operation = values.get('run_id') or 'helper-' + uuid.uuid4().hex
        values['run_id'] = operation
        key = run_key(run_id=operation, thread_id=values.get('run_thread_id') or values['thread_id'],
                      project_id=values.get('project_id', ''), conversation_id=values.get('conversation_id', ''))
        provider = self.backend_id.split('-')[0]
        native_provider = 'claude-code' if provider == 'claude' else provider
        from zf.integrations.controller.native import snapshot, delta
        previous_id = values.get('provider_session_id', '')
        before = snapshot(binding[2], native_provider, previous_id)
        from zf.integrations.controller.model_catalog import resolve_turn
        model_policy = binding[0].cpa_model_policy
        if model_policy and native_provider in model_policy.defaults:
            requested = values.get('model') or (values.get('model_restore') or {}).get('model')
            try:
                values['model'], effort = resolve_turn(
                    binding, native_provider, requested, values.get('thinking_level')
                )
                if effort:
                    values['thinking_level'] = effort
            except ManagedDenied as exc:
                from zf.runtime.provider_usage import ProviderCallNotStarted
                raise ProviderCallNotStarted(str(exc)) from exc
            # The cloud contract supplies an explicit model on every turn, including resume.
            values.pop('on_model_baseline', None)
        execution = Execution(binding, operation_id=operation, provider=provider,
                              model=values.get('model', ''),
                              session_id=values.get('run_thread_id') or values['thread_id'])
        execution.body.update(native_before=before, native_session_id=previous_id)
        try:
            execution.begin(lambda: cancel_agent_session_run(key))
        except Exception as exc:
            from zf.runtime.provider_usage import ProviderCallNotStarted
            if getattr(exc, 'response', None) is not None:
                from zf.integrations.controller.model_catalog import controller_error
                raise ProviderCallNotStarted(str(controller_error(exc))) from exc
            raise ProviderCallNotStarted(str(exc)) from exc
        callback = values.get('on_session_id')
        def native_identified(identifier):
            execution.body['native_session_id'] = identifier
            execution.ledger.put(execution.id, 'running', execution.body)
            if callback:
                callback(identifier)
        values['on_session_id'] = native_identified
        # Provider deadline and registry cancellation both bound a lost control channel.
        budget_deadline = time.monotonic() + (max(0, execution.body['budget']['expires_at'] - time.time())
                                              if execution.grant_id else execution.config.request_seconds)
        values['execution_deadline'] = min(values.get('execution_deadline') or budget_deadline, budget_deadline)
        result, provider_error = None, None
        from zf.integrations.controller.cpa_client import ACTIVE_GRANT
        token = ACTIVE_GRANT.set(execution.grant_id) if execution.grant_id and model_policy and native_provider in model_policy.defaults else None
        try:
            result = function(self, *args, **values)
            return result
        except Exception as exc:
            provider_error = exc
            raise
        finally:
            if token is not None:
                ACTIVE_GRANT.reset(token)
            usage = dict(getattr(result, 'usage', {}) or {})
            native_id = getattr(result, 'provider_session_id', '') or execution.body.get('native_session_id', '')
            after = snapshot(binding[2], native_provider, native_id)
            native_usage = delta(before, after, fresh=not previous_id or native_id != previous_id)
            if native_usage:
                usage = native_usage
            else:
                from zf.runtime.provider_usage import normalize_provider_usage
                # A Codex last-call counter is not an entire tool-using turn receipt.
                normalized = normalize_provider_usage(usage, backend=provider)
                usage = normalized['turn'] if normalized['mode'] == 'per_turn' else {}
            execution.finish(usage, status=getattr(result, 'status', 'unknown'),
                             native_session=native_id, accounting_mode=after.get('accounting_mode', 'unknown'),
                             subscription_windows=after.get('subscription_windows'), fresh_input=bool(native_usage), provider_error=provider_error or getattr(result, 'error', None),
                             usage_complete=getattr(result, 'status', '') == 'completed')
            if result is not None:
                # Preserve local cost counters; the aggregate Session event must not upload them twice.
                result.usage['_controller_accounted'] = True
                result.usage['_controller_execution_id'] = execution.id
    return invoke


def reconcile_executions(config, credentials, transport, contexts):
    """Retry only receipts/releases; never replay a provider side effect after a crash."""
    from zf.core.events import EventWriter
    from zf.core.events.factory import event_log_from_project

    ledger = Ledger(config.state_dir)
    projects = {ctx.config.observability.controller.project_id: ctx for ctx in contexts}
    unresolved = 0
    for row in ledger.rows('execution'):
        body = row['body']
        if row['status'] == 'settled':
            continue
        context = projects.get(body['project_id'])
        if context and body.get('usage_review'):
            if row['status'] == 'receipt_pending':
                from zf.integrations.controller.usage_review import publish_review
                publish_review(context, ledger, row)
            unresolved += 1
            continue
        if (context and body['deployment_id'] == credentials['deployment_id']
                and row['status'] in {'preparing', 'not_started'}
                and (body.get('result') == 'not_started'
                     or process_identity(body.get('owner', {}).get('pid', 0)) != body.get('owner'))):
            try:
                if body.get('lease_request') and not body.get('lease'):
                    body['lease'] = transport.request('POST', '/internal/v1/me/execution-leases', body['lease_request'])
                if body.get('budget_request') and not body.get('budget') and row['status'] != 'not_started':
                    body['budget'] = transport.request('POST', '/internal/v1/me/budgets/reservations', body['budget_request'])
                # Recovered grant, but the write-ahead running boundary was never crossed.
                execution = Execution((config, credentials, context), operation_id=body['parent_operation_id'],
                    provider=body['provider'], model=body['model'], session_id=body['session_id'], source=body['source'])
                execution.id, execution.body = row['id'], body
                execution.mode = body.get('mode', body.get('budget_request', {}).get('mode', execution.mode))
                if body.get('budget'):
                    execution.finish({'input_tokens': 0, 'output_tokens': 0}, status='not_started')
                else:
                    if body.get('lease') and not body.get('release'):
                        execution.release(transport)
                    ledger.put(row['id'], 'not_started', execution.body)
                    execution.collector.outbox.release_capacity(row['id'])
                    continue
                row = ledger.get(row['id'])
                body = row['body']
            except Exception:
                unresolved += 1
                continue
        if row['status'] == 'not_started' and (not body.get('lease') or body.get('release')):
            continue
        if (body['deployment_id'] != credentials['deployment_id'] or not context
                or row['status'] not in {'receipt_pending', 'settlement_pending'}):
            unresolved += 1
            continue
        if row['status'] == 'receipt_pending':
            log = event_log_from_project(context.state_dir, config=context.config)
            try:
                writer = EventWriter(log)
                writer.emit('controller.usage.receipt', actor='controller-connector', payload=body['receipt'])
                writer.emit('controller.execution.finished', actor='controller-connector', payload={
                    'operation_id': row['id'], 'run_id': body.get('parent_operation_id') or None,
                    'thread_id': body.get('session_id') or body.get('native_session_id') or None,
                    'provider_session_id': body.get('native_session_id'), 'backend': body['provider'],
                    'model': body['model'], 'source': body['source'], 'status': body['result'],
                    'usage': {'_controller_accounted': True}})
            finally:
                log.close()
            Collector(context.state_dir, context.config).outbox.release_capacity(row['id'])
            ledger.put(row['id'], 'settlement_pending', body)
        try:
            if not body.get('release'):
                proof = body.setdefault('release_digest', hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest())
                ledger.put(row['id'], 'settlement_pending', body)
                body['release'] = transport.request('POST', '/internal/v1/me/execution-leases/' + body['lease']['id'], {
                    'action': 'release', 'policy_version': body['policy_version'],
                    'result_ref': 'connector:' + row['id'], 'digest': proof})
                ledger.put(row['id'], 'settlement_pending', body)
            if body.get('cpa_access_path') == 'direct':
                ledger.put(row['id'], 'settled', body)
                continue
            extra = {}
            if body['budget'].get('guard_source'):
                from zf.integrations.controller.model_receipts import request_proofs
                proofs = body.get('guard_proofs') or request_proofs(body['budget']['id'])
                if not proofs:
                    unresolved += 1
                    continue
                extra['guard_receipts'] = proofs
                if not body.get('guard_proofs'):
                    body['guard_proofs'] = proofs
                    ledger.put(row['id'], 'settlement_pending', body)
            elif body.get('receipt', {}).get('usage_completeness') == 'partial':
                unresolved += 1
                continue
            result = transport.request('POST', '/internal/v1/me/budgets/reservations/' + body['budget']['id'] + '/settle', {
                'protocol': 'zfc.control.v1', 'origin_id': body['deployment_id'], 'record_id': body['record_id'], **extra})
            if result.get('status') != 'settled':
                raise ManagedDenied('budget settlement was not acknowledged')
            body['settlement'] = result
            ledger.put(row['id'], 'settled', body)
        except Exception:
            unresolved += 1
    return unresolved


def process_identity(pid):
    from pathlib import Path
    try:
        # Linux start ticks distinguish a new process reusing an old PID.
        return {'pid': pid, 'start': Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[19]}
    except OSError:
        return {'pid': pid, 'start': None}
