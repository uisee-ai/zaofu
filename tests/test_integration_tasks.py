"""Delivery of reviewed tracker work through the authenticated integration service."""

from pathlib import Path

import pytest

from tests.test_project_integrations import bind, command, context, issue
from zf.core.config.loader import load_config
from zf.core.task.schema import Task, TaskContract, TaskEvidence, TaskExecutionBinding
from zf.core.task.store import TaskStore
from zf.integrations.trackers import IntegrationError, Tracker
from zf.runtime.workflow_anchor import mark_workflow_fanout_anchor
from zf.runtime.workflow_requests import load_workflow_request


def prepare(s, monkeypatch):
    s.config = load_config(Path(__file__).parents[1] / "zf.yaml")
    _, binding = bind(s, comment=True, close=True)
    item = s.view()["items"][0]
    ref = {"key": item["key"], "digest": item["digest"]}
    s.execute({**ref, "operation": "override", "kind": "feat"})
    body = {
        **ref,
        "operation": "prepare",
        "route": "delivery:prd:standard",
        "objective": "Calendar",
        "scope": "src/forms",
        "acceptance": "Dates visible",
        "reviewed": True,
    }
    request = s.execute(body)
    monkeypatch.setattr(
        "zf.runtime.workflow_delivery.build_flow_submit_preview",
        lambda **_: {"status": "ready"},
    )
    monkeypatch.setattr(
        "zf.runtime.workflow_delivery.apply_flow_submit",
        lambda **_: {"status": "submitted", "run_id": "run-a"},
    )
    s.execute(
        {
            **ref,
            "operation": "review",
            "request_id": request["request_id"],
            "confirmed": True,
        }
    )
    return item, ref, request, body, binding


def work(name, *, run="run-a", status="done", sha="a" * 40, **fields):
    return Task(
        id=name,
        title=name,
        status=status,
        contract=TaskContract(acceptance_criteria=["Tests pass"], **fields),
        execution_binding=TaskExecutionBinding(workflow_run_id=run),
        evidence=TaskEvidence(verified_at="now", commit=sha),
    )


def post(ref):
    return {**ref, "operation": "comment", "confirmed": True, "message": "Delivered"}


def test_current_run_with_archive_and_anchor_reconciles_every_commit(context, monkeypatch):
    s = context
    item, ref, request, body, _ = prepare(s, monkeypatch)
    store = TaskStore(s.state / "kanban.json")
    store.add(work("design", sha="b" * 40))
    store.archive_to_monthly_shard(task_ids=["design"])
    store.add(work("code", source_key=item["key"], source_revision=item["revision"]))
    store.add(mark_workflow_fanout_anchor(work("anchor", status="in_progress"), workflow_run_id="run-a"))
    store.add(work("old", run="old", status="cancelled"))
    sent = []
    monkeypatch.setattr(Tracker, "post_comment", lambda *args: sent.append(args[-1]) or "receipt")
    assert (
        s.execute({**post(ref), "scope_version": s.view()["items"][0]["link"]["scope_version"]})["comment_id"]
        == "receipt"
    )
    assert (
        s.execute({**post(ref), "scope_version": s.view()["items"][0]["link"]["scope_version"]})["comment_id"]
        == "receipt"
    )
    assert len(sent) == 1 and all(c * 40 in sent[0] for c in "ab")
    link = s.view()["items"][0]["link"]
    assert link["task_ids"] == ["code", "design"] and not link.get("task_id")
    assert link["verified_count"] == 2
    s.execute({**body, "attempt": "rework"})
    link = s.view()["items"][0]["link"]
    assert not link.get("task_ids") and not link.get("task_id")
    assert link["history"][0]["task_ids"] == ["code", "design"]
    with pytest.raises(IntegrationError):
        s.execute({**post(ref), "scope_version": s.view()["items"][0]["link"].get("scope_version")})


@pytest.mark.parametrize(
    "blocker",
    ["cancelled", "in_progress", "unverified", "revision", "request", "manual"],
)
def test_manual_pick_cannot_hide_unfinished_or_conflicting_work(context, monkeypatch, blocker):
    s = context
    item, ref, request, _, _ = prepare(s, monkeypatch)
    store = TaskStore(s.state / "kanban.json")
    store.add(work("good"))
    other = work("other", source_key=item["key"], source_revision=item["revision"])
    if blocker in {"cancelled", "in_progress"}:
        other.status = blocker
    elif blocker == "unverified":
        other.evidence.verified_at = ""
    elif blocker == "revision":
        other.contract.source_revision = "stale"
    elif blocker == "request":
        other.execution_binding.request_id = "not-the-current-request"
    else:
        other.execution_binding.workflow_run_id = "another"
    store.add(other)
    monkeypatch.setattr(Tracker, "post_comment", lambda *_: pytest.fail("unexpected external write"))
    with pytest.raises(IntegrationError):
        s.execute(
            {
                **ref,
                "operation": "link",
                "task_id": "other" if blocker == "manual" else "good",
            }
        )
        s.execute({**post(ref), "scope_version": s.view()["items"][0]["link"].get("scope_version")})


def test_assign_agent_without_starting_or_mutating_tracker(context):
    s = context
    bind(s)
    item = s.view()["items"][0]
    body = {
        "key": item["key"],
        "digest": item["digest"],
        "operation": "assign",
        "agent_id": "dev",
    }
    with pytest.raises(IntegrationError):
        s.execute({**body, "agent_id": "outside"})
    assert s.execute(body)["agent_id"] == "dev"
    current = s.view()["items"][0]
    assert current["link"]["agent_id"] == "dev" and current["assignee"] == item["assignee"]
    assert not current["link"].get("run_id") and not (s.state / "kanban.json").exists()
    assert all(r.method == "GET" for r in s.client.calls)
    assert s.execute({**body, "agent_id": "", "previous": "dev"})["agent_id"] == ""


@pytest.mark.parametrize("state", ["landed", "missing", "cancelled", "changed", "no-criteria"])
def test_one_shot_rule_checks_every_landing_and_scope(context, monkeypatch, state):
    s = context
    _, ref, _, _, binding = prepare(s, monkeypatch)
    s.config.runtime.git.ship_target_branch = "main"
    command(s.root, "init", "--initial-branch=main")
    command(
        s.root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=dev@example.test",
        "commit",
        "--allow-empty",
        "-m",
        "initial",
    )
    sha = command(s.root, "rev-parse", "HEAD")
    store = TaskStore(s.state / "kanban.json")
    store.add(work("one", sha=sha))
    second = work("two", sha="f" * 40 if state == "missing" else sha)
    if state == "cancelled":
        second.status = "cancelled"
    if state == "no-criteria":
        second.contract.acceptance_criteria = []
    store.add(second)
    grant = {**ref, "operation": "rule", "action": "close", "label": "landed"}
    preview = s.execute(grant)
    s.execute({**grant, "preview": preview["preview"], "confirmed": True})
    calls = []
    monkeypatch.setattr(Tracker, "close", lambda *args: calls.append(args[2]["key"]))
    s.client.rows[0] = issue(
        labels=[{"name": "bug"}, {"name": "landed"}],
        title="Changed" if state == "changed" else "Date picker",
        updated_at="2026-12-17T00:30:00Z",
    )
    s.sync(binding["id"], force=True)
    s.sync(binding["id"], force=True)
    assert calls == ([ref["key"]] if state == "landed" else [])
    assert s.view()["rules"][0]["status"] == ("completed" if state == "landed" else "review")
    if state == "landed":
        def current():
            return next(i for i in s.view()["items"] if i["key"] == ref["key"])

        assert not current()["link"].get("closure_confirmed")
        s.client.rows[0].update(state="closed", updated_at="2026-12-17T00:31:00Z")
        s.sync(binding["id"], force=True)
        assert current()["link"]["closure_confirmed"]
        assert current()["link"]["accepted"] != current()["digest"]
        s.client.rows[0].update(title="Changed", updated_at="2026-12-17T00:32:00Z")
        s.sync(binding["id"], force=True)
        assert not current()["link"].get("closure_confirmed")
        assert calls == [ref["key"]]


def test_responsible_agent_bound_to_review_and_approval(context):
    import json

    s = context
    s.config = load_config(Path(__file__).parents[1] / "zf.yaml")
    bind(s)
    item = s.view()["items"][0]
    ref = {"key": item["key"], "digest": item["digest"]}
    agent = s.execute({**ref, "operation": "detail"})["agents"][0]
    s.execute({**ref, "operation": "assign", "agent_id": agent})
    s.execute({**ref, "operation": "override", "kind": "feat"})
    req = s.execute(
        {
            **ref,
            "operation": "prepare",
            "route": "delivery:prd:standard",
            "objective": "Calendar",
            "scope": "src",
            "acceptance": "Tested",
            "reviewed": True,
        }
    )
    saved = load_workflow_request(s.state, req["request_id"])
    manifest = json.loads(Path(saved["workflow_input_manifest_ref"]).read_text())
    assert manifest["source_refs"]["responsible_agent"] == agent
    with pytest.raises(IntegrationError, match="Assignment changed"):
        s.execute({**ref, "operation": "assign", "agent_id": ""})
    s.execute({**ref, "operation": "assign", "previous": agent, "agent_id": ""})
    with pytest.raises(IntegrationError, match="reviewed input"):
        s.execute({**ref, "operation": "review", "confirmed": True, "request_id": req["request_id"]})
    assert not (s.state / "kanban.json").exists()


def test_direct_review_contract_and_changed_delivery_confirmation(context, monkeypatch):
    s = context
    item, ref, request, _, _ = prepare(s, monkeypatch)
    store = TaskStore(s.state / "kanban.json")
    store.add(
        work(
            "from-contract",
            run="",
            source_key=item["key"],
            source_revision=item["revision"],
            source_ref=f"artifacts/integrations/{request['request_id']}/review.json",
        )
    )
    store.add(
        work(
            "older",
            run="",
            source_key=item["key"],
            source_revision=item["revision"],
            source_ref="artifacts/integrations/previous/review.json",
        )
    )
    view = s.view()["items"][0]["link"]
    assert view["task_ids"] == ["from-contract"]
    store.add(work("new-member"))
    monkeypatch.setattr(Tracker, "post_comment", lambda *_: pytest.fail("unreviewed delivery"))
    with pytest.raises(IntegrationError, match="Delivery evidence changed"):
        s.execute({**post(ref), "scope_version": view["scope_version"]})


def test_agent_assignment_requires_operator_and_has_no_dispatch_side_effect(context, monkeypatch):
    from fastapi.testclient import TestClient

    from tests.test_project_integrations import AUTH, URL
    from zf.core.events import EventWriter
    from zf.core.events.factory import event_log_from_project
    from zf.web.server import create_app

    s = context
    bind(s)
    item = s.view()["items"][0]
    body = {"operation": "assign", "key": item["key"], "digest": item["digest"], "agent_id": "dev"}
    store = TaskStore(s.state / "kanban.json")
    store.add(work("existing", run="old"))
    log = event_log_from_project(s.state, config=s.config)
    EventWriter(log).emit("user.message", actor="human", payload={"text": "test"})
    log.close()
    monkeypatch.setattr("zf.web.integration_routes.ProjectIntegrations", lambda *a, **kw: s)
    with TestClient(create_app(s.state, s.config, s.root)) as client:
        assert client.post(URL, json=body).status_code == 403
        assert client.post(URL, headers=AUTH, json={**body, "digest": "old"}).status_code == 409
        response = client.post(URL, headers=AUTH, json=body)
        assert response.status_code == 200, response.text
        assert client.get(URL, headers=AUTH).json()["items"][0]["link"] == {"agent_id": "dev"}
    assert [t.id for t in store.list_all_with_archive()] == ["existing"]


@pytest.mark.parametrize("explicit_version", [True, False])
def test_confirmed_workflow_to_delivery_without_manual_link(context, tmp_path, monkeypatch, explicit_version):
    from tests.test_project_integrations import Fake
    from zf.cli.main import main
    from zf.core.events.factory import event_log_from_project
    from zf.runtime.integration_delivery import available
    from zf.runtime.task_map_materialization import (
        commit_task_map_materialization,
        prepare_task_map_materialization,
    )
    from zf.runtime.project_integrations import ProjectIntegrations

    root = tmp_path / "delivery"
    assert (
        main(
            [
                "project",
                "init",
                "--name",
                "delivery",
                "--root",
                str(root),
                "--create",
                "--git-init",
                "--backend",
                "mock",
                "--skip-instruction-docs",
                "--no-workspace-register",
            ]
        )
        == 0
    )
    config = load_config(root / "zf.yaml")
    s = ProjectIntegrations(
        root, root / config.project.state_dir, "delivery", context.actor, config=config, client=Fake()
    )
    bind(s, comment=True)
    item = s.view()["items"][0]
    ref = {"key": item["key"], "digest": item["digest"]}
    route = next(r["route_id"] for r in available(config) if r["kind"] == "issue")
    agent = s.execute({**ref, "operation": "detail"})["agents"][0]
    s.execute({**ref, "operation": "assign", "agent_id": agent})
    task = s.execute(
        {
            **ref,
            "operation": "prepare",
            "reviewed": True,
            "route": route,
            "objective": "Repair the date picker",
            "scope": "src",
            "acceptance": "Choose a day",
            "reproducer": "Open the date picker",
        }
    )
    result = s.execute({**ref, "operation": "review", "request_id": task["request_id"], "confirmed": True})
    log = event_log_from_project(s.state, config=config)
    invokes = [event.payload for event in log.read_all() if event.type == "workflow.invoke.requested"]
    log.close()
    assert len(invokes) == 1 and invokes[0]["source_refs"]["responsible_agent"] == agent
    assert result["run_id"] == invokes[0]["run_id"]
    with pytest.raises(IntegrationError, match="already owns"):
        s.execute({**ref, "operation": "assign", "previous": agent, "agent_id": ""})
    store = TaskStore(s.state / "kanban.json")
    implementation = work("implementation", run=result["run_id"])
    implementation.execution_binding.request_id = task["request_id"]
    implementation.execution_binding.request_revision = invokes[0]["request_revision"]
    store.add(implementation)
    review = s.state / "artifacts" / "integrations" / task["request_id"] / "review.json"
    writer = work(
        "test",
        run="",
        source_key=item["key"],
        source_ref=str(review) if not explicit_version else str(review.relative_to(s.state)),
        evidence_contract={
            "workflow_run_id": result["run_id"],
            **({"tracker_revision": item["revision"]} if explicit_version else {}),
        },
    )
    plan, descriptor = prepare_task_map_materialization(
        state_dir=s.state, tasks=[writer], task_map_ref="artifacts/plan/task_map.json"
    )
    commit_task_map_materialization(state_dir=s.state, plan=plan, descriptor=descriptor, project_root=root)
    assert store.get("test").contract.source_revision.startswith("source-r")
    current = s.view()["items"][0]["link"]
    assert current["request_revision"] == invokes[0]["request_revision"] > task["revision"]
    assert current["task_ids"] == ["implementation", "test"]
    assert current["verified_count"] == 2 and not current["scope_conflict"]
    # A task document cannot grant writeback if the reviewed source changes.
    original = review.read_bytes()
    review.write_bytes(original + b" ")
    assert s.view()["items"][0]["link"]["scope_conflict"]
    with pytest.raises(IntegrationError, match="provenance conflicts"):
        s.execute({**post(ref), "scope_version": current["scope_version"]})
    review.write_bytes(original)
    monkeypatch.setattr(Tracker, "post_comment", lambda *_: "receipt")
    assert s.execute({**post(ref), "scope_version": current["scope_version"]})["status"] == "sent"


@pytest.mark.parametrize("field", ["source_revision", "tracker_revision"])
@pytest.mark.parametrize("published", [False, True])
@pytest.mark.parametrize("current", [False, True])
def test_tracker_revision_survives_task_doc(tmp_path, current, published, field):
    from zf.runtime.integration_tasks import DeliveryTasks
    from zf.runtime.task_doc import task_doc_contract_metadata, write_task_doc

    state = tmp_path / "state"
    store = TaskStore(state / "kanban.json")
    key = "9" * 64
    revision = "2026-12-25T09:42:21.596837+00:00"
    version = revision if current else "old"
    data = {"source_revision": version} if field == "source_revision" else {"evidence_contract": {field: version}}
    task = work("writer", source_key=key, **data)
    store.add(task)
    if published:
        for _ in range(2):
            doc = write_task_doc(state, store.get(task.id), project_root=tmp_path)
            store.patch_contract_fields(task.id, task_doc_contract_metadata(doc))
    scope = DeliveryTasks(state).resolve(key, {"run_id": "run-a", "source_revision": revision})
    assert scope.conflict == (not current)
    assert [t.id for t in scope.tasks] == (["writer"] if current else [])


def test_existing_tracker_task_retains_imported_version_across_updates(tmp_path):
    from zf.core.events.model import ZfEvent
    from zf.runtime.housekeeping import apply_task_contract_event
    from zf.runtime.task_doc import task_doc_contract_metadata, write_task_doc

    store = TaskStore(tmp_path / "kanban.json")
    # Simulate a pre-upgrade record with only the old source_revision field.
    task = Task(title="Legacy writer", contract=TaskContract(source_key="d" * 64))
    task.contract.source_revision = "remote-before-approval"
    store.add(task)
    doc = write_task_doc(tmp_path, store.get(task.id))
    store.patch_contract_fields(task.id, task_doc_contract_metadata(doc))
    assert store.get(task.id).contract.tracker_revision == "remote-before-approval"
    apply_task_contract_event(
        store,
        ZfEvent(
            type="task.contract.update",
            actor="zf-cli",
            task_id=task.id,
            payload={"contract": {"evidence_contract": {"check": "smoke"}}},
        ),
    )
    updated = store.get(task.id).contract
    assert updated.evidence_contract["check"] == "smoke"
    assert updated.tracker_revision == "remote-before-approval"
