"""Design 219 Phase 2 acceptance tests: small-feat IssueFlow, L1->L3 handoff, parent rollup, fix_of, recipe pinning & batch notes."""

from __future__ import annotations

import hashlib
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from zf.core.config.schema import ZfConfig
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.task.schema import Task, TaskContract, TaskExecutionBinding
from zf.core.task.store import TaskStore
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.control_actions_workbench import get_l1_thread_lock
from zf.runtime.task_map_materialization import (
    commit_task_map_materialization,
    prepare_task_map_materialization,
)
from zf.runtime.workflow_proposal import WorkflowProposalError, _synthesis_input
from zf.runtime.workflow_run_store import (
    load_pinned_recipe,
    pin_workflow_run_recipe,
    validate_and_apply_recipe_update,
)
from zf.web.projections.workbench_cache import WorkbenchProjectionCache
from zf.web.server import create_app


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@zaofu.local"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "ZaoFu Test"], check=True, capture_output=True)
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "app.py"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "chore: init"], check=True, capture_output=True)


def test_small_feat_routes_to_issueflow_while_prd_stays_prdflow(tmp_path: Path) -> None:
    """Design 219 §3.2A: small single-module feat can select IssueFlow without failing route validation."""
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    short_ref = write_immutable_json_sidecar(
        state_dir,
        {
            "schema_version": "workflow-short-flow-spec.v1",
            "request_id": "req-feat-1",
            "request_revision": 1,
            "flow_family": "IssueFlow",
        },
        root="workflow-synthesis",
        kind="short_flow_spec",
        schema_version="workflow-short-flow-spec.v1",
        created_by="test",
    )
    synth_ref = write_immutable_json_sidecar(
        state_dir,
        {
            "schema_version": "workflow-synthesis-result.v1",
            "request_id": "req-feat-1",
            "request_revision": 1,
            "requirement_digest": "req-sha-1",
            "selected_flow_family": "IssueFlow",
            "short_flow_spec_digest": short_ref["sha256"],
            "short_flow_spec_ref": short_ref,
        },
        root="workflow-synthesis",
        kind="synthesis_result",
        schema_version="workflow-synthesis-result.v1",
        created_by="test",
    )
    request = {
        "request_id": "req-feat-1",
        "revision": 1,
        "kind": "feat",
        "requirement_spec_digest": "req-sha-1",
        "synthesis_ref": synth_ref,
    }
    _, short_spec, _ = _synthesis_input(
        state_dir,
        request=request,
        descriptor=synth_ref,
        flow_kind="feat",
    )
    assert short_spec["flow_family"] == "IssueFlow"

    # Explicit prd still rejects IssueFlow
    with pytest.raises(WorkflowProposalError):
        _synthesis_input(
            state_dir,
            request={**request, "kind": "prd"},
            descriptor=synth_ref,
            flow_kind="prd",
        )


def test_l1_to_l3_inplace_handoff_preserves_dirty_changes_dedupes_and_locks_l1(tmp_path: Path) -> None:
    """Phase 2 acceptance: L1->L3 escalation snapshots edits, binds webchat:<thread>, locks L1 read-only, dedupes source_key."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    # Simulate in-flight L1 edits in worktree
    (repo / "app.py").write_text("x = 42\n", encoding="utf-8")

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    writer = EventWriter(EventLog(state_dir / "events.jsonl"))
    svc = ControlledActionService(state_dir, writer, config=ZfConfig(), project_root=repo, actor="operator")
    req = ZfEvent(type="web.action.requested", origin="web", actor="operator", payload={})

    res = svc.execute(
        action="task-escalate-from-l1",
        requested_action="task-escalate-from-l1",
        payload={
            "thread_id": "thr-l1-99",
            "title": "Add CLI wait timeout summary",
            "workflow_name": "IssueFlow",
            "work_type": "feat",
            "source_key": "github:zaofu#418",
            "worktree_path": str(repo),
        },
        requested=req,
    )
    assert res["ok"] is True
    assert res["status"] == "escalated"
    assert res["source_ref"] == "webchat:thr-l1-99"
    assert res["l1_read_only"] is True
    assert "app.py" in res["dirty_files"]
    assert res["handoff_snapshot_ref"].startswith("refs/zf/l1-handoff/")

    # Original L1 thread is locked read-only (second escalation returns 409)
    lock = get_l1_thread_lock(state_dir, "thr-l1-99")
    assert lock is not None and lock["read_only"] is True
    second = svc.execute(
        action="task-escalate-from-l1",
        requested_action="task-escalate-from-l1",
        payload={"thread_id": "thr-l1-99", "title": "Duplicate escalate"},
        requested=req,
    )
    assert second["ok"] is False
    assert second["status"] == "already_escalated"

    # Another thread referencing the same Tier 1 source_key deduplicates to existing Task
    dedup = svc.execute(
        action="task-escalate-from-l1",
        requested_action="task-escalate-from-l1",
        payload={"thread_id": "thr-l1-100", "title": "Same issue", "source_key": "github:zaofu#418"},
        requested=req,
    )
    assert dedup["ok"] is True
    assert dedup["status"] == "deduplicated"
    assert dedup["task_id"] == res["task_id"]

    # Overview API surfaces read-only lock cleanly
    app = create_app(state_dir, config=ZfConfig(), project_root=repo)
    client = TestClient(app)
    r_ov = client.get("/api/projects/default/main-bot/overview")
    assert r_ov.status_code == 200


def test_five_subtask_prd_parent_rollup_followup_version_pin_and_batch_notes(tmp_path: Path) -> None:
    """Phase 2 acceptance: 5-subtask PrdFlow folds to 1 parent card with progress ring, fix_of preserves Done card, recipe pin stays immutable, batch notes dispatch once."""
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    store = TaskStore(state_dir / "kanban.json")
    writer = EventWriter(EventLog(state_dir / "events.jsonl"))

    parent = Task(
        id="PRD-AUTH-V2",
        title="Auth & Multi-tenant v2",
        status="in_progress",
        contract=TaskContract(campaign="auth-v2", source_ref="prd:docs/prd/auth-v2.md"),
        execution_binding=TaskExecutionBinding(owner="PrdFlow", workflow_run_id="run-prd-2"),
    )
    store.add(parent)

    subtasks = [
        Task(id=f"DELIVER-00{i}", title=f"Subtask {i}", status="backlog")
        for i in range(1, 6)
    ]
    plan, desc = prepare_task_map_materialization(
        state_dir=state_dir,
        tasks=subtasks,
        task_map_ref="artifacts/task_map.json",
        parent_task_id="PRD-AUTH-V2",
        workflow_run_id="run-prd-2",
        writer=writer,
    )
    commit_task_map_materialization(
        state_dir=state_dir,
        plan=plan,
        descriptor=desc,
        writer=writer,
    )
    # Mark 2 done, 1 blocked, 1 in_progress, 1 ready
    store.update("DELIVER-001", status="done")
    store.update("DELIVER-002", status="done")
    store.update("DELIVER-003", status="blocked", blocked_reason="high-risk merge conflict")
    store.update("DELIVER-004", status="in_progress")

    cache = WorkbenchProjectionCache(state_dir)
    delivery = cache.query_deliveries(scope="active", view="board", detail="delivery")
    assert delivery["total_count"] == 1  # 5 subtasks folded under 1 PRD parent!
    card = delivery["items"][0]
    assert card["id"] == "PRD-AUTH-V2"
    assert card["is_parent"] is True
    assert card["child_progress"]["total"] == 5
    assert card["child_progress"]["done"] == 2
    assert card["child_progress"]["blocked"] == 1
    assert card["rolled_up_column"] == "blocked"
    assert "DELIVER-003" in card["rolled_up_attention"]

    # Recipe pinning & atomic update rollback
    recipe_file = tmp_path / "workflow.json"
    v1 = {"name": "IssueFlow", "version": "1.0.0", "stages": [{"id": "reproduce"}, {"id": "verify"}]}
    validate_and_apply_recipe_update(recipe_file, v1)
    pin = pin_workflow_run_recipe(
        state_dir,
        workflow_run_id="run-prd-2",
        workflow_name="IssueFlow",
        recipe_version="1.0.0",
        recipe_payload=v1,
    )
    # Invalid update rolls back / keeps v1 intact
    with pytest.raises(ValueError):
        validate_and_apply_recipe_update(recipe_file, {"name": "IssueFlow", "version": "2.0.0", "stages": []})
    assert json.loads(recipe_file.read_text(encoding="utf-8"))["version"] == "1.0.0"

    # Valid v2 update does NOT mutate in-flight run's pinned v1 recipe
    v2 = {"name": "IssueFlow", "version": "2.0.0", "stages": [{"id": "reproduce"}, {"id": "verify"}, {"id": "land"}]}
    validate_and_apply_recipe_update(recipe_file, v2)
    assert load_pinned_recipe(state_dir, "run-prd-2")["recipe_version"] == "1.0.0"
    assert load_pinned_recipe(state_dir, "run-prd-2")["recipe_digest"] == pin["recipe_digest"]

    # Complete DELIVER-001 (already archived) -> spawn immutable fix_of followup
    svc = ControlledActionService(state_dir, writer, config=ZfConfig(), project_root=tmp_path, actor="operator")
    req = ZfEvent(type="web.action.requested", origin="web", actor="operator", payload={})
    followup = svc.execute(
        action="task-spawn-followup",
        requested_action="task-spawn-followup",
        payload={"origin_task_id": "DELIVER-001", "title": "Fix regression in DELIVER-001"},
        requested=req,
    )
    assert followup["ok"] is True
    assert followup["fix_of"] == "DELIVER-001"
    assert followup["recipe_pin"]["recipe_version"] == "1.0.0"  # Inherited pinned recipe!
    assert store.get("DELIVER-001").status == "done"  # Original Done card never overwritten!

    # Batch line-level review notes dispatched once and pinned
    batch = svc.execute(
        action="review-dispatch-batch-notes",
        requested_action="review-dispatch-batch-notes",
        payload={
            "task_id": "PRD-AUTH-V2",
            "candidate_ref": "candidate/run-prd-2",
            "head_sha": "a" * 40,
            "notes": [
                {"file": "src/auth.py", "start_line": 12, "end_line": 18, "comment": "Validate tenant_id non-empty"},
                {"file": "src/auth.py", "start_line": 44, "end_line": 44, "comment": "Add unit test for expired token"},
            ],
        },
        requested=req,
    )
    assert batch["ok"] is True
    assert batch["notes_count"] == 2
    assert all(n["pinned"] is True for n in batch["notes"])
    refreshed = cache.query_deliveries(scope="active", view="list", detail="delivery")
    prd_row = next(r for r in refreshed["items"] if r["id"] == "PRD-AUTH-V2")
    assert prd_row["review_notes"]["open"] == 2


@pytest.fixture
def handoff(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    _init_git_repo(repo)
    state = repo / "private-data"
    state.mkdir()
    writer = EventWriter(EventLog(state / "events.jsonl"))
    service = ControlledActionService(state, writer, config=ZfConfig(), project_root=repo, actor="operator")

    def submit(action="task-escalate-from-l1", **payload):
        requested = ZfEvent(type="web.action.requested", origin="web", actor="operator", payload={})
        return service.execute(
            action=action, requested_action=action, requested=requested,
            payload={"thread_id": "test", "title": "Scope change", **payload},
        )

    return repo, state, submit


def test_handoff_rebuilds_only_approved_drafts_and_preserves_the_index(handoff, tmp_path):
    repo, state, submit = handoff

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args])

    (repo / "app.py").write_bytes(b"version = 2\r\n")
    git("add", "--", "app.py")
    (repo / "app.py").write_bytes(b"version = 3\r\n")
    (repo / "草稿 1.bin").write_bytes(b"v1\x00\xff")
    (repo / "unrelated.txt").write_text("do not copy me")
    before = git("diff", "--cached")
    result = submit(include_untracked=["草稿 1.bin"])
    lock = get_l1_thread_lock(state, "test")
    assert result["ok"] and lock["patch_ref"] == result["patch_ref"]
    assert result["unpatched_files"] == ["unrelated.txt"]
    assert set(result["dirty_files"]) == {"app.py", "草稿 1.bin", "unrelated.txt"}
    assert before == git("diff", "--cached")
    patch = state / result["patch_ref"]
    assert b"do not copy me" not in patch.read_bytes()
    target = tmp_path / "receiver"
    git("worktree", "add", "--detach", str(target), result["handoff_snapshot_ref"])
    git("-C", str(target), "apply", str(patch))
    for name in ("app.py", "草稿 1.bin"):
        assert (target / name).read_bytes() == (repo / name).read_bytes()
    assert not (target / "unrelated.txt").exists()


@pytest.mark.parametrize("draft", ["private-data/local", "../other", "missing", "app.py", "link", "ignored", "*"])
def test_invalid_handoff_selection_never_locks_or_creates_a_task(handoff, draft):
    repo, state, submit = handoff
    (state / "local").write_text("private")
    (repo / "link").symlink_to(state / "local")
    (repo / ".gitignore").write_text("ignored\n")
    (repo / "ignored").write_text("ignored")
    result = submit(include_untracked=[draft])
    assert not result["ok"] and result["status"] == "invalid_handoff"
    assert not get_l1_thread_lock(state, "test")
    assert not TaskStore(state / "kanban.json").list_all()


def test_handoff_rejects_unrelated_checkout(handoff, tmp_path):
    _, state, submit = handoff
    other = tmp_path / "other"
    other.mkdir()
    _init_git_repo(other)
    result = submit(worktree_path=str(other))
    assert not result["ok"] and not get_l1_thread_lock(state, "test")


def test_followup_duplicate_source_serializes_and_cannot_switch_parent(handoff):
    _, state, submit = handoff
    store = TaskStore(state / "kanban.json")
    for parent in ("P1", "P2"):
        store.add(Task(id=parent, title=parent, status="done"))

    def reopen(parent):
        return submit("task-spawn-followup", origin_task_id=parent, source_key=" ticket:123 ")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reopen, ["P1", "P1"]))
    assert {result["status"] for result in results} == {"created", "deduplicated"}
    assert len({result["task_id"] for result in results}) == 1
    assert len({result["workflow_run_id"] for result in results}) == 1
    assert reopen("P2")["status"] == "source_conflict"
    assert store.get("P1").status == store.get("P2").status == "done"
    assert len([e for e in EventLog(state / "events.jsonl").read_all() if e.type == "task.created"]) == 1
    child = store.get(results[0]["task_id"])
    store.update(child.id, status="done")
    assert reopen("P1")["task_id"] == child.id



def test_handoff_binds_the_approved_context_to_the_receiving_task(handoff):
    repo, state, submit = handoff
    (repo / "app.py").write_text("updated")
    (repo / "personal").write_text("private")
    result = submit()
    contract = TaskStore(state / "kanban.json").get(result["task_id"]).contract
    assert contract.affected_files == ["app.py"]
    assert contract.handoff_snapshot_ref == result["handoff_snapshot_ref"]
    body = (state / contract.handoff_artifacts[0]).read_bytes()
    assert hashlib.sha256(body).hexdigest() == contract.handoff_context_digest
    context = json.loads(body)
    assert context["workflow_run_id"] == result["workflow_run_id"]
    assert context["patch_sha256"] == result["patch_sha256"]
    assert b"personal" not in body


def test_one_writer_per_checkout_with_release_and_distinct_checkout(handoff, tmp_path):
    repo, state, submit = handoff
    other = tmp_path / "other"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "--detach", str(other)], check=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda t: submit(thread_id=t), ["first", "second"]))
    assert {item["status"] for item in results} == {"escalated", "checkout_busy"}
    winner = next(item for item in results if item["ok"])
    assert submit(thread_id="distinct", worktree_path=str(other))["ok"]
    TaskStore(state / "kanban.json").update(winner["task_id"], status="cancelled")
    assert submit(thread_id="fresh")["ok"]


@pytest.mark.parametrize("status", ["ready", "in_progress", "blocked", "cancelled"])
def test_unfinished_work_cannot_spawn_historical_followup(handoff, status):
    _, state, submit = handoff
    store = TaskStore(state / "kanban.json")
    store.add(Task(id="P", title="Original", status=status))
    assert submit("task-spawn-followup", origin_task_id="P")["status"] == "origin_not_done"
    assert [item.id for item in store.list_all_with_archive()] == ["P"]


@pytest.mark.parametrize("override", [
    {"context_from_run_id": "unrelated"}, {"workflow_run_id": "previous"},
    {"workflow_run_id": "used"}, {"workflow_run_id": ".."}, {"task_id": "P"},
])
def test_followup_cannot_rebind_or_reuse_history(handoff, override):
    _, state, submit = handoff
    store = TaskStore(state / "kanban.json")
    store.add(Task(id="P", title="Original", status="done",
                   execution_binding=TaskExecutionBinding(workflow_run_id="previous")))
    pin_workflow_run_recipe(state, workflow_run_id="used", workflow_name="Other",
                            recipe_version="1", recipe_payload={"name": "Other"})
    result = submit("task-spawn-followup", origin_task_id="P", **override)
    assert not result["ok"]
    assert len(store.list_all_with_archive()) == 1
    assert not load_pinned_recipe(state, "previous")
