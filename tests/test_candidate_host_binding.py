"""Frozen candidate host probes retain reader identity and reject stale authority."""
import json
import subprocess

import pytest

from tests.test_task_host_actions import case, approve
from zf.core.config.schema import ZfConfig, RoleConfig
from zf.core.events import ZfEvent
from zf.core.safety import write_workdir_owner_marker
from zf.runtime.sidecar_refs import write_sidecar_json
from zf.runtime.task_contract_snapshot import write_task_contract_snapshot, build_target_snapshot, write_target_snapshot
from zf.runtime.task_host_manifest import binding, preview, git


@pytest.fixture
def candidate(case):
    service, root, previous = case
    approve(service, preview(service, operation_id='op-1', kind='commit', paths=['probe.py']))
    _, _, contract, _ = binding(service, 'op-1')
    head = git(root, 'rev-parse', 'HEAD')
    subprocess.run(['git', '-C', str(root), 'checkout', '--detach'], check=True, capture_output=True)
    config = ZfConfig(roles=[RoleConfig(name='verify', instance_id='task', role_kind='reader')])
    config.runtime.workdirs.enabled = True
    config.runtime.workdirs.mode = 'worktree'
    config.runtime.workdirs.root = str(service.state_dir / 'workdirs')
    config.runtime.workdirs.required_paths = []
    config.runtime.workdirs.provision_paths = []
    service.config = config
    write_workdir_owner_marker(root.parent, project_name='test', instance_id='task',
        project_root=service.project_root, created_by='test')
    frozen = {'schema_version': 'candidate-freeze-receipt.v1', 'workflow_run_id': 'run-1',
              'task_map_generation': 'map-1', 'pdd_id': 'T1', 'candidate_head_commit': head, 'candidate_ref': 'refs/heads/candidate/T1'}
    frozen_ref = write_sidecar_json(service.state_dir, 'artifacts/freeze.json', frozen,
        kind='candidate_freeze_receipt', schema_version='candidate-freeze-receipt.v1', created_by='test')
    event = service.writer.append(ZfEvent(type='candidate.ready', payload={**frozen, 'freeze_receipt_ref': frozen_ref}))
    contract = {**contract, 'authority_scope': 'candidate', 'contract_revision': 'candidate-r1',
                'verification_owner': 'candidate_verify', 'candidate_event_id': event.id}
    contract['verification_commands'] = [{**row, 'owner': 'candidate_verify', 'reusable': False}
                                         for row in contract['verification_commands']]
    descriptor = write_task_contract_snapshot(service.state_dir, contract)
    target = build_target_snapshot(descriptor, target_commit=head, contract_snapshot=contract)
    target.update(authority_scope='candidate', candidate_ref='refs/heads/candidate/T1',
                  freeze_receipt_ref=frozen_ref['ref'], freeze_receipt_digest=frozen_ref['sha256'])
    target_ref = write_target_snapshot(service.state_dir, target)
    identity = {**previous, 'operation_id': 'candidate-1', 'task_pipeline_stage': '',
                'operation_generation': 0, 'role_instance': 'task', 'request_hash': 'candidate-hash'}
    request = {'output_profile_id': 'candidate-verify', 'target_commit': head, 'result_identity': {
        'contract_snapshot_ref': descriptor['ref'], 'contract_snapshot_digest': descriptor['sha256'],
        'target_snapshot_ref': target_ref['ref'], 'target_snapshot_digest': target_ref['sha256']}}
    req = write_sidecar_json(service.state_dir, 'artifacts/candidate-request.json', {'request': request},
        kind='test', schema_version='test.v1', created_by='test')
    result = write_sidecar_json(service.state_dir, 'artifacts/candidate-result.json',
        {**identity, 'schema_version': 'verification-result.v1', 'verdict': 'blocked', 'target_commit': head},
        kind='test', schema_version='verification-result.v1', created_by='test')
    for kind, extra in [('workflow.operation.requested', {'request_ref': req}),
                        ('fanout.child.dispatched', {'fanout_id': 'fanout', 'child_id': 'reader',
                            'stage_id': 'verify', 'run_id': 'reader-attempt', 'target_ref': 'refs/heads/candidate/T1'}),
                        ('workflow.call.result.admitted', {'semantic_verdict': 'blocked', 'control_result_ref': result}),
                        ('workflow.operation.settled', {})]:
        service.writer.append(ZfEvent(type=kind, origin='kernel', payload={**identity, **extra}))
    return service, root, identity, frozen


@pytest.mark.parametrize('change', ['', 'cause', 'previous', 'role', 'target', 'hash', 'untrusted', 'contract'])
def test_candidate_probe_accepts_only_bound_transport_retry_lineage(candidate, change):
    service, _, identity, frozen = candidate
    events = service.writer.event_log.read_all()
    first = next(e for e in events if e.type == 'fanout.child.dispatched'
                 and e.payload.get('operation_id') == 'candidate-1')
    from zf.runtime.workflow_operation import reduce_workflow_operations
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    op = reduce_workflow_operations(events)['candidate-1']
    request = hydrate_sidecar_ref(service.state_dir, op['request_ref']).payload['request']
    payload = {**first.payload, 'run_id': 'reader-attempt-retry-1', 'retry_of_run_id': 'reader-attempt',
        'payload': {**identity, **request['result_identity'], 'target_commit': request['target_commit']}}
    if change == 'previous': payload['retry_of_run_id'] = 'unrelated'
    if change == 'role': payload['role_instance'] = 'other'
    if change == 'target': payload['payload']['target_commit'] = 'f' * 40
    if change == 'hash': payload['payload']['request_hash'] = 'other'
    if change == 'contract': payload['payload']['contract_snapshot_digest'] = 'f' * 64
    service.writer.append(ZfEvent(type='fanout.child.dispatched', origin='worker' if change == 'untrusted' else 'kernel',
        causation_id='unrelated' if change == 'cause' else first.id, payload=payload))
    if change:
        with pytest.raises(ValueError):
            preview(service, operation_id='candidate-1', kind='verify', command_id='contract-verification')
    else:
        manifest = preview(service, operation_id='candidate-1', kind='verify', command_id='contract-verification')
        assert manifest['operation_id'] == 'candidate-1'
        assert manifest['head'] == request['target_commit']


def test_operator_web_probe_produces_kernel_facts_for_successor_reader(candidate, monkeypatch):
    from dataclasses import replace

    from zf.runtime.task_host_evidence import host_execution_facts
    from zf.runtime.workflow_operation import reduce_workflow_operations
    from zf.web.server import _web_action

    service, _, _, _ = candidate
    manifest = preview(service, operation_id='candidate-1', kind='verify', command_id='contract-verification')
    monkeypatch.setenv('ZF_WEB_ACTION_TOKEN', 'test-operator-token')
    payload = {'manifest': manifest, 'reviewed_digest': manifest['manifest_digest'],
               'approval_ref': 'owner:review-test'}
    result = _web_action(service.state_dir, 'task-host-assist', payload=payload,
                         project_root=service.project_root, config=service.config,
                         authorization=None, x_zf_web_token='test-operator-token')
    assert result['ok'] and result['status'] == 'completed'
    events = service.writer.event_log.read_all()
    source = reduce_workflow_operations(events)['candidate-1']
    facts = host_execution_facts(service.state_dir, source, events)
    assert len(facts) == 1
    assert facts[0]['receipt_ref'] == result['receipt_ref']
    assert facts[0]['command_id'] == manifest['command']['command_id']
    assert facts[0]['execution_origin'] == 'operator_authorized_host'
    assert facts[0]['exit_code'] == 0 and 'probe passed' in facts[0]['output']
    effect = next(e for e in events if e.id == facts[0]['event_id'])
    start = next(e for e in events if e.id == effect.causation_id)
    assert effect.actor == start.actor == 'web'
    assert effect.origin == start.origin == 'kernel'
    for event_id in (start.id, effect.id):
        unattributed = [replace(e, origin='') if e.id == event_id else e for e in events]
        assert host_execution_facts(service.state_dir, source, unattributed) == []


def test_candidate_probe_executes_on_exact_detached_target_without_product_verdict(candidate):
    service, root, _, _ = candidate
    manifest = preview(service, operation_id='candidate-1', kind='verify', command_id='contract-verification')
    assert manifest['branch'] == 'HEAD'
    result = approve(service, manifest)['result']
    assert result['exit_code'] == 0 and result['source_stable']
    assert result['target_commit'] == git(root, 'rev-parse', 'HEAD')
    assert result['operation_id'] == 'candidate-1'
    assert result['product_verdict'] == 'not_evaluated'


@pytest.mark.parametrize('change', ['source', 'branch', 'target', 'generation', 'receipt', 'new_operation', 'paused', 'commit'])
def test_candidate_probe_rejects_changed_authority_or_source_write(candidate, change):
    service, root, identity, frozen = candidate
    if change == 'source': (root / 'probe.py').write_text("print('changed')\n")
    if change == 'branch': subprocess.run(['git', '-C', str(root), 'checkout', 'worker-test'], check=True, capture_output=True)
    if change in {'target', 'generation', 'receipt'}:
        newer = {**frozen, 'candidate_head_commit': 'f' * 40} if change == 'target' else dict(frozen)
        if change == 'generation': newer['task_map_generation'] = 'next-map'
        service.writer.append(ZfEvent(type='candidate.ready', payload=newer))
    if change == 'new_operation':
        service.writer.append(ZfEvent(type='workflow.operation.requested', payload={**identity, 'operation_id': 'next-reader'}))
    if change == 'paused': service.writer.emit('run.paused', payload={'workflow_run_id': 'run-1'})
    with pytest.raises(ValueError):
        preview(service, operation_id='candidate-1', kind='commit' if change == 'commit' else 'verify',
                paths=['probe.py'] if change == 'commit' else [], command_id='contract-verification')


@pytest.mark.parametrize("change", ["", "other", "drift", "alias", "dirty"])
def test_host_probe_binds_only_the_reused_frozen_worktree(candidate, change):
    service, role_path, _, frozen = candidate
    head = frozen["candidate_head_commit"]
    ref = frozen["candidate_ref"]
    git(service.project_root, "update-ref", ref, head + "^" if change == "drift" else head)
    root = service.state_dir / "candidates" / ("T2" if change == "other" else "T1") / "worktree"
    root.parent.mkdir(parents=True)
    actual = root.with_name("real") if change == "alias" else root
    git(service.project_root, "worktree", "move", str(role_path), str(actual))
    if change == "alias":
        root.symlink_to(actual)
    if change == "dirty":
        (root / "unknown.txt").write_text("untracked")
    (role_path.parent / "meta.json").write_text(json.dumps({"reused_workspace_path": str(root)}))
    if change:
        with pytest.raises(ValueError):
            preview(service, operation_id="candidate-1", kind="verify", command_id="contract-verification")
        return
    manifest = preview(service, operation_id="candidate-1", kind="verify", command_id="contract-verification")
    assert manifest["workdir"] == str(root)
    assert approve(service, manifest)["result"]["source_stable"]


@pytest.mark.parametrize("change", ["", "wrong_ref", "dirty", "wrong_path", "no_retry", "override", "moved_head"])
def test_probe_after_restart_uses_only_the_retry_bound_detached_candidate(candidate, change):
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    from zf.runtime.workflow_operation import reduce_workflow_operations

    service, role_path, identity, frozen = candidate
    events = service.writer.event_log.read_all()
    first = next(e for e in events if e.type == "fanout.child.dispatched"
                 and e.payload.get("operation_id") == "candidate-1")
    op = reduce_workflow_operations(events)["candidate-1"]
    request = hydrate_sidecar_ref(service.state_dir, op["request_ref"]).payload["request"]
    nested = {**identity, **request["result_identity"], "target_commit": request["target_commit"]}
    if change == "wrong_path":
        nested["workdir"] = str(service.project_root)
    if change != "no_retry":
        service.writer.append(ZfEvent(type="fanout.child.dispatched", origin="kernel", causation_id=first.id,
            payload={**first.payload, "run_id": "retry", "retry_of_run_id": first.payload["run_id"], "payload": nested}))
    root = service.state_dir / "candidates" / "T1" / "worktree"
    root.parent.mkdir(parents=True)
    head = frozen["candidate_head_commit"]
    git(service.project_root, "update-ref", frozen["candidate_ref"], head + "^" if change == "wrong_ref" else head)
    git(service.project_root, "worktree", "move", str(role_path), str(root))
    meta = {"instance_id": "task", "role_kind": "reader", "git_worktree_created": False}
    if change == "override":
        meta["reused_workspace_path"] = str(service.project_root)
    (role_path.parent / "meta.json").write_text(json.dumps(meta))
    if change == "dirty":
        (root / "unexpected.txt").write_text("unexpected")
    if change == "moved_head":
        git(root, "checkout", "--detach", head + "^")
    args = dict(operation_id="candidate-1", kind="verify", command_id="contract-verification")
    if change:
        with pytest.raises(ValueError):
            preview(service, **args)
        return
    manifest = preview(service, **args)
    assert manifest["workdir"] == str(root)
    assert approve(service, manifest)["result"]["source_stable"]
