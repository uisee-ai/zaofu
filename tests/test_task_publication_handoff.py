"""A published Impl must carry authorized execution facts before reassessment."""
import subprocess

import pytest

from tests.test_host_verification import policy
from tests.test_task_host_actions import case
from tests.test_task_publication import prepare
from tests.test_task_publication_batch import batch, commits
from zf.core.config.schema import RuntimeRecoveryAuthorization
from zf.runtime.host_verification import reconcile_host_verification
from zf.runtime.recovery_authorization import run_grant_fields
from zf.runtime.run_manager import run_manager_tick
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_host_evidence import host_execution_facts
from zf.runtime.task_host_manifest import git
from zf.runtime.task_publication import reconcile_task_publication
from zf.runtime.workflow_operation import reduce_workflow_operations


def retries(service):
    return [e for e in service.writer.event_log.read_all() if e.type == 'task.rework.requested']


def test_run_manager_hands_off_parallel_writers_only_after_their_own_container_checks(batch, monkeypatch):
    service, roots = batch
    service.config.runtime.host_verification = policy()
    service.config.runtime.host_verification.max_executions_per_run = len(roots)
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0 if len(calls) > 1 else 7, 'observed', '')

    monkeypatch.setattr('zf.runtime.host_verification._run_container', run)
    for tick in range(len(roots) + 2):
        run_manager_tick(state_dir=service.state_dir, writer=service.writer, config=service.config,
                         project_root=service.project_root, auto_execute=True)
        assert len(commits(service)) == len(roots)
        assert len(calls) == min(tick + 1, len(roots))
        assert len(retries(service)) == min(tick, len(roots))
    events = service.writer.event_log.read_all()
    operations = reduce_workflow_operations(events)
    for index, retry in enumerate(retries(service)):
        before = events[:events.index(retry)]
        op = operations[retry.payload['operation_id']]
        fact, = host_execution_facts(service.state_dir, op, before)
        assert fact['target_commit'] == git(roots[index], 'rev-parse', 'HEAD')
        assert fact['exit_code'] == (7 if index == 0 else 0)
        assert fact['authorizes_execution'] is False
    assert not any(e.type in {'human.escalate', 'dev.build.done', 'task.done', 'test.passed'} for e in events)


@pytest.mark.parametrize('failure_class', ['none', 'product', 'scope_contract_gap', 'reader_execution_failure'])
def test_dirty_product_or_input_blocker_does_not_request_git_publication(case, failure_class):
    service, root = prepare(case, failure_class=failure_class)
    before = git(root, 'rev-parse', 'HEAD')
    assert reconcile_task_publication(service) == 0
    assert git(root, 'rev-parse', 'HEAD') == before
    assert not commits(service) and not retries(service)
    assert not any(e.type == 'human.escalate' for e in service.writer.event_log.read_all())


@pytest.mark.parametrize('change', ['owner_gate', 'changed_policy', 'revoked'])
def test_publish_checks_frozen_run_authority_before_git_effect(case, change):
    service, root = prepare(case)
    before = git(root, 'rev-parse', 'HEAD')
    service.config.runtime.run_manager.recovery_authorization = RuntimeRecoveryAuthorization('owner:bounded')
    service.writer.default_origin = 'kernel'
    service.writer.emit('run.admission.admitted', actor='orchestrator',
        payload={'workflow_run_id': 'run-1', **run_grant_fields(service.config)})
    if change == 'owner_gate':
        service.writer.emit('human.escalate', payload={'workflow_run_id': 'run-1', 'blocking_scope': 'run',
            'checkpoint_id': 'owner-review', 'reason': 'awaiting approval'})
    elif change == 'changed_policy':
        service.config.runtime.task_publication.paths.append('unreviewed.py')
    else:
        service.config.runtime.run_manager.recovery_authorization = None
    assert reconcile_task_publication(service) == 0
    assert git(root, 'rev-parse', 'HEAD') == before and not commits(service)


@pytest.mark.parametrize('change', ['not_authorized', 'corrupt_output', 'policy_changed', 'budget'])
def test_approved_publication_checks_only_the_authorized_self_checks(case, monkeypatch, change):
    case[0].writer.default_origin = 'kernel'
    case[2]['request_hash'] = 'request-1'
    service, root = prepare(case)
    probes = service.config.runtime.host_verification = policy()
    assert reconcile_task_publication(service) == 1
    if change == 'not_authorized':
        probes.commands = ['python3 other.py']
        assert reconcile_task_publication(service) == 1
        return
    if change == 'budget':
        probes.max_executions_per_run = 1
        service.writer.emit('runtime.action.attempt.started', payload={'workflow_run_id': 'run-1',
            'approval_ref': probes.approval_ref, 'manifest_digest': 'unrelated'})
        assert reconcile_host_verification(service) == 0
    else:
        monkeypatch.setattr('zf.runtime.host_verification._run_container',
                            lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, 'test', ''))
        assert reconcile_host_verification(service) == 1
        done = next(e for e in service.writer.event_log.read_all()
            if e.type == 'runtime.action.attempt.completed' and e.payload['kind'] == 'verify')
        if change == 'corrupt_output':
            receipt = hydrate_sidecar_ref(service.state_dir, done.payload['receipt_ref']).payload
            (service.state_dir / receipt['output_ref']['ref']).write_text('tampered')
        else:
            probes.timeout_seconds += 1
    assert reconcile_task_publication(service) == 0
    assert reconcile_task_publication(service) == 0
    assert not retries(service)
    assert sum(e.type == 'human.escalate' for e in service.writer.event_log.read_all()) == 1


def test_publication_defers_live_attempt_until_settled_without_permanent_escalation(case):
    from zf.core.state.task_attempts import TaskAttemptStore

    service, root = prepare(case)
    before = git(root, 'rev-parse', 'HEAD')
    attempts = TaskAttemptStore(service.state_dir / 'task_attempts.json')
    attempt = attempts.ensure_for_dispatch(
        run_id='run-1', task_id='T1', dispatch_id='dispatch-1', operation_id='op-1',
        role='dev', instance_id='dev-1', briefing_ref='brief', max_attempts=1,
        created_at='2026-12-18T10:00:00Z', lease_expires_at='2026-12-18T10:15:00Z',
    ).attempt
    for state in ['prepared', 'delivering', 'sent']:
        attempts.update(attempt['attempt_id'], status=state, updated_at='2026-12-18T10:00:30Z')
        assert reconcile_task_publication(service) == 0
        assert git(root, 'rev-parse', 'HEAD') == before
    attempts.update(attempt['attempt_id'], status='failed', updated_at='2026-12-18T10:01:00Z')
    assert reconcile_task_publication(service) == 1
    assert reconcile_task_publication(service) == 1
    assert len(commits(service)) == len(retries(service)) == 1
    assert not any(e.type == 'human.escalate' for e in service.writer.event_log.read_all())
