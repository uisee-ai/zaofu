"""Read-only web surfaces for studio settings and agent monitoring."""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from zf.core.cost.tracker import CostTracker
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.web import server
from zf.web.monitor_usage import project_monitor_usage


def test_monitor_receipts_are_bound_and_project_scoped(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_project_runtime_state", lambda *args, **kwargs: "running")
    state = tmp_path / "studio"
    state.mkdir()
    TaskStore(state / "kanban.json").add(Task(id="T1", title="Test assignment", assigned_to="dev-1"))
    (state / "role_sessions.yaml").write_text(
        "roles:\n  dev-1: session-one\ninstance_meta:\n  dev-1:\n    backend: codex\n"
    )
    (state / "feature_list.json").write_text("[]")
    log = EventLog(state / "events.jsonl")
    tracker = CostTracker(state / "cost.jsonl")
    log.append(ZfEvent(type="workflow.operation.requested", payload={
        "workflow_run_id": "run-a", "operation_id": "op", "parent_stage_id": "build",
    }))
    for attempt in ("a", "b"):
        log.append(ZfEvent(type="task.attempt.started", task_id="T1", payload={
            "workflow_run_id": "run-a", "operation_id": "op", "attempt_id": attempt,
            "instance_id": "dev-1", "briefing_ref": "private-input",
        }))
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
    assert [a["attempt_id"] for a in usage["active_attempts"]] == ["b"]
    assert "private-input" not in str(usage)
    assert usage["unattributed_samples"] == 1
    assert sum(row["total_tokens"] for row in usage["groups"]) == 62
    assert {(r["stage_id"], r["attempt_id"], r["role_instance"]) for r in usage["groups"]
            if r["workflow_run_id"] == "run-a"} == {("build", "a", "dev-1"), ("build", "b", "dev-1")}
    assert (state / "cost.jsonl").read_bytes() == before
    monkeypatch.setattr(server, "_project_runtime_state", lambda *args, **kwargs: "stopped")
    stopped = server._agents(state, project_root=tmp_path, include_details=False)
    assert any(a["instance_id"] == "dev-1" and a["stale"] for a in stopped)
    assert project_monitor_usage(state, log.read_all(), datetime.now(timezone.utc), agents=stopped)["active_attempts"] == []


def test_attempt_projection_uses_exact_bindings_and_ends_old_attempts(tmp_path):
    now = datetime.now(timezone.utc)
    agents = [{"instance_id": "dev-1", "active_task": "T1"}]
    identity = dict(workflow_run_id="r1", operation_id="op", instance_id="dev-1", attempt_id="a")

    def event(kind, minutes, **values):
        return ZfEvent(type=kind, task_id="T1", ts=(now - timedelta(minutes=minutes)).isoformat(),
                       payload={**identity, **values})

    events = [
        event("task.attempt.started", 22, briefing_ref="private"),
        event("workflow.operation.started", 21, active_attempt_id="a"),
        event("worker.state.changed", 20, state="waiting"),
        event("task.attempt.started", 18, attempt_id="b", lease_id="secret"),
        event("task.attempt.superseded", 17),
        event("task.attempt.started", 16, instance_id="other", operation_id="op-other", attempt_id="c"),
        event("worker.state.changed", 12, to="needs_input", attempt_id="b"),
        event("worker.state.changed", 11, state="running"),
        event("worker.heartbeat", 8, instance_id="dev-2"),
        ZfEvent(type="task.attempt.started", task_id="T1", origin="worker",
                payload={**identity, "attempt_id": "untrusted"}),
    ]

    def read():
        return project_monitor_usage(tmp_path, events, now, agents=agents)["active_attempts"]

    assert read() == [{**identity, "task_id": "T1", "attempt_id": "b",
                       "started_at": events[3].ts, "waiting_since": events[6].ts}]
    events.append(event("worker.state.changed", 5, to="busy", attempt_id="b"))
    assert read()[0]["waiting_since"] == ""
    events.append(event("workflow.operation.settled", 4, workflow_run_id="r2", attempt_id="b"))
    assert read()
    events.append(event("task.attempt.succeeded", 3, attempt_id="b"))
    assert read() == []
    events.append(event("workflow.operation.retry_started", 2, active_attempt_id="c"))
    assert read()[0]["attempt_id"] == "c"
    events.append(event("task.attempt.started", 1, instance_id="other", attempt_id="d"))
    assert read() == []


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
