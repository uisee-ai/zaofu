"""Immutable worker progress evidence, never a second Task state or verdict."""
from __future__ import annotations

import json
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from zf.core.config.product_acceptance_agent import PRODUCT_AGENT
from zf.core.events import EventWriter, ZfEvent
from zf.core.state.locks import locked_path
from zf.core.task.store import TaskStore
from zf.runtime.call_result_envelope import write_immutable_json_sidecar, canonical_json_sha256
from zf.runtime.artifact_input_index import load_attempt_source_manifest
from zf.runtime.artifact_input_lifecycle import input_lifecycle
from zf.runtime.recovery_attempt_facts import recovery_attempt_facts
from zf.runtime.result_submit import SemanticResultSubmitService
from zf.runtime.sidecar_refs import hydrate_sidecar_ref

SCHEMA = 'worker-work-record.v1'


def authorize_work_record(service: SemanticResultSubmitService, operation_id: str, role: str, credential: str):
    operation, request = service.authorize_running_operation(operation_id, role_instance=role, credential=credential)
    if operation.get('operation_type') == 'fanout_reader_child':
        from zf.runtime.reader_work_record import reader_work_record_binding
        return reader_work_record_binding(service.state_dir, service.event_log.read_all(), operation, role)
    task = TaskStore(service.state_dir / 'kanban.json').get(str(operation.get('task_id') or ''))
    if task is None or task.assigned_to != role or task.status != 'in_progress':
        raise ValueError('work record requires the current active Task assignee')
    from zf.runtime.task_run_binding import canonical_task_run
    run_id, _ = canonical_task_run(task, service.event_log.read_all())
    if run_id != operation.get('workflow_run_id'):
        raise ValueError('work record canonical Task Run mismatch')
    facts = recovery_attempt_facts(service.state_dir, task, run_id=run_id, operation_id=operation_id)
    identity = facts.get('identity', {})
    if (facts['status'] != 'bound' or identity.get('operation_id') != operation_id or identity.get('instance_id') != role
            or identity.get('status') not in {'prepared','sent','running'} or not identity.get('lease_id')):
        raise ValueError('work record canonical attempt/lease mismatch')
    try:
        expiry = datetime.fromisoformat(str(identity['lease_expires_at']))
        if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
            raise ValueError('expired')
    except (ValueError, KeyError):
        raise ValueError('work record requires an unexpired canonical lease') from None
    manifest = load_attempt_source_manifest(service.state_dir, str(operation.get('active_attempt_id') or ''))
    if (manifest.get('task_id') != task.id or manifest.get('dispatch_id') != task.active_dispatch_id
            or manifest.get('workflow_run_id') != operation.get('workflow_run_id')
            or input_lifecycle(manifest, service.event_log.read_all(), state_dir=service.state_dir)['requires_rebind']):
        raise ValueError('work record input version needs controlled rebind')
    workdir = _operation_workdir(service.event_log.read_all(), operation, request, identity=identity)
    binding = {'workflow_run_id': manifest['workflow_run_id'], 'task_id': task.id,
        'operation_id': operation_id, 'attempt_id': manifest['attempt_id'], 'dispatch_id': task.active_dispatch_id,
        'canonical_attempt_id': identity['attempt_id'], 'lease_id': identity['lease_id'],
        'actor': role, 'workdir': str(workdir), 'manifest_digest': canonical_json_sha256(manifest)}
    return binding, manifest, workdir


def _fanout_writer_workdir(events, operation, request, identity) -> Path:
    """Bind physical placement to both the operation and the Task transport."""
    from zf.runtime.fanout_identity import fanout_current_status

    fanout, child = request.get('fanout_id'), request.get('child_id')
    if not fanout or not child or not identity:
        raise ValueError('work record requires fanout child and transport identity')
    status = fanout_current_status(events, fanout)
    if not status.known or not status.current:
        raise ValueError('work record fanout is stale or unknown')
    expected = {key: operation.get(key) for key in (
        'workflow_run_id', 'task_id', 'operation_id', 'dispatch_id', 'role_instance')}
    transport = {**expected, 'attempt_id': identity.get('attempt_id'), 'lease_id': identity.get('lease_id')}
    expected.update(attempt_id=operation.get('active_attempt_id'), run_id=operation.get('dispatch_id'),
                    lease_id=identity.get('lease_id'), fanout_id=fanout, child_id=child,
                    stage_id=request.get('stage_id'), request_hash=operation.get('request_hash'))
    if request.get('task_map_generation'):
        expected['task_map_generation'] = request['task_map_generation']
    if (not all(transport.values()) or not all(expected.values())
            or not operation.get('lease_id') or operation['lease_id'] != request.get('lease_id')
            or operation.get('active_attempt_id') != request.get('active_attempt_id')):
        raise ValueError('work record fanout identity mismatch')
    sent = False
    pinned = None
    for event in events:
        if event.origin != 'kernel':
            continue
        payload = event.payload
        if event.type == 'task.attempt.sent' and payload.get('operation_id') == operation['operation_id']:
            sent = event.task_id == expected['task_id'] and all(payload.get(k) == v for k, v in transport.items())
            pinned = None
        if payload.get('fanout_id') != fanout:
            continue
        if event.type in {'fanout.cancelled', 'fanout.timed_out', 'fanout.aggregate.completed'}:
            raise ValueError('work record fanout is closed')
        if payload.get('child_id') != child:
            continue
        if event.type in {'fanout.child.completed', 'fanout.child.failed', 'fanout.child.queued'}:
            pinned = None
        if event.type != 'fanout.child.dispatched':
            continue
        if payload.get('operation_id') != operation['operation_id']:
            pinned = None
            continue
        if (not sent or event.task_id not in (None, '', expected['task_id'])
                or any(payload.get(k) != v for k, v in expected.items())):
            raise ValueError('work record fanout dispatch identity mismatch')
        raw = payload.get('workdir')
        if not isinstance(raw, str) or not Path(raw).is_absolute() or (pinned and raw != pinned):
            raise ValueError('work record fanout dispatch workdir mismatch')
        pinned = raw
    if (not pinned or not Path(pinned).is_dir() or Path(pinned).resolve() != Path(pinned)
            or (request.get('workdir') and Path(request['workdir']).resolve() != Path(pinned))):
        raise ValueError('work record requires an available pinned fanout workdir')
    return Path(pinned)


def _operation_workdir(events, operation, request, *, identity=None) -> Path:
    """Physical placement comes from the exact kernel dispatch, not request hashing."""
    from zf.runtime.worker_execution_envelope import normalize_worker_execution_envelope

    if operation.get('operation_type') == 'fanout_writer_child':
        return _fanout_writer_workdir(events, operation, request, identity)
    raw = str(request.get('workdir') or '')
    dispatches = [event for event in events
                  if event.type == 'task.pipeline.stage.dispatched' and event.origin == 'kernel'
                  and event.payload.get('operation_id') == operation['operation_id']
                  and event.payload.get('dispatch_id') == operation.get('dispatch_id')]
    if dispatches:
        event = dispatches[-1]
        payload = event.payload
        expected = {key: operation.get(key) for key in (
            'workflow_run_id', 'task_id', 'operation_id', 'dispatch_id', 'lease_id', 'role_instance')}
        expected['attempt_id'] = operation.get('active_attempt_id')
        expected.update({key: request[key] for key in (
            'task_map_generation', 'task_pipeline_stage', 'operation_generation',
            'workspace_generation', 'placement_epoch', 'task_stage_session_binding') if key in request})
        if operation.get('task_pipeline_stage'):
            # The immutable request may precede a relocation. The reducer binds
            # the current epoch to matching kernel sent/start facts.
            epoch = operation.get('placement_epoch')
            if not isinstance(epoch, int) or isinstance(epoch, bool) or epoch <= 0:
                raise ValueError('work record requires an attested current placement')
            expected['placement_epoch'] = epoch
        if event.task_id != expected['task_id'] or any(
            value in (None, '') or str(payload.get(key)) != str(value) for key, value in expected.items()
        ):
            raise ValueError('work record dispatch identity mismatch')
        envelope = normalize_worker_execution_envelope(payload.get('worker_execution_envelope'))
        if not envelope.get('envelope_digest') or any(
            str(payload.get(key)) != str(value) for key, value in envelope['identity'].items()
        ) or envelope['routing']['role_instance'] != expected['role_instance']:
            raise ValueError('work record dispatch envelope identity mismatch')
        pinned = envelope['workspace']['workdir']
        if payload.get('workdir') != pinned or (raw and Path(raw).resolve() != Path(pinned).resolve()):
            raise ValueError('work record dispatch workdir mismatch')
        if not Path(pinned).is_absolute():
            raise ValueError('work record dispatch workdir must be absolute')
        raw = pinned
    elif request.get('task_stage_session_binding'):
        raise ValueError('work record requires the current kernel dispatch')
    if not raw or not Path(raw).is_dir():
        raise ValueError('operation has no available pinned workdir')
    return Path(raw).resolve()


def _read_scoped(workdir: Path, file: Path, limit: int, *, product_observations: bool = False) -> bytes:
    import os
    import stat
    path = file.absolute()
    try:
        relative = path.relative_to(workdir)
    except ValueError:
        raise ValueError('work record file is outside the pinned workdir') from None
    if '..' in relative.parts or not relative.parts or '.git' in relative.parts or any(part.startswith('.env') for part in relative.parts):
        raise ValueError('work record file path is not allowed')
    directory = os.open(workdir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in relative.parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError('work record evidence must be a regular file')
            raw = stream.read(limit+1)
    finally:
        os.close(directory)
    if len(raw) > limit:
        raise ValueError('work record payload exceeds byte budget')
    from zf.core.security.redaction import redact_text
    text = raw.decode('utf-8')
    if redact_text(text, product_observations=product_observations) != text:
        raise ValueError('work record contains sensitive material')
    return raw


def publish_work_record(*, state_dir: Path, event_log, operation_id: str, role: str, credential: str,
                        request_id: str, record_file: Path | None = None,
                        record_body: dict[str, Any] | None = None) -> dict[str, Any]:
    if not request_id or len(request_id) > 128:
        raise ValueError('work record requires a bounded idempotency request id')
    service = SemanticResultSubmitService(state_dir=state_dir, event_log=event_log, event_writer=EventWriter(event_log))
    with locked_path(state_dir / 'work-records' / hashlib.sha256(operation_id.encode()).hexdigest()):
        binding, manifest, workdir = authorize_work_record(service, operation_id, role, credential)
        reader = binding.get('record_scope') == 'reader_result_scratch'
        observations = reader and role == PRODUCT_AGENT
        if (record_file is None) == (record_body is None):
            raise ValueError('work record requires exactly one file or JSON body')
        if record_file is not None:
            if reader and record_file.absolute() != workdir / binding['result_scratch_ref']:
                raise ValueError('Reader work record must use its signed result scratch')
            body = json.loads(_read_scoped(workdir, record_file, 16384, product_observations=observations))
        else:
            from zf.core.security.redaction import redact_text
            raw = json.dumps(record_body, ensure_ascii=False)
            if len(raw.encode('utf-8')) > 16384 or redact_text(raw, product_observations=observations) != raw:
                raise ValueError('work record body exceeds byte budget or contains sensitive material')
            body = json.loads(raw)
        if (not isinstance(body, dict) or set(body) - {'report_draft'} !=
                {'completed_actions','pending','next_step','evidence_files'}):
            raise ValueError('work record requires completed_actions, pending, next_step and evidence_files')
        if 'report_draft' in body and (not isinstance(body['report_draft'], str) or len(body['report_draft']) > 8192):
            raise ValueError('invalid work record report_draft')
        if reader and body['evidence_files']:
            raise ValueError('Reader checkpoint evidence must be cited in its draft; file capture is not authorized')
        for key in ('completed_actions','pending','evidence_files'):
            if (not isinstance(body[key], list) or len(body[key]) > 16
                    or any(not isinstance(v, str) or not v.strip() or len(v) > 1024 for v in body[key])):
                raise ValueError(f'invalid work record {key}')
        if not isinstance(body['next_step'], str) or not body['next_step'].strip() or len(body['next_step']) > 2048:
            raise ValueError('invalid work record next_step')
        captured = []
        for file in body['evidence_files']:
            relative = Path(file)
            if relative.is_absolute() or '..' in relative.parts:
                raise ValueError('evidence file must be relative to the workdir')
            raw = _read_scoped(workdir, workdir / file, 65536)
            captured.append((file, raw))
        payload_digest = canonical_json_sha256({'body': body, 'evidence': [
            {'path': file, 'sha256': hashlib.sha256(raw).hexdigest()} for file, raw in captured]})
        previous = [event for event in event_log.read_all() if event.type == 'worker.work_record.published'
                    and event.origin == 'kernel' and event.actor == role
                    and event.payload.get('operation_id') == operation_id and event.payload.get('request_id') == request_id]
        if previous:
            event = previous[-1]
            prior = hydrate_sidecar_ref(state_dir, event.payload['work_record_ref']).payload
            if prior['binding'] != binding or prior['payload_digest'] != payload_digest:
                raise ValueError('work record idempotency conflict')
            for evidence_ref in prior['evidence_refs']:
                hydrate_sidecar_ref(state_dir, evidence_ref)
            return {'event_id': event.id, 'work_record_ref': event.payload['work_record_ref'], 'replayed': True}
        evidence = []
        for file, raw in captured:
            # Preserve evidence bytes exactly in an immutable envelope. No claim
            # that a worker-produced log is an independent Verify result.
            import base64
            ref = write_immutable_json_sidecar(state_dir, {'schema_version':'work-record-evidence.v1',
                'path': file, 'sha256': hashlib.sha256(raw).hexdigest(), 'body_base64': base64.b64encode(raw).decode()},
                root='work-records/evidence', kind='work_record_evidence', schema_version='work-record-evidence.v1', created_by=role)
            evidence.append(ref)
        record = {'schema_version': SCHEMA, 'binding': binding, 'request_id': request_id,
            'payload_digest': payload_digest, 'completed_actions': body['completed_actions'], 'pending': body['pending'],
            'next_step': body['next_step'], 'evidence_refs': evidence,
            'claims_status': 'worker_report_unverified', 'authorizes_execution': False}
        if 'report_draft' in body:
            record['report_draft'] = body['report_draft']
        descriptor = write_immutable_json_sidecar(state_dir, record, root='work-records', kind='worker_work_record',
            schema_version=SCHEMA, created_by=role)
        current, _, _ = authorize_work_record(service, operation_id, role, credential)
        if binding != current:
            raise ValueError('work record binding changed before publication')
        event = service.event_writer.append(ZfEvent(type='worker.work_record.published', actor=role,
            task_id=binding['task_id'], origin='kernel', payload={
                **binding, 'request_id': request_id, 'work_record_ref': descriptor, 'payload_digest': payload_digest}))
        return {'event_id': event.id, 'work_record_ref': descriptor, 'replayed': False}


def current_work_record(state_dir: Path, events: list, manifest: dict, actor: str) -> dict:
    if (manifest.get('handoff_authority_contract') or {}).get('operation_type') == 'fanout_reader_child':
        from zf.runtime.reader_work_record import current_reader_work_record
        return current_reader_work_record(state_dir, events, manifest, actor)
    unavailable = {'status':'unavailable', 'authorizes_execution':False}
    task = TaskStore(state_dir / 'kanban.json').get(manifest.get('task_id',''))
    facts = recovery_attempt_facts(state_dir, task, run_id=manifest.get('workflow_run_id',''))
    identity = facts.get('identity', {})
    if task is None or task.active_dispatch_id != manifest.get('dispatch_id') or task.assigned_to != actor or facts['status'] != 'bound':
        return unavailable
    from zf.runtime.task_run_binding import canonical_task_run
    from zf.runtime.workflow_operation import reduce_workflow_operations
    operation = reduce_workflow_operations(events).get(identity.get('operation_id'), {})
    if (task.status != 'in_progress' or canonical_task_run(task, events)[0] != manifest.get('workflow_run_id')
            or operation.get('status') != 'running' or operation.get('active_attempt_id') != manifest['attempt_id']
            or operation.get('role_instance') != actor):
        return unavailable
    for event in reversed(events):
        if event.type != 'worker.work_record.published' or event.payload.get('attempt_id') != manifest['attempt_id']:
            continue
        if event.origin != 'kernel' or event.actor != actor or event.payload.get('operation_id') != identity.get('operation_id'):
            continue
        try:
            ref = event.payload['work_record_ref']
            record = hydrate_sidecar_ref(state_dir, ref).payload
            binding = record['binding']
            if (record.get('schema_version') != SCHEMA or binding.get('actor') != actor
                    or binding.get('operation_id') != identity.get('operation_id')
                    or binding.get('attempt_id') != manifest['attempt_id'] or binding.get('manifest_digest') != canonical_json_sha256(manifest)
                    or binding.get('canonical_attempt_id') != identity.get('attempt_id') or binding.get('lease_id') != identity.get('lease_id')
                    or binding.get('dispatch_id') != task.active_dispatch_id or not Path(binding.get('workdir','')).is_dir()
                    or input_lifecycle(manifest, events, state_dir=state_dir)['requires_rebind']):
                return unavailable
            for evidence in record['evidence_refs']:
                hydrate_sidecar_ref(state_dir, evidence)
            # Short navigation in the pack; full semantic record remains pinned.
            return {'status':'bound','authorizes_execution':False,'claims_status':'worker_report_unverified',
                'event_id':event.id,'operation_id':identity.get('operation_id'),'work_record_ref':ref,
                'completed_count':len(record['completed_actions']),'pending_count':len(record['pending']),
                'next_step':record['next_step'][:512], 'next_step_complete':len(record['next_step']) <= 512}
        except (OSError, ValueError, KeyError, TypeError):
            return unavailable  # Never silently resurrect an older good record.
    return unavailable
