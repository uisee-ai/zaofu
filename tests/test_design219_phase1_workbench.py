"""Design 219 Phase 1 acceptance tests: high-throughput cache, sharding, Needs You & Board API."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from zf.core.config.schema import ZfConfig
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.task.schema import Task, TaskContract, TaskExecutionBinding
from zf.core.task.store import TaskStore
from zf.runtime.control_actions import ControlledActionService
from zf.web.projections.workbench_cache import WorkbenchProjectionCache
from zf.web.server import create_app


def _seed_state(tmp_path: Path) -> tuple[Path, TaskStore, EventWriter]:
    state_dir = tmp_path / "custom-state"
    state_dir.mkdir(parents=True)
    store = TaskStore(state_dir / "kanban.json")
    writer = EventWriter(EventLog(state_dir / "events.jsonl"))
    return state_dir, store, writer


def test_500_mixed_tasks_sqlite_delete_and_rebuild_with_cursor_pagination(tmp_path: Path) -> None:
    """Phase 1 acceptance: 500 mixed tasks + 2 superseded -> delete SQLite -> lossless rebuild & cursor pagination."""
    state_dir, store, _ = _seed_state(tmp_path)
    base_time = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)

    active_batch: list[Task] = []
    for i in range(300):
        ts = (base_time + timedelta(minutes=i)).isoformat()
        active_batch.append(
            Task(
                id=f"ISS-{i:04d}",
                title=f"Issue task {i}",
                status="in_progress" if i % 3 else "ready",
                priority=1,
                created_at=ts,
                contract=TaskContract(
                    source_key=f"github:zaofu#{i}",
                    source_ref=f"github:zaofu#{i}",
                    campaign="iter-dec",
                ),
                execution_binding=TaskExecutionBinding(owner="IssueFlow", workflow_run_id="run-001"),
            )
        )
    # Add 2 superseded tasks that must be hidden by default
    active_batch.append(Task(id="SUP-1", title="Superseded 1", status="superseded", created_at=base_time.isoformat()))
    active_batch.append(Task(id="SUP-2", title="Superseded 2", status="superseded", created_at=base_time.isoformat()))
    store.add_many(active_batch)

    # Add 200 historical tasks archived in monthly shard
    hist_batch = [
        Task(
            id=f"HIST-{i:04d}",
            title=f"Historical task {i}",
            status="ready",
            created_at=(base_time - timedelta(days=2, minutes=i)).isoformat(),
        )
        for i in range(200)
    ]
    store.add_many(hist_batch)
    archived = store.archive_to_monthly_shard(
        task_ids=[t.id for t in hist_batch],
        scope_key="hist-batch",
        month="2026-11",
    )
    assert len(archived) == 200
    assert (state_dir / "kanban" / "archive" / "2026-11.json").exists()

    cache = WorkbenchProjectionCache(state_dir)
    first = cache.query_deliveries(scope="active", view="list", limit=50)
    assert first["total_count"] == 300
    assert first["archived_count"] == 200
    assert len(first["items"]) == 50
    assert first["has_more"] is True
    assert first["next_cursor"]

    # Delete SQLite cache file and verify lossless automatic rebuild + cursor continuation
    assert cache.db_path.exists()
    cache.db_path.unlink()
    assert not cache.db_path.exists()

    seen_ids = {item["id"] for item in first["items"]}
    cursor = first["next_cursor"]
    pages = 1
    while cursor:
        page = cache.query_deliveries(scope="active", view="list", cursor=cursor, limit=50)
        for item in page["items"]:
            assert item["id"] not in seen_ids
            seen_ids.add(item["id"])
        cursor = page["next_cursor"]
        pages += 1

    assert cache.db_path.exists()
    assert len(seen_ids) == 300
    assert "SUP-1" not in seen_ids
    assert "SUP-2" not in seen_ids
    assert pages == 6

    # Board view above soft cap (30) suggests List/Table and never mixes archive tasks
    board = cache.query_deliveries(scope="active", view="board", board_soft_cap=30)
    assert board["suggest_list_view"] is True
    assert all(not item["is_archived"] for item in board["items"])


def test_needs_you_suppression_mutual_exclusion_and_lossless_resolve_undo(tmp_path: Path) -> None:
    """Phase 1 acceptance: Spec review suppresses redundant Blocked; Mark resolved + Undo is lossless."""
    state_dir, store, writer = _seed_state(tmp_path)
    store.add(Task(id="T-SPEC", title="Spec task", status="blocked", blocked_reason="waiting plan"))
    store.add(Task(id="T-FAIL", title="Failing task", status="in_progress"))
    writer.append(ZfEvent(type="plan.ready", origin="kernel", actor="planner", task_id="T-SPEC", payload={"task_id": "T-SPEC", "title": "Approve PRD v2"}))
    writer.append(ZfEvent(type="task.blocked", origin="kernel", actor="orchestrator", task_id="T-SPEC", payload={"task_id": "T-SPEC", "reason": "blocked on spec"}))
    writer.append(ZfEvent(type="task.failed", origin="kernel", actor="worker", task_id="T-FAIL", payload={"task_id": "T-FAIL", "reason": "OOM"}))

    cache = WorkbenchProjectionCache(state_dir)
    ny = cache.query_needs_you()
    by_task = [item for item in ny["items"] if item["task_id"] == "T-SPEC"]
    assert len(by_task) == 1
    assert by_task[0]["attention_type"] == "spec_review"  # Blocked suppressed!
    assert "T-SPEC" in ny["needs_you_task_ids"]
    assert "T-FAIL" in ny["needs_you_task_ids"]

    # Mark resolved via ControlledActionService (lossless: TaskStore untouched)
    svc = ControlledActionService(state_dir, writer, config=ZfConfig(), project_root=tmp_path, actor="operator")
    req = ZfEvent(type="web.action.requested", origin="web", actor="operator", payload={})
    res = svc.execute(
        action="inbox-mark-resolved",
        requested_action="inbox-mark-resolved",
        payload={"item_id": "T-FAIL:failed", "task_id": "T-FAIL"},
        requested=req,
    )
    assert res["ok"] is True
    assert store.get("T-FAIL") is not None  # Never deletes underlying task!

    ny_after = cache.query_needs_you()
    assert all(item["item_id"] != "T-FAIL:failed" for item in ny_after["items"])

    # Undo restores the attention item
    undo_res = svc.execute(
        action="inbox-mark-resolved",
        requested_action="inbox-mark-resolved",
        payload={"item_id": "T-FAIL:failed", "task_id": "T-FAIL", "undo": True},
        requested=req,
    )
    assert undo_res["ok"] is True
    ny_restored = cache.query_needs_you()
    assert any(item["item_id"] == "T-FAIL:failed" for item in ny_restored["items"])


def test_archive_all_verified_and_project_scoped_deliveries_api(tmp_path: Path) -> None:
    """Phase 1 acceptance: Archive All Verified clears Verified & increments monthly archive shard via API."""
    state_dir, store, writer = _seed_state(tmp_path)
    store.add_many([
        Task(id="V-1", title="Verified item 1", status="verified"),
        Task(id="V-2", title="Verified item 2", status="verified"),
        Task(id="ACT-1", title="Active item", status="in_progress"),
    ])
    # Update checkpoint_note via controlled action + CAS conflict check
    svc = ControlledActionService(state_dir, writer, config=ZfConfig(), project_root=tmp_path, actor="worker")
    req = ZfEvent(type="web.action.requested", origin="web", actor="worker", payload={})
    cp1 = svc.execute(
        action="task-checkpoint-update",
        requested_action="task-checkpoint-update",
        payload={"task_id": "ACT-1", "checkpoint_note": "failing test reproduced", "phase": "reproduce"},
        requested=req,
    )
    assert cp1["ok"] is True
    cp_bad = svc.execute(
        action="task-checkpoint-update",
        requested_action="task-checkpoint-update",
        payload={"task_id": "ACT-1", "checkpoint_note": "stale overwrite", "base_note_hash": "wronghash"},
        requested=req,
    )
    assert cp_bad["ok"] is False
    assert cp_bad["status"] == "checkpoint_conflict"

    # Archive All Verified
    arch = svc.execute(
        action="board-archive-verified",
        requested_action="board-archive-verified",
        payload={"reason": "archive_all_verified"},
        requested=req,
    )
    assert arch["ok"] is True
    assert set(arch["archived_task_ids"]) == {"V-1", "V-2"}

    # Verify via FastAPI project-scoped endpoints
    app = create_app(state_dir, config=ZfConfig(), project_root=tmp_path)
    client = TestClient(app)
    r_list = client.get("/api/projects/default/deliveries?scope=active&view=list")
    assert r_list.status_code == 200
    body = r_list.json()
    assert body["total_count"] == 1
    assert body["archived_count"] == 2
    assert body["items"][0]["id"] == "ACT-1"
    assert body["items"][0]["checkpoint_note"] == "failing test reproduced"

    # L1 direct must be rejected from L3 deliveries endpoint
    r_direct = client.get("/api/projects/default/deliveries?work_type=direct")
    assert r_direct.status_code == 400

    # Agent overview exposes default title "Agent" and l3_needs_you
    r_overview = client.get("/api/projects/default/main-bot/overview")
    assert r_overview.status_code == 200
    ov = r_overview.json()
    assert ov["threads"][0]["title"] == "Agent"
    assert "l3_needs_you" in ov


def test_ship_completed_correlates_by_pdd_id_when_task_id_empty(tmp_path: Path) -> None:
    """Run-scoped ship.completed(pdd_id=...) fills landing status onto the top-level delivery card."""
    state = tmp_path / ".zf-custom"
    state.mkdir()
    store = TaskStore(state / "kanban.json")
    store.add(
        Task(
            id="PRD-PDD-1",
            title="PRD v1 delivery",
            status="done",
            contract=TaskContract(feature_id="v1", source_mode="prd"),
            execution_binding=TaskExecutionBinding(owner="PrdFlow", workflow_run_id="run-prd-v1"),
        )
    )
    writer = EventWriter(EventLog(state / "events.jsonl"))
    writer.append(
        ZfEvent(
            type="ship.completed",
            origin="kernel",
            actor="ship",
            task_id=None,
            payload={
                "pdd_id": "run-prd-v1",
                "target_branch": "main",
                "target_ref": "candidate/run-prd-v1",
                "final_commit": "e7ddf0b5dfb690e9aea3bda56921ad1cc61e3f05",
                "final_tag": "pdd/run-prd-v1-final",
            },
        )
    )
    cache = WorkbenchProjectionCache(state)
    res = cache.query_deliveries(scope="all", detail="delivery")
    item = next(row for row in res["items"] if row["id"] == "PRD-PDD-1")
    assert item["landing"]["status"] == "shipped"
    assert item["landing"]["final_commit"] == "e7ddf0b5dfb690e9aea3bda56921ad1cc61e3f05"
    assert item["landing"]["final_tag"] == "pdd/run-prd-v1-final"
