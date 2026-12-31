"""Design 219 Phase 3 acceptance tests: isolated ship-worktree, Aging/Speculative Batch, conflict classifier, Delivery Receipt, worktree_bootstrap & exclusive takeover lease."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from zf.core.config.schema import ZfConfig
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.delivery_receipt import (
    classify_terminal_error,
    load_delivery_receipt,
    receipt_path,
    guard_fork_pr_credentialed_verify,
    guard_hook_fix_only_command,
    validate_receipt_for_landing,
    write_delivery_receipt,
)
from zf.runtime.ship import ShipService
from zf.runtime.ship_conflict_classifier import classify_conflict
from zf.runtime.ship_worktree import (
    LandingQueueEntry,
    LandingQueueScheduler,
    bootstrap_worktree,
    prune_worktrees,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    _git(repo, "config", "user.email", "test@zaofu.local")
    _git(repo, "config", "user.name", "ZaoFu Test")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    (repo / ".gitignore").write_text("node_modules/\n.env.local\ncustom-state/\n", encoding="utf-8")
    _git(repo, "add", "README.md", ".gitignore")
    _git(repo, "commit", "-m", "chore: init")


def _good_merge_risk() -> dict[str, str]:
    return {
        "alignment": "Matches approved spec AC-1..AC-3 with no unrelated changes",
        "impact": "Scoped to isolated module; no auth or storage schema change",
        "verification": "pytest tests/test_unit.py exit 0; before-red after-green verified",
        "rollback_cost": "Clean git revert of single merge commit restores prior behavior",
        "error_detection": "Structured error logs and counter metrics expose any regression",
    }


def test_isolated_ship_worktree_with_dirty_project_root_and_custom_state_dir(tmp_path: Path) -> None:
    """Phase 3 acceptance: dirty project_root + custom state_dir -> ship succeeds in <state_dir>/ship-worktree without touching dirty files."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)

    # Create candidate branch
    _git(repo, "checkout", "-b", "candidate/F-219")
    (repo / "feature.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "feature.py")
    _git(repo, "commit", "-m", "feat: add feature module")
    cand_sha = _git(repo, "rev-parse", "HEAD")

    # Return to main and leave dirty tracked modifications in project_root
    _git(repo, "checkout", "main")
    (repo / "README.md").write_text("human editing in project_root!\n", encoding="utf-8")

    state_dir = tmp_path / "my-custom-state"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(type="candidate.integration.completed", origin="kernel", actor="integrator", payload={"branch": "candidate/F-219", "pdd_id": "F-219"}))

    # Write valid Delivery Receipt anchored to exact cand_sha
    write_delivery_receipt(
        state_dir,
        task_id="F-219",
        tested_sha=cand_sha,
        reviewed_sha=cand_sha,
        merge_risk=_good_merge_risk(),
        criteria=[{"id": "AC-1", "status": "passed", "evidence": "unit test"}],
    )

    cfg = ZfConfig()
    cfg.runtime.git.ship_target_branch = "main"
    cfg.runtime.git.landing_use_isolated_worktree = True
    cfg.runtime.git.ship_final_command = "python3 -c 'import feature; assert feature.VALUE == 1'"

    svc = ShipService(state_dir=state_dir, project_root=repo, config=cfg, event_log=log)
    result = svc.ship(pdd_id="F-219", event_writer=writer)
    assert result.ok is True
    assert result.status == "completed"
    assert result.payload["isolated_worktree"] is True
    # Main ref advanced cleanly via CAS while human dirty file in project_root remained untouched!
    assert (repo / "README.md").read_text(encoding="utf-8") == "human editing in project_root!\n"
    assert _git(repo, "show", "main:feature.py") == "VALUE = 1"
    assert not (state_dir / "ship-worktree").exists()


def test_stale_receipt_blocks_ship_and_emits_stale_marked(tmp_path: Path) -> None:
    """Phase 3 acceptance: appending 1 commit after verify marks old receipt stale and blocks landing."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    _git(repo, "checkout", "-b", "candidate/F-STALE")
    (repo / "a.py").write_text("A = 1\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-m", "feat: v1")
    tested_sha = _git(repo, "rev-parse", "HEAD")

    # Append 1 unverified commit
    (repo / "a.py").write_text("A = 2\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-m", "fix: unverified tweak")
    _git(repo, "checkout", "main")

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(type="candidate.integration.completed", origin="kernel", actor="integrator", payload={"branch": "candidate/F-STALE", "pdd_id": "F-STALE"}))
    write_delivery_receipt(
        state_dir,
        task_id="F-STALE",
        tested_sha=tested_sha,
        merge_risk=_good_merge_risk(),
        criteria=[{"id": "AC-1", "status": "passed"}],
    )

    cfg = ZfConfig()
    cfg.runtime.git.ship_target_branch = "main"
    cfg.runtime.git.landing_use_isolated_worktree = True
    svc = ShipService(state_dir=state_dir, project_root=repo, config=cfg, event_log=log)
    res = svc.ship(pdd_id="F-STALE", event_writer=writer)
    assert res.ok is False
    assert res.status == "blocked"
    assert any("receipt stale" in b for b in res.payload["blockers"])
    assert any(ev.type == "receipt.stale_marked" for ev in log.read_all())


def test_aging_promotion_and_speculative_batch_merge_bisect(tmp_path: Path) -> None:
    """Phase 3 acceptance: 3 drift retests promote P2 to P0 head; speculative batch bisects out bad candidate and lands good ones."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)

    # 1. Aging promotion on 3rd drift retest
    sched = LandingQueueScheduler(max_drift_retests=3, batch_max_size=4)
    p2_prd = LandingQueueEntry(task_id="PRD-BIG", candidate_ref="candidate/prd-big", priority=2)
    p0_fix = LandingQueueEntry(task_id="BUG-P0", candidate_ref="fix/bug-p0", priority=0)
    assert sched.record_drift_retest(p2_prd, event_writer=writer) is False
    assert sched.record_drift_retest(p2_prd, event_writer=writer) is False
    assert sched.record_drift_retest(p2_prd, event_writer=writer) is True
    assert p2_prd.priority == 0
    assert any(ev.type == "ship.queue.promoted_aging" for ev in log.read_all())
    assert sched.order_queue([p2_prd, p0_fix])[0].task_id == "PRD-BIG"

    # 2. Speculative batch merge: 2 good branches + 1 bad branch (breaks test)
    for name, fname, content in [
        ("feat/good-1", "good1.py", "OK = True\n"),
        ("feat/bad-2", "bad2.py", "BROKEN = True\n"),
        ("feat/good-3", "good3.py", "OK = True\n"),
    ]:
        _git(repo, "checkout", "-b", name, "main")
        (repo / fname).write_text(content, encoding="utf-8")
        _git(repo, "add", fname)
        _git(repo, "commit", "-m", f"feat: {name}")
    _git(repo, "checkout", "main")

    entries = [
        LandingQueueEntry(task_id="T-GOOD-1", candidate_ref="feat/good-1", priority=1),
        LandingQueueEntry(task_id="T-BAD-2", candidate_ref="feat/bad-2", priority=1),
        LandingQueueEntry(task_id="T-GOOD-3", candidate_ref="feat/good-3", priority=1),
    ]
    # Gate fails whenever bad2.py is present in merged tree
    gate_cmd = "python3 -c 'import pathlib, sys; sys.exit(1 if pathlib.Path(\"bad2.py\").exists() else 0)'"
    batch_res = sched.speculative_batch_land(
        repo,
        state_dir,
        target_branch="main",
        entries=entries,
        final_command=gate_cmd,
    )
    assert set(batch_res["landed_task_ids"]) == {"T-GOOD-1", "T-GOOD-3"}
    assert [f["task_id"] for f in batch_res["failed"]] == ["T-BAD-2"]
    assert _git(repo, "show", "main:good1.py") == "OK = True"
    assert _git(repo, "show", "main:good3.py") == "OK = True"


def test_preflight_conflict_classifier_receipt_guards_and_error_taxonomy(tmp_path: Path) -> None:
    """Phase 3 acceptance: zero-token merge-tree preflight, low/high risk classification, Fork PR & hook guards."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feat/conflicting")
    (repo / "README.md").write_text("branch edit\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "docs: branch edit")
    _git(repo, "checkout", "main")
    (repo / "README.md").write_text("main edit\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "docs: main edit")

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    svc = ShipService(state_dir=state_dir, project_root=repo, config=ZfConfig(), event_log=log)
    pf = svc.preflight_check_ref(target_branch="main", candidate_ref="feat/conflicting", task_id="T-CONF", event_writer=writer)
    assert pf["has_conflict"] is True
    assert "README.md" in pf["conflict_files"]
    assert any(ev.type == "ship.preflight.conflict_detected" for ev in log.read_all())

    # Conflict classifier: mechanical INDEX.md = low, protected schema or mixed = high
    assert classify_conflict(["skills/INDEX.md"]).risk_level == "low"
    assert classify_conflict(["src/zf/core/task/schema.py"]).risk_level == "high"
    assert classify_conflict(["skills/INDEX.md", "src/zf/core/task/schema.py"]).risk_level == "high"

    # Bare risk labels rejected
    ok_bare, reasons = validate_receipt_for_landing(
        {"tested_sha": "a" * 40, "reviewed_sha": "a" * 40, "merge_risk": {"alignment": "low", "impact": "low", "verification": "low", "rollback_cost": "low", "error_detection": "low"}, "criteria": [{"status": "passed"}]},
        current_head_sha="a" * 40,
    )
    assert ok_bare is False and len(reasons) == 5

    # Fork PR & hook fix-only & RFC 7807 error taxonomy
    assert guard_fork_pr_credentialed_verify(is_fork=True)[0] is False
    assert guard_fork_pr_credentialed_verify(is_fork=False, is_draft=False)[0] is True
    assert guard_hook_fix_only_command(["git", "commit", "--no-verify"])[0] is False
    assert guard_hook_fix_only_command(["ruff", "check", "--fix", "src/"])[0] is True
    assert classify_terminal_error("agent_process_failed") == {"terminal_state": "ERROR", "retryable": False, "category": "process_or_timeout"}
    assert classify_terminal_error("conflict_409") == {"terminal_state": "FAILED", "retryable": True, "category": "concurrency_conflict"}


def test_exclusive_takeover_lease_409_and_worktree_bootstrap(tmp_path: Path) -> None:
    """Phase 3 acceptance: concurrent takeover returns 409; valid handback succeeds; worktree_bootstrap skips tracked files."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    base_sha = _git(repo, "rev-parse", "HEAD")

    # Seed gitignored assets + tracked file in project_root
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "pkg.txt").write_text("ok\n", encoding="utf-8")
    (repo / ".env.local").write_text("SECRET=1\n", encoding="utf-8")

    wt = tmp_path / "wt-1"
    prune_worktrees(repo)
    _git(repo, "worktree", "add", "--detach", str(wt), "main")
    bs = bootstrap_worktree(
        repo,
        wt,
        shared_directories=["node_modules", "README.md"],
        copy_gitignored_files=[".env.local", "README.md"],
    )
    assert bs["linked"] == ["node_modules"]
    assert bs["copied"] == [".env.local"]
    assert "README.md" in bs["skipped"]  # Tracked file strictly refused!
    assert (wt / "node_modules").is_symlink()
    assert (wt / ".env.local").read_text(encoding="utf-8") == "SECRET=1\n"

    # Exclusive takeover lease via ControlledActionService
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    writer = EventWriter(EventLog(state_dir / "events.jsonl"))
    svc = ControlledActionService(state_dir, writer, config=ZfConfig(), project_root=repo, actor="alice")
    req = ZfEvent(type="web.action.requested", origin="web", actor="alice", payload={})

    acq = svc.execute(
        action="task-takeover-local",
        requested_action="task-takeover-local",
        payload={"task_id": "T-LOCK", "holder": "alice", "mode": "local", "base_commit": base_sha},
        requested=req,
    )
    assert acq["ok"] is True
    lease_id = acq["lease"]["lease_id"]

    # Second concurrent client gets 409 fail-closed rejection
    dup = svc.execute(
        action="task-takeover-local",
        requested_action="task-takeover-local",
        payload={"task_id": "T-LOCK", "holder": "bob", "mode": "main_bot", "base_commit": base_sha},
        requested=req,
    )
    assert dup["ok"] is False
    assert dup["status"] == "takeover_conflict"
    assert dup.get("_status_code") == 409

    # Valid commit ancestry handback releases lease cleanly
    (wt / "fix.py").write_text("FIXED = True\n", encoding="utf-8")
    _git(wt, "add", "fix.py")
    _git(wt, "commit", "-m", "fix: resolve high-risk conflict")
    new_sha = _git(wt, "rev-parse", "HEAD")

    hb = svc.execute(
        action="task-handback-local",
        requested_action="task-handback-local",
        payload={
            "task_id": "T-LOCK",
            "lease_id": lease_id,
            "holder": "alice",
            "base_commit": base_sha,
            "head_commit": new_sha,
            "verification_note": "pytest green locally",
        },
        requested=req,
    )
    assert hb["ok"] is True
    assert hb["status"] == "handed_back"
    assert hb["lease"]["active"] is False
    _git(repo, "worktree", "remove", "--force", str(wt))


def test_receipt_never_admits_mismatched_review_or_unknown_candidate():
    current = "c" * 40
    receipt = {"tested_sha": current, "reviewed_sha": current, "merge_risk": _good_merge_risk(),
               "criteria": [{"id": "AC-1", "status": "passed"}]}
    for field, value in [("reviewed_sha", "d" * 40), ("reviewed_sha", "invalid"),
                         ("criteria", [{"id": "AC-1", "status": "unverified"}]),
                         ("criteria", []), ("criteria", "not a list")]:
        ok, reasons = validate_receipt_for_landing({**receipt, field: value}, current_head_sha=current)
        assert not ok and any(field in reason for reason in reasons)
    assert not validate_receipt_for_landing(receipt, current_head_sha="")[0]
    assert validate_receipt_for_landing(receipt, current_head_sha=current) == (True, [])



def test_receipt_keeps_versions_and_never_infers_review(tmp_path):
    data = dict(task_id="ORDER", tested_sha="a" * 40, merge_risk=_good_merge_risk(),
                criteria=[{"id": "AC1", "status": "passed"}])
    first = write_delivery_receipt(tmp_path, **data)
    assert not validate_receipt_for_landing(first, current_head_sha=data["tested_sha"])[0]
    second = write_delivery_receipt(tmp_path, **data, reviewed_sha=data["tested_sha"])
    assert validate_receipt_for_landing(second, current_head_sha=data["tested_sha"])[0]
    assert load_delivery_receipt(tmp_path, "ORDER") == second
    assert first["artifact_uid"] != second["artifact_uid"]
    assert len(list(receipt_path(tmp_path, "ORDER").parent.glob("rcpt-*.json"))) == 2


@pytest.mark.parametrize("damage", ["malformed", "tampered", "other", "deleted", "missing_review"])
def test_unverifiable_receipt_blocks_actual_ship(tmp_path, damage):
    repo = tmp_path / "project"
    repo.mkdir()
    _init_repo(repo)
    initial = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-b", "candidate/F-CHECK")
    (repo / "feature").write_text("1")
    _git(repo, "add", "--", "feature")
    _git(repo, "commit", "-m", "feat: candidate")
    head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "main")
    state = tmp_path / "state"
    state.mkdir()
    log = EventLog(state / "events.jsonl")
    writer = EventWriter(log)
    writer.append(ZfEvent(type="candidate.integration.completed", origin="kernel", actor="integrator",
                          payload={"branch": "candidate/F-CHECK", "pdd_id": "F-CHECK"}))
    record = write_delivery_receipt(
        state, task_id="F-CHECK", tested_sha=head, reviewed_sha="" if damage == "missing_review" else head,
        merge_risk=_good_merge_risk(), criteria=[{"id": "AC1", "status": "passed"}],
    )
    current = receipt_path(state, "F-CHECK")
    if damage == "malformed":
        current.write_text("{")
    elif damage == "deleted":
        current.unlink()
    elif damage in ("tampered", "other"):
        field = "task_id" if damage == "other" else "created_at"
        current.write_text(json.dumps({**record, field: "other"}))
    cfg = ZfConfig()
    cfg.runtime.git.ship_target_branch = "main"
    cfg.runtime.git.landing_use_isolated_worktree = True
    svc = ShipService(state_dir=state, project_root=repo, config=cfg, event_log=log)
    result = svc.ship(pdd_id="F-CHECK", event_writer=writer)
    assert result.status == "blocked" and "receipt" in str(result.payload["blockers"]).lower()
    assert _git(repo, "rev-parse", "main") == initial
