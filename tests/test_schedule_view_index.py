"""The HTTP schedule view can reuse folds but must never reuse response permissions."""

from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from tests.test_project_schedules import project, save
from zf.core.events import ZfEvent
from zf.core.task.store import Task, TaskStore
from zf.runtime.schedule_ledger import History, ScheduleViewIndex, record
from zf.web.server import create_app


def test_view_reuses_only_unchanged_prefixes_and_survives_rotation(tmp_path, monkeypatch):
    s = project(tmp_path)
    idx = ScheduleViewIndex(s.state)
    accepted = []
    original = History.accept

    def observe(history, event, state):
        accepted.append(event.id)
        original(history, event, state)

    monkeypatch.setattr(History, "accept", observe)
    record(s, "execution.claimed", {"occurrence": "one", "status": "running", "id": "A"})
    try:
        first = idx.read(s.log)
        first.runs["one"].pop("status")
        assert idx.read(s.log).runs["one"]["status"] == "running"
        assert len(accepted) == 1
        record(s, "execution.finished", {"occurrence": "one", "status": "completed", "id": "A"})
        with ThreadPoolExecutor(max_workers=4) as executor:
            snapshots = list(executor.map(lambda _: idx.read(s.log), range(8)))
        assert all(snapshot.runs["one"]["status"] == "completed" for snapshot in snapshots)
        assert len(accepted) == 2
        archive = s.log.path.parent / s.log.path.stem
        archive.mkdir(exist_ok=True)
        s.log.path.rename(archive / "2026-12-01-0001.jsonl")
        record(s, "execution.claimed", {"occurrence": "two", "status": "running", "id": "B"})
        assert set(idx.read(s.log).runs) == {"one", "two"}
        assert len(accepted) == 5
        # Replacing the entire log must discard rows beyond the new boundary.
        other = project(tmp_path / "empty")
        try:
            assert not idx.read(other.log).runs
        finally:
            other.close()
    finally:
        s.close()


def test_get_reuses_index_but_revalidates_permissions_and_evidence(tmp_path, monkeypatch):
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "simulated-only")
    monkeypatch.delenv("ZF_WEB_TRUSTED_SESSION", raising=False)
    s = project(tmp_path)
    TaskStore(s.state / "kanban.json").add(Task("demo"))
    save(s)
    s.log.append(ZfEvent(type="loop.started", actor="zf-cli"))
    url = "/api/projects/default/schedules"
    headers = {"X-ZF-Web-Token": "simulated-only"}
    client = TestClient(create_app(s.state, s.config, tmp_path))
    seen = []
    original = ScheduleViewIndex.read

    def observe(index, log):
        seen.append(index)
        return original(index, log)

    monkeypatch.setattr(ScheduleViewIndex, "read", observe)
    try:
        assert not client.get(url).json()["writable"]
        first = client.get(url, headers=headers).json()
        assert first["writable"] and len(first["jobs"]) == 1
        assert seen[0] is seen[1]
        save(s, name="Another report")
        assert len(client.get(url).json()["jobs"]) == 2
        assert not client.get(url).json()["writable"]
        # Losing evidence must fail closed even without another append.
        import zf.runtime.schedule_ledger as ledger
        with monkeypatch.context() as broken:
            def missing(*args):
                raise FileNotFoundError
            broken.setattr(ledger, "read_body", missing)
            failed = client.get(url, headers=headers).json()
            assert not failed["jobs"] and len(failed["errors"]) == 2
        assert len(client.get(url, headers=headers).json()["jobs"]) == 2
    finally:
        client.close()
        s.close()
