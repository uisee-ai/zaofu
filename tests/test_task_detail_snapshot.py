"""Task detail must keep its incremental view usable on a large ledger."""

from fastapi.testclient import TestClient

from zf.core.events import EventLog, ZfEvent
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.web import server
from zf.web.projections import events, tasks


def test_task_detail_reuses_matching_rows_when_only_one_derived_view_fits(tmp_path, monkeypatch):
    state = tmp_path / "project-state"
    TaskStore(state / "kanban.json").add(Task(id="T-42", title="Archived evidence"))
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(type="task.created", task_id="T-42"))
    log.append(ZfEvent(type="candidate.ready", payload={
        "nested": [{"description": "mentions t-42 here", "candidate_ref": "original"}],
    }))
    log.append(ZfEvent(type="task.updated", task_id="other", payload={"candidate_ref": "foreign"}))
    client = TestClient(server.create_app(state, project_root=tmp_path, read_only=True))

    # Simulate a single decoded project already exceeding the process budget.
    monkeypatch.setattr(events, "_EVENTS_WITH_SEQ_CACHE", {})
    monkeypatch.setattr(events, "_DERIVED_CACHE", {})
    monkeypatch.setattr(events, "_CACHE_BUDGET_BYTES", 1)
    original = tasks._events_mentioning_task
    scans = []

    def collect(rows, task_id):
        scans.append(len(rows))
        return original(rows, task_id)

    monkeypatch.setattr(tasks, "_events_mentioning_task", collect)

    def read():
        response = client.get("/api/projects/default/tasks/T-42")
        assert response.status_code == 200
        result = response.json()
        assert "error" not in result["handoff_summary"]
        return result["links"]["candidate"]

    assert read() == "original"
    assert read() == "original"
    log.append(ZfEvent(type="task.updated", task_id="T-42", payload={"candidate_ref": "updated"}))
    assert read() == "updated"
    replacement = EventLog(state / "next.jsonl")
    replacement.append(ZfEvent(type="task.created", task_id="T-42"))
    replacement.path.replace(log.path)
    assert read() == ""
    assert scans == [3, 1, 1]


def test_task_run_fallback_does_not_see_an_append_halfway_through_detail(tmp_path, monkeypatch):
    state = tmp_path / "ledger"
    TaskStore(state / "kanban.json").add(Task(id="T-7", title="Pinned task"))
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(type="task.created", task_id="T-7"))
    client = TestClient(server.create_app(state, project_root=tmp_path, read_only=True))
    original = tasks.read_task_runs

    def append_after_run_read(**kwargs):
        runs = original(**kwargs)
        log.append(ZfEvent(type="task.updated", task_id="T-7"))
        return runs

    def counts():
        response = client.get("/api/projects/default/tasks/T-7")
        assert response.status_code == 200
        data = response.json()
        fallback = next(row for row in data["runs"] if row["run_id"] == "event-log-latest")
        return len(data["events"]), fallback["summary"]["event_count"]

    with monkeypatch.context() as patch:
        patch.setattr(tasks, "read_task_runs", append_after_run_read)
        assert counts() == (1, 1)
    assert counts() == (2, 2)
