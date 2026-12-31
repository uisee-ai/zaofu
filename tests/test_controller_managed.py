"""Managed entrypoints, grant failures and receipt recovery against a strict wire peer."""

import json
import time
from types import SimpleNamespace

import httpx2
import pytest
import yaml
from tests.test_controller_workspace import workspace as workspace, enrolled, add_project, configure_projects

from zf.core.config.controller_workspace import load_controller_workspace
from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.integrations.controller.binding import bind, managed_config, ManagedDenied
from zf.integrations.controller.execution import Execution, managed_turn, reconcile_executions
from zf.integrations.controller.installation import Installation
from zf.integrations.controller.ledger import Ledger
from zf.integrations.controller.workspace import synchronize_workspace, project_contexts
from zf.integrations.controller.workspace_transport import WorkspaceTransport
from zf.runtime.provider_usage import ProviderCallNotStarted


@pytest.fixture
def managed(workspace, tmp_path, monkeypatch):
    config, peer, code = workspace
    enrolled(workspace)
    project_id, context = add_project(config, tmp_path / 'project')
    config = configure_projects(config, peer, [project_id])
    raw = yaml.safe_load(config.path.read_text())
    raw['workspace']['controller'].update(management='managed', gateway_origin='https://workspace.example.test')
    config.path.write_text(yaml.safe_dump(raw))
    config = load_controller_workspace(config.path)
    peer.policy.update(capabilities=['observe', 'gateway', 'commands', 'budget'], limits={'management': 'managed'})
    peer.policy.update(applied_version=2, applied_deployment=peer.deployment_id)
    old_handle = peer.handle
    peer.leases, peer.budgets, peer.settlements = [], [], []
    peer.deny_budget = False
    peer.access_allowed, peer.command_receipts, peer.commands = True, [], []

    def handle(request):
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        if path == '/__zf/jwks.json':
            return httpx2.Response(200, json=peer.jwks)
        if path == '/internal/v1/me/exports':
            return httpx2.Response(200, json=[])
        if path == '/internal/v1/me/activity':
            return httpx2.Response(200, json={'status': 'recorded'})
        if peer.revoked:
            return httpx2.Response(403, json={'error': 'revoked'})
        if path == '/internal/v1/me/execution-readiness':
            return httpx2.Response(200, json={**body, 'protocol': 'zfc.control.v1', 'executable': not peer.deny_budget,
                'deployment_id': peer.deployment_id, 'generation': peer.generation})
        if path == '/internal/v1/me/execution-leases':
            assert set(body) == {'request_id', 'execution_id', 'kind', 'project_id', 'policy_version', 'seconds'}
            result = {**body, 'id': 'lease-' + str(len(peer.leases)), 'executable': True,
                      'expires_at': int(time.time()) + body['seconds']}
            peer.leases.append(result)
            return httpx2.Response(200, json=result)
        if path.startswith('/internal/v1/me/execution-leases/'):
            assert 'protocol' not in body
            lease = next(row for row in peer.leases if path.endswith('/' + row['id']))
            return httpx2.Response(200, json={**lease, 'status': 'released' if body['action'] == 'release' else 'held',
                'expires_at': int(time.time()) + 30})
        if path == '/internal/v1/me/budgets/reservations':
            if peer.deny_budget:
                return httpx2.Response(409, json={'error': 'budget_exhausted'})
            result = {'input': body, 'id': 'budget-' + str(len(peer.budgets)), 'executable': True,
                      'expires_at': int(time.time()) + body['expires_in']}
            peer.budgets.append(result)
            return httpx2.Response(200, json=result)
        if path.endswith('/settle'):
            records = [r['payload'] for r in peer.records.values() if r['payload'].get('record_id') == body['record_id']]
            assert records
            latest = max(records, key=lambda r: r['revision'])
            assert latest['tokens'] is not None
            if latest['completeness'] != 'complete':
                return httpx2.Response(409, json={'error': 'usage_unresolved'})
            peer.settlements.append(latest)
            return httpx2.Response(200, json={'status': 'settled'})
        if path == '/internal/v1/me/access/check':
            if not peer.access_allowed:
                return httpx2.Response(403, json={'error': 'session_revoked'})
            return httpx2.Response(200, json={**body, 'authorized': True,
                'workspace_id': config.workspace_id, 'deployment_id': peer.deployment_id, 'generation': peer.generation})
        if path == '/internal/v1/me/control':
            return httpx2.Response(200, json={'protocol': 'zfc.control.v1', 'policy': peer.policy,
                'deployment_id': peer.deployment_id, 'generation': peer.generation, 'commands': peer.commands})
        if path.endswith('/authorize'):
            return httpx2.Response(200, json={'protocol': 'zfc.control.v1', 'authorized': True, 'command': peer.commands[0]})
        if '/control/commands/' in path:
            peer.command_receipts.append(body)
            return httpx2.Response(200, json={'status': body['status']})
        return old_handle(request)

    monkeypatch.setattr(peer, 'handle', handle)
    # The original fixture captured a bound handler in each Client construction; delegate dynamically.
    original = httpx2.Client.__init__
    def initialize(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self._transport = httpx2.MockTransport(handle)
    monkeypatch.setattr(httpx2.Client, '__init__', initialize)
    bind(config)
    synchronize_workspace(config)
    credentials = Installation(config).credentials()
    ctx = project_contexts(config, credentials, [project_id])[0]
    return config, peer, ctx, credentials


def test_managed_binding_cannot_be_disabled_by_project_or_environment(managed, monkeypatch):
    config, peer, context, credentials = managed
    assert managed_config().workspace_id == config.workspace_id
    raw = yaml.safe_load(config.path.read_text())
    raw['workspace']['controller']['management'] = 'observed'
    config.path.write_text(yaml.safe_dump(raw))
    with pytest.raises(ManagedDenied):
        managed_config()


def test_managed_lost_credentials_denies_backend_before_provider_launch(managed):
    config, _, context, _ = managed
    (Installation(config).path / 'binding.json').unlink()
    calls = []
    class Backend:
        backend_id = 'fixture'
        @managed_turn
        def run_turn(self, **kwargs):
            calls.append(kwargs)
    with pytest.raises(FileNotFoundError):
        Backend().run_turn(cwd=context.project_root, thread_id='thread', provider_session_id='', timeout_s=30)
    assert not calls


def test_backend_reuse_is_admitted_each_turn_and_receipts_are_not_duplicated(managed):
    config, peer, context, credentials = managed
    calls = []
    class Backend:
        backend_id = 'fixture'
        @managed_turn
        def run_turn(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(status='completed', provider_session_id='native-fixture',
                                   usage={'input_tokens': 12, 'output_tokens': 3})
    backend = Backend()
    for _ in range(2):
        result = backend.run_turn(cwd=context.project_root, thread_id='thread', provider_session_id='native-fixture', timeout_s=30)
        assert result.usage['_controller_accounted']
    assert len(peer.leases) == len(peer.budgets) == len(calls) == 2
    assert len({row['input']['request_id'] for row in peer.budgets}) == 2
    synchronize_workspace(config)
    with WorkspaceTransport(config, credentials) as transport:
        assert reconcile_executions(config, credentials, transport, [context]) == 0
    assert len(peer.settlements) == 2
    assert sum(row['tokens']['input_tokens'] + row['tokens']['output_tokens'] for row in peer.settlements) == 30
    peer.deny_budget = True
    with pytest.raises(ProviderCallNotStarted) as denied:
        backend.run_turn(cwd=context.project_root, thread_id='thread', provider_session_id='native-fixture', timeout_s=30)
    assert isinstance(denied.value.__cause__, httpx2.HTTPStatusError)
    assert len(calls) == 2


def test_managed_turn_uses_public_session_identity_for_receipts_and_remote_fences(managed):
    config, peer, context, _ = managed
    project_id = context.config.observability.controller.project_id
    writer = EventWriter(event_log_from_project(context.state_dir, config=context.config))
    writer.emit('agent.session.run.started', actor='web', payload={
        'thread_id': 'visible-thread', 'run_id': 'turn-1', 'source': 'kanban'})
    calls = []

    class Backend:
        backend_id = 'fixture'

        @managed_turn
        def run_turn(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(status='completed', provider_session_id='native-thread',
                                   usage={'input_tokens': 12, 'output_tokens': 3})

    backend = Backend()
    args = dict(cwd=context.project_root, thread_id='internal-thread-binding',
                run_thread_id='visible-thread', provider_session_id='', timeout_s=30)
    result = backend.run_turn(**args)
    writer.emit('agent.session.run.completed', actor='web', payload={
        'thread_id': 'visible-thread', 'run_id': 'turn-1', 'source': 'kanban',
        'provider_session_id': 'native-thread', 'usage': result.usage})
    synchronize_workspace(config)
    rows = [r['payload'] for r in peer.records.values()]
    assert {r['session_id'] for r in rows if r['kind'] == 'session'} == {'visible-thread'}
    assert {r['session_id'] for r in rows if r['kind'] == 'usage'} == {'visible-thread'}
    assert calls[0]['thread_id'] == 'internal-thread-binding'
    assert Ledger(config.state_dir).rows('execution')[0]['body']['native_session_id'] == 'native-thread'

    peer.commands = [{'id': 'stop-visible-thread', 'workspace_id': config.workspace_id,
        'deployment_id': peer.deployment_id, 'generation': 1, 'policy_version': 2,
        'expires_at': int(time.time()) + 60, 'user_id': 'owner', 'session_id': 'login',
        'payload': {'action': 'session.stop', 'project_id': project_id,
                    'session_id': 'visible-thread', 'operation_id': None}}]
    synchronize_workspace(config)
    assert peer.command_receipts[-1]['status'] == 'completed'
    leases = len(peer.leases)
    with pytest.raises(ProviderCallNotStarted, match='admission is closed'):
        backend.run_turn(**args)
    assert len(calls) == 1 and len(peer.leases) == leases
    writer.event_log.close()


def test_pre_provider_denial_preserves_failure_without_missing_usage(managed):
    from zf.runtime.agent_session_stream import AgentSessionIdentity, AgentSessionStreamEmitter

    config, peer, context, _ = managed
    writer = EventWriter(event_log_from_project(context.state_dir, config=context.config))
    peer.deny_budget = True
    calls = []

    class Backend:
        backend_id = 'fixture'

        @managed_turn
        def run_turn(self, **kwargs):
            calls.append(kwargs)
            raise RuntimeError('provider failed after invocation')

    for denied in (True, False):
        peer.deny_budget = denied
        stream = AgentSessionStreamEmitter(writer=writer, identity=AgentSessionIdentity(
            run_id='turn-' + str(denied), thread_id='visible', source='kanban', actor='web'))
        stream.start()
        try:
            Backend().run_turn(cwd=context.project_root, thread_id='visible', timeout_s=30)
        except Exception as exc:
            stream.fail(reason=exc)
        synchronize_workspace(config)
        events = writer.event_log.read_all()
        failed = [e for e in events if e.type == 'agent.session.run.failed'][-1]
        assert (failed.payload.get('provider_started') is False) is denied
        receipts = [r['payload'] for r in peer.records.values() if r['payload']['kind'] == 'usage']
        if denied:
            assert not calls and not peer.budgets and not receipts
            assert any(r['payload'].get('operation_id') == 'turn-True'
                       and r['payload'].get('status') == 'failed' for r in peer.records.values())
        else:
            assert len(calls) == 1 and len(peer.budgets) == 1
            assert receipts and all(r['tokens'] is None for r in receipts)
    writer.event_log.close()


def test_managed_event_factory_uses_deployment_binding_without_editing_project(managed):
    config, _, context, _ = managed
    from zf.core.config.loader import load_config
    original = load_config(context.config_path)
    assert not original.observability.controller.enabled
    writer = EventWriter(event_log_from_project(context.state_dir, config=original))
    writer.emit('agent.usage', actor='fixture', payload={'usage': {'input_tokens': 1, 'output_tokens': 2}})
    from zf.integrations.controller.collector import Collector
    assert any(row['payload']['kind'] == 'usage' for row in Collector(context.state_dir, context.config).outbox.pending(32))
    assert not load_config(context.config_path).observability.controller.enabled


def test_closed_session_fence_prevents_reused_session_before_any_grant(managed):
    config, peer, context, credentials = managed
    ledger = Ledger(config.state_dir)
    ledger.insert('stop', 'fence', 'closed', {'project_id': context.config.observability.controller.project_id,
                                           'session_id': 'closed-session'})
    with pytest.raises(ManagedDenied):
        Execution((config, credentials, context), operation_id='op', provider='codex', model='m',
                  session_id='closed-session').begin(lambda: None)
    assert not peer.leases


def test_outbox_retains_ack_replays_controller_restore_and_closes_quarantine(managed):
    _, _, context, _ = managed
    from zf.integrations.controller.collector import Collector, now
    from tests.test_controller_observation import ack
    outbox = Collector(context.state_dir, context.config).outbox
    outbox.enqueue('restore-fixture', now(), {'kind': 'usage', 'record_id': 'record'})
    messages = outbox.pending(32)
    outbox.acknowledge(messages, ack(messages))
    response = {'protocol': 'zfc.control.v1', 'recovery_epoch': 1, 'streams': [], 'dispositions': [],
                'streams_truncated': False, 'dispositions_truncated': False}
    outbox.reconcile(outbox.config.deployment_id, response)
    replay = outbox.pending(32)
    assert any(row['message_id'] == messages[-1]['message_id'] for row in replay)
    outbox.acknowledge(replay, ack(replay, 'rejected'))
    response['dispositions'] = [{'workspace_id': outbox.config.workspace_id,
                                'message_id': row['message_id'], 'action': 'close'} for row in replay]
    outbox.reconcile(outbox.config.deployment_id, response)
    assert outbox.status()['quarantined_records'] == 0
    assert outbox.pending(32) == []


def test_expired_lease_cancels_without_releasing_unknown_liability(managed):
    config, peer, context, credentials = managed
    execution = Execution((config, credentials, context), operation_id='op', provider='codex', model='m')
    cancelled = []
    execution.begin(lambda: cancelled.append(True))
    execution.stop.set()
    execution.thread.join(timeout=2)
    execution.stop.clear()
    execution.body['lease']['expires_at'] = time.time() - 1
    execution.watch(lambda: cancelled.append(True))
    assert cancelled
    assert execution.ledger.get(execution.id)['status'] == 'running'


def gateway_token(config, peer, *, path='/', method='GET', overrides=None):
    import base64
    from authlib.jose import JsonWebToken
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    peer.jwks = {'keys': [{'kty': 'OKP', 'crv': 'Ed25519', 'alg': 'EdDSA', 'use': 'sig', 'kid': 'fixture',
                          'x': base64.urlsafe_b64encode(public).decode().rstrip('=')}]}
    claims = {'iss': config.gateway_origin, 'origin': config.gateway_origin, 'aud': 'zf-workspace:' + config.workspace_id,
              'sub': 'owner', 'sid': 'login', 'auth_version': 1, 'policy_version': 2,
              'workspace_id': config.workspace_id, 'deployment_id': peer.deployment_id, 'generation': 1,
              'iat': int(time.time()), 'exp': int(time.time()) + 25, 'method': method, 'path': path,
              **(overrides or {})}
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return JsonWebToken(['EdDSA']).encode({'alg': 'EdDSA', 'kid': 'fixture'}, claims, pem).decode()


@pytest.mark.parametrize('overrides', [
    {'aud': 'zf-workspace:other'}, {'generation': 2}, {'origin': 'https://evil.test'},
    {'deployment_id': 'retired'}, {'exp': 1}, {'path': '/other'}, {'method': 'POST'},
])
def test_gateway_context_signature_is_insufficient_without_exact_binding(managed, overrides):
    config, peer, _, _ = managed
    from zf.integrations.controller.access import AccessVerifier
    token = gateway_token(config, peer, overrides=overrides)
    with pytest.raises(ManagedDenied):
        AccessVerifier(config).verify(token, 'GET', '/')


def test_actual_web_app_rejects_local_trusted_token_and_revoked_gateway_context(managed, monkeypatch):
    config, peer, context, _ = managed
    from fastapi.testclient import TestClient
    from zf.web.server import create_app
    monkeypatch.setenv('ZF_WEB_TRUSTED_SESSION', '1')
    monkeypatch.setenv('ZF_WEB_ACTION_TOKEN', 'local-test-only-token')
    app = create_app(context.state_dir, config=context.config, project_root=context.project_root)
    with TestClient(app, base_url=config.gateway_origin) as client:
        assert client.get('/', headers={'x-zf-web-token': 'local-test-only-token'}).status_code == 403
        token = gateway_token(config, peer)
        response = client.get('/', headers={'x-zf-access-context': token})
        assert response.status_code != 403
        peer.access_allowed = False
        assert client.get('/', headers={'x-zf-access-context': token}).status_code == 403


def test_command_retry_runs_controlled_action_once_and_preserves_kernel_state(managed):
    config, peer, context, _ = managed
    writer = EventWriter(event_log_from_project(context.state_dir, config=context.config))
    writer.emit('agent.session.run.started', actor='fixture', payload={'thread_id': 'session-a', 'run_id': 'run-a'})
    peer.commands = [{'id': 'command-a', 'workspace_id': config.workspace_id,
        'deployment_id': peer.deployment_id, 'generation': 1, 'policy_version': 2,
        'expires_at': int(time.time()) + 60, 'user_id': 'owner', 'session_id': 'login',
        'payload': {'action': 'session.stop', 'project_id': context.config.observability.controller.project_id,
                    'session_id': 'session-a', 'operation_id': None}}]
    synchronize_workspace(config)
    synchronize_workspace(config)
    attempts = [e for e in writer.event_log.read_all() if e.type == 'runtime.action.attempt.started']
    assert len(attempts) == 1
    assert [r['status'] for r in peer.command_receipts] == ['accepted', 'running', 'completed']
    assert not (context.state_dir / 'kanban.json').exists()
    assert Ledger(config.state_dir).rows('fence')[0]['status'] == 'closed'


@pytest.mark.parametrize('read_only', [False, True])
def test_gateway_login_controls_workspace_actions_without_local_credentials(managed, monkeypatch, read_only):
    from fastapi.testclient import TestClient
    from zf.cli.web_access import configure_web_access, dashboard_launch_url
    from zf.core.task.store import TaskStore
    from zf.core.workspace.registry import workspace_home
    from zf.web.server import create_app

    config, peer, ctx, _ = managed
    monkeypatch.setenv('ZF_WEB_ACTION_TOKEN', 'obsolete-local-credential')
    configure_web_access(host='0.0.0.0', read_only=read_only)
    assert '#' not in dashboard_launch_url('localhost', 8002)
    assert not (workspace_home() / 'web-action-token').exists()
    app = create_app(ctx.state_dir, config=ctx.config, project_root=ctx.project_root, read_only=read_only)
    with TestClient(app, base_url=config.gateway_origin) as client:
        session_path = '/api/web-session'
        assert client.get(session_path, headers={'x-zf-web-token':'obsolete-local-credential'}).status_code == 403
        session = client.get(session_path, headers={'x-zf-access-context':gateway_token(config, peer, path=session_path)}).json()
        assert session['mode'] == ('read_only' if read_only else 'controller_session')
        assert session['actions_enabled'] is (not read_only)
        assert session['requires_token'] is session['token_fallback_enabled'] is False
        action = '/api/actions/create-task'
        headers = {'x-zf-access-context':gateway_token(config, peer, path=action, method='POST'), 'origin':config.gateway_origin}
        payload = {'title':'Cloud action proof','contract':{'behavior':'accept the task','verification':'check admission'}}
        assert client.post(action, headers={**headers,'origin':'https://other.test'}, json=payload).status_code == 403
        response = client.post(action, headers=headers, json=payload)
        assert response.status_code == (403 if read_only else 201), response.text
        if not read_only:
            assert TaskStore(ctx.state_dir / 'kanban.json').get(response.json()['task_id']) is not None
        peer.access_allowed = False
        assert client.post(action, headers=headers, json=payload).status_code == 403


def test_operator_websocket_accepts_only_current_gateway_session(managed):
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    from zf.web.server import create_app

    config, peer, ctx, _ = managed
    path = '/api/operator/control'
    app = create_app(ctx.state_dir, config=ctx.config, project_root=ctx.project_root)
    headers = {'origin': config.gateway_origin, 'x-zf-access-context':gateway_token(config, peer, method='WEBSOCKET', path=path)}
    with TestClient(app, base_url=config.gateway_origin) as client:
        with client.websocket_connect(path, headers=headers) as ws:
            assert ws.receive_json()['type'] == 'restore'
            assert ws.receive_json()['type'] == 'state'
        peer.access_allowed = False
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(path, headers=headers):
                pytest.fail('revoked Gateway session opened an operator socket')


def test_guarded_partial_native_receipt_retries_from_durable_execution(managed, monkeypatch):
    from zf.integrations.controller import model_receipts

    config, peer, context, credentials = managed
    execution = Execution((config, credentials, context), operation_id="parent", provider="codex",
                          model="gpt-fixture", session_id="thread").begin(lambda: None)
    execution.body["budget"]["guard_source"] = "fixture-cpa"
    proofs = [{"attempt_id": "fixture-attempt", "request_id": "req_" + "a" * 24, "proof": "a" * 64}]
    monkeypatch.setattr(model_receipts, "request_proofs", lambda grant: proofs)
    execution.finish({}, status="completed", usage_complete=False)
    row = execution.ledger.get(execution.id)
    assert row["body"]["guard_proofs"] == proofs
    monkeypatch.setattr(model_receipts, "request_proofs", lambda grant: pytest.fail("proofs already persisted"))
    settled = []
    def reply(method, path, body):
        assert path.endswith("/" + row["body"]["budget"]["id"] + "/settle")
        assert body["guard_receipts"] == proofs and body["origin_id"] == credentials["deployment_id"]
        settled.append(body["record_id"])
        return {"status": "settled"}
    assert reconcile_executions(config, credentials, SimpleNamespace(request=reply), [context]) == 0
    assert settled == [row["body"]["record_id"]]


def test_processed_prefix_after_closed_gap_does_not_replay_settled_records(managed):
    from tests.test_controller_observation import ack
    from zf.integrations.controller.collector import Collector, now

    _, _, context, _ = managed
    outbox = Collector(context.state_dir, context.config).outbox
    for i in range(3):
        outbox.enqueue(f'gap-{i}', now(), {'kind': 'operation', 'operation_id': f'op-{i}'})
    sent = outbox.pending(32)
    first, gap, last = sent[-3:]
    outbox.acknowledge(sent[:-2], ack(sent[:-2]))
    outbox.acknowledge([gap], ack([gap], 'rejected'))
    outbox.acknowledge([last], ack([last]))
    origin = outbox.config.deployment_id
    stream = dict(origin_id=origin, workspace_id=outbox.config.workspace_id,
                  stream_id=outbox.status()['stream_id'], contiguous_seq=first['seq'], processed_seq=last['seq'])
    response = dict(protocol='zfc.control.v1', recovery_epoch=0, streams=[stream],
                    dispositions=[dict(workspace_id=stream['workspace_id'], message_id=gap['message_id'], action='close')])
    outbox.reconcile(origin, response)
    assert outbox.status()['pending_records'] == 0
    with outbox.connect() as db:
        assert db.execute('SELECT status FROM messages WHERE message_id=?', (gap['message_id'],)).fetchone()[0] == 'disposed'
    stream['processed_seq'] = last['seq'] + 1
    with pytest.raises(ValueError, match='watermark'):
        outbox.reconcile(origin, response)
    stream['processed_seq'] = gap['seq']
    response.update(recovery_epoch=1, dispositions=[])
    outbox.reconcile(origin, response)
    assert outbox.pending(32) == [last]


def test_managed_turn_only_reports_the_verified_subject_for_the_matching_run(managed):
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from uuid import uuid4

    from zf.integrations.controller.access import (
        ManagedAccessMiddleware, request_authority, request_subject, run_attributed_turn, turn_subject,
    )

    config, peer, context, _ = managed
    uid = str(uuid4())

    class Backend:
        backend_id = 'fixture'

        @managed_turn
        def run_turn(self, **kwargs):
            assert request_authority.get() is None
            return SimpleNamespace(status='completed', provider_session_id='native',
                                   usage={'input_tokens': 12, 'output_tokens': 3})

    def dispatch():
        actor = request_subject.get()
        assert actor == uid
        with ThreadPoolExecutor(max_workers=1) as pool:
            for run in ('a', 'b'):
                args = dict(cwd=context.project_root, thread_id='thread', run_id=run,
                            provider_session_id='', timeout_s=30, initiator_id=str(uuid4()))
                pool.submit(run_attributed_turn, Backend().run_turn, actor, 'a', args).result()
                assert pool.submit(turn_subject.get).result() is None

    async def app(scope, receive, send):
        await asyncio.to_thread(dispatch)

    async def deny(message):
        pytest.fail("unexpected refusal")

    verifier = SimpleNamespace(verify=lambda *_: {'sub': uid})
    scope = {'type': 'http', 'method': 'POST', 'path': '/api/projects/a/actions/chat-orchestrator',
             'headers': [(b'x-zf-access-context', b'test'), (b'origin', config.gateway_origin.encode())]}
    asyncio.run(ManagedAccessMiddleware(app, config, verifier)(scope, None, deny))
    assert request_subject.get() is None
    synchronize_workspace(config)
    events = [r["payload"] for r in peer.records.values() if r["payload"]["kind"] == "usage"]
    assert {r["run_id"]: r.get("identity_refs") for r in events} == {
        "a": {"initiator_id": uid}, "b": None,
    }
