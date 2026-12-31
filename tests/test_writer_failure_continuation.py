"""Replay a real failed writer handoff in a disposable Git repository."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.test_writer_fanout_runtime import _commit, _git, _state, provision_role_submit_credential
from zf.core.events.model import ZfEvent


def _failed_writer(tmp_path, *, file="a.txt", dirty=False, owner_pending=False, explicit_generation=True, grant=False, extra_parent=False):
    state, log, transport, runtime = _state(tmp_path, synthesize_canonical=True)
    runtime.config.workflow.flow_metadata = {
        "result_protocol": {"mode": "blocking", "semantic_submit_profiles": {"implementation": "blocking"}}
    }
    if grant:
        from zf.core.config.schema import RuntimeRecoveryAuthorization
        from zf.runtime.run_admission import admit_workflow_invoke

        runtime.config.runtime.run_manager.recovery_authorization = RuntimeRecoveryAuthorization(
            "owner:frozen-policy", max_reader_rebuilds_per_run=1,
        )
        admission = admit_workflow_invoke(runtime, ZfEvent(
            type="workflow.invoke.requested", payload={"workflow_run_id":"trace-1"},
        ))
        assert admission.status == "admitted"
    provision_role_submit_credential(state, "dev-1")
    path = state / "artifacts/F-11111111/task_map.json"
    plan = json.loads(path.read_text())
    plan["tasks"] = plan["tasks"][:1]
    path.write_text(json.dumps(plan))
    ready = runtime.event_writer.append(ZfEvent(
        type="task_map.ready", actor="zf-cli", correlation_id="trace-1",
        payload={"pdd_id": "F-11111111", "workflow_run_id": "trace-1", "trace_id": "trace-1",
                 "task_map_ref": str(path.relative_to(state)), "target_ref": "main",
                 **({"task_map_generation":"map-g1"} if explicit_generation else {})},
    ))
    runtime.run_once(events=[ready])
    events = log.read_all()
    d = next(e.payload for e in events if e.type == "fanout.child.dispatched")
    ta = next(e.payload for e in events if e.type == "task.attempt.started")
    work = Path(d["workdir"])
    if extra_parent:
        _commit(work, "a.txt", "first partial\n", "prior progress")
    commit = _commit(work, file, "committed partial implementation\n", "save partial")
    if dirty:
        (work / "local.txt").write_text("local progress")
    _block(runtime, d, ta, commit)
    # Baseline workflow opens a run-level human gate. Test both resolved and unresolved forms.
    if not owner_pending:
        from zf.runtime.run_manager import RUN_MANAGER_HUMAN_DECISION_APPLIED
        gate = next(e for e in log.read_all() if e.type == "human.escalate")
        runtime.event_writer.append(ZfEvent(
            type=RUN_MANAGER_HUMAN_DECISION_APPLIED, actor="run-manager", correlation_id="trace-1",
            payload={"workflow_run_id": "trace-1", "decision_token": gate.id, "source_event_id": gate.id},
        ))
    return runtime, log, d, work, commit


def _block(runtime, d, ta, commit):
    failure = runtime.event_writer.append(ZfEvent(
        type="dev.blocked", actor=d["role_instance"], origin="worker", task_id="TASK-1", correlation_id="trace-1",
        payload={**{k: d[k] for k in ("fanout_id", "child_id", "task_map_generation", "workflow_run_id",
                    "run_id", "operation_id", "dispatch_id", "lease_id", "source_branch", "pdd_id",
                    "contract_revision", "stage_id")},
                 "source_commit": commit, "failure_class": "runner_failure", "status": "failed",
                 "attempt_id": ta["attempt_id"], "reason": "browser unavailable"},
    ))
    runtime.run_once(events=[failure])


def _resume(runtime, log, *, candidate=False):
    from zf.runtime.run_manager import _execute_candidate_rework_apply, _pending_candidate_rework_actions
    from zf.runtime.workflow_resume import build_workflow_batch_resume_checkpoints
    from zf.runtime.workflow_resume_apply import _apply_batch_checkpoint

    events = log.read_all()
    state = runtime.state_dir
    runtime._set_worker_state("dev-1", "idle", reason="controlled resume", force=True)
    if candidate:
        action, = _pending_candidate_rework_actions(state, runtime.config, events, project_root=runtime.project_root)
        assert _execute_candidate_rework_apply(
            state_dir=state, writer=runtime.event_writer, config=runtime.config,
            project_root=runtime.project_root, action=action, causation_id=events[-1].id,
        ) == "applied"
    else:
        checkpoint, = build_workflow_batch_resume_checkpoints(state, events=events)
        assert checkpoint.safe_resume_action == "repair_failed_children"
        assert _apply_batch_checkpoint(
            runtime.event_writer, checkpoint, state_dir=state, events=events, project_root=runtime.project_root,
        ).applied
    ready, = [e for e in log.read_all()[len(events):] if e.type == "task_map.ready"]
    runtime.run_once(events=[ready])
    return log.read_all()[len(events):]


@pytest.mark.parametrize("candidate", [False, True])
def test_verified_clean_partial_becomes_writer_checkout_only(tmp_path, candidate):
    runtime, log, old, work, commit = _failed_writer(tmp_path, extra_parent=candidate)
    failed = next(e for e in log.read_all() if e.type == "fanout.child.failed")
    assert failed.payload["continuation_commit"] == commit
    events = _resume(runtime, log, candidate=candidate)
    assert _git(work, "rev-parse", "HEAD") == commit
    retry, = [e.payload for e in events if e.type == "fanout.child.dispatched"]
    assert retry["target_ref"] == commit
    assert retry["continuation_source_event_id"] == failed.id
    assert retry["continuation_commit"] == commit
    assert retry["operation_id"] != old["operation_id"]
    assert retry["lease_id"] != old["lease_id"]
    assert retry["base_commit"] == old["base_commit"] == _git(tmp_path, "rev-parse", "HEAD")
    assert retry["contract_snapshot_digest"] == old["contract_snapshot_digest"]
    assert retry["contract_snapshot_ref"] == old["contract_snapshot_ref"]
    assert not any(e.type in {"task.ref.updated", "fanout.child.completed", "candidate.ready"} for e in events)


@pytest.mark.parametrize("problem", ["dirty", "late_dirt", "scope", "branch", "owner_pending"])
def test_unproven_partial_never_resets_writer(tmp_path, problem):
    runtime, log, old, work, commit = _failed_writer(
        tmp_path, file="other.txt" if problem == "scope" else "a.txt", dirty=problem == "dirty", owner_pending=problem == "owner_pending",
    )
    if problem == "late_dirt":
        (work / "local.txt").write_text("local progress")
    if problem == "branch":
        commit = _commit(work, "a.txt", "later progress\n", "newer work")
    events = _resume(runtime, log)
    assert _git(work, "rev-parse", "HEAD") == commit
    if "dirt" in problem:
        assert (work / "local.txt").read_text() == "local progress"
    assert not any(e.type in {"fanout.child.dispatched", "task.dispatched"} for e in events)
    assert any("writer continuation" in e.payload.get("reason", "") for e in events)


@pytest.mark.parametrize("changed", [False, True])
def test_writer_rework_rechecks_admitted_policy(tmp_path, changed):
    runtime, log, _, work, commit = _failed_writer(tmp_path, grant=True)
    if changed:
        runtime.config.runtime.run_manager.recovery_authorization = None
    events = _resume(runtime, log)
    assert _git(work, "rev-parse", "HEAD") == commit
    assert bool([e for e in events if e.type == "fanout.child.dispatched"]) is (not changed)
    if changed:
        assert any("run_recovery_authorization_changed" in e.payload.get("reason", "") for e in events)


def test_candidate_rework_cannot_rebind_changed_contract(tmp_path):
    # The legacy task map lacked a generation. Adding one creates a new
    # authority revision even though the calculated generation ID is equal.
    runtime, log, _, work, commit = _failed_writer(tmp_path, explicit_generation=False)
    events = _resume(runtime, log, candidate=True)
    assert _git(work, "rev-parse", "HEAD") == commit
    assert not any(e.type == "fanout.child.dispatched" for e in events)
    assert any("contract_revision mismatch" in e.payload.get("reason", "") for e in events)


def _with_modified_view(runtime, mutate):
    """Change only the evidence seen by the continuation reader, never its ledger."""
    from zf.runtime.writer_failure_continuation import verified_writer_continuation

    read = runtime.event_log.read_all
    def check(*args, **kwargs):
        with patch.object(runtime.event_log, "read_all", side_effect=lambda: mutate(read())):
            return verified_writer_continuation(*args, **kwargs)
    return patch("zf.runtime.writer_failure_continuation.verified_writer_continuation", side_effect=check)


def test_late_terminal_defers_then_resumes_original_head_once(tmp_path):
    runtime, log, _, work, commit = _failed_writer(tmp_path)
    def delay(events):
        return [e for e in events if e.type != "workflow.operation.failed"]
    with _with_modified_view(runtime, delay):
        events = _resume(runtime, log, candidate=True)
    assert not any(e.type in {"task.attempt.started", "fanout.child.dispatched"} for e in events)
    assert any("operation not settled" in e.payload.get("reason", "") for e in events)
    assert _git(work, "rev-parse", "HEAD") == commit
    offset = len(log.read_all())
    runtime.run_once(events=[])
    runtime.run_once(events=[])
    retry, = [e.payload for e in log.read_all()[offset:] if e.type == "fanout.child.dispatched"]
    assert retry["continuation_commit"] == commit == _git(work, "rev-parse", "HEAD")


@pytest.mark.parametrize(("kind","field"), [
    ("dev.blocked", "lease_id"), ("task.attempt.sent", "attempt_id"),
    ("workflow.operation.failed", "request_hash"), ("fanout.child.failed", "role_instance"),
    ("fanout.child.failed", "task_map_generation"), ("fanout.child.failed", "contract_snapshot_digest"),
    ("fanout.child.failed", "stage_id"), ("fanout.child.failed", "partial_head_commit"),
    ("integration.failed", "fanout_id"), ("task_map.ready", "workflow_run_id"),
    ("workflow.resume.checkpoint", "checkpoint_id"),
])
def test_unbound_checkpoint_does_not_start_an_attempt(tmp_path, kind, field):
    runtime, log, _, work, commit = _failed_writer(tmp_path)
    def damage(events):
        target = next(e for e in reversed(events) if e.type == kind)
        target.payload[field] = "" if field == "partial_head_commit" else "unrelated"
        return events
    with _with_modified_view(runtime, damage):
        events = _resume(runtime, log)
    assert _git(work, "rev-parse", "HEAD") == commit
    assert not any(e.type in {"task.attempt.started", "fanout.child.dispatched"} for e in events)
    assert any("writer continuation blocked" in e.payload.get("reason", "") for e in events)


def test_second_failure_binds_latest_operation_and_keeps_original_base(tmp_path):
    runtime, log, old, work, first = _failed_writer(tmp_path)
    events = _resume(runtime, log)
    previous = next(e.payload for e in events if e.type == "fanout.child.dispatched")
    attempt = next(e.payload for e in events if e.type == "task.attempt.started")
    assert previous["continuation_commit"] == first
    second = _commit(work, "a.txt", "more progress\n", "second partial")
    _block(runtime, previous, attempt, second)
    failures = [e for e in log.read_all() if e.type == "fanout.child.failed"]
    assert len(failures) == 2
    events = _resume(runtime, log, candidate=True)
    retry, = [e.payload for e in events if e.type == "fanout.child.dispatched"]
    assert retry["continuation_source_event_id"] == failures[-1].id
    assert retry["target_ref"] == retry["continuation_commit"] == second
    assert retry["base_commit"] == old["base_commit"]
    assert _git(work, "rev-parse", "HEAD^") == first


@pytest.mark.parametrize("change", ["foreign_root", "merge", "reverted_scope", "moved_base"])
def test_only_direct_in_scope_history_can_continue(tmp_path, change):
    from zf.runtime.writer_failure_continuation import _verify_checkout
    from zf.runtime.workdirs import WorkdirManager

    runtime, _, old, work, commit = _failed_writer(tmp_path)
    role = next(r for r in runtime.config.roles if r.instance_id == "dev-1")
    manager = WorkdirManager(state_dir=runtime.state_dir, project_root=tmp_path, config=runtime.config)
    if change == "moved_base":
        _commit(tmp_path, "a.txt", "changed main\n", "main moved")
    elif change == "reverted_scope":
        _commit(work, "b.txt", "intermediate\n", "outside scope")
        _git(work,"rm","b.txt")
        _git(work,"commit","-m","remove out-of-scope path")
    else:
        tree = _git(work,"rev-parse","HEAD^{tree}")
        parents = ("-p",commit,"-p",old["base_commit"]) if change == "merge" else ()
        other = _git(work, "commit-tree", tree, *parents, "-m", "unbound lineage")
        _git(work, "update-ref", "HEAD", other)
    with pytest.raises(ValueError, match="writer continuation blocked"):
        _verify_checkout(tmp_path, manager.plan(role), "main", old["base_commit"],
                         _git(work, "rev-parse", "HEAD"), ["a.txt"])


def test_verify_rejection_rework_allows_clean_published_writer_head(tmp_path):
    """After Verify rejects a cleanly completed & published writer commit, rework must not deadlock."""
    from types import SimpleNamespace
    from zf.core.events import ZfEvent
    from zf.runtime.workdirs import WorkdirManager
    from zf.runtime.writer_failure_continuation import verified_writer_continuation

    runtime, log, old, work, commit = _failed_writer(tmp_path)
    # Replace prior writer failure with a clean published completion + downstream verify failure.
    events_path = log.path
    kept = [
        e for e in log.read_all()
        if e.type not in {"fanout.child.failed", "dev.blocked"}
    ]
    events_path.write_text("", encoding="utf-8")
    for e in kept:
        log.append(e)
    log.append(ZfEvent(
        type="task.ref.updated",
        actor="zf-cli",
        origin="kernel",
        task_id="T1",
        payload={"task_id": "T1", "source_commit": commit},
    ))
    log.append(ZfEvent(
        type="fanout.child.completed",
        actor="zf-cli",
        origin="kernel",
        task_id="T1",
        payload={
            "task_id": "T1",
            "role_instance": "dev-1",
            "stage_id": "prd-lanes-impl",
            "source_commit": commit,
        },
    ))
    log.append(ZfEvent(
        type="fanout.child.failed",
        actor="zf-cli",
        origin="kernel",
        task_id="T1",
        payload={
            "task_id": "T1",
            "role_instance": "verify-1",
            "stage_id": "prd-lanes-verify",
            "reason": "semantic verdict: rejected",
        },
    ))

    role = next(r for r in runtime.config.roles if r.instance_id == "dev-1")
    manager = WorkdirManager(state_dir=runtime.state_dir, project_root=tmp_path, config=runtime.config)
    ctx = SimpleNamespace(stage_id="prd-lanes-impl", fanout_id="fanout-rework-2", trigger_event_id="evt-t")
    child = SimpleNamespace(child_id="dev-1-T1")
    item = {"task_id": "T1", "rework_source": "test.failed", "resume_scope": "failed_children_only"}

    # Clean HEAD matching published completion -> allowed to enter rework (returns {}).
    assert verified_writer_continuation(
        runtime, runtime.task_store.get("T1"), item, ctx, child, role, manager, "main"
    ) == {}

    # Unaccounted extra commit on top of published completion -> MUST still fail closed!
    _commit(work, "a.txt", "unaccounted extra commit\n", "unaccounted")
    with pytest.raises(ValueError, match="checkout changed without a sealed checkpoint"):
        verified_writer_continuation(
            runtime, runtime.task_store.get("T1"), item, ctx, child, role, manager, "main"
        )


def test_verify_rejection_rework_continues_from_published_writer_head(tmp_path):
    """Post-verify rework preserves the clean published writer commit instead of resetting to base."""
    runtime, log, old, work, commit = _failed_writer(tmp_path)
    kept = [
        e for e in log.read_all()
        if e.type not in {"fanout.child.failed", "dev.blocked", "integration.failed", "human.escalate"}
    ]
    log.path.write_text("", encoding="utf-8")
    for event in kept:
        log.append(event)
    runtime.event_writer.append(ZfEvent(
        type="task.ref.updated",
        actor="zf-cli",
        origin="kernel",
        task_id="TASK-1",
        correlation_id="trace-1",
        payload={"task_id": "TASK-1", "source_commit": commit, "task_ref": "task/TASK-1"},
    ))
    completed = runtime.event_writer.append(ZfEvent(
        type="fanout.child.completed",
        actor="zf-cli",
        origin="kernel",
        task_id="TASK-1",
        correlation_id="trace-1",
        payload={
            "task_id": "TASK-1",
            "fanout_id": old["fanout_id"],
            "role_instance": "dev-1",
            "stage_id": old["stage_id"],
            "source_commit": commit,
            "status": "completed",
        },
    ))
    test_failed = runtime.event_writer.append(ZfEvent(
        type="test.failed",
        actor="zf-cli",
        origin="kernel",
        correlation_id="trace-1",
        payload={
            "pdd_id": "F-11111111",
            "workflow_run_id": "trace-1",
            "target_ref": "candidate/F-11111111",
            "reason": "edge-case fix needed",
        },
    ))
    runtime._set_worker_state("dev-1", "idle", reason="verify rejection rework", force=True)
    rework_ready = runtime.event_writer.append(ZfEvent(
        type="task_map.ready",
        actor="zf-cli",
        causation_id=test_failed.id,
        correlation_id="trace-1",
        payload={
            "pdd_id": "F-11111111",
            "workflow_run_id": "trace-1",
            "trace_id": "trace-1",
            "task_map_ref": old["task_map_ref"],
            "task_map_generation": old["task_map_generation"],
            "source_commit": old["base_commit"],
            "candidate_base_commit": old["base_commit"],
            "target_ref": "main",
            "task_ids": ["TASK-1"],
            "resume_scope": "failed_children_only",
            "rework_source": "test.failed",
            "rework_of": test_failed.id,
            "rework_attempt": 1,
            "rework_feedback": ["Fix edge case cleanly"],
            "source": "run_manager_candidate_rework",
        },
    ))
    offset = len(log.read_all())
    runtime.run_once(events=[rework_ready])
    emitted = log.read_all()[offset:]

    retry, = [e.payload for e in emitted if e.type == "fanout.child.dispatched"]
    assert _git(work, "rev-parse", "HEAD") == commit
    assert (work / "a.txt").read_text(encoding="utf-8") == "committed partial implementation\n"
    assert retry["handoff_kind"] == "published_task_rework_continuation"
    assert retry["continuation_commit"] == commit
    assert retry["continuation_source_event_id"] == completed.id
    assert retry["target_ref"] == commit
    assert retry["base_commit"] == old["base_commit"]
    assert retry["contract_snapshot_digest"] == old["contract_snapshot_digest"]


