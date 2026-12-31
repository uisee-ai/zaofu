"""Release settled task-stage occupants without weakening workspace exclusivity."""
import json
import os
from pathlib import Path
import tempfile

from zf.core.config.schema import RoleConfig
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime import environment_usage
from zf.runtime.task_attempt_runtime import active_task_attempt_identities_for_role
from zf.runtime.workflow_operation import reduce_workflow_operations


_ACTIVE = {'requested', 'reserved', 'running', 'suspended'}


def bind_task_browser_lifetime(
    registry: RoleSessionRegistry, role: RoleConfig, cwd: Path, env_prefix: list[str], argv: list[str],
) -> None:
    """Keep native browser daemons private to one placement and expire idle probes."""
    meta = registry.instance_meta().get(role.instance_id, {})
    key = meta.get('active_task_stage_binding_key')
    if not key or meta.get('active_task_workspace') != str(cwd):
        return
    binding = registry.task_stage_bindings().get(key, {})
    if binding.get('status') != 'active' or binding.get('current_role_instance') != role.instance_id:
        return

    # A session name alone can be reused by other tasks. Keep Unix socket paths
    # short even if the task or temporary directory has a long absolute path.
    parent = Path(tempfile.gettempdir()).resolve()
    if (len(os.fsencode(parent)) > 40 or parent.is_relative_to(cwd)
            or parent.is_relative_to(Path(registry.project_root).resolve())):
        parent = Path('/tmp')
    directory = tempfile.mkdtemp(prefix='zf-ab-', dir=parent)
    browser_env = {'AGENT_BROWSER_SOCKET_DIR': directory, 'AGENT_BROWSER_IDLE_TIMEOUT_MS': '60000'}
    env_prefix.extend(f'{k}={v}' for k, v in browser_env.items())
    if role.backend == 'codex' and role.transport == 'tmux':
        for key, value in browser_env.items():
            argv[1:1] = ['-c', f'shell_environment_policy.set.{key}={json.dumps(value)}']


def _prior_workspace_transferred(runtime, role, prior_path, metadata, operations):
    """A dispatched Verify may own the previous workspace after this writer exited."""
    try:
        if runtime.transport.is_alive(role.instance_id):
            return False
    except Exception:
        return False
    previous = metadata.get(role.instance_id, {})
    writers = [op for op in operations.values()
               if op.get('role_instance') == role.instance_id
               and op.get('task_stage_session_binding') == previous.get('active_task_stage_binding_key')
               and op.get('task_pipeline_stage') == 'impl' and op.get('status') == 'settled'
               and op.get('semantic_verdict') == 'passed' and op.get('call_result_admitted_event_id')]
    if len(writers) != 1 or previous.get('active_task_workspace') != str(prior_path):
        return False
    if any(op.get('role_instance') == role.instance_id and op.get('status') in _ACTIVE
           for op in operations.values()):
        return False
    writer = writers[0]
    identity = ('workflow_run_id', 'task_id', 'task_map_generation',
                'operation_generation', 'workspace_generation')
    if any(writer.get(key) is None for key in identity):
        return False
    for reader in operations.values():
        reader_meta = metadata.get(reader.get('role_instance'), {})
        if (reader.get('role_instance') != role.instance_id
                and reader.get('task_pipeline_stage') == 'verify' and reader.get('status') == 'running'
                and all(reader.get(key) == writer[key] for key in identity)
                and reader.get('task_stage_session_binding')
                and reader.get('task_stage_session_binding') == reader_meta.get('active_task_stage_binding_key')
                and reader_meta.get('active_task_workspace') == str(prior_path)):
            try:
                return bool(runtime.transport.is_alive(reader['role_instance']))
            except Exception:
                return False
    return False


def ensure_stage_workspace_idle(runtime, registry, role, task, run_id, map_id, project_path, prior_path):
    """Only retire a same-task predecessor whose admitted operation and turn ended."""
    from zf.runtime.task_pipeline_runtime import TaskPipelineWaiting

    events = runtime.event_log.read_all()
    operations = reduce_workflow_operations(events)
    bindings = registry.task_stage_bindings()
    metadata = registry.instance_meta()
    for old_role in runtime.all_roles():
        if old_role.instance_id == role.instance_id:
            continue
        meta = metadata.get(old_role.instance_id, {})
        key = str(meta.get('active_task_stage_binding_key') or '')
        bound = bindings.get(key, {})
        if (meta.get('active_task_workspace') != str(project_path)
                or bound.get('workflow_run_id') != run_id or bound.get('task_id') != str(task.id)):
            continue
        owned = [op for op in operations.values() if op.get('role_instance') == old_role.instance_id]
        if any(op.get('status') in _ACTIVE for op in owned):
            continue
        settled = [op for op in owned if op.get('status') == 'settled'
                   and op.get('call_result_admitted_event_id')
                   and op.get('task_stage_session_binding') == key
                   and op.get('workflow_run_id') == run_id and op.get('task_id') == str(task.id)
                   and op.get('task_map_generation') == map_id]
        if not settled or active_task_attempt_identities_for_role(runtime,
                role_name=old_role.name, instance_id=old_role.instance_id):
            continue
        from zf.core.config.provider_registry import get_provider_descriptor

        desc = get_provider_descriptor(old_role.backend)
        expects_turn_close = bool(desc is not None and desc.supports_hooks)
        ids = {op['operation_id'] for op in settled}
        requested = [i for i, event in enumerate(events) if event.type == 'workflow.operation.requested'
                     and event.payload.get('operation_id') in ids]
        if not requested:
            continue
        if expects_turn_close:
            closed = [i for i, event in enumerate(events) if event.type == 'provider.turn.closed'
                      and event.actor == old_role.instance_id]
            if not closed or max(closed) <= max(requested):
                continue
            fence_index = max(closed)
        else:
            # Providers without hooks/turn-close signals (e.g. antigravity)
            # never emit provider.turn.closed; retire once the operation is
            # settled and the worker returned to idle.
            if getattr(runtime, '_last_worker_state', {}).get(old_role.instance_id, 'idle') != 'idle':
                continue
            settled_indices = [
                i for i, event in enumerate(events)
                if event.type == 'workflow.operation.settled'
                and event.payload.get('operation_id') in ids
            ]
            if not settled_indices or max(settled_indices) <= max(requested):
                continue
            fence_index = max(settled_indices)
        if any(event.actor == old_role.instance_id and event.type in {
                'provider.turn.started', 'agent.tool.use', 'codex.hook.pre_tool_use', 'agent.text',
        } for event in events[fence_index + 1:]):
            continue
        # Use the existing lifecycle owner to preserve session and workdir records.
        # The subsequent process-holder probe still rejects surviving children.
        try:
            if runtime.transport.is_alive(old_role.instance_id):
                runtime._suspend_role(old_role, now=runtime._now())
            if runtime.transport.is_alive(old_role.instance_id):
                raise TaskPipelineWaiting('waiting_for_worker_exit', 'predecessor exit is pending')
        except TaskPipelineWaiting:
            raise
        except Exception as exc:
            raise TaskPipelineWaiting('waiting_for_worker_exit', 'predecessor exit cannot be confirmed') from exc
    try:
        candidates = {str(project_path), str(prior_path or '')} - {''}
        if (prior_path and Path(prior_path).resolve() != Path(project_path).resolve()
                and _prior_workspace_transferred(runtime, role, prior_path, metadata, operations)):
            # Verify already crossed the predecessor-exit fence for this exact
            # Task generation. Its lock does not exclude a writer in another Task.
            candidates.discard(str(prior_path))
        for candidate in candidates:
            environment_usage.assert_workspace_idle(Path(candidate))
    except environment_usage.EnvironmentInUse as exc:
        # Only expose actionable guidance, never the holder's paths or command line.
        raise TaskPipelineWaiting('waiting_for_worker_exit',
                                  'A workspace process holder remains. Please check for lingering test processes. '
                                  'Dispatch retries automatically after all holders exit.') from exc
    except (OSError, ValueError) as exc:
        raise TaskPipelineWaiting('waiting_for_worker_exit',
                                  'Cannot confirm process holder exit. Check workspace and process access.') from exc
