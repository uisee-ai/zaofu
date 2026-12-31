"""One installation identity, zero or more explicitly consented Project projections."""

from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from zf.core.config.controller import ControllerObservationConfig
from zf.core.config.loader import ConfigError, load_config
from zf.core.config.project_context import ProjectContext
from zf.core.state.locks import locked_path
from zf.core.workspace.registry import WorkspaceRegistry
from zf.integrations.controller import sync_diagnostics
from zf.integrations.controller.client import collect_project
from zf.integrations.controller.collector import Collector, now
from zf.integrations.controller.installation import Installation, private_read
from zf.integrations.controller.outbox import Outbox, OutboxFull
from zf.integrations.controller.workspace_transport import WorkspaceTransport


PROGRESS_HEARTBEAT_SECONDS = 10


def observation(config, credentials, project_id=''):
    from zf.integrations.controller.runtime_settings import applied
    config = applied(config)
    cloud = ControllerObservationConfig(enabled=True, endpoint=config.endpoint, issuer=config.issuer,
        workspace_id=config.workspace_id, deployment_id=credentials['deployment_id'], project_id=project_id,
        client_id=credentials['client_id'], mode=config.effective_mode, development=config.development,
        interval_seconds=config.interval_seconds, batch_size=config.batch_size,
        max_pending_records=config.max_pending_records, max_pending_bytes=config.max_pending_bytes)
    # Applied-policy metadata is intentionally absent from the Project YAML schema.
    cloud._mode_epoch = config.mode_epoch
    cloud._provider_modes = config.provider_modes
    cloud._cpa_request_namespace = config.cpa_request_namespace
    return cloud


def project_contexts(config, credentials, project_ids):
    from zf.integrations.controller.runtime_settings import applied
    config = applied(config)
    registry = WorkspaceRegistry(workspace=config.workspace)
    contexts, states, roots = [], set(), set()
    for project_id in project_ids:
        entry = registry.get(project_id)
        if entry is None and config.hosting == 'cloud':
            from zf.integrations.controller.project_admission import retired_entry
            entry = retired_entry(config, project_id)
        if entry is None or entry.project_id != project_id:
            raise ValueError('policy requires an exact registered Project ID')
        root, path = Path(entry.root).resolve(), Path(entry.config_path).resolve()
        if config.hosting == 'cloud' and config.project_root.resolve() not in root.parents:
            raise ValueError('cloud Project must live under its private project_root')
        if path != root / 'zf.yaml':
            raise ValueError('Project configuration ownership mismatch')
        project = load_config(path)
        state = Path(project.project.state_dir)
        state = (state if state.is_absolute() else root / state).resolve()
        if config.hosting == 'cloud' and root not in state.parents:
            raise ValueError('cloud Project state must remain inside its private Project root')
        if state in states or root in roots or state == config.state_dir.resolve():
            raise ValueError('Projects must have independent roots and state directories')
        states.add(state)
        roots.add(root)
        cloud = observation(config, credentials, project_id)
        previous = project.observability.controller
        if previous.enabled and any(getattr(previous, name) != getattr(cloud, name)
                for name in ('endpoint', 'issuer', 'workspace_id', 'deployment_id', 'project_id', 'mode')):
            raise ValueError('Project already has a different Controller binding')
        # This overlay belongs only to the read projection. It never modifies a Project's zf.yaml.
        project = replace(project, observability=replace(project.observability, controller=cloud))
        contexts.append(ProjectContext(root, path, project, state))
    return contexts


def apply_policy(config, credentials, transport, installation):
    # Provider admission uses this same short local lock; an old overlay cannot race a mode change.
    with locked_path(installation.path / 'admission', timeout_seconds=15):
        policy, contexts, commands = _apply_policy(config, credentials, transport, installation)
    if config.management == 'managed':
        from zf.integrations.controller.commands import consume_commands
        from zf.integrations.controller.runtime_settings import applied
        consume_commands(applied(config), credentials, transport, policy, contexts, commands)
    return policy, contexts


def _apply_policy(config, credentials, transport, installation):
    from zf.integrations.controller.runtime_settings import applied, overlay, prepare, PolicyNotApplied
    result = transport.request('GET', '/internal/v1/me/control')
    if (result.get('protocol') != 'zfc.control.v1'
            or result.get('deployment_id') != credentials['deployment_id']
            or type(result.get('generation')) is not int or result['generation'] != credentials['generation']):
        raise ValueError('Controller policy identity mismatch')
    policy = result.get('policy')
    if (not isinstance(policy, dict) or policy.get('workspace_id') != config.workspace_id
            or type(policy.get('version')) is not int or policy['version'] < 1
            or not isinstance(policy.get('limits'), dict)
            or not isinstance(policy.get('projects'), list) or len(policy['projects']) > 1000
            or not all(isinstance(p, str) for p in policy['projects'])
            or len(set(policy['projects'])) != len(policy['projects'])):
        raise ValueError('invalid Controller policy')
    error, contexts = None, []
    saved = installation.path / 'policy.json'
    snapshot = {'version': policy['version'], 'projects': policy['projects'],
                'deployment_id': credentials['deployment_id'], 'generation': credentials['generation'],
                'management': policy['limits'].get('management')}
    previous = {}
    if snapshot['management'] == 'managed' or policy['limits'].get('runtime_settings'):
        snapshot.update(capabilities=policy.get('capabilities'), limits=policy['limits'])
    if saved.exists():
        previous = json.loads(private_read(saved))
        if (policy['version'] < previous['version']
                or (policy['version'] == previous['version'] and snapshot != {k: v for k, v in previous.items() if k != 'mode_epoch'}
                    and snapshot['generation'] <= previous['generation'])):
            raise ValueError('policy rollback or same-version conflict')
    capabilities = set(policy.get('capabilities') or [])
    if (snapshot['management'] != config.management
            or (config.management == 'observed' and capabilities != {'observe'})
            or (config.management == 'managed' and ('observe' not in capabilities
                or not capabilities <= {'observe', 'gateway', 'commands', 'budget'}))):
        error = 'unsupported'
    elif config.hosting == 'external' and not set(policy['projects']).issubset(config.projects):
        error = 'local_consent_required'
    else:
        try:
            if config.management == 'managed':
                from zf.integrations.controller.binding import managed_config
                bound = managed_config()
                if bound is None or bound.path.resolve() != config.path.resolve():
                    raise ValueError('managed takeover is required')
            contexts = project_contexts(applied(config), credentials, policy['projects'])
            # Persist each source boundary before reporting the scope as applied.
            for context in contexts:
                Collector(context.state_dir, context.config)
            from zf.integrations.controller.binding import retired_projects
            old_projects = sorted(set(previous.get('projects', [])) | set(policy['projects']) | set(retired_projects(config)))
            error = prepare(config, snapshot, previous,
                lambda: project_contexts(applied(config), credentials, old_projects), credentials)
        except (ConfigError, ValueError, OSError):
            error = 'local_configuration_invalid'
    if error is None:
        from zf.integrations.controller.binding import retired_projects
        retired = set(retired_projects(config)) if config.management == 'managed' else set()
        if saved.exists() and config.management == 'managed':
            retired.update(json.loads(private_read(saved))['projects'])
        retired.difference_update(snapshot['projects'])
        installation.write('retired-projects.json', {'projects': sorted(retired)})
        installation.write('policy.json', snapshot)
        config = overlay(config, snapshot)
        contexts = project_contexts(config, credentials, policy['projects'])
        from zf.core.state.atomic_io import atomic_write_text
        for context in contexts:
            Collector(context.state_dir, context.config)
            pointer = context.state_dir / 'controller' / 'settings-owner.json'
            atomic_write_text(pointer, json.dumps({'config': str(config.path.resolve())}))
            pointer.chmod(0o600)
    transport.request('POST', '/internal/v1/me/control/policy', {
        'protocol': 'zfc.control.v1', 'version': policy['version'], 'applied': error is None, 'error': error,
        **({'settings_digest': policy['limits']['runtime_settings_digest']} if policy['limits'].get('runtime_settings') else {})})
    if error:
        raise PolicyNotApplied('Controller policy was not applied: ' + error)
    if config.management == 'managed' and 'agent_releases' in result:
        from zf.integrations.controller.team_agents import sync
        sync(config, credentials, transport, policy, contexts, result['agent_releases'])
    return policy, contexts, result.get('commands', [])


def heartbeat(outbox, generation, projects, diagnostics=None):
    import zf

    status = outbox.status()
    statuses = [status] + projects
    oldest = min((row['oldest_pending'] for row in statuses if row.get('oldest_pending')), default=None)
    timestamp = now()
    outbox.enqueue('heartbeat:' + outbox.config.deployment_id + ':' + timestamp, timestamp, {
        'kind': 'heartbeat', 'version': time.time_ns(), 'connector_version': 'workspace-runtime-v2',
        'runtime_version': zf.__version__, 'project_id': None, 'coverage': 'zf_event_ledger',
        'coverage_since': status['coverage_since'], 'kernel_status': 'unknown',
        'applied_generation': generation,
        **({'sync_diagnostics': {k: diagnostics[k] for k in sync_diagnostics.WIRE_FIELDS if k in diagnostics}} if diagnostics else {}),
        'pending_records': sum(row['pending_records'] for row in statuses),
        'pending_bytes': sum(row['pending_bytes'] for row in statuses),
        'oldest_pending_at': datetime.fromtimestamp(oldest, timezone.utc).isoformat() if oldest else None})


def synchronize_workspace(config):
    installation = Installation(config)
    with locked_path(installation.path / 'sync', timeout_seconds=15):
        credentials = installation.credentials()
        prior = sync_diagnostics.previous(installation, credentials)
        attempt, started = int(time.time()), time.monotonic()
        try:
            result = _sync(config, installation, credentials, prior)
        except Exception as exc:
            sync_diagnostics.finish(installation, credentials, prior, attempt, started,
                                    error=sync_diagnostics.failure_category(exc))
            raise
        sync_diagnostics.finish(installation, credentials, prior, attempt, started, result=result)
        return result


def _sync(config, installation, credentials, prior):
    from zf.integrations.controller.runtime_settings import applied, PolicyNotApplied
    last_pulse = time.monotonic()
    with WorkspaceTransport(config, credentials) as transport:
        if credentials != installation.decode(json.loads(private_read(installation.path / 'binding.json'))):
            raise ValueError('credentials changed; retry synchronization')
        transport.handshake(receipt_only=True)
        diagnostics = prior if 'sync_diagnostics_v1' in transport.hello.get('capabilities', []) else None
        receipt_only = transport.hello['status'] != 'active'
        policy_error = None
        if receipt_only:
            policy = json.loads(private_read(installation.path / 'policy.json'))
            contexts = project_contexts(applied(config), credentials, policy['projects'])
        else:
            try:
                policy, contexts = apply_policy(config, credentials, transport, installation)
            except PolicyNotApplied as exc:
                if ('execution_drain_required' not in str(exc) and 'local_consent_required' not in str(exc)
                        or not (installation.path / 'policy.json').exists()):
                    # Liveness is independent of policy acceptance. Without this,
                    # one rejected update makes the controller's freshness gate
                    # prevent the owner from submitting its correction.
                    outbox = Outbox(config.state_dir, observation(config, credentials))
                    try:
                        heartbeat(outbox, credentials['generation'], [], diagnostics)
                    except OutboxFull:
                        pass
                    transport.deliver(outbox)
                    raise
                policy_error = str(exc).rsplit(': ', 1)[-1]
                policy = json.loads(private_read(installation.path / 'policy.json'))
                contexts = project_contexts(applied(config), credentials, policy['projects'])
        config = applied(config)
        transport.config = config
        from zf.integrations.controller.binding import retired_projects
        retired = set(retired_projects(config)) - set(policy['projects'])
        contexts += project_contexts(config, credentials, sorted(retired))
        outbox = Outbox(config.state_dir, observation(config, credentials))
        turns = "turn_observation_v1" in transport.hello.get("capabilities", [])
        collectors = [Collector(ctx.state_dir, ctx.config, turns=turns) for ctx in contexts]

        def progress():
            nonlocal last_pulse
            if receipt_only or time.monotonic() - last_pulse < PROGRESS_HEARTBEAT_SECONDS:
                return
            last_pulse = time.monotonic()
            # A stalled scan must stop producing pulses. Use the same durable stream and writer as the final heartbeat.
            try:
                heartbeat(outbox, credentials['generation'], [c.outbox.status() for c in collectors], diagnostics)
            except OutboxFull:
                pass
            # A transient pulse failure must not prevent subsequent Projects from entering their own outboxes.
            import httpx2
            try:
                transport.deliver(outbox)
            except httpx2.TransportError:
                pass
            except httpx2.HTTPStatusError as exc:
                if exc.response.status_code < 500:
                    raise

        rows = []
        for context, collector in zip(contexts, collectors):
            try:
                if receipt_only or collector.cloud.project_id in retired:
                    from zf.core.events import EventLog
                    log = EventLog(context.state_dir / 'events.jsonl')
                    try:
                        for index, event in enumerate(log.read_all(), 1):
                            if event.type in {'agent.usage', 'controller.usage.receipt'}:
                                collector(event)
                            if not receipt_only and index % 64 == 0:
                                progress()
                    finally:
                        log.close()
                    deferred = False
                else:
                    deferred = collect_project(context, collector, heartbeat=False, progress=progress)
                status = transport.deliver(collector.outbox)
                rows.append({'project_id': collector.cloud.project_id,
                             'status': 'quarantined' if status['quarantined_records'] else 'synchronized',
                             'collection_deferred': deferred, **status})
            except Exception as exc:
                # Keep receipts, continue other Projects, and never print provider or credential bodies.
                rows.append({'project_id': collector.cloud.project_id, 'status': 'delivery_failed',
                             'error_type': type(exc).__name__, **collector.outbox.status()})
            progress()
        try:
            if not receipt_only:
                heartbeat(outbox, credentials['generation'], rows, diagnostics)
        except OutboxFull:
            pass  # A full queue must still drain; the next watch iteration reports a fresh heartbeat.
        status = transport.deliver(outbox)
        health_failures = 0
        if not receipt_only:
            from zf.integrations.controller.health import deliver
            for state_dir in [config.state_dir] + [context.state_dir for context in contexts]:
                health_failures += deliver(state_dir, transport)
        unresolved = 0
        if config.management == 'managed':
            from zf.integrations.controller.execution import reconcile_executions
            unresolved = reconcile_executions(config, credentials, transport, contexts)
            if not receipt_only:
                from zf.integrations.controller.maintenance import maintain
                maintain(config, credentials, transport, [ctx for ctx in contexts
                    if ctx.config.observability.controller.project_id not in retired], unresolved,
                    observation_contexts=contexts, delivery_incomplete=bool(policy_error or health_failures or
                        any(r["status"] != "synchronized" or r.get("collection_deferred") for r in rows)))
    complete = policy_error is None and all(row['status'] == 'synchronized' for row in rows) and not status['quarantined_records']
    return {'status': 'synchronized' if complete else 'partial',
            'policy_error': policy_error,
            'health_delivery_failures': health_failures,
            'workspace_id': config.workspace_id, 'deployment_id': credentials['deployment_id'],
            'management': config.management, 'policy_version': policy['version'], 'projects': rows,
            'unapproved_projects': sorted(set(config.projects) - set(policy['projects'])),
            'deployment_outbox': status, 'unresolved_executions': unresolved}


def workspace_status(config):
    installation = Installation(config)
    if not (installation.path / 'binding.json').exists():
        return {'status': 'unenrolled', 'workspace_id': config.workspace_id, 'online_verified': False}
    credentials = installation.credentials()
    result = installation.summary(credentials)
    result['sync_diagnostics'] = sync_diagnostics.previous(installation, credentials) or None
    policy = installation.path / 'policy.json'
    if policy.exists():
        result['last_applied_policy'] = json.loads(private_read(policy))
    return result
