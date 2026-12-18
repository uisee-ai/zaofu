"""Operator intake, immutable IssueFlow evidence and real Git receiver boundaries."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from tests.test_control_actions_workflow_request import _execute, _service
from tests.test_design219_phase2_routing_handoff import _init_git_repo
from zf.core.task.schema import Task, TaskEvidence
from zf.core.task.store import TaskStore
from zf.runtime.issue_handoff import restore_writer_handoff
from zf.runtime.light_flow_contract import inherit_light_task_contract
from zf.runtime.workflow_prepare import prepared_task_error
from zf.runtime.workflow_requests import load_workflow_request, mark_workflow_request


@pytest.fixture
def handoff(tmp_path):
    _init_git_repo(tmp_path)
    service, log = _service(tmp_path)
    service.config.runtime.run_manager.backend = "mock"
    service.config.runtime.workdirs.enabled = True
    service.config.runtime.workdirs.mode = "worktree"
    (tmp_path / "app.py").write_text("x = 2\n")
    (tmp_path / "approved").write_bytes(b"binary\x00\xff")
    (tmp_path / "private").write_text("skip")
    result = _execute(service, "task-escalate-from-l1", {
        "thread_id": "test", "title": "Clear filter and restore four tickets",
        "work_type": "feat", "include_untracked": ["approved"],
    })
    assert result["ok"]
    return service, log, result


def prepare(service, task_id, **extra):
    return _execute(service, "workflow-request", {
        "task_id": task_id, "prepare_issue_flow": True, "actor": "web", **extra,
    })


@pytest.mark.parametrize(("enabled", "mode"), [(False, "worktree"), (True, "dry-run")])
def test_patch_needs_an_isolated_writer_before_synthesis(handoff, enabled, mode):
    service, log, result = handoff
    service.config.runtime.workdirs.enabled = enabled
    service.config.runtime.workdirs.mode = mode
    rejected = prepare(service, result["task_id"])
    assert rejected["ok"] is False
    assert rejected["reason"] == "issue_patch_worktree_required"
    assert not any(e.type in {"workflow.synthesis.requested", "workflow.invoke.requested"} for e in log.read_all())
    service.config.runtime.workdirs.enabled = True
    service.config.runtime.workdirs.mode = "worktree"
    assert prepare(service, result["task_id"])["status"] == "synthesis_queued"


def test_preparation_preserves_one_revision_and_rechecks_all_inputs(handoff):
    service, log, result = handoff
    state = service.state_dir
    task_id = result["task_id"]
    for fields in [{"kind": "prd"}, {"task_input_binding": {"task_id": "other"}}, {"objective": "other"}]:
        assert prepare(service, task_id, **fields)["status"] == "issue_handoff_stale"
    reply = prepare(service, task_id)
    assert reply["status"] == "synthesis_queued", reply
    assert prepare(service, task_id)["synthesis_operation_id"] == reply["synthesis_operation_id"]
    request = load_workflow_request(state, reply["request_id"])
    assert request["kind"] == "issue"
    manifest = json.loads(Path(request["workflow_input_manifest_ref"]).read_text())
    assert manifest["task_input_binding"]["task_id"] == task_id
    assert manifest["source_refs"]["task_source_ref"] == "webchat:test"
    reader = Path(manifest["source_ref"])
    assert "approved" in reader.read_text() and "private" not in reader.read_text()
    assert not prepared_task_error(state, request)
    reader.write_text("unapproved")
    assert prepared_task_error(state, request)
    assert not any(e.type == "workflow.invoke.requested" for e in log.read_all())


def test_handoff_rejects_stale_bytes_and_unusable_frontier(handoff):
    service, _, result = handoff
    task_id = result["task_id"]
    service.config.workflow.orchestration.normal_frontier_owner = "wrc"
    assert prepare(service, task_id)["reason"] == "wrc_requires_blocking_task_pipeline"
    service.config.workflow.orchestration.normal_frontier_owner = "run_manager"
    (service.state_dir / result["patch_ref"]).write_text("stale")
    assert prepare(service, task_id)["status"] == "issue_handoff_stale"


def test_followup_uses_separate_request_and_preserves_delivery(handoff):
    service, _, _ = handoff
    service.config.runtime.workdirs.enabled = False
    store = TaskStore(service.state_dir / "kanban.json")
    store.add(Task(id="ORIG", title="Delivered", status="done", evidence=TaskEvidence(commit="a" * 40)))
    followup = _execute(service, "task-spawn-followup", {
        "origin_task_id": "ORIG", "source_key": "issue:107", "title": "Keep tenant isolated",
    })
    child = store.get(followup["task_id"])
    assert child.contract.evidence_contract["fix_of_commit"] == "a" * 40
    response = prepare(service, child.id)
    assert response["status"] == "synthesis_queued", response
    assert store.get("ORIG").status == "done"


def test_approved_slice_replays_exact_patch_only_on_clean_pinned_writer(handoff, tmp_path):
    service, _, result = handoff
    state = service.state_dir
    reply = prepare(service, result["task_id"])
    rid = reply["request_id"]
    request = load_workflow_request(state, rid)
    manifest = json.loads(Path(request["workflow_input_manifest_ref"]).read_text())
    item = {"task_id": rid.upper() + "-DELIVER-001"}
    inherit_light_task_contract({"tasks": [item]}, task_store=TaskStore(state / "kanban.json"),
                                task_id=result["task_id"], source_refs=manifest["source_refs"], request_id=rid)
    from zf.runtime.writer_fanout_admission import writer_task_items

    item = writer_task_items({"tasks": [item]})[0]
    target = state / "writer"
    subprocess.run(["git", "worktree", "add", "--detach", str(target), "HEAD"], cwd=tmp_path, check=True)
    with pytest.raises(ValueError, match="run identity"):
        restore_writer_handoff(state, str(target), item)
    for status in ("proposed", "approved", "submitted", "running"):
        mark_workflow_request(state, rid, status=status, actor="test", writer=service.writer, run_id=rid)
    with pytest.raises(ValueError, match="isolated"):
        restore_writer_handoff(state, str(tmp_path), item)
    restore_writer_handoff(state, str(target), item)
    assert (target / "app.py").read_text() == "x = 2\n"
    assert (target / "approved").read_bytes() == b"binary\x00\xff"
    assert not (target / "private").exists()
    with pytest.raises(ValueError, match="other edits"):
        restore_writer_handoff(state, str(target), item)


def test_submit_fence_requires_the_exact_owner_and_review(handoff, monkeypatch):
    from zf.runtime.issue_handoff import matches_issue_receiver
    from zf.runtime import workflow_requests

    service, _, result = handoff
    state = service.state_dir
    owner = result["task_id"]
    rid = prepare(service, owner)["request_id"]
    request = load_workflow_request(state, rid)
    review = dict(request_id=rid, kind="issue", proposal_ref={"ref": "review"}, proposal_digest="digest")
    monkeypatch.setattr(workflow_requests, "load_workflow_request", lambda *_: {**request, **review})
    assert matches_issue_receiver(state, owner, review)
    assert not matches_issue_receiver(state, "other", review)
    for field in ("proposal_digest", "proposal_ref", "kind", "task_id"):
        assert not matches_issue_receiver(state, owner, {**review, field: "other"})


def test_v5_issue_followup_preserves_baseline_and_rejects_ambiguous_dirty_writer(handoff):
    from zf.core.config.loader import load_config

    service, _, dirty = handoff
    service.config = load_config(Path(__file__).parents[1] / "zf-issue-v5.yaml")
    assert prepare(service, dirty["task_id"])["reason"] == "issue_patch_requires_pinned_light_writer"
    store = TaskStore(service.state_dir / "kanban.json")
    store.add(Task(id="PARENT", title="Tickets", status="done", evidence=TaskEvidence(commit="b" * 40)))
    child = _execute(service, "task-spawn-followup", {
        "origin_task_id": "PARENT", "source_key": "issue:tenant", "title": "Restrict tenant data",
    })
    response = prepare(service, child["task_id"])
    assert response["status"] == "synthesis_queued", response
    assert store.get("PARENT").status == "done"
