"""Controller commands at the existing deterministic action boundary."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time


def execute(service, payload):
    if service.surface != 'controller' or service.source != 'controller':
        return {'ok': False, 'status': 'denied'}
    from zf.integrations.controller.binding import project_binding
    from zf.integrations.controller.execution import current_policy
    from zf.integrations.controller.ledger import Ledger
    from zf.integrations.controller.workspace_transport import WorkspaceTransport

    binding = project_binding(service.project_root)
    if binding is None:
        return {'ok': False, 'status': 'managed_binding_required'}
    config, credentials, context = binding
    project_id = context.config.observability.controller.project_id
    if payload.get('project_id') != project_id:
        return {'ok': False, 'status': 'project_scope_mismatch'}
    ledger = Ledger(config.state_dir)
    command = ledger.get(payload.get('command_id'))
    if not command or command['kind'] != 'command' or command['status'] != 'executing':
        return {'ok': False, 'status': 'current_command_required'}
    action = payload['action']
    if action in {'project.load', 'project.unload'}:
        with WorkspaceTransport(config, credentials) as transport:
            policy = current_policy(config, credentials, transport, project_id)
            return project_lifecycle(service, payload, config, ledger, transport, policy)
    session, operation = payload.get('session_id'), payload.get('operation_id')
    execution_id = payload.get('execution_id')
    if action not in {'session.stop', 'session.resume', 'operation.cancel'}:
        return {'ok': False, 'status': 'unsupported'}
    if not session and not operation:
        return {'ok': False, 'status': 'target_required'}
    events = service.writer.event_log.read_all()
    matches = [event for event in events if (
        (not session or session in {event.payload.get('thread_id'), event.payload.get('session_id'),
                                   event.payload.get('provider_session_id')})
        and (not operation or operation in {event.payload.get('operation_id'), event.payload.get('run_id')})
    )]
    targeted = [row for row in ledger.rows('execution') if row['body']['project_id'] == project_id
                and (not session or session in {row['body'].get('session_id'), row['body'].get('native_session_id')})
                and (not operation or operation in {row['id'], row['body'].get('parent_operation_id')})
                and (not execution_id or execution_id == row['id'])]
    if (not matches and not targeted) or (execution_id and not targeted):
        return {'ok': False, 'status': 'target_not_found'}
    if action == 'operation.cancel':
        session = None
    key = 'fence:' + project_id + ':' + ('session:' + session if session else 'operation:' + operation)
    body = {'project_id': project_id, 'session_id': session, 'operation_id': operation,
            'command_id': payload['command_id'], 'execution_id': execution_id if action == 'operation.cancel' else None}
    status = 'open' if action == 'session.resume' else 'closed'
    ledger.insert(key, 'fence', status, body)
    ledger.put(key, status, body)
    if status == 'closed' and not await_stopped(ledger, targeted):
        return {'ok': False, 'status': 'stop_unconfirmed', 'effect': 'admission_closed'}
    # A resume removes the Session admission fence. The next user/Kernel turn uses the
    # original native Session; this command never fabricates a new semantic prompt.
    event = service.writer.emit('runtime.action.completed', actor=service.actor, payload={
        'action': action, 'status': 'completed', **body})
    return {'ok': True, 'status': 'completed', 'event_id': event.id,
            'effect': 'admission_open' if status == 'open' else 'execution_stopped'}


def project_lifecycle(service, payload, config, ledger, transport, policy):
    project_id = payload['project_id']
    key = 'project:' + project_id
    if payload['action'] == 'project.unload':
        from zf.core.state.locks import locked_path
        with locked_path(config.state_dir / ('runtime-admission-' + project_id), timeout_seconds=15):
            return unload_project(service, config, ledger, transport, policy, key)
    old = ledger.get(key)
    if old and old['status'] != 'unloaded':
        from zf.integrations.controller.installation import Installation
        from zf.integrations.controller.project_lease import retire_released
        retire_released(ledger, key, transport, policy, Installation(config).credentials(), service.state_dir)
        old = ledger.get(key)
    if old and old['status'] in {'loaded', 'starting'}:
        if confirm_project_owner(service, config, ledger, transport, policy, old):
            return {'ok': True, 'status': 'completed', 'effect': 'already_loaded'}
        return {'ok': False, 'status': 'previous_runtime_unresolved'}
    if payload['action'] == 'project.load':
        if old and old['status'] != 'unloaded':
            return {'ok': False, 'status': 'previous_runtime_unresolved'}
        lease = transport.request('POST', '/internal/v1/me/execution-leases', {
            'request_id': payload['command_id'], 'execution_id': payload['command_id'], 'kind': 'project',
            'project_id': project_id, 'policy_version': policy['version'], 'seconds': config.lease_seconds})
        if not lease.get('executable'):
            return {'ok': False, 'status': 'lease_denied'}
        body = {'project_id': project_id, 'lease': lease, 'policy_version': policy['version'],
                'requested_at': command_time(payload['command_id'], ledger)}
        acquired = (ledger.put_if_current(old, 'starting', body) if old
                    else ledger.insert(key, 'project', 'starting', body))
        if not acquired:
            from zf.integrations.controller.project_lease import release_project
            release_project(transport, body)
            return {'ok': False, 'status': 'previous_runtime_unresolved'}
        starting = ledger.get(key)
        if starting['status'] != 'starting' or starting['body'] != body:
            return {'ok': False, 'status': 'previous_runtime_unresolved'}
        env = os.environ.copy()
        env.update(ZF_CONTROLLER_WORKSPACE_CONFIG=str(config.path), ZF_PROJECT_ROOT=str(service.project_root),
                   ZF_STATE_DIR=str(service.state_dir), ZF_CONTROLLER_PROJECT_LEASE=lease['id'])
        log = config.state_dir / 'installation' / (payload['command_id'] + '.log')
        fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as output:
            child = subprocess.Popen(cli('start'), cwd=service.project_root, env=env,
                                     stdin=subprocess.DEVNULL, stdout=output, stderr=output, start_new_session=True)
        body['pid'] = child.pid
        from zf.integrations.controller.execution import process_identity
        body['owner'] = process_identity(child.pid)
        # The child can publish its own identity before Popen returns.
        ledger.put_if_current(starting, 'starting', body)
        expiry = ledger.get(payload['command_id'])['body']['command']['expires_at']
        deadline = time.monotonic() + min(180, expiry - time.time() - 2)
        while time.monotonic() < deadline:
            if child.poll() is not None:
                return {'ok': False, 'status': 'runtime_start_failed'}
            current = ledger.get(key)
            if (current['status'] != 'starting' or current['body'].get('lease', {}).get('id') != lease['id']
                    or current['body'].get('owner') != body['owner']):
                return {'ok': False, 'status': 'previous_runtime_unresolved'}
            if confirm_project_owner(service, config, ledger, transport, policy, current):
                return {'ok': True, 'status': 'completed', 'effect': 'watcher_started', 'pid': child.pid}
            time.sleep(0.2)
        return {'ok': False, 'status': 'runtime_start_unknown'}
    raise ValueError('unsupported project action')


def confirm_project_owner(service, config, ledger, transport, policy, current):
    # Recover late readiness only for the same live process and renewable lease.
    from zf.integrations.controller.execution import process_identity
    from zf.runtime.workflow_runtime_start import _ready_owner

    body = current['body']
    pid, owner = body.get('pid'), body.get('owner', {})
    lease = body.get('lease', {}).get('id')
    if (not pid or not lease or not owner.get('start') or body.get('policy_version') != policy['version']
            or owner != process_identity(pid)):
        return False
    guard = service.state_dir / 'processes' / 'watcher.pid.json'
    try:
        record = json.loads(guard.read_text())
    except (ValueError, OSError):
        return False
    if not isinstance(record, dict) or record.get('owner_pid') != pid:
        return False
    if record.get('epoch'):
        if _ready_owner(service.state_dir) != pid:
            return False
    elif not body.get('requested_at'):
        return False
    if body.get('requested_at') and not any(
            event.type == 'loop.started' and event.ts >= body['requested_at']
            for event in service.writer.event_log.read_all()):
        return False
    renewed = transport.request('POST', '/internal/v1/me/execution-leases/' + lease, {
        'action': 'renew', 'policy_version': policy['version'], 'seconds': config.lease_seconds})
    if (renewed.get('id') != lease or renewed.get('status') != 'held'
            or renewed.get('expires_at', 0) <= time.time() or owner != process_identity(pid)):
        return False
    return ledger.put_if_current(current, 'loaded', body)


def unload_project(service, config, ledger, transport, policy, key):
    from zf.integrations.controller.project_lease import release_project, retire_released
    from zf.runtime.workflow_runtime_start import _runtime_owner
    project_id = key[8:]
    old = ledger.get(key)
    def executions_stopped():
        return await_stopped(ledger, [row for row in ledger.rows('execution') if row['body']['project_id'] == project_id])

    if old and old['status'] == 'unloaded':
        if _runtime_owner(service.state_dir) or not executions_stopped():
            return {'ok': False, 'status': 'runtime_stop_unconfirmed'}
        return {'ok': True, 'status': 'completed', 'effect': 'runtime_stopped'}
    body = old['body'] if old else {'project_id': project_id}
    acquired = ledger.put_if_current(old, 'draining', body) if old else ledger.insert(key, 'project', 'draining', body)
    if not acquired:
        return {'ok': False, 'status': 'runtime_stop_unconfirmed'}
    result = subprocess.run(cli('stop'), cwd=service.project_root, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45, check=False)
    if result.returncode or _runtime_owner(service.state_dir):
        return {'ok': False, 'status': 'runtime_stop_unconfirmed'}
    if not executions_stopped():
        return {'ok': False, 'status': 'execution_stop_unconfirmed'}
    current = ledger.get(key)
    if current['body'].get('lease', {}).get('id') != body.get('lease', {}).get('id'):
        return {'ok': False, 'status': 'runtime_stop_unconfirmed'}
    if current['status'] == 'unloaded':
        return {'ok': True, 'status': 'completed', 'effect': 'runtime_stopped'}
    if body.get('lease'):
        from zf.integrations.controller.installation import Installation
        try:
            release_project(transport, body)
        except Exception as exc:
            if getattr(getattr(exc, 'response', None), 'status_code', None) != 409:
                raise
            # An older watcher may have released this exact lease with the v1 digest.
            retire_released(ledger, key, transport, policy, Installation(config).credentials(), service.state_dir)
            latest = ledger.get(key)
            if latest['status'] != 'unloaded' or latest['body'].get('lease', {}).get('id') != body['lease']['id']:
                raise
            return {'ok': True, 'status': 'completed', 'effect': 'runtime_stopped'}
    if not ledger.put_if_current(current, 'unloaded', current['body']):
        latest = ledger.get(key)
        if latest['status'] != 'unloaded' or latest['body'].get('lease', {}).get('id') != body.get('lease', {}).get('id'):
            return {'ok': False, 'status': 'runtime_stop_unconfirmed'}
    return {'ok': True, 'status': 'completed', 'effect': 'runtime_stopped'}


def cli(command):
    return [sys.executable, '-c', 'from zf.cli.main import main; raise SystemExit(main())', command]


def await_stopped(ledger, rows, seconds=12):
    deadline = time.monotonic() + seconds
    while any(ledger.get(row['id'])['status'] in {'preparing', 'running'} for row in rows):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


def command_time(identifier, ledger):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ledger.get(identifier)['updated'], timezone.utc).isoformat()
