"""Fast task reads must stay inside the submitted request and its verified plan lineage."""

import hashlib
import json

import pytest

from tests.test_workflow_config_apply import _proposal
from zf.core.config.project_context import resolve_project_context
from zf.core.task.schema import Task, TaskContract, TaskExecutionBinding
from zf.core.task.store import TaskStore
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.plan_artifact_package import build_plan_artifact_package, write_plan_artifact_package
from zf.runtime.run_contract import write_run_contract_snapshot
from zf.runtime.workflow_requests import workflow_request_path
from zf.web.projections.workflow_task_canvas import read_task_canvas


def _package(state, contract, generation, rows, prior=None):
    body = {"schema_version": "task-map.v1", "tasks": rows}
    port = write_immutable_json_sidecar(
        state, body, root="plan-ports", kind="task_map", schema_version="task-map.v1", created_by="test",
    )
    package = build_plan_artifact_package(
        workflow_run_id="run", flow_kind="issue", producer_stage_id="plan", run_contract=contract,
        plan_revision=generation, task_map_generation=generation, supersedes=prior, required_ports=["task_map"],
        produced=[{**port, "logical_name": "task_map", "artifact_kind": "task_map", "producer_stage_id": "plan"}],
    )
    descriptor = write_plan_artifact_package(state, package)
    ref = f"artifacts/fanouts/{generation}/task_map.json"
    path = state / ref
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(body, indent=2))
    refs = {"plan_artifact_package_ref": descriptor["ref"], "plan_artifact_package_digest": descriptor["sha256"],
            "task_map_ref": ref, "task_map_generation": generation}
    return descriptor, TaskContract(evidence_contract={"workflow_run_id": "run", "source_refs": refs})


@pytest.fixture
def canvas(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    proposal, ref, _ = _proposal(project)
    context = resolve_project_context(cwd=project, require_config=True)
    state = context.state_dir
    digest = proposal["proposal_digest"]
    req = {"request_id": "req-apply", "project_id": "project", "run_id": "run", "revision": 1,
           "confirmed": True, "status": "running", "proposal_ref": ref, "proposal_digest": digest,
           "proposal_revision": 1, "task_id": "root"}
    workflow_request_path(state, "req-apply").write_text(json.dumps(req))
    contract = write_run_contract_snapshot(state, {
        "schema_version": "run-contract.v1", "workflow": {"kind": "issue", "proposal_digest": digest},
    })
    prior, first = _package(state, contract, "prior", [
        {"task_id": "A"}, {"task_id": "B", "supersedes_task_ids": ["A"]},
    ])
    _, second = _package(state, contract, "latest", [
        {"task_id": "A"}, {"task_id": "C", "payload": {"supersedes_task_ids": ["B", "foreign"]}},
    ], prior)
    binding = TaskExecutionBinding(workflow_run_id="run")
    store = TaskStore(state / "kanban.json")
    store.add_many([
        Task(id="root", execution_binding=TaskExecutionBinding(owner="workflow", request_id="req-apply",
                                                              request_revision=1)),
        Task(id="foreign", title="other project", execution_binding=TaskExecutionBinding(workflow_run_id="elsewhere")),
        Task(id="A", title="Base", execution_binding=binding, contract=first),
        Task(id="C", title="Current", execution_binding=binding, contract=second, blocked_by=["A", "foreign"]),
        Task(id="B", title="Old", execution_binding=binding, contract=first),
    ])
    store.update("B", status="done", completed_at="2026-12-30T12:01:00Z")
    return context, req, store


def test_task_canvas_uses_current_records_and_one_verified_plan_head(canvas):
    context, req, _ = canvas
    projection = read_task_canvas(context, "project", "req-apply")
    assert projection is not None
    assert projection["schema_version"] == "workflow-task-canvas.v1"
    assert projection["root_task_id"] == "root"
    assert projection["proposal_digest"] == req["proposal_digest"]
    cards = {task["id"]: task for task in projection["tasks"]}
    assert set(cards) == {"A", "B", "C"}
    assert cards["B"]["status"] == "done"
    assert cards["B"]["supersedes_task_ids"] == []
    assert cards["C"]["supersedes_task_ids"] == ["B"]
    assert cards["C"]["blocked_by"] == ["A"]
    assert "foreign" not in repr(projection)
    assert "source_refs" not in repr(projection)


@pytest.mark.parametrize(("key", "value"), [
    ("status", "approved"), ("run_id", ""), ("run_id", "elsewhere"), ("project_id", "other"),
    ("revision", 2), ("proposal_digest", "stale"), ("request_id", "different"), ("task_id", "foreign"),
])
def test_task_canvas_falls_back_on_a_changed_request(canvas, key, value):
    context, req, _ = canvas
    workflow_request_path(context.state_dir, "req-apply").write_text(json.dumps({**req, key: value}))
    assert read_task_canvas(context, "project", "req-apply") is None


def test_task_canvas_reuses_a_verified_contract_only_within_one_read(canvas, monkeypatch):
    from zf.web.projections import workflow_task_canvas as module

    context, _, _ = canvas
    reads = []
    load = module.load_run_contract_snapshot

    def count(state, descriptor):
        reads.append(descriptor)
        return load(state, descriptor)

    monkeypatch.setattr(module, "load_run_contract_snapshot", count)
    for count_reads in (1, 2):
        assert read_task_canvas(context, "project", "req-apply")
        assert len(reads) == count_reads


def test_task_canvas_declines_an_indirect_request_file(canvas):
    context, _, _ = canvas
    path = workflow_request_path(context.state_dir, "req-apply")
    path.symlink_to(path.rename(path.with_suffix(".copy")))
    assert read_task_canvas(context, "project", "req-apply") is None


@pytest.mark.parametrize("failure", ["tamper", "escape", "unbound", "foreign-run", "too-large", "encoding"])
def test_task_canvas_rejects_unverifiable_revisions(canvas, failure):
    context, _, store = canvas
    current = store.get("C")
    evidence = current.contract.evidence_contract
    path = context.state_dir / evidence["source_refs"]["task_map_ref"]
    if failure == "escape":
        other = context.project_root.parent / "task_map.json"
        path.replace(other)
        path.symlink_to(other)
    elif failure == "too-large":
        path.write_bytes(path.read_bytes() + b" " * (8 * 1024 * 1024))
    elif failure == "encoding":
        path.write_bytes(b"\xff")
    elif failure == "tamper":
        path.write_text(json.dumps({"tasks": [{"task_id": "C", "supersedes_task_ids": ["A"]}]}))
    else:
        if failure == "unbound":
            evidence["source_refs"]["task_map_generation"] = "prior"
        else:
            evidence["workflow_run_id"] = "different"
        store.update("C", contract=current.contract)
    assert read_task_canvas(context, "project", "req-apply") is None


def test_task_canvas_discards_an_inflight_task_change(canvas, monkeypatch):
    context, _, store = canvas
    original = TaskStore.list_all_with_archive

    def change(self):
        tasks = original(self)
        store.update("A", title="Next generation")
        return tasks

    monkeypatch.setattr(TaskStore, "list_all_with_archive", change)
    assert read_task_canvas(context, "project", "req-apply") is None


def test_task_canvas_prefers_reopened_tasks_and_does_not_rebuild_the_terminal_index(canvas):
    context, _, store = canvas
    reopened = store.get("B")
    reopened.status = "in_progress"
    reopened.completed_at = None
    store.reopen(reopened)
    index = context.state_dir / "kanban-terminal-index.json"
    index.unlink()
    result = read_task_canvas(context, "project", "req-apply")
    assert [card["status"] for card in result["tasks"] if card["id"] == "B"] == ["in_progress"]
    assert not index.exists()


def test_task_canvas_rejects_a_current_task_rebound_to_a_different_run(canvas):
    context, _, store = canvas
    reopened = store.get("B")
    reopened.status = "in_progress"
    reopened.execution_binding.workflow_run_id = "other"
    store.reopen(reopened)
    assert read_task_canvas(context, "project", "req-apply") is None


def test_task_canvas_verifies_the_immutable_request_manifest_when_the_root_is_indirect(canvas):
    context, req, _ = canvas
    state = context.state_dir
    manifest = state / "workflow-requests" / "input.json"
    manifest.write_text(json.dumps({
        "request_id": "req-apply", "project_id": "project", "request_revision": 1,
        "task_input_binding": {"task_id": req.pop("task_id"), "task_contract_digest": "pinned"},
    }))
    req["workflow_input_manifest_ref"] = str(manifest)
    req["workflow_input_manifest_digest"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    workflow_request_path(state, "req-apply").write_text(json.dumps(req))
    assert read_task_canvas(context, "project", "req-apply")["root_task_id"] == "root"
    manifest.write_text(manifest.read_text().replace("root", "foreign"))
    assert read_task_canvas(context, "project", "req-apply") is None


def test_task_canvas_resolves_only_the_server_default_alias(canvas):
    context, req, _ = canvas
    workflow_request_path(context.state_dir, "req-apply").write_text(json.dumps({**req, "project_id": "default"}))
    assert read_task_canvas(context, "project", "req-apply") is None
    assert read_task_canvas(context, "other", "req-apply", default_project_id="project") is None
    result = read_task_canvas(context, "project", "req-apply", default_project_id="project")
    assert result["project_id"] == "project"
    assert result["proposal_digest"] == req["proposal_digest"]
