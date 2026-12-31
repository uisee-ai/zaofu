"""Exercise the release observer with synthetic evidence and an isolated local Git repo."""

from dataclasses import replace
import json
import sys

import pytest

from tests.e2e import observe_delivery as observer
from tests.test_completion_gate_scope import _terminal_chain
from tests.test_ship import _git, _init_repo
from zf.core.events import ZfEvent


def _events(topology="light"):
    chain = _terminal_chain(topology, True)
    start, goal = chain[0], chain[-3]
    run = start.payload["workflow_run_id"]
    binding = dict(workflow_run_id=run, run_id=run, claim_id="claim", target_commit=goal.payload["target_commit"])

    def row(kind, **fields):
        return ZfEvent(type=kind, actor="web", origin="kernel", correlation_id=run,
                       payload={**binding, **fields})

    approval = row("run.delivery.approved" if topology == "light" else "plan.approved", branch="dev")
    goal.payload.update(claim_id="claim", delivery_approval_event_id=approval.id)
    delivery = [approval, row("run.delivery.requested", delivery_operation_id="op",
                             delivery_approval_event_id=approval.id),
                row("ship.completed", source_commit=binding["target_commit"], target_branch="dev", final_commit="f"*40),
                row("run.delivery.settled", delivery_operation_id="op")]
    return chain[:-3] + delivery + chain[-3:]


@pytest.mark.parametrize("topology", ["light", "fanout_reader"])
def test_live_alarm_is_separate_from_current_detector(tmp_path, monkeypatch, topology):
    monkeypatch.setattr(observer, "same_delivery_tree", lambda *_: True)
    events = _events(topology)
    result = observer.audit(events, tmp_path, tmp_path, "dev", 1)
    assert not result["issues"], result
    alert = ZfEvent(type="runtime.attention.needed", origin="kernel",
                    payload={"fingerprint": "failure:completion_without_gate:" + events[-2].id})
    after = observer.audit([*events, alert], tmp_path, tmp_path, "dev", 1)
    assert after["issues"] == ["recorded_gate_alert"]
    assert after["replayed_moves"] == []
    incomplete = observer.audit(events[:-1], tmp_path, tmp_path, "dev", 1)
    assert incomplete["replayed_moves"] == [events[-2].id]


@pytest.mark.parametrize("fault", ["approval", "operation", "duplicate", "dispatch", "tree", "receipt"])
def test_observer_rejects_broken_or_repeated_delivery(tmp_path, monkeypatch, fault):
    monkeypatch.setattr(observer, "same_delivery_tree", lambda *_: fault != "tree")
    events = _events()
    request = next(e for e in events if e.type == "run.delivery.requested")
    if fault == "approval":
        request.payload["delivery_approval_event_id"] = "other"
    if fault == "operation":
        request.payload["delivery_operation_id"] = "old"
    if fault == "duplicate":
        events.append(replace(request, id="duplicate"))
    if fault == "dispatch":
        events.append(replace(request, id="dispatch", type="fanout.child.dispatched"))
    if fault == "receipt":
        events[-1].causation_id = "foreign"
    result = observer.audit(events, tmp_path, tmp_path, "dev", 1)
    assert result["runs"][0]["issues"]


def test_tree_checks_use_the_recorded_delivery_not_the_moving_branch_tip(tmp_path):
    first = _init_repo(tmp_path)
    (tmp_path / "changed.txt").write_text("later accepted feature")
    _git(tmp_path, "add", "--", "changed.txt")
    _git(tmp_path, "commit", "-m", "test: add a subsequent feature", "--", "changed.txt")
    second = _git(tmp_path, "rev-parse", "HEAD")
    assert observer.same_delivery_tree(tmp_path, first, first, "main")
    assert not observer.same_delivery_tree(tmp_path, first, second, "main")
    assert not observer.same_delivery_tree(tmp_path, first, first, "foreign")


@pytest.mark.parametrize("seconds,code", [(599, 1), (600, 0)])
def test_live_window_starts_at_the_first_observed_receipt(tmp_path, monkeypatch, capsys, seconds, code):
    from types import SimpleNamespace

    events = _events()
    clock = iter([0, 10, 20, 20 + seconds])
    samples = iter([events[:-1], events, events])
    (tmp_path / "events.jsonl").touch()
    ctx = SimpleNamespace(project_root=tmp_path, config=None, state_dir=tmp_path)
    log = SimpleNamespace(read_all_readonly=lambda: next(samples), close=lambda: None)
    monkeypatch.setattr(observer, "time", SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _: None))
    monkeypatch.setattr(observer, "resolve_project_context", lambda **_: ctx)
    monkeypatch.setattr(observer, "event_log_from_project", lambda *a, **kw: log)
    monkeypatch.setattr(observer, "same_delivery_tree", lambda *_: True)
    monkeypatch.setattr(sys, "argv", ["observe", str(tmp_path), "--watch", "--timeout", "619"])
    assert observer.main() == code
    assert json.loads(capsys.readouterr().out)["observed_seconds"] == seconds
