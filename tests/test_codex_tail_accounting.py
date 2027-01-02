"""A late cost delta belongs to a proven turn, without reviving its task."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import pytest

from tests.test_scheduler_task_attempt import _runtime
from zf.core.cost.tracker import CostTracker
from zf.core.events.model import ZfEvent
from zf.runtime.backend_session_reader import CodexSessionReader, read_role_usage
from zf.runtime.execution_usage_facts import execution_usage_facts, group_execution_usage
from zf.runtime.housekeeping import apply_agent_usage_event
from zf.runtime.provider_usage_reconciliation import build_disk_usage_event, reconcile_provider_usage_tail
from zf.web.monitor_usage import project_monitor_usage
from zf.web.projections.workflow_index import workflow_observations


@pytest.mark.parametrize("case", [
    "shared_window", "shared_window_stale", "shared_window_duplicate", "shared_window_cancelled",
    "shared_window_replaced", "shared_window_bad_header", "shared_window_unfinished", "shared_window_rollback",
    "shared_window_wrong_workspace", "shared_window_other_model", "shared_window_redispatched",
    "poll", "shutdown", "shared_poll", "shared_reader", "shared_boundary", "shared_other_root",
    "shared_wrong_workspace", "shared_turn_aborted", "shared_link", "shared_hardlink",
    "shared_wrong_uuid", "shared_uncached", "shared_different_turn", "shared_bad_input", "shared_aborted",
    "other_turn", "different_role", "untrusted", "wrong_session",
    "no_send", "another_attempt", "unsettled", "partial", "wrong_run", "conflict", "bad_input", "wrong_envelope", "aborted", "wrong_model", "unscoped",
])
def test_accounting_only_uses_an_unambiguous_native_turn(tmp_path, monkeypatch, case):
    runtime, _, state = _runtime(tmp_path)
    role = replace(runtime.config.roles[0], backend="codex", role_kind="writer")
    if case == "shared_reader":
        role = replace(role, role_kind="reader")
    cfg = replace(runtime.config, roles=[role])
    who = role.instance_id
    session, turn = str(uuid4()), str(uuid4())
    path = state / "workdirs" / who / "codex-home" / "sessions" / "2026/12/31" / f"rollout-2026-12-31T10-00-00-{session}.jsonl"
    if case.startswith("shared_"):
        root = tmp_path / "home" / "sessions"
        monkeypatch.setattr("zf.runtime.backend_session_reader.CODEX_SESSIONS_ROOT", root)
        path = (root if case != "shared_other_root" else tmp_path / "elsewhere") / "2026/12/31" / path.name
        if case == "shared_wrong_uuid":
            path = path.with_name(path.name.replace(session, str(uuid4())))
    path.parent.mkdir(parents=True)
    registry = runtime._role_lifecycle_registry()
    registry.bind_codex_session(who, session, session_path=path)
    tracker = CostTracker(state / "cost.jsonl")
    start = datetime.now(timezone.utc) - timedelta(seconds=45)
    name = dict(workflow_run_id="RUN", run_id="RUN", task_id="T", operation_id="OP", lease_id="lease",
                dispatch_id="dispatch", attempt_id="attempt")
    append = runtime.event_writer.append

    def emit(kind, **body):
        return append(ZfEvent(type=kind, actor="orchestrator", origin="kernel", payload=body))

    def record(kind, sec, **payload):
        with path.open("a") as f:
            f.write(json.dumps(dict(type=kind, timestamp=(start + timedelta(seconds=sec)).isoformat(),
                                    payload=payload)) + "\n")

    def message():
        record("response_item", 2, role="user", type="message",
               content=[dict(type="input_text", text="private worker instruction")])

    def sample(sec, total):
        tokens = dict(input_tokens=total, output_tokens=10)
        record("event_msg", sec, type="token_count", turn_id=turn,
               info=dict(last_token_usage=tokens, total_token_usage=tokens))

    def read():
        return read_role_usage(CodexSessionReader(), path, state=state, role=role,
                               session=session, cached=None if case in ('unscoped', 'shared_uncached') else path)

    def receipt(**identity):
        event = build_disk_usage_event(role=role, usage=read(), config=cfg, usage_identity=identity)
        event.origin = "kernel"
        return event

    if case != "no_send":
        emit("task.attempt.sent", **name, role_instance=who)
    record("session_meta", 0, id=session, cwd=str(tmp_path if case == "shared_wrong_workspace" else state))
    record("event_msg", 1, type="task_started", turn_id=turn)
    record("turn_context", 1, turn_id=turn, cwd=str(state), model="test")
    message()
    sample(3, 50)
    if case in ("shared_link", "shared_hardlink"):
        original = path.rename(tmp_path / "other.jsonl")
        if case == "shared_link":
            path.symlink_to(original)
        else:
            path.hardlink_to(original)
        assert read() is None
        return
    if case.startswith("shared_"):
        observed = read()
        assert not observed.native_turn_sample and not observed.provider_usage_turn_id
        assert bool(observed.registered_prompt) == (case == "shared_reader")
    first = receipt(**name)
    if case == 'wrong_envelope':
        first.correlation_id = 'another_run'
    apply_agent_usage_event(tracker, append(first))
    if case != "unsettled":
        emit("workflow.operation.settled", workflow_run_id="OTHER" if case == "wrong_run" else "RUN",
             task_id="T", operation_id="OP")
    if case == "conflict":
        sample(4, 60)
        append(receipt(**{**name, "attempt_id": "other"}))
    if case in ("other_turn", "shared_different_turn"):
        record("event_msg", 5, type="task_complete", turn_id=turn)
        turn = str(uuid4())
        record("event_msg", 6, type="task_started", turn_id=turn)
        record("turn_context", 6, turn_id=turn, cwd=str(state), model="test")
    if case in ("bad_input", "shared_bad_input"):
        message()
    if case == "another_attempt":
        emit("task.attempt.sent", **{**name, "attempt_id": "other"}, role_instance=who)
    sample(7, 80)
    completion = "task_aborted" if case in ("aborted", "shared_aborted") else "task_complete"
    record("event_msg", 8, type="turn_aborted" if case == "shared_turn_aborted" else completion, turn_id=turn)
    if case.startswith("shared_window"):
        closed = read()
        assert closed.accounting_turn_sha256
        next_turn = turn if case == "shared_window_duplicate" else str(uuid4())
        start_sec = 6 if case == "shared_window_rollback" else 9
        record("event_msg", start_sec, type="task_started", turn_id=next_turn)
        record("turn_context", 9, turn_id=next_turn,
               cwd=str(tmp_path if case == "shared_window_wrong_workspace" else state),
               model="other" if case == "shared_window_other_model" else "test")
        if case == "shared_window_cancelled":
            record("event_msg", 10, type="turn_aborted", turn_id=next_turn)
        elif case == "shared_window_replaced":
            turn = next_turn
            sample(10, 100)
        elif case == "shared_window_stale":
            record("event_msg", 10, type="task_complete", turn_id=next_turn)
            record("event_msg", 11, type="task_started", turn_id=str(uuid4()))
        elif case == "shared_window_bad_header":
            record("session_meta", 10, id=str(uuid4()), cwd=str(state))
        elif case == "shared_window_unfinished":
            with path.open("a") as stream:
                stream.write('{"type":')
        elif case == "shared_window_redispatched":
            emit("task.attempt.sent", **{**name, "attempt_id": "new"}, role_instance=who)
        observed = read()
        assert not observed.registered_prompt and not observed.native_turn_sample and not observed.provider_usage_turn_id
        if case in ("shared_window", "shared_window_redispatched"):
            assert observed.accounting_turn_sha256 == closed.accounting_turn_sha256
        else:
            assert not observed.accounting_turn_sha256
    if case in ("shutdown", "shared_boundary"):
        for _ in range(2):
            reconcile_provider_usage_tail(state_dir=state, project_root=tmp_path, config=cfg,
                                           event_log=runtime.event_log,
                                           capture_phase="session_boundary" if case == "shared_boundary" else "shutdown_tail")
    elif case in ("shared_poll", "shared_reader"):
        assert runtime._synthesize_agent_usage(role, read())
        assert not runtime._synthesize_agent_usage(role, read())
    else:
        tail = receipt(usage_binding_status="unattributed")
        if case == "untrusted":
            tail.origin = "worker"
        if case == "different_role":
            tail.actor = "other"
        if case == "wrong_session":
            tail.payload["provider_session_id"] = str(uuid4())
        if case == "wrong_model":
            tail.payload["model"] = "another"
        if case == "partial":
            tail.payload["dispatch_id"] = "other"
        apply_agent_usage_event(tracker, append(tail))
    events = runtime.event_log.read_all()
    last = events[-1]
    assert last.type == "agent.usage" and not last.task_id and not last.correlation_id
    assert not last.payload.get("operation_id")
    assert "private worker instruction" not in str(events)
    verified = case in ("shared_window", "poll", "shutdown", "shared_poll", "shared_boundary", "shared_reader")
    facts = execution_usage_facts(state, workflow_run_id="RUN")
    assert facts["unattributed_project_samples"] == (0 if verified else 1)
    group, = facts["groups"]
    assert group["sample_count"] == (2 if verified else 1)
    assert group["total_tokens"] == (90 if verified else 60)
    assert group["billed_usd"] is None
    assert group["accounting_only_samples"] == int(verified)
    monitor = project_monitor_usage(state, events, datetime.now(timezone.utc))
    assert monitor["unattributed_samples"] == (0 if verified else 1)
    assert len(tracker.usage_records()) == 2
    if case.startswith("shared_"):
        rebuilt = CostTracker.rebuild_from_events(events, tmp_path / "rebuilt.jsonl")
        assert group_execution_usage({e.id: e for e in events}, rebuilt.usage_records(), workflow_run_id="RUN") == facts
    observed = workflow_observations(state, events, {"RUN"})
    assert list(observed) == ["RUN"]
    assert observed["RUN"]["tokens"] == group["total_tokens"]
    assert observed["RUN"]["operation_tokens"] == {"OP": group["total_tokens"]}
    assert workflow_observations(state, events, {"unknown"}) == {}


@pytest.mark.parametrize("case", [
    "ok", "wrong_request", "not_semantic", "different_checkpoint", "no_start", "wrong_attempt",
    "wrong_dispatch", "different_settlement", "another_run", "partial_tail", "foreign_task", "missing_attempt",
])
def test_resident_checkpoint_has_no_task_attempt_but_an_exact_start(tmp_path, case):
    """A taskless checkpoint may continue its own accounting after settlement."""
    from zf.runtime.settled_usage import settled_usage_identities

    runtime, _, state = _runtime(tmp_path)
    role = "orchestrator"
    rid, op, sha = "RUN", "resident-op", "1" * 64
    taskless = dict(workflow_run_id=rid, operation_id=op, task_id="", request_hash=sha)
    attempt = dict(role_instance=role, active_attempt_id="oa", lease_id="oa")
    sample = dict(source="disk_reader", backend="codex", usage_semantics="cumulative",
                  provider_session_id="session", model="model", usage_series_id="series",
                  accounting_turn_sha256="a" * 64, usage=dict(input_tokens=50, output_tokens=10))

    def emit(kind, payload, *, actor="zf-cli", run=rid, cause=None):
        return runtime.event_writer.append(ZfEvent(
            type=kind, origin="kernel", actor=actor, payload=payload, correlation_id=run, causation_id=cause))

    if case == "missing_attempt":
        attempt.pop("active_attempt_id")
    request = {**taskless, **attempt, "operation_type": "orchestrator_agent_semantic"}
    if case == "wrong_request":
        request["request_hash"] = "b" * 64
    if case == "not_semantic":
        request["operation_type"] = "task-stage"
    emit("workflow.operation.requested", request)
    trigger = {} if case == "missing_attempt" else {"attempt_id": "other" if case == "different_checkpoint" else "oa"}
    checkpoint = emit("orchestrator.semantic.checkpoint.requested", {**taskless, **trigger})
    start = {**taskless, **attempt, "dispatch_id": checkpoint.id}
    if case != "no_start":
        emit("workflow.operation.started", start, cause="wrong" if case == "wrong_dispatch" else checkpoint.id)
    first = emit("agent.usage", {
        **sample, "operation_id": op, "workflow_run_id": rid, "task_id": "T" if case == "foreign_task" else "",
        "attempt_id": "other" if case == "wrong_attempt" else "oa", "lease_id": "oa",
        "dispatch_id": checkpoint.id, "usage_sample_id": "first"}, actor=role)
    emit("workflow.operation.settled", {
        **taskless, "request_hash": "e" * 64 if case == "different_settlement" else sha})
    if case == "another_run":
        emit("workflow.operation.started", {**start, "workflow_run_id": "OTHER"}, run="OTHER")
    tail = emit("agent.usage", {
        **sample, "usage_sample_id": "tail", "usage_binding_status": "unattributed",
        "usage": dict(input_tokens=80, output_tokens=10),
        **({"operation_id": op} if case == "partial_tail" else {})}, actor=role, run=None)
    tracker = CostTracker(state / "cost.jsonl")
    for event in (first, tail):
        apply_agent_usage_event(tracker, event)
    events = runtime.event_log.read_all()
    identities = settled_usage_identities(events)
    assert set(identities) == ({tail.id} if case == "ok" else set())
    group, = execution_usage_facts(state, workflow_run_id=rid)["groups"]
    assert group["total_tokens"] == (90 if case == "ok" else 60)
    assert workflow_observations(state, events, {rid})[rid]["tokens"] == group["total_tokens"]


@pytest.mark.parametrize("case", [
    "ok", "no_send", "different_lease", "wrong_attempt", "no_dispatch", "stale", "wrong_role",
    "wrong_request", "foreign_run", "changed_turn", "different_task", "wrong_anchor",
    "broken_handoff", "unrelated_checkpoint", "later_turn", "stale_physical",
])
def test_plan_tail_matches_its_own_logical_and_physical_leases(case):
    """A resident planner can emit a proven final delta after its next checkpoint starts."""
    from zf.runtime.settled_usage import settled_usage_identities

    role = "planner"
    envelope = dict(workflow_run_id="RUN", task_id="TASK", operation_id="plan", request_hash="1" * 64)
    logical = dict(role_instance=role, active_attempt_id="dispatch", lease_id="dispatch")
    receipt = dict(role_instance=role, attempt_id="physical", lease_id="lease", dispatch_id="dispatch")
    usage = dict(source="disk_reader", backend="codex", usage_semantics="cumulative",
                 provider_session_id="session", model="model", usage_series_id="series",
                 accounting_turn_sha256="a" * 64)
    events = []

    def emit(kind, payload, actor="zf-cli", task="TASK", run="RUN"):
        events.append(ZfEvent(type=kind, origin="kernel", actor=actor, payload=payload,
                              task_id=task, correlation_id=run))

    emit("workflow.operation.requested", {**envelope, **logical, "operation_type": "fanout_reader_child"})
    if case != "no_send":
        emit("task.attempt.sent", {**envelope, **receipt}, "orchestrator")
    emit("workflow.operation.started", {**envelope, **logical, "dispatch_id": "dispatch"})
    dispatch = {**envelope, **receipt, "attempt_id": "dispatch", "run_id": "dispatch"}
    fault = {"different_lease": "lease_id", "wrong_attempt": "attempt_id", "wrong_role": "role_instance",
             "wrong_request": "request_hash", "foreign_run": "workflow_run_id", "different_task": "task_id"}
    if case in fault:
        dispatch[fault[case]] = "other"
    if case == "stale_physical":
        emit("task.attempt.sent", {**envelope, **receipt, "attempt_id": "new"}, "orchestrator")
    if case != "no_dispatch":
        emit("fanout.child.dispatched", dispatch)
    emit("agent.usage", {**envelope, **usage, "attempt_id": "other" if case == "wrong_anchor" else "dispatch",
                         "dispatch_id": "dispatch", "lease_id": "dispatch"}, role)
    emit("workflow.operation.settled", envelope)
    follow_run = "other" if case == "unrelated_checkpoint" else "RUN"
    follow = dict(workflow_run_id=follow_run, operation_id="checkpoint", request_hash="c"*64, task_id="")
    resident = dict(active_attempt_id="oa", lease_id="oa", role_instance=role)
    emit("workflow.operation.requested", {**follow, **resident, "operation_type": "orchestrator_agent_semantic"},
         task=None, run=follow_run)
    emit("orchestrator.semantic.checkpoint.requested", {**follow, "attempt_id": "oa"}, task=None, run=follow_run)
    checkpoint_id = events[-1].id
    emit("workflow.operation.started", {**follow, **resident, "dispatch_id": checkpoint_id}, task=None, run=follow_run)
    if case != "broken_handoff":
        events[-1].causation_id = checkpoint_id
    if case == "later_turn":
        emit("agent.usage", {**usage, **follow, **resident, "attempt_id": "oa", "dispatch_id": checkpoint_id,
                             "accounting_turn_sha256": "c" * 64}, role, None, follow_run)
    if case == "stale":
        emit("task.attempt.sent", {**envelope, **receipt, "attempt_id": "new"}, "orchestrator")
    if case == "changed_turn":
        usage["accounting_turn_sha256"] = "2" * 64
    emit("agent.usage", {**usage, "usage_binding_status": "unattributed"}, role, None, None)
    identities = settled_usage_identities(events)
    assert set(identities) == ({events[-1].id} if case == "ok" else set())
