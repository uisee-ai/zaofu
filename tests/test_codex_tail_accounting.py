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
from zf.runtime.execution_usage_facts import execution_usage_facts
from zf.runtime.housekeeping import apply_agent_usage_event
from zf.runtime.provider_usage_reconciliation import build_disk_usage_event, reconcile_provider_usage_tail
from zf.web.monitor_usage import project_monitor_usage
from zf.web.projections.workflow_index import workflow_observations


@pytest.mark.parametrize("case", [
    "poll", "shutdown", "other_turn", "different_role", "untrusted", "wrong_session",
    "no_send", "another_attempt", "unsettled", "partial", "wrong_run", "conflict", "bad_input", "wrong_envelope", "aborted", "wrong_model", "unscoped",
])
def test_accounting_only_uses_an_unambiguous_native_turn(tmp_path, case):
    runtime, _, state = _runtime(tmp_path)
    role = replace(runtime.config.roles[0], backend="codex", role_kind="writer")
    cfg = replace(runtime.config, roles=[role])
    who = role.instance_id
    session, turn = str(uuid4()), str(uuid4())
    path = state / "workdirs" / who / "codex-home" / "sessions" / "2026/12/31" / f"rollout-2026-12-31T10-00-00-{session}.jsonl"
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
                               session=session, cached=None if case == 'unscoped' else path)

    def receipt(**identity):
        event = build_disk_usage_event(role=role, usage=read(), config=cfg, usage_identity=identity)
        event.origin = "kernel"
        return event

    if case != "no_send":
        emit("task.attempt.sent", **name, role_instance=who)
    record("session_meta", 0, id=session, cwd=str(state))
    record("event_msg", 1, type="task_started", turn_id=turn)
    record("turn_context", 1, turn_id=turn, cwd=str(state), model="test")
    message()
    sample(3, 50)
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
    if case == "other_turn":
        record("event_msg", 5, type="task_complete", turn_id=turn)
        turn = str(uuid4())
        record("event_msg", 6, type="task_started", turn_id=turn)
        record("turn_context", 6, turn_id=turn, cwd=str(state), model="test")
    if case == "bad_input":
        message()
    if case == "another_attempt":
        emit("task.attempt.sent", **{**name, "attempt_id": "other"}, role_instance=who)
    sample(7, 80)
    record("event_msg", 8, type="task_aborted" if case == "aborted" else "task_complete", turn_id=turn)
    if case == "shutdown":
        for _ in range(2):
            reconcile_provider_usage_tail(state_dir=state, project_root=tmp_path, config=cfg,
                                           event_log=runtime.event_log)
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
    verified = case in ("poll", "shutdown")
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
    observed = workflow_observations(state, events, {"RUN"})
    assert list(observed) == ["RUN"]
    assert observed["RUN"]["tokens"] == group["total_tokens"]
    assert observed["RUN"]["operation_tokens"] == {"OP": group["total_tokens"]}
    assert workflow_observations(state, events, {"unknown"}) == {}
