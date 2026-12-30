from fastapi.testclient import TestClient
import pytest

from zf.core.task.schema import Task, TaskContract
from zf.core.task.store import TaskStore
from zf.web import board_bootstrap as module, server


def test_task_reading_record_serves_the_selected_contract_without_event_replay(tmp_path, monkeypatch):
    store = TaskStore(tmp_path / "kanban.json")
    store.add(Task(id="active", title="Active task", contract=TaskContract(behavior="Read this task")))
    store.add(Task(id="closed", title="Finished", status="done",
                   contract=TaskContract(behavior="Archived body", acceptance="TOKEN=private")))
    (tmp_path / "events.jsonl").touch()
    monkeypatch.setattr(server, "_task_detail", lambda *a, **kw: pytest.fail("full projection requested"))
    with TestClient(server.create_app(tmp_path, project_root=tmp_path)) as client:
        for task_id, behavior in [("active", "Read this task"), ("closed", "Archived body")]:
            response = client.get(f"/api/projects/default/tasks/{task_id}/record")
            assert response.status_code == 200
            assert response.json()["id"] == task_id
            assert response.json()["contract"]["behavior"] == behavior
            assert "private" not in response.text
        assert client.get("/api/projects/default/tasks/absent/record").status_code == 404
        assert client.get("/api/projects/missing-project/tasks/active/record").status_code == 404


def test_standalone_task_can_read_chat_capabilities_without_snapshot_or_grant(tmp_path, monkeypatch):
    (tmp_path / "events.jsonl").touch()
    TaskStore(tmp_path / "kanban.json").add(Task(id="active", title="Active task"))
    monkeypatch.setenv("ZF_KANBAN_AGENT_BACKEND", "codex-headless")
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "never-return-this-token")
    monkeypatch.delenv("ZF_WEB_TRUSTED_SESSION", raising=False)
    monkeypatch.delenv("ZF_WEB_PASSCODE", raising=False)

    def forbidden(*args, **kwargs):
        pytest.fail("chat capabilities must not read project snapshots or runtime history")

    for name in ("_snapshot_slice", "_runtime", "_light_runtime_projection"):
        monkeypatch.setattr(server, name, forbidden)
    with TestClient(server.create_app(tmp_path, project_root=tmp_path)) as client:
        response = client.get("/api/projects/default/kanban-agent/capabilities")
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert set(body) == {"project_id", "allowed", "agent_surface"}
        assert body["project_id"] == "default"
        assert "chat-orchestrator" in body["allowed"]
        assert body["agent_surface"]["configured_backend"] == "codex-headless"
        assert any(row["id"] == "codex-headless" for row in body["agent_surface"]["backends"])
        assert "never-return-this-token" not in response.text
        assert client.get("/api/projects/missing-project/kanban-agent/capabilities").status_code == 404
        # Project capabilities do not authorize requests.
        assert client.get("/api/web-session").json()["actions_enabled"] is False
        request = {"project_id": "default", "payload": {"message": "Check this task"}}
        assert client.post("/api/projects/default/actions/chat-orchestrator", json=request).status_code == 403


def test_real_route_reads_tasks_without_event_projection_or_unknown_metrics(tmp_path, monkeypatch):
    state = tmp_path / "custom-state"
    store = TaskStore(state / "kanban.json")
    store.add(Task(id="active", title="TOKEN=private", status="in_progress", assigned_to="dev-1"))
    store.add(Task(id="archived", title="finished", status="done"))
    (state / "events.jsonl").touch()
    app = server.create_app(state, project_root=tmp_path)
    def forbidden(*args, **kwargs):
        raise AssertionError("TaskStore first paint scanned events or built a complete projection")
    from zf.web.projections import read_model, events
    monkeypatch.setattr(read_model, "rebuild", forbidden)
    monkeypatch.setattr(events, "_events_with_seq", forbidden)
    monkeypatch.setattr(server, "_snapshot_slice", forbidden)
    before = (state / "kanban.json").read_bytes()
    result = TestClient(app).get("/api/projects/default/board-tasks")
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["source"] == "TaskStore" and body["derived_state"] == "pending"
    assert body["project_id"] == "default"
    assert body["tasks"][0]["status"] == "in_progress"
    assert "private" not in result.text
    assert [task["id"] for task in body["archive_tasks"]] == ["archived"]
    assert not {"cost", "metrics_snapshot", "runtime", "seq"} & body.keys()
    assert (state / "kanban.json").read_bytes() == before


def test_bootstrap_retries_store_change_and_never_returns_a_mixed_list(tmp_path, monkeypatch):
    store = TaskStore(tmp_path / "kanban.json")
    store.add(Task(id="one", title="before", status="pending"))
    original = TaskStore.list_all_with_archive
    calls = []
    def changed(self, **kwargs):
        value = original(self, **kwargs)
        calls.append(True)
        if len(calls) == 1:
            self.update("one", title="after")
        return value
    monkeypatch.setattr(TaskStore, "list_all_with_archive", changed)
    data = module.board_tasks(tmp_path, project_id="project")
    assert data["tasks"][0]["title"] == "after" and len(calls) == 2
    counter = iter(range(10))
    monkeypatch.setattr(module, "_identity", lambda _: next(counter))
    with pytest.raises(module.BoardTasksChanged):
        module.board_tasks(tmp_path, project_id="project")


def test_corrupt_task_file_is_unavailable_not_empty(tmp_path):
    (tmp_path / "events.jsonl").touch()
    app = server.create_app(tmp_path, project_root=tmp_path)
    (tmp_path / "kanban.json").write_text("{invalid")
    response = TestClient(app).get("/api/projects/default/board-tasks")
    assert response.status_code == 503 and "tasks" not in response.json()
