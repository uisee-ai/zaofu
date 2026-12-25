import pytest

from zf.autoresearch.failure_signals import detect_completion_without_gate
from zf.core.events import ZfEvent


def event(kind, task="A", **payload):
    return ZfEvent(type=kind, task_id=task, payload=payload)


@pytest.mark.parametrize("gate_task,gate_run,gate_generation", [
    ("B", "run-1", "g1"), ("A", "run-2", "g1"), ("A", "run-1", "g0"),
    ("A", "", "g1"),
])
def test_foreign_gate_cannot_suppress_completion_alert(tmp_path, gate_task, gate_run, gate_generation):
    done = event("task.done", workflow_run_id="run-1", task_map_generation="g1")
    gate = event("test.passed", gate_task, workflow_run_id=gate_run, task_map_generation=gate_generation)
    signals = detect_completion_without_gate([gate, done], state_dir=tmp_path)
    assert len(signals) == 1
    assert signals[0].event_ids == [done.id]


def test_one_task_gate_only_closes_its_own_alert(tmp_path):
    gate = event("test.passed")
    done = event("task.done")
    other = event("task.done", "B")
    signals = detect_completion_without_gate([gate, done, other], state_dir=tmp_path)
    assert len(signals) == 1
    assert signals[0].event_ids == [other.id]


@pytest.mark.parametrize("reset", ["task.requeued", "task.rework.requested", "task.contract.update"])
def test_legacy_gate_does_not_survive_new_task_work(tmp_path, reset):
    done = event("task.done")
    assert detect_completion_without_gate([event("test.passed"), event(reset), done], state_dir=tmp_path)


def test_gate_must_precede_completion(tmp_path):
    done = event("task.done")
    assert detect_completion_without_gate([done, event("test.passed")], state_dir=tmp_path)
    assert not detect_completion_without_gate([event("test.passed"), done], state_dir=tmp_path)


def test_legacy_explicit_correlation_scopes_are_not_globally_unscoped(tmp_path):
    gate, done = event("test.passed"), event("task.done")
    gate.correlation_id, done.correlation_id = "run-1", "run-2"
    assert detect_completion_without_gate([gate, done], state_dir=tmp_path)


def test_other_run_requeue_does_not_invalidate_gate(tmp_path):
    events = [event("test.passed", workflow_run_id="run-1"),
              event("task.requeued", workflow_run_id="run-2"),
              event("task.done", workflow_run_id="run-1")]
    assert not detect_completion_without_gate(events, state_dir=tmp_path)


@pytest.mark.parametrize("fault", ["", "wrong_task", "wrong_generation", "wrong_digest", "worker_origin", "missing"])
def test_typed_terminal_uses_its_exact_integration_receipt(tmp_path, fault):
    from types import SimpleNamespace
    from zf.core.events import EventLog, EventWriter
    from zf.runtime.sidecar_refs import write_sidecar_json
    from zf.runtime.task_pipeline_terminal import _emit_task_done_once

    log = EventLog(tmp_path / "events.jsonl")
    writer = EventWriter(log)
    body = {"task_id": "A", "workflow_run_id": "run-1", "task_map_generation": "g1",
            "candidate_generation": "cg1", "new_candidate_head": "a" * 40}
    descriptor = write_sidecar_json(tmp_path, "artifacts/integration.json", body,
        kind="task-integration-receipt", schema_version="task-integration-receipt.v1", created_by="kernel")
    integrated = writer.append(ZfEvent(type="integration.queue.integrated", origin="kernel", task_id="A",
        payload={**body, "receipt_ref": descriptor, "receipt_digest": descriptor["sha256"]}))
    _emit_task_done_once(SimpleNamespace(event_log=log, event_writer=writer), task_id="A",
        receipt=body, receipt_ref=descriptor, integration_event=integrated)
    events = log.read_all()
    done = events[-1]
    if fault == "wrong_task":
        integrated.task_id = "B"
        events[0] = integrated
    elif fault == "wrong_generation":
        done.payload["task_map_generation"] = "g2"
    elif fault == "wrong_digest":
        done.payload["integration_receipt_digest"] = "b" * 64
    elif fault == "worker_origin":
        done.origin = "worker"
    elif fault == "missing":
        (tmp_path / "artifacts/integration.json").unlink()
    assert bool(detect_completion_without_gate(events, state_dir=tmp_path)) == bool(fault)


def _parent_settlement():
    run = "external-6f82fbc0570e62d3e18fd25f6840"
    parent = "ISSUE-" + run.upper()
    target = "b5e144e85d74294264ff3e8493389406a3baf0b9"

    def row(kind, task=None, **payload):
        return ZfEvent(type=kind, actor="zf-cli", origin="kernel", correlation_id=run,
                       task_id=task, payload=payload)

    accepted = row("workflow.invoke.accepted", parent, task_id=parent, goal_id=run, workflow_run_id=run)
    verify = row("test.passed", target_commit=target, status="completed", workflow_run_id=run)
    judge = row("judge.passed", goal_id=run, target_commit=target, workflow_run_id=run,
                status="completed", verdict="passed", product_acceptance_verdict="passed")
    goal = row("run.goal.completed", goal_id=run, target_commit=target, workflow_run_id=run,
               verified_target_commit=target, product_acceptance_verdict="passed")
    doc = row("task.doc.updated", parent, source_event=goal.type)
    done = row("task.status_changed", parent, source="reactor_move", trigger_event=goal.type,
               to="done", **{"from": "backlog"})
    # EventWriter chains a task transition through the latest task-local document event.
    done.causation_id = doc.id
    return [accepted, verify, judge, goal, doc, done]


def test_collect_recognizes_verified_run_parent_only(tmp_path):
    from zf.autoresearch.failure_signals import collect_failure_signals
    from zf.core.events import EventLog

    log = EventLog(tmp_path / "events.jsonl")
    rows = _parent_settlement()
    for row in rows:
        log.append(row)
    sibling = event("task.done", "other", workflow_run_id=rows[0].correlation_id)
    log.append(sibling)
    # A later verifier failure wakes the scanner for the entire history.
    log.append(ZfEvent(type="verify.failed", correlation_id=rows[0].correlation_id))
    failures = [s for s in collect_failure_signals(tmp_path) if s.category == "self_declared_completion"]
    assert [s.event_ids for s in failures] == [[sibling.id]]


@pytest.mark.parametrize("index", range(5))
def test_parent_settlement_needs_the_complete_chain(tmp_path, index):
    rows = _parent_settlement()
    del rows[index]
    assert detect_completion_without_gate(rows, state_dir=tmp_path)[0].event_ids == [rows[-1].id]


@pytest.mark.parametrize("index", range(6))
def test_parent_settlement_requires_kernel_evidence(tmp_path, index):
    rows = _parent_settlement()
    rows[index].origin = "worker"
    assert detect_completion_without_gate(rows, state_dir=tmp_path)


@pytest.mark.parametrize("index,key,value", [
    (0, "task_id", "other"), (0, "goal_id", "other"), (1, "workflow_run_id", "other"),
    (1, "target_commit", "old"), (2, "target_commit", "old"), (2, "goal_id", "other"),
    (2, "verdict", "failed"), (2, "status", "failed"), (2, "product_acceptance_verdict", "rejected"),
    (3, "verified_target_commit", "old"), (3, "workflow_run_id", "other"), (3, "candidate_head_commit", "old"),
    (3, "verification_batch_event_id", "old-batch"), (5, "task_id", "sibling"),
    (3, "product_acceptance_verdict", "rejected"), (4, "source_event", "other"),
    (5, "source", "worker"), (5, "trigger_event", "judge.passed"), (5, "target_commit", "old"),
])
def test_mismatched_parent_evidence_keeps_alert(tmp_path, index, key, value):
    rows = _parent_settlement()
    rows[index].payload[key] = value
    assert detect_completion_without_gate(rows, state_dir=tmp_path)


def test_parent_receipt_is_ordered_and_cannot_cover_subsequent_work(tmp_path):
    accepted, verify, judge, goal, doc, done = _parent_settlement()
    for rows in (
        [accepted, judge, goal, verify, doc, done],
        [accepted, verify, judge, doc, done, goal],
        [accepted, verify, judge, goal, event("task.requeued", done.task_id,
                                            workflow_run_id=done.correlation_id), doc, done],
    ):
        assert detect_completion_without_gate(rows, state_dir=tmp_path)


@pytest.mark.parametrize("kind", ["candidate.ready", "test.failed", "verify.failed", "judge.failed",
                                  "run.goal.failed", "run.goal.blocked"])
def test_parent_cannot_reuse_evidence_after_new_candidate_or_failure(tmp_path, kind):
    accepted, verify, judge, goal, doc, done = _parent_settlement()
    changed = ZfEvent(type=kind, origin="kernel", correlation_id=accepted.correlation_id)
    rows = [accepted, verify, judge, changed, goal, doc, done]
    assert detect_completion_without_gate(rows, state_dir=tmp_path)


def test_parent_move_cannot_consume_another_projection_or_be_replayed(tmp_path):
    from dataclasses import replace

    rows = _parent_settlement()
    unrelated = replace(rows[-1], causation_id="unrelated", id="unrelated-move")
    replay = replace(rows[-1], id="replay")
    assert detect_completion_without_gate([*rows[:-1], unrelated], state_dir=tmp_path)
    assert detect_completion_without_gate([*rows, replay], state_dir=tmp_path)[0].event_ids == ["replay"]


def test_parent_proof_does_not_cover_ordinary_task_done(tmp_path):
    rows = _parent_settlement()
    rows[-1].type = "task.done"
    assert detect_completion_without_gate(rows, state_dir=tmp_path)

def test_batch_publication_and_individual_reader_have_distinct_ids(tmp_path):
    rows = _parent_settlement()
    rows[3].payload.update(verification_event_id="reader", verification_batch_event_id=rows[1].id)
    assert not detect_completion_without_gate(rows, state_dir=tmp_path)


def _light_settlement():
    accepted, verify, judge, goal, _, done = _parent_settlement()
    accepted.payload.update(topology="light", run_contract_digest="contract")
    verify.payload.update(task_map_generation="gen", run_contract_digest="contract")
    for row in (goal, judge):
        row.payload.update(product_acceptance_required=False, product_acceptance_verdict="",
                           task_map_generation="gen", source_event_id="closure")
    goal.payload.update(verification_batch_event_id=verify.id, run_contract_digest="contract")
    judge.payload.update(authority="compat_projection")
    judge.causation_id = "closure"
    links = dict(source="workflow_run_terminal", workflow_run_id=accepted.correlation_id,
                 trigger_event=goal.type, trigger_event_id=goal.id)
    done.payload.update(links)
    done.causation_id = goal.id
    receipt = ZfEvent(type="task.done.evidence", actor="zf-cli", origin="kernel",
                      task_id=done.task_id, causation_id=done.id, correlation_id=done.correlation_id,
                      payload={**links, "evidence_refs": [goal.id]})
    return [accepted, verify, goal, judge, done, receipt]


def test_light_container_is_settled_only_after_its_own_receipt(tmp_path):
    rows = _light_settlement()
    assert not detect_completion_without_gate(rows, state_dir=tmp_path)
    for index in (0, 1, 2, 3, 5):
        incomplete = rows[:index] + rows[index+1:]
        assert detect_completion_without_gate(incomplete, state_dir=tmp_path)
    replay = event("task.done", rows[0].task_id, workflow_run_id=rows[0].correlation_id)
    assert detect_completion_without_gate([*rows, replay], state_dir=tmp_path)[0].event_ids == [replay.id]


@pytest.mark.parametrize("index,key,value", [
    (0, "topology", "standard"), (0, "run_contract_digest", "other"),
    (1, "task_map_generation", "old"), (1, "target_commit", "old"),
    (2, "verification_batch_event_id", "foreign"), (2, "product_acceptance_required", True),
    (2, "product_acceptance_verdict", "rejected"), (2, "source_event_id", "other"),
    (3, "authority", "worker"), (3, "verdict", "failed"), (3, "target_commit", "old"),
    (3, "product_acceptance_verdict", "failed"), (3, "goal_id", "other"),
    (4, "trigger_event_id", "other"), (4, "workflow_run_id", "other"),
    (5, "task_id", "sibling"), (5, "run_id", "other"), (4, "target_commit", "old"),
    (5, "source", "worker"), (5, "trigger_event_id", "other"), (5, "evidence_refs", ["old"]),
])
def test_light_completion_never_borrows_an_unrelated_receipt(tmp_path, index, key, value):
    rows = _light_settlement()
    rows[index].payload[key] = value
    assert detect_completion_without_gate(rows, state_dir=tmp_path)


def test_light_receipt_requires_a_kernel_causal_chain(tmp_path):
    for index, field in [(i, "origin") for i in range(6)] + [
        (3, "causation_id"), (4, "causation_id"), (5, "causation_id"), (5, "task_id"),
    ]:
        rows = _light_settlement()
        setattr(rows[index], field, "foreign")
        assert detect_completion_without_gate(rows, state_dir=tmp_path)
    rows = _light_settlement()
    assert detect_completion_without_gate(rows[:4] + rows[4:][::-1], state_dir=tmp_path)
