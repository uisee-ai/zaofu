"""Caller tests for shared, ordered recovery at the Orchestrator boundary."""

from types import SimpleNamespace

from zf.core.events.model import ZfEvent
from zf.runtime import channel_prd_evaluation_reactor, completed_turn_continuation
from zf.runtime.orchestrator_periodic_sweep import run_replay_sweep


def _runtime(tmp_path, *types):
    path = tmp_path / "journal"
    path.touch()
    rows, calls = [], []

    def append(kind):
        rows.append(ZfEvent(type=kind, actor="test"))
        with path.open("a") as stream:
            stream.write(kind + "\n")

    for kind in types:
        append(kind)

    def read():
        calls.append("read")
        return list(rows)

    def work(name):
        return lambda *args, **kwargs: calls.append(name)

    runtime = SimpleNamespace(
        state_dir=tmp_path,
        event_log=SimpleNamespace(path=path, read_all=read),
        _safe_housekeeping=lambda key, fn: fn(),
        _emit_housekeeping_failure=lambda key, exc: calls.append(("failure", key)),
        _recover_writer_fanout_task_bindings=work("bind"),
        _recover_unrecorded_writer_fanout_results=work("write"),
        _reconcile_reader_fanout_triggers=work("trigger"),
        _recover_unrecorded_reader_fanout_results=work("readers"),
        _reconcile_run_goal_completion=work("goal"),
    )
    return runtime, calls, append


def test_no_idle_scan_on_unrelated_wake(tmp_path):
    runtime, calls, _ = _runtime(tmp_path)
    run_replay_sweep(runtime, events=[ZfEvent(type="task.created", actor="test")])
    assert calls == []


def test_idle_does_not_poll_absent_work_or_redo_window(tmp_path, monkeypatch):
    runtime, calls, _ = _runtime(tmp_path, "task.created")
    monkeypatch.setattr(completed_turn_continuation, "reconcile_completed_turns",
                        lambda _: calls.append("turn"))
    run_replay_sweep(runtime, events=[])
    assert calls == ["read", "trigger", "readers", "goal"]


def test_replay_refreshes_after_append_and_preserves_failure_isolation(tmp_path, monkeypatch):
    runtime, calls, append = _runtime(tmp_path, "channel.prd_evaluation.requested")

    def evaluate(*args, **kwargs):
        append("provider.turn.closed")
        raise ValueError("invalid projection")

    monkeypatch.setattr(channel_prd_evaluation_reactor, "reconcile_channel_prd_evaluations", evaluate)
    monkeypatch.setattr(completed_turn_continuation, "reconcile_completed_turns",
                        lambda _: calls.append("turn"))
    run_replay_sweep(runtime, events=None)
    assert calls == ["read", ("failure", "channel_prd_evaluations"), "read", "trigger",
                     "readers", "goal", "turn"]


def test_manifest_recovery_without_a_started_event(tmp_path):
    runtime, calls, _ = _runtime(tmp_path)
    (tmp_path / "fanouts").mkdir()
    run_replay_sweep(runtime, events=[])
    assert calls.index("bind") < calls.index("write") < calls.index("readers")
    assert calls.count("read") == 1



def test_missing_ledger_does_not_treat_orphan_manifests_as_unbound(tmp_path):
    runtime, calls, _ = _runtime(tmp_path)
    (tmp_path / "fanouts").mkdir()

    def unreadable():
        raise OSError("unreadable ledger")

    def guard(name, consume):
        try:
            consume()
        except OSError as exc:
            runtime._emit_housekeeping_failure(name, exc)

    runtime._safe_housekeeping = guard
    runtime.event_log.read_all = unreadable
    run_replay_sweep(runtime, events=None)
    assert calls == [("failure", "event_replay")]


def test_only_full_history_replays_old_intents(tmp_path, monkeypatch):
    runtime, calls, _ = _runtime(tmp_path)
    old = ZfEvent(type="channel.prd_evaluation.requested", actor="test", ts="2001-01-01T00:00:00Z")
    runtime.event_log.read_all = lambda: [old]
    monkeypatch.setattr(channel_prd_evaluation_reactor, "reconcile_channel_prd_evaluations",
                        lambda _, *, events: calls.append(("channel", events)))
    runtime._recover_unrecorded_reader_fanout_results = lambda *, events: calls.append(("window", events))
    run_replay_sweep(runtime, events=[])
    assert calls == [("channel", [old]), ("window", []), "goal"]
