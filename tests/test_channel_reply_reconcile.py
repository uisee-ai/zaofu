"""Unknown delivery recovery uses native metadata and the existing action path."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.channel_projection import project_channel
from zf.runtime.channel_reply_reconcile import native_abort_receipt
from zf.runtime.channel_synthesis_lock import synthesis_request_in_flight
from zf.runtime.channel_adapter import dispatch_reply_request
from zf.runtime.channel_run_owner import provider_run_fields_for_request
from zf.runtime.sidecar_refs import hydrate_sidecar_ref

SID = '01a1c55c-8800-7c01-8db8-c0184a539f6c'
TURN = '01a1c55c-8843-7d52-957b-36e6faa1a5bd'
NOW = datetime.now(timezone.utc)


def _fixture(tmp_path, monkeypatch, *, synthesis=False):
    state = tmp_path / '.state'
    writer = EventWriter(EventLog(state / 'events.jsonl'))
    writer.emit('channel.created', actor='web', payload={'channel_id': 'ch-test', 'name': 'recovery', 'owner_actor_ref': 'web'})
    writer.emit('channel.member.added', actor='web', payload={'channel_id': 'ch-test', 'member_id': 'critic',
        'member_type': 'persona_agent', 'backend': 'codex-headless', 'permissions': ['read', 'message']})
    if synthesis:
        writer.emit('channel.synthesis.requested', actor='web', payload={
            'channel_id': 'ch-test', 'thread_id': 'main', 'request_id': 'synth-30'})
    writer.emit('channel.message.posted', actor='web', payload={'channel_id': 'ch-test', 'message_id': 'msg-one',
        'thread_id': 'main', 'member_id': 'web', 'role': 'user', 'text': 'Review this requirement.',
        'refs': {'synthesis_request_id': 'synth-30'} if synthesis else {}})
    body = {'channel_id': 'ch-test', 'thread_id': 'main', 'request_id': 'reply-one', 'message_id': 'msg-one',
            'target_member_id': 'critic', 'backend': 'codex-headless', 'status': 'pending', 'run_generation': 1}
    body.update(provider_run_fields_for_request('ch-test', body))
    writer.append(ZfEvent(type='channel.agent.reply.requested', payload=body, ts=NOW.isoformat()))
    started = writer.append(ZfEvent(type='channel.agent.reply.started', payload=body, ts=NOW.isoformat()))
    failure = writer.append(ZfEvent(type='channel.agent.reply.failed', causation_id=started.id,
        payload={**body, 'provider_session_id': SID, 'failure_status': 'delivery_unknown', 'retryable': False},
        ts=(NOW + timedelta(seconds=10)).isoformat()))
    home = tmp_path / 'provider-home'
    monkeypatch.setenv('CODEX_HOME', str(home))
    native = home / 'sessions/2026/11/10' / f'rollout-test-{SID}.jsonl'
    native.parent.mkdir(parents=True)
    rows = [
        {'type': 'session_meta', 'payload': {'id': SID, 'cwd': str(tmp_path)}},
        {'type': 'event_msg', 'timestamp': (NOW + timedelta(seconds=1)).isoformat(), 'payload': {'type': 'task_started', 'turn_id': TURN}},
        {'type': 'event_msg', 'timestamp': (NOW + timedelta(seconds=9)).isoformat(), 'payload': {'type': 'turn_aborted', 'turn_id': TURN}},
    ]
    native.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    service = ControlledActionService(state, writer, project_root=tmp_path, actor='web', source='operator', surface='web')
    dispatch = Mock()
    monkeypatch.setattr('zf.runtime.control_actions_channel_msg.dispatch_channel_replies_background', dispatch)
    payload = {'channel_id': 'ch-test', 'reconcile_request_id': 'reply-one', 'failure_event_id': failure.id, 'run_generation': 1}
    return service, payload, native, rows, dispatch


def _execute(service, payload):
    requested = service.writer.emit('web.action.requested', actor=service.actor, payload={'action': 'channel-drain-replies'})
    return service.execute(action='channel-drain-replies', requested_action='channel-drain-replies', requested=requested, payload=payload)


def test_reconciled_reply_retains_failure_and_dispatches_new_generation_once(tmp_path, monkeypatch):
    service, payload, _, _, dispatch = _fixture(tmp_path, monkeypatch)
    result = _execute(service, payload)
    assert result['ok'], result
    assert result['run_generation'] == 2
    receipt = hydrate_sidecar_ref(service.state_dir, result['native_abort_receipt_ref']).payload
    assert receipt['request_id'] == 'reply-one'
    assert receipt['failure_event_id'] == payload['failure_event_id']
    assert receipt['native_turn_id'] == TURN
    assert receipt['run_generation'] == 1
    assert _execute(service, payload)['replayed']
    events = service.writer.event_log.read_all()
    assert len([e for e in events if e.type == 'channel.agent.reply.requested']) == 2
    assert len([e for e in events if e.type == 'channel.agent.reply.failed']) == 1
    assert not any(e.type in {'channel.synthesis.proposed', 'channel.prd.confirmed'} for e in events)
    assert dispatch.called
    actual = dispatch_reply_request(state_dir=service.state_dir, writer=service.writer, channel_id='ch-test',
        request_id='reply-one', actor='web', source='test', project_root=tmp_path, deterministic_reply='Recovered reply')
    assert actual.completed == ['reply-one']
    channel = project_channel(service.state_dir, 'ch-test')
    assert channel['reply_requests'][0]['status'] == 'completed'
    assert channel['reply_requests'][0]['run_generation'] == 2
    service.writer.emit('channel.agent.reply.completed', actor='old-worker', payload={
        'channel_id': 'ch-test', 'request_id': 'reply-one', 'run_generation': 1})
    assert project_channel(service.state_dir, 'ch-test')['reply_requests'][0]['run_generation'] == 2


@pytest.mark.parametrize('fault', ['running', 'completed', 'completed_then_aborted', 'wrong_turn', 'wrong_session', 'wrong_project',
                                    'later_turn', 'ambiguous_turn', 'malformed', 'missing', 'stale_generation', 'stale_failure', 'non_owner'])
def test_unknown_or_mismatched_evidence_never_retries(tmp_path, monkeypatch, fault):
    service, payload, native, rows, dispatch = _fixture(tmp_path, monkeypatch)
    if fault == 'running': rows.pop()
    elif fault == 'completed': rows[-1]['payload']['type'] = 'task_complete'
    elif fault == 'completed_then_aborted':
        rows.insert(-1, {'type': 'event_msg', 'timestamp': (NOW + timedelta(seconds=8)).isoformat(),
                         'payload': {'type': 'task_complete', 'turn_id': TURN}})
    elif fault == 'wrong_turn': rows[-1]['payload']['turn_id'] = 'other'
    elif fault == 'wrong_session': rows[0]['payload']['id'] = 'other'
    elif fault == 'wrong_project': rows[0]['payload']['cwd'] = '/different'
    elif fault in {'later_turn', 'ambiguous_turn'}:
        rows.append({'type': 'event_msg', 'timestamp': (NOW + timedelta(seconds=20 if fault == 'later_turn' else 5)).isoformat(),
                     'payload': {'type': 'task_started', 'turn_id': 'other'}})
    elif fault == 'stale_generation': payload['run_generation'] = 2
    elif fault == 'stale_failure': payload['failure_event_id'] = 'other'
    elif fault == 'non_owner': service.actor = 'stranger'
    native.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    if fault == 'malformed': native.write_text('{partial')
    if fault == 'missing': native.unlink()
    result = _execute(service, payload)
    assert not result['ok'], result
    dispatch.assert_not_called()
    assert project_channel(service.state_dir, 'ch-test')['reply_requests'][0]['run_generation'] == 1


def test_concurrent_recovery_does_not_duplicate_generation(tmp_path, monkeypatch):
    service, payload, *_ = _fixture(tmp_path, monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: _execute(service, payload), range(2)))
    assert any(result['ok'] for result in results)
    assert len([e for e in service.writer.event_log.read_all() if e.type == 'channel.agent.reply.requested']) == 2


@pytest.mark.parametrize("terminal", ["turn_aborted", "task_complete", "task_completed"])
def test_retire_superseded_synthesis_releases_handoff_without_retry(tmp_path, monkeypatch, terminal):
    from dataclasses import replace

    from zf.runtime.automation_projection import _channel_attention
    from zf.runtime.workflow_config_handoff import current_handoff_blockers

    service, payload, native, rows, dispatch = _fixture(tmp_path, monkeypatch, synthesis=True)
    rows[-1]["payload"]["type"] = terminal
    rows[-1]["timestamp"] = (NOW + timedelta(seconds=11)).isoformat()
    native.write_text("".join(json.dumps(row) + "\n" for row in rows))
    service.writer.emit("channel.discussion.started", actor="web", payload={
        "channel_id": "ch-test", "thread_id": "main", "discussion_id": "d-new", "revision": 1})
    assert current_handoff_blockers(service.state_dir) == ["Channel reply reply-one"]
    outcome = _execute(service, payload)
    assert outcome["ok"], outcome
    assert outcome["status"] == "superseded"
    assert _execute(service, payload)["replayed"]
    history = service.writer.event_log.read_all()
    assert not _channel_attention(history)["failed_replies"]
    failures = [e for e in history if e.type == "channel.agent.reply.failed"]
    assert len(failures) == 2
    original, superseded = failures
    assert _channel_attention([original])["failed_replies"]
    for key, value in (("run_generation", 2), ("native_terminal_receipt_ref", None),
                       ("reconciles_failure_event_id", "other"), ("channel_id", "unrelated")):
        wrong = replace(superseded, payload={**superseded.payload, key: value})
        assert _channel_attention([original, wrong])["failed_replies"]
    receipt = hydrate_sidecar_ref(service.state_dir, outcome["native_terminal_receipt_ref"]).payload
    assert receipt["native_terminal"]["type"] == terminal
    assert receipt["failure_event_id"] == payload["failure_event_id"]
    assert current_handoff_blockers(service.state_dir) == []
    channel = project_channel(service.state_dir, "ch-test")
    assert synthesis_request_in_flight(channel, "main") is None
    assert channel["synthesis_requests"][0]["status"] == "stale_ignored"
    rows = channel["reply_requests"]
    assert rows[0]["terminal_disposition"] == "superseded" and not rows[0]["retryable"]
    events = service.writer.event_log.read_all()
    assert sum(e.type == "channel.agent.reply.requested" for e in events) == 1
    assert not any(e.type == "channel.synthesis.proposed" for e in events)
    dispatch.assert_not_called()


@pytest.mark.parametrize("fault", ["alive", "other_channel", "other_thread", "ambiguous", "wrong_owner"])
def test_superseded_synthesis_requires_exact_terminal_and_owner(tmp_path, monkeypatch, fault):
    from zf.runtime.workflow_config_handoff import current_handoff_blockers

    service, payload, native, rows, dispatch = _fixture(tmp_path, monkeypatch, synthesis=True)
    rows[-1]["payload"]["type"] = "task_complete"
    if fault == "alive":
        rows.pop()
    if fault == "ambiguous":
        rows.append({**rows[1], "payload": {"type": "task_started", "turn_id": "another"}})
    if fault == "wrong_owner":
        service.actor = "other"
    native.write_text("".join(json.dumps(row) + "\n" for row in rows))
    service.writer.emit("channel.discussion.started", actor="web", payload={
        "channel_id": "other" if fault == "other_channel" else "ch-test",
        "thread_id": "other" if fault == "other_thread" else "main", "discussion_id": "d-new"})
    assert not _execute(service, payload)["ok"]
    assert current_handoff_blockers(service.state_dir) == ["Channel reply reply-one"]
    assert synthesis_request_in_flight(project_channel(service.state_dir, "ch-test"), "main")["request_id"] == "synth-30"
    dispatch.assert_not_called()


def test_stale_timeout_and_queued_replies_release_cross_channel_blockers(tmp_path, monkeypatch):
    from zf.runtime.channel_adapter import dispatch_pending_replies
    from zf.runtime.channel_run_owner import active_reply_for_target
    from zf.runtime.workflow_config_handoff import current_handoff_blockers

    service, payload, native, rows, dispatch = _fixture(tmp_path, monkeypatch, synthesis=True)
    rows[-1].update(timestamp=(NOW + timedelta(seconds=11)).isoformat())
    rows[-1]["payload"]["type"] = "task_complete"
    native.write_text("".join(json.dumps(row) + "\n" for row in rows))
    service.writer.emit("channel.discussion.started", actor="web", payload={
        "channel_id": "ch-test", "thread_id": "main", "discussion_id": "d-new", "revision": 1})
    for i in [1, 2]:
        mid = f"decision-{i}"
        service.writer.emit("channel.message.posted", actor="web", payload={
            "message_id": mid, "thread_id": "main", "channel_id": "ch-test", "role": "user",
            "member_id": "web", "text": "Use 15 minutes."})
        body = {"channel_id": "ch-test", "message_id": mid, "thread_id": "main",
                "target_member_id": "critic", "request_id": f"queued-{i}",
                "backend": "codex-headless", "run_generation": 1, "status": "queued"}
        service.writer.emit("channel.agent.reply.requested", actor="web", payload={
            **body, **provider_run_fields_for_request("ch-test", body)})
    assert len(current_handoff_blockers(service.state_dir)) == 3
    assert active_reply_for_target(project_channel(service.state_dir, "ch-test"), "critic")
    assert _execute(service, payload)["ok"]
    assert _execute(service, payload)["replayed"]
    dispatch.assert_called_once()
    assert not active_reply_for_target(project_channel(service.state_dir, "ch-test"), "critic")
    assert len(current_handoff_blockers(service.state_dir)) == 2
    result = dispatch_pending_replies(
        state_dir=service.state_dir, writer=service.writer, channel_id="ch-test", actor="web",
        source="test", project_root=tmp_path, allow_queued=True, deterministic_reply="Confirmed 15")
    assert "reply-one" not in result.dispatched and "queued-2" in result.completed
    service.writer.emit("channel.agent.reply.failed", actor="late", payload={
        "channel_id": "ch-test", "request_id": "reply-one", "run_generation": 1,
        "failure_status": "delivery_unknown"})
    assert not current_handoff_blockers(service.state_dir)
    assert not active_reply_for_target(project_channel(service.state_dir, "ch-test"), "critic")


def _new_reply(service, *, worker=""):
    writer = service.writer
    writer.emit("channel.message.posted", actor="web", payload={
        "message_id": "fresh", "channel_id": "ch-test", "thread_id": "main", "role": "user",
        "member_id": "web", "text": "Start a new discussion."})
    request = {"channel_id": "ch-test", "thread_id": "main", "message_id": "fresh",
               "target_member_id": "critic", "request_id": "new", "backend": "codex-headless",
               "status": "pending", "run_generation": 1}
    if worker:
        request["worker_session_id"] = worker
    request.update(provider_run_fields_for_request("ch-test", request))
    writer.emit("channel.agent.reply.requested", actor="web", payload=request)
    return request


@pytest.mark.parametrize(("restart", "worker"), [(False, ""), (True, ""), (True, "shared-session")])
def test_only_explicit_restart_isolates_a_new_channel_turn_after_unknown_delivery(tmp_path, monkeypatch, restart, worker):
    from zf.runtime.channel_run_owner import channel_provider_thread_key
    service, _, *_ = _fixture(tmp_path, monkeypatch)
    if restart:
        service.writer.emit("channel.discussion.closed", actor="web", payload={
            "channel_id": "ch-test", "thread_id": "main", "reason": "explicit_restart"})
        service.writer.emit("channel.discussion.started", actor="web", payload={
            "channel_id": "ch-test", "thread_id": "main", "discussion_id": "new-session"})
    _new_reply(service, worker=worker)
    rows = project_channel(service.state_dir, "ch-test")["reply_requests"]
    keys = [channel_provider_thread_key(channel_id="ch-test", request=r, message={}) for r in rows]
    result = dispatch_reply_request(state_dir=service.state_dir, writer=service.writer, channel_id="ch-test",
                                    request_id="new", actor="web", source="web", deterministic_reply="Fresh answer")
    assert result.completed == (["new"] if restart and not worker else [])
    assert (keys[0] != keys[1]) == restart
    assert rows[0]["failure_status"] == "delivery_unknown"
    assert sum(e.type == "channel.agent.reply.started" and e.payload["request_id"] == "reply-one"
               for e in service.writer.event_log.read_all()) == 1


@pytest.mark.parametrize("fault", ["", "moved", "wrong-run", "not-owner", "started"])
def test_cancel_unstarted_request_checks_owner_generation_and_dispatch(tmp_path, monkeypatch, fault):
    service, _, _, _, dispatch = _fixture(tmp_path, monkeypatch)
    request = _new_reply(service)
    payload = {"channel_id": "ch-test", "cancel_request_id": "new", "run_id": request["run_id"], "run_generation": 1}
    if fault == "wrong-run":
        payload["run_id"] = "another"
    if fault == "moved":
        payload["run_generation"] = 2
    if fault == "not-owner":
        service.actor = "other"
    if fault == "started":
        service.writer.emit("channel.agent.reply.started", actor="web", payload=request)
    receipt = _execute(service, payload)
    if fault:
        assert receipt["_status_code"] == 409
    else:
        from zf.runtime.channel_conversation_projection import project_channel_conversation

        assert receipt["ok"] and receipt["status"] == "cancelled"
        assert _execute(service, payload)["replayed"]
        page = project_channel_conversation(service.state_dir, "ch-test")
        receipts = {r["request_id"]: r for msg in page["messages"] for r in msg.get("recipient_status", [])}
        assert receipts["new"]["status"] == "cancelled"
        assert receipts["reply-one"]["status"] == "failed"
    cancels = [e for e in service.writer.event_log.read_all()
               if e.type == "channel.agent.reply.failed" and e.payload.get("failure_status") == "cancelled"]
    assert len(cancels) == (0 if fault else 1)
    dispatch.assert_not_called()
