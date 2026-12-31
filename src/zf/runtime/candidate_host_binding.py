"""Exact frozen-candidate authority for reviewed host probes, never source writes."""
import json
from pathlib import Path

from zf.core.events import ZfEvent
from zf.core.safety import assert_owned_workdir
from zf.runtime.candidate_plan_recovery import candidate_recovery_superseded
from zf.runtime.candidate_verification_authority import _latest_frozen_candidate
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_contract_snapshot import descriptor_from_payload, hydrate_task_contract_snapshot, hydrate_target_snapshot
from zf.runtime.workdirs import WorkdirManager, WorkdirPlan


def _validate_dispatch_lineage(dispatches, op, identity, target):
    if not dispatches or dispatches[0].payload.get('role_instance') != op['role_instance']:
        raise ValueError('candidate reader lacks a bound dispatch workspace')
    first = dispatches[0]
    by_run = {first.payload.get('run_id'): first}
    for dispatched in dispatches[1:]:
        p = dispatched.payload
        previous = by_run.get(p.get('retry_of_run_id'))
        nested = p.get('payload') or {}
        scopes = ('fanout_id', 'child_id', 'stage_id', 'workflow_run_id', 'role_instance', 'target_ref')
        pins = ('contract_snapshot_ref', 'contract_snapshot_digest', 'target_snapshot_ref', 'target_snapshot_digest')
        if (dispatched.origin != 'kernel' or previous is None or dispatched.causation_id != previous.id
                or not p.get('run_id') or p['run_id'] in by_run
                or any(not first.payload.get(k) or p.get(k) != first.payload[k] for k in scopes)
                or nested.get('operation_id') != op['operation_id']
                or nested.get('request_hash') != op['request_hash']
                or nested.get('workflow_run_id') != op['workflow_run_id']
                or nested.get('task_map_generation') != op['task_map_generation']
                or nested.get('target_commit') != target['target_commit']
                or any(not identity.get(k) or nested.get(k) != identity[k] for k in pins)):
            raise ValueError('candidate reader dispatch retry is not bound to its original authority')
        by_run[p['run_id']] = dispatched


def binding(service, op, request, events, operations):
    if (op.get('status') != 'settled' or not op.get('call_result_admitted_event_id')
            or op.get('semantic_verdict') not in {'blocked', 'failed', 'abstained'}):
        raise ValueError('candidate host probe requires a settled admitted unavailable verification')
    result = hydrate_sidecar_ref(service.state_dir, op.get('admitted_control_result_ref') or {}).payload
    if (result.get('schema_version') != 'verification-result.v1'
            or result.get('verdict') not in {'blocked', 'failed', 'abstained'}
            or any(result.get(k) != op.get(k) for k in ('operation_id', 'task_id', 'workflow_run_id', 'request_hash'))):
        raise ValueError('candidate verification result identity is invalid')
    run = build_run_admission_projection(events).runs.get(op['workflow_run_id'])
    if run is None or run.status != 'running':
        raise ValueError('candidate host probe requires a running admitted Run')
    requests = [e for e in events if e.type == 'workflow.operation.requested'
                and e.payload.get('role_instance') == op['role_instance']]
    if not requests or requests[-1].payload.get('operation_id') != op['operation_id']:
        raise ValueError('candidate reader has a newer operation')
    if any(other.get('operation_id') != op['operation_id']
           and other.get('role_instance') == op['role_instance']
           and other.get('status') in {'requested', 'reserved', 'running', 'suspended'}
           for other in operations.values()):
        raise ValueError('candidate reader is still owned by another operation')
    identity = request['result_identity']
    contract, target, freeze, receipt = _frozen_target(service, events, op, identity, request.get('target_commit'))
    if result.get('target_commit') != target.get('target_commit'):
        raise ValueError('candidate freeze or target is no longer current')
    dispatches = [e for e in events if e.type == 'fanout.child.dispatched'
                  and e.payload.get('operation_id') == op['operation_id']]
    _validate_dispatch_lineage(dispatches, op, identity, target)
    role = next((r for r in service.config.roles if r.instance_id == op['role_instance']), None)
    if role is None:
        raise ValueError('candidate reader role is no longer configured')
    manager = WorkdirManager(state_dir=service.state_dir, project_root=service.project_root, config=service.config)
    plan = manager.plan(role)
    if not plan.enabled or plan.mode != 'worktree' or plan.role_kind != 'reader':
        raise ValueError('candidate host probe requires the configured reader worktree')
    dispatched_nested = (dispatches[-1].payload.get('payload') or {}) if dispatches else {}
    dispatched_workdir = str(
        dispatched_nested.get('workdir')
        or (dispatches[-1].payload.get('workdir') if dispatches else '')
        or request.get('workdir')
        or ''
    ).strip()
    from zf.runtime.reader_snapshots import ReaderSnapshotPool

    pool = ReaderSnapshotPool(state_dir=service.state_dir, project_root=service.project_root, config=service.config)
    if dispatched_workdir and pool.find_snapshot_dir(Path(dispatched_workdir)) is not None:
        root = Path(dispatched_workdir)
        snap_dir = pool.find_snapshot_dir(root)
        assert snap_dir is not None
        if pool.is_snapshot_tainted(snap_dir):
            raise ValueError('candidate reader snapshot is tainted by source mutation')
        assert_owned_workdir(snap_dir, state_dir=service.state_dir)
    else:
        assert_owned_workdir(Path(plan.workdir), state_dir=service.state_dir)
        root = manager.effective_project_path(role)
        if root != Path(plan.project_path):
            # Reader activation can reuse a detached candidate. Never trust a
            # metadata override or fall back to the operator's checkout.
            pdd = receipt.get('pdd_id')
            # Boot can reset the role slot while a pinned reader retry retains
            # the detached candidate. Never probe the project checkout.
            if root == service.project_root and len(dispatches) > 1 and not dispatched_workdir:
                meta_path = Path(plan.workdir) / 'meta.json'
                try:
                    meta = json.loads(meta_path.read_text(encoding='utf-8'))
                except (OSError, ValueError) as exc:
                    raise ValueError('candidate reader metadata is unavailable') from exc
                if (not isinstance(meta, dict) or meta_path.is_symlink()
                        or meta.get('instance_id') != op['role_instance'] or meta.get('role_kind') != 'reader'
                        or meta.get('git_worktree_created') is not False or meta.get('reused_workspace_path')
                        or Path(plan.project_path).exists() or Path(plan.project_path).is_symlink()
                        or any(d.payload.get('workdir') or (d.payload.get('payload') or {}).get('workdir')
                               for d in dispatches)):
                    raise ValueError('candidate reader slot is not an unbound restart slot')
                root = service.state_dir / 'candidates' / str(pdd) / 'worktree'
            _validate_reuse(service, op, target, freeze, receipt, root, dispatches[-1].payload.get('target_ref'))
        if dispatched_workdir and Path(dispatched_workdir) != root:
            raise ValueError('candidate dispatch workspace differs from reader checkout')
    _validate_checkout(service, root, target['target_commit'])
    return op, request, contract, root


def _frozen_target(service, events: list[ZfEvent], op: dict, identity: dict,
                   target_commit: str) -> tuple[dict, dict, ZfEvent, dict]:
    expected = {k: op[k] for k in ('workflow_run_id', 'task_id', 'task_map_generation')}
    contract = hydrate_task_contract_snapshot(service.state_dir, descriptor_from_payload(identity), expected=expected)
    target = hydrate_target_snapshot(service.state_dir,
        {'ref': identity['target_snapshot_ref'], 'sha256': identity['target_snapshot_digest']},
        expected={**expected, 'contract_snapshot_digest': identity['contract_snapshot_digest']})
    freeze = _latest_frozen_candidate(events, op['workflow_run_id'])
    if (contract.get('authority_scope') != 'candidate' or target.get('authority_scope') != 'candidate'
            or freeze is None or freeze.payload.get('task_map_generation') != op['task_map_generation']
            or freeze.payload.get('candidate_head_commit') != target.get('target_commit')
            or freeze.payload.get('candidate_ref') != target.get('candidate_ref')
            or target_commit != target.get('target_commit')):
        raise ValueError('candidate freeze or target is no longer current')
    if candidate_recovery_superseded(events, freeze, op['workflow_run_id']):
        raise ValueError('candidate recovery target superseded')
    descriptor = freeze.payload.get('freeze_receipt_ref') or {}
    if (descriptor.get('ref') != target.get('freeze_receipt_ref')
            or descriptor.get('sha256') != target.get('freeze_receipt_digest')):
        raise ValueError('candidate freeze receipt differs from dispatched target')
    receipt = hydrate_sidecar_ref(service.state_dir, descriptor).payload
    return contract, target, freeze, receipt


def _validate_reuse(service, op: dict, target: dict, freeze: ZfEvent, receipt: dict,
                    root: Path, target_ref: str) -> None:
    from zf.runtime.task_host_manifest import git

    pdd = receipt.get('pdd_id')
    ref = str(target.get('candidate_ref') or '')
    if (not isinstance(pdd, str) or pdd in ('', '.', '..') or Path(pdd).name != pdd
            or freeze.payload.get('pdd_id') != pdd or op['task_id'] != pdd
            or ref != f'refs/heads/{service.config.runtime.git.candidate_branch_prefix}/{pdd}'
            or receipt.get('candidate_ref') != ref or receipt.get('candidate_head_commit') != target['target_commit']
            or target_ref != ref
            or root != service.state_dir / 'candidates' / pdd / 'worktree'
            or git(service.project_root, 'rev-parse', '--verify', ref) != target['target_commit']):
        raise ValueError('candidate reuse differs from frozen workspace')


def _validate_checkout(service, root: Path, target_commit: str) -> None:
    from zf.runtime.task_host_manifest import git

    if root.resolve() != root or not root.is_relative_to(service.state_dir.resolve()):
        raise ValueError('candidate worktree path is not owned')
    if (Path(git(root, 'rev-parse', '--show-toplevel')).resolve() != root
            or git(root, 'rev-parse', '--path-format=absolute', '--git-common-dir') != git(
                service.project_root, 'rev-parse', '--path-format=absolute', '--git-common-dir')
            or git(root, 'rev-parse', 'HEAD') != target_commit
            or git(root, 'rev-parse', '--abbrev-ref', 'HEAD') != 'HEAD'):
        raise ValueError('candidate reader must be detached at the exact frozen repository target')


def reader_dependency_checkout(service, events: list[ZfEvent], payload: dict, plan: WorkdirPlan) -> Path:
    """Resolve a declared Reader reuse from the current freeze, never from a metadata path alone."""
    from zf.runtime.task_host_manifest import git

    slot = Path(plan.workdir)
    metadata = slot / 'meta.json'
    if slot.resolve() != slot or not slot.is_relative_to(service.state_dir.resolve()) or metadata.is_symlink():
        raise ValueError('unsafe Reader workspace metadata')
    meta = json.loads(metadata.read_text(encoding='utf-8')) if metadata.is_file() else {}
    if not isinstance(meta, dict):
        raise ValueError('invalid Reader workspace metadata')
    if not meta.get('reused_workspace_path') and meta.get('checkout_policy') != 'reuse_candidate_worktree':
        return Path(plan.project_path)

    _, target, freeze, receipt = _frozen_target(service, events, payload, payload, payload['target_commit'])
    role = payload['role_instance']
    marker = assert_owned_workdir(slot, state_dir=service.state_dir)
    root = service.state_dir / 'candidates' / payload['task_id'] / 'worktree'
    if (marker.instance_id != role or marker.project_root != str(service.project_root.resolve())
            or meta.get('instance_id') != role or meta.get('role_kind') != 'reader'
            or meta.get('checkout_policy') != 'reuse_candidate_worktree'
            or meta.get('git_worktree_created') is not False
            or meta.get('source_commit') != target['target_commit']
            or meta.get('project_path') != str(root) or meta.get('reused_workspace_path') != str(root)
            or target.get('candidate_event_id') != freeze.id or receipt.get('status') != 'frozen'
            or any(receipt.get(k) != freeze.payload.get(k) for k in ('freeze_id', 'workflow_run_id', 'task_map_generation'))
            or (payload.get('target_ref') and payload['target_ref'] != target['candidate_ref'])):
        raise ValueError('candidate dependency checkout differs from the pinned Reader')
    _validate_reuse(service, payload, target, freeze, receipt, root, meta.get('target_ref'))
    _validate_checkout(service, root, target['target_commit'])
    if git(root, 'status', '--porcelain', '--untracked-files=all'):
        raise ValueError('candidate dependency checkout is dirty')
    return root
