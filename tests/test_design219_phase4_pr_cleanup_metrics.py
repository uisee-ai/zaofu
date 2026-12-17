"""Design 219 Phase 4 acceptance tests: remote PR gate, Squash quarantine merge proof, post-ship dual guards & anti-vanity metrics."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from zf.core.config.schema import ZfConfig
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.ship import ShipService
from zf.runtime.ship_pr_adapter import BranchPolicyViolation, HeadCommitDriftError
from zf.runtime.worktree_cleanup import (
    prove_branch_merged,
    run_post_merge_security_check,
    scan_unreviewed_work,
)
from zf.web.projections.delivery_metrics import compute_delivery_metrics
from zf.web.server import create_app


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    _git(repo, "config", "user.email", "test@zaofu.local")
    _git(repo, "config", "user.name", "ZaoFu Test")
    (repo / "app.py").write_text("X = 1\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "chore: init")


def test_remote_pr_branch_policy_idempotency_head_match_and_merge_queue(tmp_path: Path) -> None:
    """Phase 4 acceptance: branch allowlist blocks main, retries yield 1 PR, head drift blocked, Merge Queue enqueued."""
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    cfg = ZfConfig()
    cfg.runtime.git.landing_mode = "remote_pr"
    svc = ShipService(state_dir=state_dir, project_root=tmp_path, config=cfg, event_log=log)

    # 1. Protected branch rejected fail-closed
    with pytest.raises(BranchPolicyViolation):
        svc.sync_pr(operation_key="op-bad", branch="main", head_commit="a" * 40, title="Bad push")
    with pytest.raises(BranchPolicyViolation):
        svc.sync_pr(operation_key="op-rel", branch="release/1.0", head_commit="a" * 40, title="Bad release push")

    # 2. Same Run retried twice produces ONLY 1 PR + Multi-Repo strips Closes #N
    created_calls: list[dict] = []

    def mock_transport(req: dict) -> dict:
        created_calls.append(req)
        return {"pr_url": "https://github.com/org/repo/pull/418", "pr_state": "open"}

    targets = [
        {"repo": "org/provider", "branch": "feat/multi-1", "merge_order": 1, "status": "open"},
        {"repo": "org/consumer", "branch": "feat/multi-1", "merge_order": 2, "status": "open"},
    ]
    r1 = svc.sync_pr(
        operation_key="run-418:pr",
        branch="feat/task-418",
        head_commit="a" * 40,
        title="[1/2] Add schema field",
        body="Closes #418",
        task_id="T-418",
        targets=targets,
        transport=mock_transport,
        event_writer=writer,
    )
    r2 = svc.sync_pr(
        operation_key="run-418:pr",
        branch="feat/task-418",
        head_commit="a" * 40,
        title="[1/2] Add schema field",
        body="Closes #418",
        task_id="T-418",
        targets=targets,
        transport=mock_transport,
        event_writer=writer,
    )
    assert r1.created is True and r2.idempotent_hit is True
    assert r1.pr_url == r2.pr_url == "https://github.com/org/repo/pull/418"
    assert len(created_calls) == 1  # Never opened a duplicate PR!
    assert "Closes #" not in created_calls[0]["body"]  # Multi-repo disabled auto-close!

    # 3. --match-head-commit rejects drifted head
    with pytest.raises(HeadCommitDriftError):
        svc.merge_pr(
            operation_key="run-418:pr",
            expected_head_sha="a" * 40,
            live_head_sha="b" * 40,
            target_branch="main",
            task_id="T-418",
        )

    # 4. Merge Queue adaptation selects enqueuePullRequest
    enq = svc.merge_pr(
        operation_key="run-418:pr",
        expected_head_sha="a" * 40,
        live_head_sha="a" * 40,
        target_branch="main",
        task_id="T-418",
        merge_queue_required=True,
    )
    assert enq["strategy"] == "enqueuePullRequest"
    assert enq["status"] == "enqueued"

    # 5. Atomic stacked PR failure aborts whole stack
    with pytest.raises(HeadCommitDriftError):
        svc.merge_pr(
            operation_key="run-418:pr",
            expected_head_sha="a" * 40,
            live_head_sha="a" * 40,
            target_branch="main",
            stacked_layers=[
                {"pr_url": "p1", "checks_passed": True, "head_sha": "a" * 40, "expected_head_sha": "a" * 40},
                {"pr_url": "p2", "checks_passed": False, "head_sha": "b" * 40, "expected_head_sha": "b" * 40},
            ],
        )


def test_quarantine_squash_merge_proof_safe_cleanup_and_unmerged_protection(tmp_path: Path) -> None:
    """Phase 4 acceptance: Squash merge proven via quarantine patch-id & safely deleted; unmerged branch refused."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    base_sha = _git(repo, "rev-parse", "HEAD")

    # Branch 1: two commits, then squash-merged onto main (NOT an ancestor!)
    _git(repo, "checkout", "-b", "fix/squashed-bug")
    (repo / "bugfix.py").write_text("STEP = 1\n", encoding="utf-8")
    _git(repo, "add", "bugfix.py")
    _git(repo, "commit", "-m", "wip: step 1")
    (repo / "bugfix.py").write_text("STEP = 2\n", encoding="utf-8")
    _git(repo, "add", "bugfix.py")
    _git(repo, "commit", "-m", "fix: step 2")

    _git(repo, "checkout", "main")
    _git(repo, "merge", "--squash", "fix/squashed-bug")
    _git(repo, "commit", "-m", "fix: squashed bug (#99)")
    squashed_head = _git(repo, "rev-parse", "HEAD")

    # Branch 2: truly unmerged branch
    _git(repo, "checkout", "-b", "feat/unmerged", base_sha)
    (repo / "unmerged.py").write_text("UNMERGED = True\n", encoding="utf-8")
    _git(repo, "add", "unmerged.py")
    _git(repo, "commit", "-m", "feat: unmerged")
    _git(repo, "checkout", "main")

    # Snapshot object count before quarantine proof to prove zero main object-store pollution
    objects_before = set((repo / ".git" / "objects").rglob("*"))
    proof = prove_branch_merged(repo, branch="fix/squashed-bug", target_branch="main")
    objects_after = set((repo / ".git" / "objects").rglob("*"))
    assert proof.merged is True
    assert proof.proof_kind in {"squash_patch_id", "squash_tree_equivalent"}
    assert objects_before == objects_after  # Main object store 0 pollution!

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    svc = ShipService(state_dir=state_dir, project_root=repo, config=ZfConfig(), event_log=EventLog(state_dir / "events.jsonl"))

    # Safe cleanup deletes proven squashed branch
    cleaned = svc.cleanup_after_ship(branch="fix/squashed-bug", target_branch="main")
    assert cleaned.ok is True
    assert cleaned.status == "cleaned"
    assert cleaned.deleted_branch is True

    # Unmerged branch is strictly protected -> merged_not_closed!
    blocked = svc.cleanup_after_ship(branch="feat/unmerged", target_branch="main")
    assert blocked.ok is False
    assert blocked.status == "merged_not_closed"
    assert blocked.deleted_branch is False
    assert _git(repo, "branch", "--list", "feat/unmerged") == "feat/unmerged"

    # Post-merge silent security sentinel: clean diff stays silent; secret hit alerts with file:line
    clean_sec = run_post_merge_security_check(repo, base_commit=base_sha, final_commit=squashed_head)
    assert clean_sec["silent"] is True and clean_sec["alert"] is False

    (repo / "leak.py").write_text("TOKEN = 'ghp_1234567890abcdefghijklmno'\n", encoding="utf-8")
    _git(repo, "add", "leak.py")
    _git(repo, "commit", "-m", "chore: accidental leak")
    leak_head = _git(repo, "rev-parse", "HEAD")
    hit_sec = run_post_merge_security_check(repo, base_commit=squashed_head, final_commit=leak_head)
    assert hit_sec["alert"] is True
    assert hit_sec["findings"][0]["file"] == "leak.py"
    assert hit_sec["findings"][0]["rule"] == "hardcoded_token"


def test_post_ship_unreviewed_guard_and_anti_vanity_metrics(tmp_path: Path) -> None:
    """Phase 4 acceptance: unreviewed reminder detects stalled Verify; Metrics isolates background spend & includes abandoned PR sunk cost."""
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    now = datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc)
    old_ts = (now - timedelta(hours=30)).isoformat()
    abandoned_ts = (now - timedelta(days=10)).isoformat()

    store = TaskStore(state_dir / "kanban.json")
    store.add(Task(id="STALL-1", title="Stalled in verify", status="testing", created_at=old_ts))
    stalled = scan_unreviewed_work(state_dir, reminder_hours=24, now=now)
    assert len(stalled) == 1 and stalled[0]["task_id"] == "STALL-1"

    writer = EventWriter(EventLog(state_dir / "events.jsonl"))
    # Business delivery spend: $4.00 for merged PR-1 + $6.00 sunk on abandoned PR-2 (inactive 10 days)
    writer.append(ZfEvent(type="task.created", origin="kernel", actor="kernel", task_id="T-1", ts=(now - timedelta(hours=4)).isoformat(), payload={"task_id": "T-1"}))
    writer.append(ZfEvent(type="usage.recorded", origin="kernel", actor="dev", task_id="T-1", ts=(now - timedelta(hours=3)).isoformat(), payload={"task_id": "T-1", "cost_usd": 4.0}))
    writer.append(ZfEvent(type="ship.pr.synced", origin="kernel", actor="ship-pr", task_id="T-1", ts=(now - timedelta(hours=3)).isoformat(), payload={"task_id": "T-1", "operation_key": "pr-1", "pr_url": "https://pr/1", "pr_state": "open"}))
    writer.append(ZfEvent(type="review.notes.dispatched", origin="kernel", actor="alice", task_id="T-1", ts=(now - timedelta(hours=2)).isoformat(), payload={"task_id": "T-1", "notes_count": 1}))
    writer.append(ZfEvent(type="ship.pr.merged", origin="kernel", actor="ship-pr", task_id="T-1", ts=(now - timedelta(hours=1)).isoformat(), payload={"task_id": "T-1", "operation_key": "pr-1", "pr_url": "https://pr/1", "merge_commit": "c" * 40, "target_branch": "main", "human_takeover": False, "human_touchpoints": 1}))

    # Abandoned PR (10 days inactive, $6.00 sunk)
    writer.append(ZfEvent(type="usage.recorded", origin="kernel", actor="dev", task_id="T-ABANDON", ts=abandoned_ts, payload={"task_id": "T-ABANDON", "cost_usd": 6.0}))
    writer.append(ZfEvent(type="ship.pr.synced", origin="kernel", actor="ship-pr", task_id="T-ABANDON", ts=abandoned_ts, payload={"task_id": "T-ABANDON", "operation_key": "pr-2", "pr_url": "https://pr/2", "pr_state": "open"}))

    # Background spend (scorer/benchmark): $12.50 MUST be isolated from delivery_spend_usd!
    writer.append(ZfEvent(type="usage.recorded", origin="kernel", actor="scorer-agent", ts=(now - timedelta(hours=1)).isoformat(), payload={"spend_category": "scorer", "cost_usd": 12.5}))

    m = compute_delivery_metrics(state_dir, abandoned_pr_inactivity_days=7, now=now)
    assert m["background_spend_usd"] == 12.5
    assert m["delivery_spend_usd"] == 10.0  # $4 merged + $6 abandoned sunk, excluding $12.5 background!
    assert m["abandoned_pr_count"] == 1
    assert m["abandoned_pr_sunk_usd"] == 6.0
    assert m["merged_pr_count"] == 1
    assert m["cost_per_merged_pr_usd"] == 10.0  # Sunk cost properly amortized into merged PR cost!
    assert m["dora_medians_seconds"]["kickoff_to_pr_open"] == 3600.0
    assert m["dora_medians_seconds"]["pr_open_to_first_human_review"] == 3600.0
    assert m["dora_medians_seconds"]["first_human_review_to_merge"] == 3600.0

    # Also verify HTTP endpoint returns 200
    app = create_app(state_dir, config=ZfConfig(), project_root=tmp_path)
    client = TestClient(app)
    resp = client.get("/api/projects/default/deliveries/metrics")
    assert resp.status_code == 200
    assert resp.json()["background_spend_usd"] == 12.5


@pytest.mark.parametrize("policy,local", [
    ("uncommitted", ".env.local"),
    ("uncommitted", "notes/.env"),
    ("any_local_files", "cache.bin"),
    ("uncommitted", None),
])
def test_cleanup_protects_ignored_local_files_and_unrelated_checkout(tmp_path, policy, local):
    repo, checkout, state = tmp_path / "project", tmp_path / "linked", tmp_path / "state"
    repo.mkdir()
    _init_repo(repo)
    _git(repo, "branch", "delivered")
    branch = "delivered" if local else "unrelated"
    if not local:
        _git(repo, "branch", branch)
    _git(repo, "worktree", "add", str(checkout), branch)
    if local:
        with (repo / ".git/info/exclude").open("a") as exclusions:
            exclusions.write(f"\n{local}\n")
        (checkout / local).parent.mkdir(exist_ok=True)
        (checkout / local).write_text("preserve")
    cfg = ZfConfig()
    cfg.runtime.git.cleanup_keep_when = policy
    service = ShipService(state_dir=state, project_root=repo, config=cfg, event_log=EventLog(state / "events.jsonl"))
    result = service.cleanup_after_ship(branch="delivered", target_branch="main", worktree_path=checkout)
    assert not result.ok and result.status == "merged_not_closed"
    assert _git(checkout, "branch", "--show-current") == branch
    assert _git(repo, "rev-parse", "delivered") == _git(repo, "rev-parse", "main")
    if local:
        assert (checkout / local).read_text() == "preserve"
        (checkout / local).unlink()
        assert service.cleanup_after_ship(branch="delivered", target_branch="main", worktree_path=checkout).ok
