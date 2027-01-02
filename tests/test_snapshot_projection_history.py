"""Dashboard event history cost and request isolation at the HTTP entry point."""

from collections import Counter

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from zf.core.events import EventLog, ZfEvent
from tests.test_web_server import state_dir  # noqa: F401
from zf.web import server


def test_snapshot_does_not_duplicate_the_chat_ledger_for_each_projection(state_dir, monkeypatch):
    from zf.core.events import log as event_log

    history = EventLog(state_dir / "events.jsonl")
    for i in range(35):
        history.append(ZfEvent(type="kanban.agent.reply", payload={"answer": str(i), "usage": {"total": i}}))
    counts = Counter()
    clone = event_log._clone_event

    def observe(event):
        if event.type == "kanban.agent.reply":
            counts[event.id] += 1
        return clone(event)

    monkeypatch.setattr(event_log, "_clone_event", observe)
    monkeypatch.setattr(server, "_snapshot_cache_seconds", lambda: 0)
    with TestClient(server.create_app(state_dir)) as client:
        response = client.get("/api/snapshot")
        assert response.status_code == 200
        data = response.json()
        for key in ("assignment_routes", "recovery", "mutation_audit", "worktree_drift", "hook_registry",
                    "provider_health", "execution_patterns", "pause_lifecycle"):
            assert data[key] and not data[key].get("error"), (key, data[key])
        assert isinstance(data["channels"], list)
        assert max(counts.values(), default=0) <= 2
        history.append(ZfEvent(type="kanban.agent.reply", payload={"answer": "another turn"}))
        assert client.get("/api/snapshot").json()["seq"] == data["seq"] + 1


def test_snapshot_request_does_not_expose_cached_ledger_objects(state_dir, monkeypatch):
    history = EventLog(state_dir / "events.jsonl")
    history.append(ZfEvent(type="kanban.agent.reply", payload={"usage": {"total": 10}}))

    def expose(_state, *, events=None, **kwargs):
        return {"rows": [r.payload for r in events if r.type == "kanban.agent.reply"]}

    monkeypatch.setattr(server, "project_assignment_routes", expose)
    snapshot = server._snapshot(state_dir)
    snapshot["assignment_routes"]["rows"][0]["usage"]["total"] = 0
    assert server._snapshot(state_dir)["assignment_routes"]["rows"][0]["usage"]["total"] == 10
    assert history.read_all_readonly()[-1].payload["usage"]["total"] == 10
