"""Caller and replay checks for the incremental page readers."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from zf.core.events import EventLog, ZfEvent
from zf.core.task.schema import Task, TaskContract, TaskExecutionBinding
from zf.core.task.store import TaskStore
from zf.web import server
from zf.web.projections import events, read_model, tasks
from zf.web.projections.workflow_list import workflow_titles
from zf.web.projections.page_sync import _manifest, _patch


def client_for(state: Path):
    (state / "events.jsonl").touch(exist_ok=True)
    if not (state / "kanban.json").exists():
        (state / "kanban.json").write_text("[]")
    return TestClient(server.create_app(state, project_root=state.parent))


def resume(response):
    return {"X-ZF-View": "v1", "X-ZF-After": response.headers["X-ZF-Cursor"]}


def apply(base, response):
    patch = response.json()
    assert response.headers["X-ZF-Base"] == base.headers["X-ZF-Cursor"]
    first = base.json()
    doc = {key: first[key] for key in patch["keep"]}
    doc.update(patch["changed"])
    for key, order in patch["lists"].items():
        doc[key] = [first[key][row] if isinstance(row, int) else row for row in order]
    for key, stamps in patch.get("times", {}).items():
        row = doc[key] = {**first[key], "generated_at": stamps.pop("generated_at")}
        for name, dates in stamps.items():
            row[name] = [{**item, "generated_at": date} for item, date in zip(row[name], dates, strict=True)]
    return doc


def test_titles_without_request_files_do_not_require_a_task_store(tmp_path):
    from types import SimpleNamespace

    assert workflow_titles(SimpleNamespace(state_dir=tmp_path)) == {"items": [], "derived_state": "pending"}


def test_changed_lists_are_complete_when_rows_repeat():
    old = {"items": [{"id": 1}, {"id": 2}], "removed": True}
    new = {"items": [{"id": 2}, {"id": 2}, {"id": 3}], "added": False}
    assert _patch(new, _manifest(new), _manifest(old)) == {
        "changed": {"added": False}, "keep": [], "lists": {"items": [1, 1, {"id": 3}]},
    }


def test_workflow_delta_survives_restart_deletion_reorder_and_lost_checkpoint(tmp_path):
    state = tmp_path / "custom"
    root = state / "workflow-requests"
    root.mkdir(parents=True)
    def write(key, timestamp):
        (root / (key + ".json")).write_text(json.dumps({
            "request_id": key, "updated_at": timestamp, "status": "proposed", "private": "x" * 2048,
        }))
    for key in "abc":
        write(key, "2025-01-01-" + key)
    route = "/api/projects/default/workflow-requests"
    first = client_for(state).get(route, headers={"x-zf-view": "v1"})
    assert first.status_code == 200
    client = client_for(state)
    steady = client.get(route, headers=resume(first))
    assert apply(first, steady) == first.json()
    assert len(steady.content) < len(first.content) // 5
    (root / "c.json").unlink()
    write("a", "2026-01-01")
    write("d", "2026-01-02")
    changed = client.get(route, headers=resume(first))
    assert apply(first, changed) == client.get(route).json()
    assert [r["request_id"] for r in apply(first, changed)["items"]] == ["d", "a", "b"]
    assert 1 in changed.json()["lists"]["items"]
    for path, headers in [(route, resume(first)), (route + "?observations=true", resume(changed))]:
        reset = client.get(path, headers=headers)
        assert "X-ZF-Base" not in reset.headers and len(reset.json()["items"]) == 3
    assert "X-ZF-Base" not in client.get(route).headers


def test_light_lists_skip_ledger_and_keep_archived_bindings(tmp_path, monkeypatch):
    state = tmp_path / "custom"
    store = TaskStore(state / "kanban.json")
    store.add(Task(id="item", title="Local", contract=TaskContract(
        work_item_kind="feat", feature_id="goal", source_key="external-1", behavior="large body")))
    store.add(Task(id="old", title="Old task", status="done",
                   execution_binding=TaskExecutionBinding(workflow_run_id="previous")))
    assert store.archive_to_monthly_shard(["old"]) == ["old"]
    root = state / "workflow-requests"
    root.mkdir()
    for i in range(60):
        (root / f"{i}.json").write_text(json.dumps({"request_id": f"r{i}", "task_id": "item",
            "updated_at": str(i).zfill(3), "status": "approved", "proposal": "sensitive"}))
    client = client_for(state)
    with monkeypatch.context() as m:
        def fail(*args, **kwargs):
            raise AssertionError("an initial list replayed project history")
        m.setattr(EventLog, "read_all_readonly", fail)
        m.setattr(EventLog, "read_all", fail)
        m.setattr(events, "_events_with_seq", fail)
        m.setattr(read_model, "rebuild", fail)
        work = client.get("/api/projects/default/board-tasks?work_items=true")
        assert work.json()["tasks"][0]["contract"]["work_item_kind"] == "feat"
        assert "large body" not in work.text
        titles = client.get("/api/projects/default/workflow-titles")
        assert len(titles.json()["items"]) == 50
        assert titles.json()["items"][0]["request_id"] == "r59"
        assert "approved" not in titles.text and "sensitive" not in titles.text
    archive = client.get("/api/projects/default/workflow-archive").json()
    assert archive["archive_tasks"][0]["task_card"]["execution"]["workflow_run_id"] == "previous"
    assert [row["id"] for row in archive["tasks"]] == ["item"]


def test_inbox_badge_and_panel_agree_after_append_without_forcing_an_index(tmp_path, monkeypatch):
    state = tmp_path / "custom"
    state.mkdir()
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(type="plan.approval.requested", payload={"plan_id": "p"}))
    client = client_for(state)
    path = "/api/projects/default/operator/inbox"
    first = client.get(path, headers={"X-ZF-View": "v1"})
    count = client.get(path, headers={"X-ZF-View": "count"})
    assert count.json()["summary"] == first.json()["summary"]
    assert count.json()["summary"]["pending"] == 1
    assert "items" not in count.json() and "event_index" not in count.text
    assert read_model.projection_status(state)["projected_seq"] == 0
    log.append(ZfEvent(type="plan.approved", payload={"plan_id": "p"}))
    updated = client.get(path, headers=resume(first))
    current = apply(first, updated)
    assert current["summary"]["pending"] == 0
    assert current["items"] == client.get(path).json()["items"]


def test_task_reference_fold_keeps_nested_payloads_and_resets_on_replacement(tmp_path, monkeypatch):
    state = tmp_path / "custom"
    state.mkdir()
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(type="task.created", task_id="chosen"))
    log.append(ZfEvent(type="candidate.failed", payload={"other": {"reason": "x" * 20000 + " CHOSEN"}}))
    log.append(ZfEvent(type="task.updated", task_id="unrelated"))
    original = tasks._events_mentioning_task
    scanned = []
    def counted(rows, task):
        scanned.append(len(rows))
        return original(rows, task)
    monkeypatch.setattr(tasks, "_events_mentioning_task", counted)
    def check():
        rows = events._events_with_seq(state)
        actual = tasks._task_mentions(state, None, rows, "chosen")
        assert actual == original(rows, "chosen")
        return rows, len(actual)
    pinned, size = check()
    assert size == 2
    check()
    log.append(ZfEvent(type="task.updated", task_id="chosen"))
    assert check()[1] == 3
    assert scanned == [3, 1]
    assert tasks._task_mentions(state, None, pinned, "chosen") == original(pinned, "chosen")
    replacement = EventLog(state / "replacement.jsonl")
    replacement.append(ZfEvent(type="task.created", task_id="different"))
    replacement.path.replace(log.path)
    assert check()[1] == 0


def test_task_detail_shares_events_and_preserves_progress_and_run(tmp_path, monkeypatch):
    state = tmp_path / "custom"
    TaskStore(state / "kanban.json").add(Task(id="one", title="First", status="in_progress"))
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(type="run.started", task_id="one", payload={"run_id": "r"}))
    log.append(ZfEvent(type="worker.progress", task_id="one", payload={"phase": "implement"}))
    client = client_for(state)
    def fail(*args, **kwargs):
        raise AssertionError("duplicate full event copy")
    monkeypatch.setattr(EventLog, "read_all", fail)
    response = client.get("/api/projects/default/tasks/one", headers={"X-ZF-View": "v1"})
    assert response.status_code == 200, response.text[:200]
    data = response.json()
    assert any(row["run_id"] == "r" for row in data["runs"])
    assert data["progress_projection"]["current_phase"] == "implement"
    assert len(data["events"]) == 2
    repeated = client.get("/api/projects/default/tasks/one", headers=resume(response))
    assert apply(response, repeated)["events"] == data["events"]
    assert "operations" in repeated.json()["times"]
    log.append(ZfEvent(type="worker.progress", task_id="one", payload={"phase": "test"}))
    changed = client.get("/api/projects/default/tasks/one", headers=resume(repeated))
    assert changed.json()["changed"]["progress_projection"]["current_phase"] == "test"


def test_only_projected_times_move_without_retransmitting_operation_evidence():
    def task(at, evidence):
        return {"operations": {"generated_at": at, "operations": [{"generated_at": at, "proof": evidence}]}}
    base = _manifest(task("a", "evidence"))
    next_read = task("b", "evidence")
    patch = _patch(next_read, _manifest(next_read), base)
    assert patch["times"] == {"operations": {"generated_at": "b", "operations": ["b"]}}
    assert not patch["changed"]
    modified = task("c", "other")
    assert _patch(modified, _manifest(modified), base)["changed"] == modified


def test_inbox_panel_and_count_do_not_rehydrate_index_rows(tmp_path, monkeypatch):
    state = tmp_path / "custom"
    state.mkdir()
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent(type="plan.approval.requested", payload={"plan_id": "first"}))
    client = client_for(state)
    read_model.rebuild(state)
    assert not read_model.projection_status(state)["tail_behind"]
    calls = []
    original = read_model.hydrate_events

    def record(*args, **kwargs):
        calls.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(read_model, "hydrate_events", record)
    path = "/api/projects/default/operator/inbox"
    panel = client.get(path, headers={"X-ZF-View": "v1"})
    badge = client.get(path, headers={"X-ZF-View": "count"})
    assert panel.json()["summary"] == badge.json()["summary"]
    assert badge.json()["summary"]["pending"] == 1
    log.append(ZfEvent(type="plan.rejected", payload={"plan_id": "first"}))
    log.append(ZfEvent(type="plan.approval.requested", payload={"plan_id": "second"}))
    updated = apply(panel, client.get(path, headers=resume(panel)))
    assert [row["plan_id"] for row in updated["pending"]] == ["second"]
    assert not calls


def test_inbox_snapshot_keeps_synthesis_sources_in_order_once():
    noise = ZfEvent(type="unrelated.message")
    evidence = ZfEvent(type="external.preview.created")
    approval = ZfEvent(type="approval.requested", payload={
        "owner_route": "plan_synth_owner_decision", "source_event_id": evidence.id,
    })
    workflow = ZfEvent(type="workflow.request.submitted")
    known = ZfEvent(type="approval.requested", payload={
        "owner_route": "plan_synth_owner_decision", "source_event_id": workflow.id,
    })
    events = (noise, evidence, approval, workflow, known)
    assert read_model.inbox_snapshot_events(events) == [evidence, approval, workflow, known]


def test_inbox_panel_and_count_keep_approvals_after_legacy_null_payload(tmp_path):
    state = tmp_path / "custom"
    state.mkdir()
    log = EventLog(state / "events.jsonl")
    log.append(ZfEvent.from_dict({"type": "run.completed", "payload": None}))
    log.append(ZfEvent(type="plan.approval.requested", payload={"plan_id": "first"}))
    client = client_for(state)
    path = "/api/projects/default/operator/inbox"
    panel = client.get(path, headers={"X-ZF-View": "v1"})
    badge = client.get(path, headers={"X-ZF-View": "count"})
    assert panel.status_code == badge.status_code == 200
    assert [row["plan_id"] for row in panel.json()["pending"]] == ["first"]
    assert panel.json()["summary"] == badge.json()["summary"]
    assert badge.json()["summary"]["pending"] == 1


def test_workflow_archive_reuses_only_an_unchanged_archive_generation(tmp_path, monkeypatch):
    from zf.web.projections import workflow_list

    state = tmp_path / "custom"
    state.mkdir()
    client = client_for(state)
    store = TaskStore(state / "kanban.json")
    store.add(Task(id="old", title="First", status="done",
                   execution_binding=TaskExecutionBinding(workflow_run_id="archived")))
    assert store.archive_to_monthly_shard(["old"]) == ["old"]
    path = "/api/projects/default/workflow-archive"
    calls = []
    original = workflow_list.page_events

    def track(context):
        calls.append(context.state_dir)
        return original(context)

    monkeypatch.setattr(workflow_list, "page_events", track)
    first = client.get(path, headers={"X-ZF-View": "v1"})
    assert first.json()["archive_tasks"][0]["title"] == "First"
    assert client.get(path).json() == first.json()
    assert len(calls) == 1
    EventLog(state / "events.jsonl").append(ZfEvent(
        type="workflow.invoke.accepted", actor="kernel", origin="kernel",
        payload={"workflow_run_id": "archived", "request_id": "new-binding"},
    ))
    changed = client.get(path, headers=resume(first))
    binding = apply(first, changed)["archive_tasks"][0]["task_card"]["execution"]
    assert binding == {"workflow_run_id": "archived", "request_id": "new-binding"}
    assert len(calls) == 2
    store.add(Task(id="another", title="Second", status="done"))
    assert store.archive_to_monthly_shard(["another"]) == ["another"]
    assert {t["id"] for t in client.get(path).json()["archive_tasks"]} == {"old", "another"}
    assert len(calls) == 3
    store.add(Task(id="active", title="Now"))
    assert [t["id"] for t in client.get(path).json()["tasks"]] == ["active"]
    # Fanout membership can change with no change to archived task files.
    manifest = state / "fanouts" / "current" / "manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"children": [{"task_id": "active", "child_id": "child"}]}))
    assert client.get(path).json()["tasks"] == []
    assert len(calls) == 5
