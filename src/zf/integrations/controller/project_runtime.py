"""Hold the shared Project slot across a real foreground Kernel watcher lifetime."""

from functools import wraps
import os
from pathlib import Path
import subprocess
import threading
import time
import uuid

from zf.integrations.controller.binding import ManagedDenied, project_binding
from zf.integrations.controller.execution import current_policy, process_identity
from zf.integrations.controller.ledger import Ledger
from zf.integrations.controller.workspace_transport import WorkspaceTransport


def per_turn_only(policy, backend):
    from zf.core.config.backend_identity import catalog_backend_id

    client = catalog_backend_id(backend)
    return policy is not None and ("claude-code" if client == "claude" else client) in policy.defaults


def apply_startup_policy(config, policy):
    """Do not prewarm ungrantable TUI processes or rewrite the user's YAML."""
    from dataclasses import replace

    if not policy:
        return
    manager = config.runtime.run_manager
    if manager.resident_agent.transport == "tmux" and per_turn_only(policy, manager.backend):
        manager.resident_agent.enabled = False
        config.runtime.autoresearch_resident.enabled = False
    for role in config.roles:
        if (role.name != "orchestrator" and role.transport == "tmux"
                and role.lifecycle.mode == "eager" and per_turn_only(policy, role.backend)):
            role.lifecycle = replace(role.lifecycle, mode="on_demand")


def managed_runtime(function):
    @wraps(function)
    def invoke(args):
        binding = project_binding(Path.cwd())
        if binding is None or getattr(args, 'dry_run', False):
            return function(args)
        if getattr(args, 'no_watch', False):
            raise ManagedDenied('managed runtimes require the foreground watcher to enforce Project leases')
        config, credentials, context = binding
        ledger, key = Ledger(config.state_dir), 'project:' + context.config.observability.controller.project_id
        stop = threading.Event()
        from zf.core.state.locks import locked_path
        from zf.integrations.controller.project_lease import release_project, retire_released

        with locked_path(config.state_dir / ('runtime-admission-' + key[8:]), timeout_seconds=15), WorkspaceTransport(config, credentials) as transport:
            policy = current_policy(config, credentials, transport, key[8:])
            previous = ledger.get(key)
            claim = os.environ.get('ZF_CONTROLLER_PROJECT_LEASE')
            if previous and claim != previous['body'].get('lease', {}).get('id'):
                retire_released(ledger, key, transport, policy, credentials, context.state_dir)
                previous = ledger.get(key)
            if previous and previous['status'] == 'draining':
                raise ManagedDenied('Project still has an unresolved draining runtime')
            if previous and previous['status'] in {'starting', 'loaded'}:
                body = previous['body']
                if not claim or claim != body['lease']['id']:
                    raise ManagedDenied('Project already has an unresolved runtime lease')
                lease = transport.request('POST', '/internal/v1/me/execution-leases/' + claim, {
                    'action': 'renew', 'policy_version': policy['version'], 'seconds': config.lease_seconds})
            else:
                identifier = 'project-' + uuid.uuid4().hex
                lease = transport.request('POST', '/internal/v1/me/execution-leases', {
                    'request_id': identifier, 'execution_id': identifier, 'kind': 'project',
                    'project_id': key[8:], 'policy_version': policy['version'], 'seconds': config.lease_seconds})
                body = {'project_id': key[8:], 'policy_version': policy['version'], 'lease': lease,
                        'deployment_id': credentials['deployment_id'], 'generation': credentials['generation']}
            if not (lease.get('executable') or lease.get('status') == 'held'):
                raise ManagedDenied('Project lease is not executable')
            body.update(pid=os.getpid(), owner=process_identity(os.getpid()))
            ledger.insert(key, 'project', 'starting', body)
            ledger.put(key, 'starting', body)

        def watch():
            deadline = time.monotonic() + min(config.lease_seconds, lease['expires_at'] - time.time())
            while not stop.wait(min(5, max(.05, deadline - time.monotonic()))):
                try:
                    if time.monotonic() >= deadline:
                        raise ManagedDenied('Project lease expired')
                    with WorkspaceTransport(config, credentials) as transport:
                        current_policy(config, credentials, transport, key[8:])
                        renewed = transport.request('POST', '/internal/v1/me/execution-leases/' + body['lease']['id'], {
                            'action': 'renew', 'policy_version': policy['version'], 'seconds': config.lease_seconds})
                        if renewed.get('status') != 'held':
                            raise ManagedDenied('Project lease revoked')
                        deadline = time.monotonic() + min(config.lease_seconds, renewed['expires_at'] - time.time())
                except Exception as exc:
                    if isinstance(exc, ManagedDenied) or getattr(getattr(exc, 'response', None), 'status_code', 0) in {401, 403, 409}:
                        from zf.runtime.controller_actions import cli
                        ledger.put(key, 'draining', body)
                        subprocess.run(cli('stop'), cwd=context.project_root, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45, check=False)
                        return
        thread = threading.Thread(target=watch, daemon=True, name='ControllerProjectLease')
        thread.start()
        try:
            return function(args)
        finally:
            stop.set()
            thread.join(timeout=12)
            from zf.runtime.workflow_runtime_start import _runtime_owner
            if not _runtime_owner(context.state_dir):
                previous = ledger.get(key)
                if previous and previous['body'].get('lease', {}).get('id') == body['lease']['id']:
                    try:
                        with WorkspaceTransport(config, credentials) as transport:
                            release_project(transport, body)
                        ledger.put_if_current(previous, 'unloaded', body)
                    except Exception:
                        if previous['status'] != 'unloaded':
                            ledger.put_if_current(previous, 'draining', body)
    return invoke
