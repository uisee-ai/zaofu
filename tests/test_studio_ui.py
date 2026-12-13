"""Read-only web surfaces for studio settings and agent monitoring."""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from zf.core.cost.tracker import CostTracker
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.web import server
from zf.web.monitor_usage import project_monitor_usage


def test_monitor_receipts_are_bound_and_project_scoped(tmp_path):
    state = tmp_path / "studio"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    (state / "feature_list.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    tracker = CostTracker(state / "cost.jsonl")
    log.append(ZfEvent(type="workflow.operation.requested", payload={
        "workflow_run_id": "run-a", "operation_id": "op", "parent_stage_id": "build",
    }))
    for attempt in ("a", "b"):
        event = ZfEvent(type="agent.usage", payload={"workflow_run_id": "run-a", "operation_id": "op",
                                                    "active_attempt_id": attempt, "prompt": "private-input"})
        log.append(event)
        tracker.record_usage("dev", 20, 5, instance_id="dev-1", source_event_id=event.id)
    tracker.record_usage("other", 10, 2)
    tracker.record_usage("old", 100, 50, occurred_at="2020-01-01T00:00:00+00:00")
    before = (state / "cost.jsonl").read_bytes()
    response = TestClient(server.create_app(state, project_root=tmp_path)).get("/api/projects/default/agent-monitoring")
    assert response.status_code == 200, response.text
    usage = response.json()["execution_usage"]
    assert "private-input" not in str(usage)
    assert usage["unattributed_samples"] == 1
    assert sum(row["total_tokens"] for row in usage["groups"]) == 62
    assert {(r["stage_id"], r["attempt_id"], r["role_instance"]) for r in usage["groups"]
            if r["workflow_run_id"] == "run-a"} == {("build", "a", "dev-1"), ("build", "b", "dev-1")}
    assert (state / "cost.jsonl").read_bytes() == before


def test_minute_samples_distinguish_gaps_and_repeated_heartbeats(tmp_path):
    now = datetime.now(timezone.utc).replace(second=20)
    events = [ZfEvent(type="worker.heartbeat", actor=name, ts=(now - timedelta(minutes=age)).isoformat())
              for name, age in [("a", 0), ("a", 0), ("b", 0), ("a", 2), ("old", 61)]]
    data = project_monitor_usage(tmp_path, events, now)
    assert data["heartbeat_counts"] == [None] * 57 + [1, None, 2]
    assert data["groups"] == []


def test_provider_recheck_uses_command_status_without_leaking_override(tmp_path, monkeypatch):
    state = tmp_path / "studio"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    (state / "feature_list.json").write_text("[]")
    EventLog(state / "events.jsonl").append(ZfEvent(type="worker.heartbeat", actor="dev-1"))
    client = TestClient(server.create_app(state, project_root=tmp_path))
    monkeypatch.setenv("ZF_KANBAN_AGENT_QODER_HEADLESS_CMD", "/missing/private/path --acp")
    url = "/api/projects/default/main-bot/providers"
    response = client.get(url)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    rows = {r["id"]: r for r in response.json()["providers"]}
    assert len(rows) == 5 and "kimi-headless-canary" not in rows
    assert not rows["qoder-headless"]["available"] and "private/path" not in response.text
    assert rows["antigravity-headless"]["commands"] == ["agy"]
    monkeypatch.setenv("ZF_KANBAN_AGENT_QODER_HEADLESS_CMD", "/bin/echo --acp")
    assert any(r["id"] == "qoder-headless" and r["available"] for r in client.get(url).json()["providers"])
