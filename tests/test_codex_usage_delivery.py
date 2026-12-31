"""Verify disk accounting at the boundary between Codex and a delivered operation."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from uuid import uuid4

import pytest

from tests.test_scheduler_task_attempt import _runtime, _send
from zf.core.events import ZfEvent
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.backend_session_reader import CodexSessionReader, read_role_usage
from zf.runtime.injection import build_task_prompt
from zf.runtime.task_attempt_runtime import mark_task_attempt_sent, prepare_task_attempt
from zf.runtime.transport import DispatchContext


def _read(state, role, session, turn, prompt, started, *, fault=""):
    path = state.parent / f"rollout-2026-12-31T21-43-02-{session}.jsonl"
    if role.role_kind == "writer" and fault != "writer_unscoped":
        path = state / "workdirs" / role.instance_id / "codex-home/sessions/2026/12/31" / path.name
        path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        ("session_meta", {"id": session}, -1),
        ("event_msg", {"type": "task_started", "turn_id": turn}, 0),
        ("response_item", {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": "<environment_context/>"}]}, 0),
        ("turn_context", {"turn_id": turn, "model": "test", "cwd": str(state)}, 0),
        ("response_item", {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": prompt}]}, 1),
        ("event_msg", {"type": "token_count", "info": {
            "last_token_usage": {"input_tokens": 20, "output_tokens": 5}}}, 2),
    ]
    if fault == "repeated_turn":
        rows[1:1] = [("event_msg", {"type": "task_started", "turn_id": str(uuid4())}, -1)]
    elif fault == "future_input":
        rows[-2] = (*rows[-2][:2], 3)
    elif fault in ("extra", "bound_extra", "writer_bound_extra"):
        rows.insert(-1, rows[-2])
    elif fault == "foreign_context":
        rows[3][1]["turn_id"] = str(uuid4())
    elif fault == "closed":
        rows.insert(-1, ("event_msg", {"type": "task_complete", "turn_id": turn}, 1))
    elif fault == "writer_bound_extra_new_turn":
        rows.extend([("event_msg", {"type": "task_complete", "turn_id": turn}, 3),
                     ("event_msg", {"type": "task_started", "turn_id": str(uuid4())}, 4)])
    elif fault == "assistant":
        rows[-2][1]["role"] = "assistant"
    elif fault == "stale_prompt":
        rows[-2], rows[-1] = rows[-1], rows[-2]
    path.write_text("".join(json.dumps(dict(
        type=t, payload=p, timestamp=(started + timedelta(seconds=offset)).isoformat(),
    )) + "\n" for t, p, offset in rows))
    registry = RoleSessionRegistry(
        state / "role_sessions.yaml", project_root=str(state.parent))
    registry.bind_codex_session(role.instance_id, session, session_path=path)
    return read_role_usage(CodexSessionReader(), path, state=state, role=role, session=session,
                           cached=None if fault == "uncached" else path)


@pytest.mark.parametrize("fault", [
    "", "retry", "wrong_prompt", "foreign_context", "too_early", "extra", "closed",
    "uncached", "assistant", "stale_prompt", "wrong_recycle", "missing_recycle",
    "conflicting_hook", "wrong_dispatch", "other_active", "other_operation", "future_input", "repeated_turn",
    "writer", "writer_no_hook", "writer_unlinked", "writer_digest", "writer_unscoped", "writer_context",
    "writer_old_hook", "reader_old_hook", "bound_extra", "writer_bound_extra", "writer_bound_extra_new_turn", "decorated", "digest_mismatch",
])
def test_fanout_registration_matches_exact_delivery(tmp_path, fault):
    runtime, _, state = _runtime(tmp_path, mode="enforce")
    writer = fault.startswith("writer")
    role = replace(runtime.config.roles[0], backend="codex", role_kind="writer" if writer else "reader")
    session, old, turn = (str(uuid4()) for _ in range(3))
    retry = fault in ("retry", "wrong_recycle", "missing_recycle")
    name = role.instance_id
    send = "read-retry-1" if retry else "read"
    path = state / "briefings" / f"{name}-{send}.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text("Check this candidate")
    if retry and fault != "missing_recycle":
        runtime.event_writer.append(ZfEvent(type="worker.recycled", actor=name, origin="kernel", payload={
            "old_session": old, "new_session": "", "trace_id": "RUN", "task_id": "T",
            "dispatch_id": send if fault != "wrong_recycle" else "other", "instance_id": name,
            "session_strategy": "reader_task_boundary_clear_codex",
        }))
    context = DispatchContext(task_id="T", role_name=role.name, instance_id=name,
                              dispatch_id=send, run_id="RUN", operation_id="read-op")
    attempt = prepare_task_attempt(runtime, context=context, briefing_path=path)
    started = datetime.now(timezone.utc)
    prompt = build_task_prompt(name, path, "fanout_child") + (" edited" if fault == "wrong_prompt" else "")
    evidence = {"role_instance": name}
    if fault in ("decorated", "digest_mismatch"):
        if fault == "decorated":
            prompt += " Resume this specific turn."
        evidence["delivery_prompt_sha256"] = hashlib.sha256(prompt.encode()).hexdigest() if fault == "decorated" else "stale"
    mark_task_attempt_sent(runtime, attempt, delivery_evidence=evidence)
    if "bound_extra" in fault:
        started += timedelta(seconds=1)
    keys = dict(task_id="T", workflow_run_id="RUN", operation_id="read-op", role_instance=name, dispatch_id=send)
    for kind in ("requested", "started"):
        runtime.event_writer.append(ZfEvent(type="workflow.operation." + kind, origin="kernel", payload={
            **keys, "operation_type": "fanout_writer_child" if writer else "fanout_reader_child",
            "active_attempt_id": "logical",
            "request_hash": "pinned", "provider_session_id": old if retry else session if "bound_extra" in fault else "",
        }))
    dispatch = runtime.event_writer.append(ZfEvent(type="fanout.child.dispatched", origin="kernel", payload={
        **keys, "briefing_path": str(path), "attempt_id": attempt.context.attempt_id,
        "lease_id": attempt.context.lease_id, "retry_of_run_id": "read" if retry else "",
    }))
    registry = runtime._role_lifecycle_registry()
    if not writer or fault == "writer_context":
        registry.update_instance_meta(name, fanout_context_task_id="T", fanout_context_trace_id="RUN",
                                      fanout_context_dispatch_id="other" if fault in ("wrong_dispatch", "writer_context") else send)
    if fault == "conflicting_hook":
        runtime.event_writer.append(ZfEvent(type="codex.hook.user_prompt_submit", origin="kernel",
            actor=name, payload={"session_id": session, "turn_id": str(uuid4())}))
    if fault == "other_active":
        prepare_task_attempt(runtime, context=replace(context, task_id="T2", operation_id="op2",
                                                      dispatch_id="send2"), briefing_path=path)
    if fault == "other_operation":
        for kind in ("requested", "started"):
            runtime.event_writer.append(ZfEvent(type="workflow.operation." + kind, origin="kernel", payload={
                **keys, "operation_id": "other", "dispatch_id": "other", "provider_session_id": session,
                "operation_type": "fanout_reader_child", "active_attempt_id": "other", "request_hash": "other",
            }))
    if fault == "too_early":
        started -= timedelta(seconds=1)
    if writer and fault != "writer_no_hook":
        digest = hashlib.sha256(prompt.encode()).hexdigest()
        runtime.event_writer.append(ZfEvent(
            type="codex.hook.user_prompt_submit", actor=name, origin="kernel",
            causation_id="foreign" if fault == "writer_unlinked" else dispatch.id,
            payload=dict(session_id=session, turn_id=turn,
                         submitted_prompt_sha256="wrong" if fault == "writer_digest" else digest),
        ))
    if fault in ("writer_old_hook", "reader_old_hook"):
        runtime.event_writer.append(ZfEvent(
            type="codex.hook.user_prompt_submit", actor=name, origin="kernel", causation_id=dispatch.id,
            payload=dict(session_id=old, turn_id=str(uuid4()),
                         submitted_prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest()),
        ))
        started += timedelta(seconds=1)
    usage = _read(state, role, session, turn, prompt, started, fault=fault)
    assert usage and (writer or not usage.native_turn_sample)
    assert runtime._synthesize_agent_usage(role, usage)
    event = runtime.event_log.query(type="agent.usage")[-1]
    assert not runtime._synthesize_agent_usage(role, usage)
    assert prompt not in str(event.payload)
    if fault in ("", "retry", "writer", "decorated"):
        assert event.correlation_id == "RUN" and event.task_id == "T"
        assert event.payload["attempt_id"] == attempt.context.attempt_id
        assert event.payload["lease_id"] == attempt.context.lease_id
        assert event.payload["dispatch_id"] == send
    else:
        assert event.payload["usage_binding_status"] == "unattributed"
        assert not event.task_id and not event.correlation_id


def test_unbound_semantic_operation_requires_kernel_hook_and_exact_turn(tmp_path):
    runtime, _, state = _runtime(tmp_path, mode="enforce")
    role = replace(runtime.config.roles[0], backend="codex", role_kind="reader",
                   name="orchestrator", instance_id="orchestrator")
    operation = "op-check"
    session, turn = str(uuid4()), str(uuid4())
    keys = dict(operation_id=operation, role_instance=role.instance_id, workflow_run_id="RUN",
                operation_type="orchestrator_agent_semantic", active_attempt_id="check",
                lease_id="check", request_hash="request", dispatch_id="checkpoint")
    for kind in ("requested", "started"):
        runtime.event_writer.append(ZfEvent(type="workflow.operation." + kind, origin="kernel", payload=keys))
    prompt = ("Execute the typed Orchestrator Agent semantic checkpoint in "
              f"{state}/briefings/orchestrator-{operation}.md. Read every required source and submit exactly "
              "one typed result; do not mutate canonical runtime state.")
    usage = _read(state, role, session, turn, prompt, datetime.now(timezone.utc))
    resolve = runtime._active_workflow_operation_identity_for_usage_role
    assert resolve(role, usage) == ({}, False)
    hook = dict(session_id=session, turn_id=turn, submitted_prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest())
    for origin, fields, ok in [("worker", hook, False), ("kernel", {**hook, "turn_id": str(uuid4())}, False),
                               ("kernel", hook, True), ("kernel", {**hook, "submitted_prompt_sha256": "wrong"}, False)]:
        runtime.event_writer.append(ZfEvent(type="codex.hook.user_prompt_submit", origin=origin,
                                            actor=role.instance_id, payload=fields))
        assert (resolve(role, usage)[0].get("operation_id") == operation) is ok


def test_sent_receipt_hashes_final_transport_input(tmp_path):
    runtime, _, state = _runtime(tmp_path)
    _send(runtime, state, dispatch_id="disp-1")
    sent, = runtime.event_log.query(type="task.attempt.sent")
    assert sent.payload["delivery_prompt_sha256"] == hashlib.sha256(b"read briefing").hexdigest()
    assert "read briefing" not in str(sent.payload)


@pytest.mark.parametrize("fault", ["retry", "collision"])
def test_semantic_operation_cannot_borrow_another_delivery(tmp_path, fault):
    runtime, _, state = _runtime(tmp_path, mode="enforce")
    role = replace(runtime.config.roles[0], backend="codex", role_kind="reader",
                   name="orchestrator", instance_id="orchestrator")
    session, turn = str(uuid4()), str(uuid4())
    keys = dict(operation_id="check", role_instance=role.instance_id, workflow_run_id="RUN",
                operation_type="orchestrator_agent_semantic", active_attempt_id="check",
                lease_id="check", request_hash="request", dispatch_id="original")

    def emit(kind, **overrides):
        runtime.event_writer.append(ZfEvent(type="workflow.operation." + kind, origin="kernel",
                                            payload={**keys, **overrides}))

    emit("requested")
    emit("started")
    from zf.runtime.orchestrator_agent_transport import checkpoint_prompt
    prompt = checkpoint_prompt(state / "briefings/orchestrator-check.md")
    usage = _read(state, role, session, turn, prompt, datetime.now(timezone.utc))
    runtime.event_writer.append(ZfEvent(type="codex.hook.user_prompt_submit", origin="kernel",
        actor=role.instance_id, payload=dict(session_id=session, turn_id=turn,
                                             submitted_prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest())))
    resolve = runtime._active_workflow_operation_identity_for_usage_role
    assert resolve(role, usage)[0]["dispatch_id"] == "original"
    if fault == "collision":
        for kind in ("requested", "started"):
            emit(kind, operation_id="other", role_instance="other", provider_session_id=session)
    else:
        emit("failed")
        emit("retry_started", dispatch_id="retry", recovery_class="transient_transport")
    assert resolve(role, usage) == ({}, False)
