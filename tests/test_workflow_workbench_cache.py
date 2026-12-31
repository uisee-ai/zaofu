"""Request graph cache parity, source invalidation and cold/hot read behavior."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from zf.core.config.loader import load_config
from zf.core.events import EventLog, EventWriter
from zf.core.events.model import ZfEvent
from zf.core.task.schema import Task, TaskExecutionBinding
from zf.core.task.store import TaskStore
from zf.runtime.sdlc_graph import build_sdlc_graph
from zf.runtime.workflow_requests import mark_workflow_request
from zf.web.projections import read_model, workflow_workbench_cache as cache
from zf.web.projections.workflow_workbench_sources import read_workbench_sources
from tests.test_workflow_preview_review import setup  # noqa: F401


def url(binding):
    return f"/api/projects/default/workflow-requests/{binding['request_id']}/graph"


def submit(service, binding, run="run-a"):
    for status in ("approved", "submitted"):
        mark_workflow_request(service.state_dir, binding["request_id"],
                              status=status, actor="test", run_id=run)


def oracle(client, service, binding, as_of=0):
    context = SimpleNamespace(state_dir=service.state_dir, project_root=service.project_root,
                              config=load_config(service.config_path))
    body = client.get(url(binding).removesuffix("/graph")).json()
    from zf.core.security.redaction import redact_obj
    return redact_obj(build_sdlc_graph(read_workbench_sources(context, body, as_of=as_of)))


def test_hot_read_and_new_app_reuse_sqlite_without_hydrating_or_rebuilding(setup, monkeypatch):
    client, service, binding = setup
    first = client.get(url(binding))
    assert first.status_code == 200, first.text
    assert first.json() == oracle(client, service, binding)
    with sqlite3.connect(read_model.db_path(service.state_dir)) as conn:
        assert conn.execute("SELECT count(*) FROM projection_cache WHERE kind='workflow-workbench'").fetchone()[0] == 1
    fail = Mock(side_effect=AssertionError("hot read rebuilt the graph"))
    monkeypatch.setattr(cache, "read_workbench_sources", fail)
    monkeypatch.setattr(cache, "build_sdlc_graph", fail)
    monkeypatch.setattr(cache, "event_log_from_project", fail)
    from zf.web.server import create_app
    fresh = TestClient(create_app(service.state_dir, config=load_config(service.config_path),
                                  project_root=service.project_root))
    assert fresh.get(url(binding)).json() == first.json()
    unchanged = fresh.get(url(binding), headers={"If-None-Match": first.headers["etag"]})
    assert unchanged.status_code == 304 and unchanged.content == b""
    assert unchanged.headers["etag"] == first.headers["etag"]
    fail.assert_not_called()


def test_cold_dependency_discovery_reuses_the_same_unchanged_ledger(setup, monkeypatch):
    client, service, binding = setup
    factory = cache.event_log_from_project
    reads = []
    def observed(*args, **kwargs):
        log = factory(*args, **kwargs)
        def read():
            reads.append(True)
            return log.read_all_readonly()
        return SimpleNamespace(read_all_readonly=read)
    monkeypatch.setattr(cache, "event_log_from_project", observed)
    monkeypatch.setattr(read_model, "hydrate_events_by_ref", Mock(side_effect=AssertionError("decoded ledger was indexed again")))
    response = client.get(url(binding))
    assert response.status_code == 200, response.text
    assert response.json() == oracle(client, service, binding)
    assert len(reads) == 1


def test_event_and_history_generations_remain_exact_and_isolated(setup):
    client, service, binding = setup
    submit(service, binding)
    first = client.get(url(binding))
    service.writer.append(ZfEvent(id="foreign", type="run.goal.blocked", origin="kernel",
                                 payload={"workflow_run_id": "run-b"}))
    service.writer.append(ZfEvent(id="ours", type="run.goal.blocked", origin="kernel",
                                 payload={"workflow_run_id": "run-a"}))
    latest = client.get(url(binding), headers={"If-None-Match": first.headers["etag"]})
    assert latest.status_code == 200 and latest.json() == oracle(client, service, binding)
    nodes = {n["id"]: n for n in latest.json()["nodes"]}
    assert nodes["run:run-a"]["status"] == "blocked"
    assert "run:run-b" not in nodes and "event:foreign" not in nodes
    historical = client.get(url(binding) + "?as_of=1")
    assert historical.json() == oracle(client, service, binding, as_of=1)
    assert historical.headers["etag"] != latest.headers["etag"]
    assert client.get(url(binding)).json() == latest.json()


@pytest.mark.parametrize("archived", [False, True])
def test_store_only_changes_including_archives_invalidate(setup, archived):
    client, service, binding = setup
    submit(service, binding)
    service.writer.append(ZfEvent(type="task.created", task_id="T-CACHE",
                                 correlation_id="run-a", payload={"workflow_run_id": "run-a"}))
    first = client.get(url(binding))
    store = TaskStore(service.state_dir / "kanban.json")
    store.add(Task(id="T-CACHE", title="New task", status="done" if archived else "pending",
                   execution_binding=TaskExecutionBinding(workflow_run_id="run-a")))
    updated = client.get(url(binding), headers={"If-None-Match": first.headers["etag"]})
    assert updated.status_code == 200 and updated.json() == oracle(client, service, binding)
    assert any(node["id"] == "task:T-CACHE" for node in updated.json()["nodes"])


@pytest.mark.parametrize("external", [False, True])
def test_plan_sidecar_edit_delete_and_repair_without_events_invalidates(setup, external):
    client, service, binding = setup
    submit(service, binding)
    path = (service.project_root / "docs/plan-cache.md" if external
            else service.state_dir / "artifacts/plan-cache.md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# First plan\n")
    service.writer.append(ZfEvent(type="plan.approval.requested", payload={
        "workflow_run_id": "run-a", "plan_id": "PLAN-CACHE", "plan_artifact_ref": str(path),
    }))
    previous = client.get(url(binding))
    assert previous.json()["plans"][0]["markdown"] == "# First plan\n"
    for content in ("# Revised plan\n", None, "# Repaired plan\n"):
        if content is None:
            path.unlink()
        else:
            path.write_text(content)
        response = client.get(url(binding), headers={"If-None-Match": previous.headers["etag"]})
        assert response.status_code == 200, response.text
        assert response.json() == oracle(client, service, binding)
        if content:
            assert response.json()["plans"][0]["markdown"] == content
        previous = response


def test_conditional_read_does_not_deserialize_cached_graph(setup, monkeypatch):
    client, service, binding = setup
    first = client.get(url(binding))
    original = read_model.get_cached_projection
    def metadata_only(state, key, **kwargs):
        assert key.endswith(":source"), "304 read loaded the full graph body"
        return original(state, key, **kwargs)
    monkeypatch.setattr(read_model, "get_cached_projection", metadata_only)
    response = client.get(url(binding), headers={"If-None-Match": first.headers["etag"]})
    assert response.status_code == 304 and not response.content


def test_sqlite_write_failure_still_returns_canonical_graph(setup, monkeypatch):
    client, service, binding = setup
    monkeypatch.setattr(read_model, "set_cached_projection", Mock(side_effect=sqlite3.OperationalError("locked")))
    response = client.get(url(binding))
    assert response.status_code == 200, response.text
    assert response.json() == oracle(client, service, binding)


def test_nested_package_artifact_changes_invalidate_without_ledger_changes(setup):
    client, service, binding = setup
    submit(service, binding)
    plan = service.project_root / "docs/nested-plan.md"
    plan.write_text("# Bound Plan\n")
    package = service.state_dir / "artifacts/nested-package.json"
    package.write_text(json.dumps({
        "schema_version": "plan-preview-bundle.v1", "workflow_run_id": "run-a",
        "artifacts": [{"name": "accepted_plan", "ref": str(plan),
                       "sha256": hashlib.sha256(plan.read_bytes()).hexdigest()}],
    }))
    service.writer.append(ZfEvent(type="plan.approval.requested", payload={
        "workflow_run_id": "run-a", "plan_id": "NESTED",
        "plan_artifact_package_ref": str(package),
        "plan_artifact_package_digest": hashlib.sha256(package.read_bytes()).hexdigest(),
    }))
    first = client.get(url(binding))
    assert first.status_code == 200 and first.json()["plans"][0]["markdown"] == "# Bound Plan\n"
    plan.write_text("# Tampered Plan\n")
    changed = client.get(url(binding), headers={"If-None-Match": first.headers["etag"]})
    assert changed.status_code == 200 and changed.json() == oracle(client, service, binding)
    assert changed.json()["plans"][0]["markdown"] != "# Bound Plan\n"


def test_changing_source_never_publishes_a_mixed_generation(setup, monkeypatch):
    client, service, binding = setup
    original = cache.build_sdlc_graph
    def changing(inputs):
        value = original(inputs)
        store = TaskStore(service.state_dir / "kanban.json")
        store.add(Task(id=f"T-{len(store.list_all())}", title="Concurrent task mutation"))
        return value
    monkeypatch.setattr(cache, "build_sdlc_graph", changing)
    response = client.get(url(binding))
    assert response.status_code == 503 and response.headers["retry-after"] == "1"
    assert not read_model.db_path(service.state_dir).exists() or not any(
        key.startswith("workflow-workbench.") for key, in sqlite3.connect(
            read_model.db_path(service.state_dir)).execute("SELECT key FROM projection_cache"))


def test_concurrent_reads_share_a_stable_build(setup, monkeypatch):
    client, service, binding = setup
    # Warm once to discover dependencies; a source change now needs one rebuild.
    client.get(url(binding))
    service.writer.append(ZfEvent(type="user.message", payload={"request_id": binding["request_id"]}))
    counter = Mock(wraps=cache.build_sdlc_graph)
    monkeypatch.setattr(cache, "build_sdlc_graph", counter)
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: client.get(url(binding)), range(4)))
    assert all(r.status_code == 200 for r in responses)
    assert all(r.json() == responses[0].json() for r in responses)
    assert counter.call_count == 1


def test_review_packet_generation_invalidates_previous_graph_cache_and_etag(setup, monkeypatch):
    client, service, binding = setup
    submit(service, binding)
    plan = service.project_root / "docs/lineage-cache-plan.md"
    plan.write_text("# Bound plan\n")
    service.writer.append(ZfEvent(type="plan.approval.requested", payload={
        "workflow_run_id": "run-a", "pdd_id": "TASK-42", "plan_id": "PLAN-LINEAGE",
        "plan_artifact_ref": str(plan),
    }))

    # A previous server persisted the old review representation under v2.
    build = cache.build_sdlc_graph
    def old_graph(inputs):
        graph = build(inputs)
        section = next(s for s in graph["plans"][0]["review_packet"]["sections"]
                       if s["id"] == "provenance")
        section["counts"]["lineage_ids"] = 1
        section["notes"] = ["run-a"]
        return graph

    with monkeypatch.context() as old:
        old.setattr(cache, "CACHE_VERSION", "workflow-workbench.v2")
        old.setattr(cache, "build_sdlc_graph", old_graph)
        stale = client.get(url(binding))
    assert stale.status_code == 200
    assert stale.json()["plans"][0]["review_packet"]["sections"][-1]["notes"] == ["run-a"]

    # Unchanged source files must not let the old persisted graph or its 304
    # receipt suppress recomputation after the projection implementation changes.
    latest = client.get(url(binding), headers={"If-None-Match": stale.headers["etag"]})
    assert latest.status_code == 200
    assert latest.headers["etag"] != stale.headers["etag"]
    assert latest.json() == oracle(client, service, binding)
    section = next(s for s in latest.json()["plans"][0]["review_packet"]["sections"]
                   if s["id"] == "provenance")
    assert section["counts"]["lineage_ids"] == 2
    assert "pdd_id=TASK-42" in section["notes"][0]
    assert client.get(url(binding), headers={"If-None-Match": latest.headers["etag"]}).status_code == 304
    with monkeypatch.context() as old:
        old.setattr(cache, "CACHE_VERSION", "workflow-workbench.v2")
        assert client.get(url(binding), headers={"If-None-Match": stale.headers["etag"]}).status_code == 304


def test_event_appends_during_graph_build_return_a_pinned_prefix(setup, monkeypatch):
    client, service, binding = setup
    original = cache.build_sdlc_graph
    built_heads = []
    def appending(inputs):
        built_heads.append(inputs['scope']['head_seq'])
        service.writer.append(ZfEvent(type='worker.progress', payload={'request_id':binding['request_id']}))
        return original(inputs)
    monkeypatch.setattr(cache, 'build_sdlc_graph', appending)
    response = client.get(url(binding))
    assert response.status_code == 200, response.text
    assert len(built_heads) == 1  # Appending providers do not force three full rebuilds.
    assert response.json()['scope']['head_seq'] == built_heads[-1]
    assert len(service.writer.event_log.read_all()) > built_heads[-1]
    updated = client.get(url(binding), headers={'If-None-Match':response.headers['etag']})
    assert updated.status_code == 200
    assert updated.json()['scope']['head_seq'] > response.json()['scope']['head_seq']


def test_graph_serializes_expanded_config_once_per_read(setup, monkeypatch):
    client, _, binding = setup
    original = cache.fingerprint
    configs = []
    def observed(state, paths, config=None, **kwargs):
        if config is not None: configs.append(config)
        return original(state, paths, config, **kwargs)
    monkeypatch.setattr(cache, 'fingerprint', observed)
    response = client.get(url(binding))
    assert response.status_code == 200
    assert len(configs) == 1


def test_workflow_activity_is_the_same_on_reload_and_history(setup):
    from zf.runtime.workflow_activity import project_workflow_activity

    client, service, binding = setup
    submit(service, binding)
    writer = EventWriter(EventLog(service.state_dir / "events.jsonl"), default_origin="kernel")
    request = {"workflow_run_id": "run-a", "request_id": binding["request_id"]}
    writer.emit("workflow.invoke.accepted", payload=request)
    for task, phases in [("old", ["requested", "started", "failed"]), ("active", ["requested", "started"])]:
        for phase in phases:
            writer.emit("workflow.operation." + phase, task_id=task, payload={**request, "task_id": task,
                "operation_type": "fanout_writer_child", "operation_id": task, "parent_stage_id": "impl",
                "task_map_generation": "G1", "role_instance": task, "active_attempt_id": task + "-1",
                "request_hash": "hash-" + task})
    events = writer.event_log.read_all()
    current, _ = project_workflow_activity(events, "run-a")
    assert current["phase"] == "running"
    assert current["blocked_operation_ids"] == ["old"] and current["active_operation_ids"] == ["active"]
    writer.emit("human.escalate", actor="run-manager", payload={**request, "blocking_scope": "run",
                "checkpoint_id": "owner", "decision_token": "owner-token"})
    assert project_workflow_activity(writer.event_log.read_all(), "run-a")[0]["phase"] == "running"
    detail_url = url(binding).removesuffix("/graph")
    assert client.get(detail_url).json()["lifecycle"]["execution_phase"] == current["phase"]
    writer.emit("run.paused", payload=request)
    for page in ("", "/structure"):
        graph = client.get(url(binding) + page).json()
        assert graph["scope"]["activity"]["phase"] == "paused"
        history = client.get(url(binding) + page, params={"as_of": len(events)}).json()
        assert history["scope"]["activity"] == current and history["scope"]["execution_started"]


def test_graph_and_detail_wait_on_a_live_owner_decision_until_resolution(setup):
    client, service, binding = setup
    submit(service, binding)
    writer = EventWriter(EventLog(service.state_dir / "events.jsonl"), default_origin="kernel")
    request = {"workflow_run_id": "run-a", "request_id": binding["request_id"]}
    writer.emit("workflow.invoke.accepted", payload=request)
    writer.emit("run.manager.action.planned", actor="run-manager",
                payload={**request, "action": "orchestrator-rework-triage", "recovery_case_id": "repair"})

    def check(phase):
        assert client.get(url(binding)).json()["scope"]["activity"]["phase"] == phase
        detail = client.get(url(binding).removesuffix("/graph")).json()
        assert detail["lifecycle"]["execution_phase"] == phase

    gate = {**request, "blocking_scope": "run", "checkpoint_id": "checkpoint", "decision_token": "token"}
    for change in ({"blocking_scope": "side"}, {"workflow_run_id": "other"}):
        writer.emit("human.escalate", actor="run-manager",
                    payload={**gate, "decision_token": str(change), **change})
    check("recovering")
    writer.emit("human.escalate", actor="run-manager", payload=gate)
    check("waiting_human")
    cursor = len(writer.event_log.read_all())
    writer.emit("run.manager.human_decision.applied", actor="run-manager", payload={"decision_token": "token"})
    check("recovering")
    past = client.get(url(binding), params={"as_of": cursor}).json()
    assert past["scope"]["activity"]["phase"] == "waiting_human"


def test_graph_replays_run_recovery_with_its_own_request_id(setup):
    from zf.runtime.workflow_activity import project_workflow_activity

    client, service, binding = setup
    submit(service, binding)
    writer = EventWriter(EventLog(service.state_dir / "events.jsonl"), default_origin="kernel")
    request = {"workflow_run_id": "run-a", "request_id": binding["request_id"]}
    writer.emit("workflow.invoke.accepted", payload=request)
    for phase in ("requested", "started", "failed"):
        writer.emit("workflow.operation." + phase, task_id="check", payload={
            **request, "task_id": "check", "operation_type": "fanout_reader_child",
            "operation_id": "check", "parent_stage_id": "verify", "task_map_generation": "G1",
            "role_instance": "verify", "active_attempt_id": "check-1", "request_hash": "hash-check",
        })
    # A foreign action cannot recover this Run even if it carries its intake request ID.
    writer.emit("run.manager.action.planned", payload={
        **request, "workflow_run_id": "run-b", "recovery_case_id": "foreign",
    })
    before = writer.event_log.read_all()
    assert project_workflow_activity(before, "run-a")[0]["phase"] == "blocked"
    action = {"workflow_run_id": "run-a", "request_id": "oa-candidate-review-1",
              "action": "orchestrator-rework-triage", "recovery_case_id": "repair"}
    writer.emit("run.manager.action.planned", actor="run-manager", payload=action)
    writer.emit("run.manager.action.applied", actor="run-manager", payload=action)
    events = writer.event_log.read_all()
    current, _ = project_workflow_activity(events, "run-a")
    assert current["phase"] == "recovering" and current["recovery_case_ids"] == ["repair"]
    assert current["blocked_operation_ids"] == ["check"]
    detail = client.get(url(binding).removesuffix("/graph")).json()
    assert detail["lifecycle"]["execution_phase"] == current["phase"]
    for page in ("", "/structure"):
        path = url(binding) + page
        assert client.get(path).json()["scope"]["activity"] == current
        past = client.get(path, params={"as_of": len(before)}).json()["scope"]["activity"]
        assert past["phase"] == "blocked" and not past["recovery_case_ids"]
    writer.emit("run.paused", payload=request)
    for page in ("", "/structure"):
        path = url(binding) + page
        assert client.get(path).json()["scope"]["activity"]["phase"] == "paused"
        assert client.get(path, params={"as_of": len(events)}).json()["scope"]["activity"] == current


def test_studio_graph_is_smaller_and_isolated_from_full_and_historical_reads(setup):
    client, service, binding = setup
    submit(service, binding)
    store = TaskStore(service.state_dir / "kanban.json")
    store.add(Task(id="VISIBLE", title="Bound task", status="pending",
                   execution_binding=TaskExecutionBinding(workflow_run_id="run-a")))
    for name, kind in (("hidden", "worker.runtime.observed"), ("start", "task.attempt.started"),
                       ("finish", "task.attempt.succeeded")):
        service.writer.append(ZfEvent(id=name, origin="kernel", task_id="VISIBLE", type=kind,
                                     payload={"workflow_run_id": "run-a", "attempt_id": "try-1",
                                              "log": "EXTRA-PRIVATE-PAYLOAD"}))

    path = url(binding)
    full = client.get(path)
    compact = client.get(path, params={"view": "studio"}, headers={"If-None-Match": full.headers["etag"]})
    assert compact.status_code == 200, compact.text
    graph = compact.json()
    assert graph["schema_version"] == "sdlc-workbench-studio.v1"
    assert graph["scope"]["head_seq"] == full.json()["scope"]["head_seq"]
    assert graph["scope"]["run_id"] == "run-a"
    assert len(compact.content) < len(full.content)
    assert "EXTRA-PRIVATE-PAYLOAD" not in compact.text
    assert [row["id"] for row in graph["timeline"] if row.get("task_id") == "VISIBLE"] == ["start", "finish"]
    task = next(item for item in graph["nodes"] if item["id"] == "task:VISIBLE")
    assert task["data"]["actual"]["title"] == "Bound task"
    assert "contract" not in task["data"]["actual"]
    headers = {"If-None-Match": compact.headers["etag"]}
    assert client.get(path, params={"view": "studio"}, headers=headers).status_code == 304
    assert client.get(path, headers=headers).json() == full.json()
    historical = client.get(path, params={"view": "studio", "as_of": 1}, headers=headers)
    assert historical.json() == oracle(client, service, binding, as_of=1)
    service.writer.append(ZfEvent(id="more", type="task.updated", task_id="VISIBLE",
                                 payload={"workflow_run_id": "run-a"}))
    refreshed = client.get(path, params={"view": "studio"}, headers=headers)
    assert refreshed.status_code == 200
    assert refreshed.json()["timeline"][-1]["id"] == "more"


def test_studio_cache_contention_does_not_block_a_canonical_response(setup):
    client, service, binding = setup
    submit(service, binding)
    read_model.set_cached_projection(service.state_dir, "warmup", kind="test", source_seq=0, payload={})
    with sqlite3.connect(read_model.db_path(service.state_dir)) as competing:
        competing.execute("BEGIN IMMEDIATE")
        response = client.get(url(binding), params={"view": "studio"})
        assert response.status_code == 200
        assert response.json()["scope"]["run_id"] == "run-a"


def test_default_alias_workbench_follows_the_resolved_route_without_rewriting_origin(setup, tmp_path, monkeypatch):
    from zf.core.config.project_context import resolve_project_context
    from zf.core.workspace import WorkspaceRegistry
    from zf.web.server import create_app

    client, service, binding = setup
    submit(service, binding)
    config = load_config(service.config_path)
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "workspace-home"))
    context = resolve_project_context(cwd=service.project_root, require_config=True)
    canonical = WorkspaceRegistry().upsert_context(context).project_id
    assert canonical == client.get("/api/workspace/projects").json()["server_default_project_id"]
    alias = url(binding)
    path = alias.replace("/default/", f"/{canonical}/")
    previous = client.get(alias).json()["scope"]
    assert previous["project_id"] == "default"
    expected = {**previous, "project_id": canonical}
    structure = client.get(path + "/structure")
    assert structure.json()["scope"]["project_id"] == canonical
    for route, headers in ((path, {}), (path + "?view=studio", {}),
                           (path + "/execution", {"X-ZF-Structure-Generation": structure.headers["etag"]})):
        response = client.get(route, headers=headers)
        assert response.status_code == 200, response.text
        scope = response.json()["scope"]
        for key in ("project_id", "request_id", "run_id", "revision", "proposal_digest"):
            assert scope[key] == expected[key]
    assert client.get(path, params={"as_of": previous["source_seq"]}).json()["scope"]["project_id"] == canonical
    assert client.get(alias.removesuffix("/graph")).json()["result"]["project_id"] == "default"
    assert client.get(alias).json()["scope"] == previous
    assert client.get(path).json()["scope"] == expected

    # A different server default must not inherit an alias mapping from the SQLite cache.
    other = TestClient(create_app(service.state_dir, config=config, project_root=service.project_root,
                                  default_project_enabled=False))
    assert other.get(path).json()["scope"]["project_id"] == "default"
    assert other.get(path + "/structure").json()["scope"]["project_id"] == "default"
    assert other.get(path + "/execution", headers={
        "X-ZF-Structure-Generation": structure.headers["etag"],
    }).status_code == 409
    assert client.get(path).json()["scope"] == expected
