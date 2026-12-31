"""End-to-end host verification for RSI worktree lifecycle, detached private refs, slot pool, and safe GC."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from zf.autoresearch.orchestrator import (
    AutoresearchRunConfig,
    cleanup_autoresearch_run,
    prepare_worktree,
)
from zf.autoresearch.runtime_cleanup import finalize_resident_worktree
from zf.autoresearch.scenarios import resolve_scenario
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.runtime.repair_candidate_publish import publish_repair_candidate
from zf.runtime.rsi_worktree_gc import (
    gc_rsi_workspaces,
    scan_rsi_workspaces,
)
from zf.runtime.rsi_worktree_lifecycle import (
    RSI_AUTORESEARCH_REF_PREFIX,
    RSI_REPAIR_REF_PREFIX,
    acquire_self_repair_workspace,
    assert_safe_harness_target,
    reclaim_self_repair_workspace,
    repair_private_ref_name,
    resolve_ref_commit,
)
from zf.runtime.self_repair_lifecycle import REPAIR_SPAWNED, repair_operation_id
from zf.runtime.self_repair_process import RESULT_SCHEMA
from zf.runtime.self_repair_runner import (
    CLOSEOUT_REQUIRED,
    dispatch_pending_self_repairs,
    emit_self_repair_closeouts,
)
from zf.runtime.sidecar_refs import sidecar_path, write_sidecar_json
from zf.runtime.source_repair_apply import apply_verified_checkpoint_repair
from zf.runtime.source_repair_recovery import probe_and_rollback_failed_boot


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "dev", "-q")
    _git(path, "config", "user.name", "RSI Test")
    _git(path, "config", "user.email", "rsi-test@example.invalid")
    (path / "src" / "zf").mkdir(parents=True, exist_ok=True)
    (path / "src" / "zf" / "sample.py").write_text("VALUE = 1\n", encoding="utf-8")
    (path / ".gitignore").write_text(".zf/\nreports/\n", encoding="utf-8")
    _git(path, "add", ".")
    _git(path, "commit", "-qm", "chore: seed harness")
    return _git(path, "rev-parse", "HEAD")


def _dispatch_req(fp: str = "stall:demo", attempt: int = 0, candidate_id: str = "C-1") -> ZfEvent:
    return ZfEvent(
        type="autoresearch.repair.dispatch_requested",
        payload={
            "fingerprint": fp,
            "attempt": attempt,
            "candidate_id": candidate_id,
            "candidate_path": "/tmp/cand.md",
            "repair_task_payload": {
                "contract": {
                    "scope": ["src/zf/**"],
                    "verification_commands": ["git diff --check"],
                }
            },
        },
    )


def _local_branches(repo: Path) -> list[str]:
    out = _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/")
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def _worktree_paths(repo: Path) -> list[str]:
    out = _git(repo, "worktree", "list", "--porcelain")
    return [
        ln.removeprefix("worktree ").strip()
        for ln in out.splitlines()
        if ln.startswith("worktree ")
    ]


# ---------------------------------------------------------------------------
# Phase 1: Host repo test guard + terminal reclamation
# ---------------------------------------------------------------------------


def test_pytest_host_harness_guard_blocks_live_repo_and_allows_temp_repo(tmp_path: Path) -> None:
    import zf

    live_repo = Path(zf.__file__).resolve().parents[2]
    with pytest.raises(ValueError, match="refusing to create self-repair worktree"):
        assert_safe_harness_target(
            live_repo,
            state_dir=tmp_path / ".zf",
            env={"PYTEST_CURRENT_TEST": "tests/test_example.py::test_leak"},
        )
    # Isolated temp repo is allowed
    assert_safe_harness_target(
        tmp_path / "isolated",
        state_dir=tmp_path / ".zf",
        env={"PYTEST_CURRENT_TEST": "tests/test_example.py::test_ok"},
    )
    # Production (outside pytest) is allowed
    assert_safe_harness_target(live_repo, state_dir=tmp_path / ".zf", env={})


def test_failed_and_no_commit_self_repair_archives_dirty_diff_and_releases_slot(tmp_path: Path) -> None:
    repo = tmp_path / "harness"
    base = _init_repo(repo)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    req = _dispatch_req("stall:fail-case", attempt=0, candidate_id="C-FAIL")
    writer.append(req)

    assert dispatch_pending_self_repairs(
        log.read_all(),
        writer,
        root=str(repo),
        tmp_root=str(tmp_path / "tmp"),
        spawn=False,
    ) == 1
    # Zero refs/heads/self-repair/* branches created!
    assert _local_branches(repo) == ["dev"]

    dispatched = next(e for e in log.read_all() if e.type == "autoresearch.repair.dispatched")
    wt = Path(dispatched.payload["worktree"])
    assert dispatched.payload["workspace_mode"] == "slot_pool"
    assert dispatched.payload["slot_id"] == "slot-0"
    assert dispatched.payload["repair_ref"].startswith(RSI_REPAIR_REF_PREFIX)

    # Simulate dirty uncommitted edits left behind when repair process fails
    (wt / "src" / "zf" / "sample.py").write_text("VALUE = 999\n", encoding="utf-8")
    op_id = repair_operation_id(
        "stall:fail-case",
        0,
        dispatched.payload["repair_contract_digest"],
    )
    result_ref = f"operator/self-repair/processes/{op_id}.json"
    write_sidecar_json(
        state_dir,
        result_ref,
        {
            "schema_version": RESULT_SCHEMA,
            "operation_id": op_id,
            "status": "failed",
            "returncode": 1,
            "reason": "provider_failed",
            "repair_contract_digest": dispatched.payload["repair_contract_digest"],
        },
        kind="self_repair_process_result",
        schema_version=RESULT_SCHEMA,
        created_by="test",
    )
    writer.append(ZfEvent(
        type=REPAIR_SPAWNED,
        actor="zf-self-repair",
        payload={
            "fingerprint": "stall:fail-case",
            "attempt": 0,
            "candidate_id": "C-FAIL",
            "backend": "codex",
            "operation_id": op_id,
            "result_ref": result_ref,
            "repair_contract_digest": dispatched.payload["repair_contract_digest"],
        },
        causation_id=dispatched.id,
    ))

    assert emit_self_repair_closeouts(log.read_all(), writer, root=str(repo)) == 0
    # Dirty patch archived, slot reset to clean idle, zero branches/refs leaked
    archived = list((state_dir / "artifacts" / "self-repair" / "reclaimed").glob("*.patch"))
    assert len(archived) == 1
    assert "VALUE = 999" in archived[0].read_text(encoding="utf-8")
    assert _git(wt, "status", "--porcelain") == ""
    assert _git(wt, "rev-parse", "HEAD") == base
    assert _local_branches(repo) == ["dev"]
    assert resolve_ref_commit(repo, dispatched.payload["repair_ref"]) == ""


# ---------------------------------------------------------------------------
# Phase 2: Detached publish -> private ref -> cherry-pick apply -> boot_verified reclaim
# ---------------------------------------------------------------------------


def test_detached_publish_pins_private_ref_and_boot_verified_reclaims_slot(tmp_path: Path) -> None:
    repo = tmp_path / "harness"
    base = _init_repo(repo)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    log = EventLog(state_dir / "events.jsonl")
    writer = EventWriter(log)
    writer.append(_dispatch_req("stall:apply-ok", attempt=0, candidate_id="C-APPLY"))

    assert dispatch_pending_self_repairs(
        log.read_all(),
        writer,
        root=str(repo),
        tmp_root=str(tmp_path / "tmp"),
        spawn=False,
    ) == 1
    assert _local_branches(repo) == ["dev"]

    dispatched = next(e for e in log.read_all() if e.type == "autoresearch.repair.dispatched")
    wt = Path(dispatched.payload["worktree"])
    repair_ref = dispatched.payload["repair_ref"]
    (wt / "src" / "zf" / "sample.py").write_text("VALUE = 42\n", encoding="utf-8")

    policy = SimpleNamespace(
        enabled=True,
        publish_candidate=True,
        apply_policy="verified_checkpoint_apply",
        allow_paths=["src/zf/**"],
        deny_paths=["**/events.jsonl"],
    )
    contract = {"base_commit": base, "scope": ["src/zf/**"]}
    repair_commit = publish_repair_candidate(
        writer=writer,
        state_dir=state_dir,
        harness=repo,
        root=wt,
        payload=dispatched.payload,
        contract=contract,
        policy=policy,
    )
    assert repair_commit and repair_commit != base
    # Still ZERO refs/heads/ branches created, yet private ref pins the exact commit!
    assert _local_branches(repo) == ["dev"]
    assert resolve_ref_commit(repo, repair_ref) == repair_commit

    # Emit closeout and cherry-pick apply to harness
    assert emit_self_repair_closeouts(log.read_all(), writer, root=str(repo)) == 1
    closeout = next(e for e in log.read_all() if e.type == CLOSEOUT_REQUIRED)
    assert closeout.payload["repair_ref"] == repair_ref

    receipt = apply_verified_checkpoint_repair(
        root=repo,
        worktree=wt,
        base_commit=base,
        repair_commit=repair_commit,
        checkpoint_id="cp-1",
        safe_resume_action="resume",
        validation_event_id="val-1",
        allow_paths=["src/zf/**"],
        deny_paths=["**/events.jsonl"],
    )
    assert receipt["ok"] is True
    assert receipt["worktree"] == str(wt.resolve())
    receipt["repair_ref"] = repair_ref
    receipt["slot_id"] = dispatched.payload["slot_id"]

    # Record matching loop.started boot receipt -> probe_and_rollback_failed_boot verifies & reclaims!
    load_ref = write_sidecar_json(
        state_dir,
        "artifacts/runtime/load-receipt.json",
        {
            "schema_version": "runtime-load.v1",
            "state_dir": str(state_dir.resolve()),
            "source_root": receipt["source_root"],
            "source_revision": receipt["applied_commit"],
            "source_tree_sha256": receipt["source_tree_sha256"],
        },
        kind="runtime-load",
        schema_version="runtime-load.v1",
        created_by="test",
    )
    writer.append(ZfEvent(
        type="loop.started",
        actor="zf-cli",
        origin="kernel",
        payload={"runtime_load_ref": load_ref},
    ))
    boot = probe_and_rollback_failed_boot(
        repo,
        state_dir,
        receipt,
        read_events=log.read_all,
        writer=writer,
        boot_timeout_seconds=1.0,
    )
    assert boot["status"] == "boot_verified"
    reclaim = boot["worktree_reclaim"]
    assert reclaim["status"] == "slot_released"
    assert reclaim["merge_proof"]["merged"] is True
    assert reclaim["merge_proof"]["proof_kind"] in {"rebase_cherry", "squash_patch_id", "squash_tree_equivalent", "ancestor"}
    assert reclaim["deleted_ref"] is True
    assert resolve_ref_commit(repo, repair_ref) == ""
    assert _local_branches(repo) == ["dev"]


def test_discarded_repair_archives_commit_patch_and_reclaims_slot_and_ref(tmp_path: Path) -> None:
    repo = tmp_path / "harness"
    base = _init_repo(repo)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    acquired = acquire_self_repair_workspace(
        repo,
        base_root=tmp_path / "tmp",
        branch="self-repair/obsolete-a0",
        base_commit=base,
        contract_digest="d" * 64,
        candidate_id="C-OLD",
        state_dir=state_dir,
        mode="slot_pool",
        max_slots=2,
    )
    wt = Path(acquired["worktree"])
    (wt / "src" / "zf" / "sample.py").write_text("VALUE = 77\n", encoding="utf-8")
    _git(wt, "add", "src/zf/sample.py")
    _git(wt, "commit", "-qm", "fix: obsolete candidate")
    obsolete_sha = _git(wt, "rev-parse", "HEAD")

    reclaimed = reclaim_self_repair_workspace(
        harness_root=repo,
        worktree=wt,
        outcome="discarded",
        state_dir=state_dir,
        branch="self-repair/obsolete-a0",
        repair_ref=acquired["repair_ref"],
        base_commit=base,
        source_commit=obsolete_sha,
        slot_id=acquired["slot_id"],
        reason="replaced_by_newer_candidate",
    )
    assert reclaimed["status"] == "slot_released"
    assert reclaimed["archive_path"]
    assert "VALUE = 77" in Path(reclaimed["archive_path"]).read_text(encoding="utf-8")
    assert _git(wt, "rev-parse", "HEAD") == base
    assert resolve_ref_commit(repo, acquired["repair_ref"]) == ""


# ---------------------------------------------------------------------------
# Phase 3: Bounded RSI Slot Pool reuse & overflow isolation
# ---------------------------------------------------------------------------


def test_slot_pool_reuses_released_slot_and_overflows_safely_on_burst(tmp_path: Path) -> None:
    repo = tmp_path / "harness"
    base = _init_repo(repo)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    tmp_root = tmp_path / "tmp"

    first = acquire_self_repair_workspace(
        repo, base_root=tmp_root, branch="self-repair/seq-1-a0", base_commit=base,
        contract_digest="1" * 64, candidate_id="C1", state_dir=state_dir,
        mode="slot_pool", max_slots=2,
    )
    assert first["ok"] and first["slot_id"] == "slot-0" and first["reused_slot"] is False
    reclaim_self_repair_workspace(
        harness_root=repo, worktree=Path(first["worktree"]), outcome="no_commit",
        state_dir=state_dir, branch="self-repair/seq-1-a0", base_commit=base, slot_id="slot-0",
    )
    second = acquire_self_repair_workspace(
        repo, base_root=tmp_root, branch="self-repair/seq-2-a0", base_commit=base,
        contract_digest="2" * 64, candidate_id="C2", state_dir=state_dir,
        mode="slot_pool", max_slots=2,
    )
    assert second["ok"] and second["slot_id"] == "slot-0" and second["reused_slot"] is True
    assert second["worktree"] == first["worktree"]
    # Still only 1 extra worktree (main + slot-0)!
    assert len(_worktree_paths(repo)) == 2

    # Concurrent burst beyond max_slots=2: slot-0 (active), slot-1, then overflow detached
    third = acquire_self_repair_workspace(
        repo, base_root=tmp_root, branch="self-repair/burst-2-a0", base_commit=base,
        contract_digest="3" * 64, candidate_id="C3", state_dir=state_dir,
        mode="slot_pool", max_slots=2,
    )
    fourth = acquire_self_repair_workspace(
        repo, base_root=tmp_root, branch="self-repair/burst-3-a0", base_commit=base,
        contract_digest="4" * 64, candidate_id="C4", state_dir=state_dir,
        mode="slot_pool", max_slots=2,
    )
    assert third["slot_id"] == "slot-1"
    assert fourth["workspace_mode"] == "detached" and fourth["slot_id"] == ""
    assert len({str(second["worktree"]), str(third["worktree"]), str(fourth["worktree"])}) == 3
    assert _local_branches(repo) == ["dev"]


# ---------------------------------------------------------------------------
# Phase 2: Autoresearch detached worktrees + lazy private ref + CLI cleanup
# ---------------------------------------------------------------------------


def test_autoresearch_detached_worktree_auto_cleans_and_preserves_committed_work(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    template = repo / "zf-template.yaml"
    template.write_text(
        "project:\n  name: ar-test\n  state_dir: .zf\nroles: []\n",
        encoding="utf-8",
    )
    _git(repo, "add", "zf-template.yaml")
    _git(repo, "commit", "-qm", "chore: add template")

    wt1 = tmp_path / "ar-clean"
    out1 = tmp_path / "out-clean"
    out1.mkdir()
    cfg1 = AutoresearchRunConfig(
        worktree=wt1,
        config_template=template,
        output_dir=out1,
        sync_dirty=False,
        reuse_worktree=False,
    )
    with patch("zf.autoresearch.orchestrator.repo_root", return_value=repo):
        prepare_worktree(cfg1, scenario=resolve_scenario("controlled-stuck-recovery"), run_id="run-clean", run_dir=out1)
        assert _local_branches(repo) == ["dev"]
        assert _git(wt1, "branch", "--show-current") == ""
        cleaned = cleanup_autoresearch_run(cfg1, run_id="run-clean")
        assert cleaned["worktree_finalize"]["status"] == "cleaned"
        assert not wt1.exists()
        assert _local_branches(repo) == ["dev"]

    # Case 2: worktree has a real candidate commit -> finalize pins private ref and retains
    wt2 = tmp_path / "ar-committed"
    out2 = wt2 / ".zf" / "autoresearch" / "runs" / "run-commit"
    cfg2 = AutoresearchRunConfig(
        worktree=wt2,
        config_template=template,
        sync_dirty=False,
        reuse_worktree=False,
    )
    with patch("zf.autoresearch.orchestrator.repo_root", return_value=repo):
        prepare_worktree(cfg2, scenario=resolve_scenario("controlled-stuck-recovery"), run_id="run-commit", run_dir=out2)
    cleanup_autoresearch_run(cfg2, run_id="run-commit")
    (wt2 / "src" / "zf" / "sample.py").write_text("VALUE = 123\n", encoding="utf-8")
    _git(wt2, "add", "src/zf/sample.py")
    _git(wt2, "commit", "-qm", "feat: experiment improvement")
    commit_sha = _git(wt2, "rev-parse", "HEAD")

    fin = finalize_resident_worktree(worktree=wt2, loop_request_id="run-commit", archive_required=False)
    assert fin["status"] == "retained"
    assert fin["reason"] == "candidate_commits_present"
    assert fin["private_ref"] == f"{RSI_AUTORESEARCH_REF_PREFIX}run-commit"
    assert resolve_ref_commit(repo, fin["private_ref"]) == commit_sha
    assert _local_branches(repo) == ["dev"]


# ---------------------------------------------------------------------------
# Phase 3: Unified Safe RSI GC (dry-run, apply, archive_unmerged, active protection)
# ---------------------------------------------------------------------------


def test_rsi_gc_classifies_protects_active_and_archives_unmerged_before_prune(tmp_path: Path) -> None:
    repo = tmp_path / "harness"
    base = _init_repo(repo)
    rsi_root = tmp_path / "tmp" / "zf-self-repair"
    rsi_root.mkdir(parents=True)

    # 1. Clean legacy self-repair worktree at base (safe_to_prune)
    wt_clean = rsi_root / "self-repair_clean-a0"
    _git(repo, "worktree", "add", "-b", "self-repair/clean-a0", str(wt_clean), "HEAD")

    # 2. Orphan unregistered directory without .git (safe_to_prune)
    orphan = rsi_root / "self-repair_orphan-a0"
    orphan.mkdir()
    (orphan / "junk.txt").write_text("stale\n", encoding="utf-8")

    # 3. Unmerged worktree with a real commit (archive_then_prune)
    wt_unmerged = rsi_root / "self-repair_unmerged-a0"
    _git(repo, "worktree", "add", "--detach", str(wt_unmerged), "HEAD")
    (wt_unmerged / "src" / "zf" / "sample.py").write_text("VALUE = 555\n", encoding="utf-8")
    _git(wt_unmerged, "add", "src/zf/sample.py")
    _git(wt_unmerged, "commit", "-qm", "fix: unmerged experiment")

    # 4. Active pooled slot held by live current PID (active_protected)
    active = acquire_self_repair_workspace(
        repo,
        base_root=tmp_path / "tmp",
        branch="self-repair/live-a0",
        base_commit=base,
        contract_digest="9" * 64,
        candidate_id="C-LIVE",
        state_dir=tmp_path / "state",
        mode="slot_pool",
        max_slots=2,
    )
    wt_active = Path(active["worktree"])

    scan = scan_rsi_workspaces(repo, target_branch="dev", extra_roots=(rsi_root,))
    by_path = {row["path"]: row["classification"] for row in scan["worktrees"]}
    assert by_path[str(wt_clean)] == "safe_to_prune"
    assert by_path[str(orphan)] == "safe_to_prune"
    assert by_path[str(wt_unmerged)] == "archive_then_prune"
    assert by_path[str(wt_active)] == "active_protected"

    # Dry-run mutates nothing
    dry = gc_rsi_workspaces(repo, target_branch="dev", apply=False, extra_roots=(rsi_root,))
    assert dry["mode"] == "dry_run"
    assert wt_clean.exists() and orphan.exists() and wt_unmerged.exists() and wt_active.exists()

    # Apply without --archive-unmerged prunes ONLY safe_to_prune, protects active & retains unmerged
    applied = gc_rsi_workspaces(
        repo, target_branch="dev", apply=True, archive_unmerged=False, extra_roots=(rsi_root,),
    )
    assert not wt_clean.exists()
    assert not orphan.exists()
    assert "self-repair/clean-a0" not in _local_branches(repo)
    assert wt_unmerged.exists()
    assert wt_active.exists()
    assert applied["reclaimed_bytes"] >= 0

    # Apply WITH --archive-unmerged archives patch first, then removes unmerged while keeping active
    archived_gc = gc_rsi_workspaces(
        repo, target_branch="dev", apply=True, archive_unmerged=True, extra_roots=(rsi_root,),
    )
    assert not wt_unmerged.exists()
    assert wt_active.exists()
    unmerged_action = next(a for a in archived_gc["actions"] if a["target"] == str(wt_unmerged))
    assert unmerged_action["action"] == "removed_worktree"
    assert Path(unmerged_action["archive_path"]).is_file()
    assert "VALUE = 555" in Path(unmerged_action["archive_path"]).read_text(encoding="utf-8")


def test_cli_self_repair_gc_and_cleanup_rsi_entrypoints(tmp_path: Path, capsys) -> None:
    import argparse
    from zf.cli import cleanup as cleanup_cli
    from zf.cli import self_repair as self_repair_cli

    repo = tmp_path / "harness"
    _init_repo(repo)
    wt = tmp_path / "tmp" / "zf-self-repair" / "self-repair_cli-a0"
    wt.parent.mkdir(parents=True, exist_ok=True)
    _git(repo, "worktree", "add", "-b", "self-repair/cli-a0", str(wt), "HEAD")

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers()
    self_repair_cli.register(sub)
    ns = parser.parse_args(["self-repair", "gc", "--harness-root", str(repo), "--target-branch", "dev", "--format", "json"])
    assert ns.func(ns) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "dry_run"
    assert out["summary"]["worktrees_safe_to_prune"] >= 1

    # zf cleanup --rsi dry-run + --apply
    state_dir = repo / ".zf"
    state_dir.mkdir()
    cparser = argparse.ArgumentParser()
    csub = cparser.add_subparsers()
    cleanup_cli.register(csub)
    cns = cparser.parse_args(["cleanup", "--state-dir", str(state_dir), "--rsi", "--apply", "--harness-root", str(repo)])
    assert cns.func(cns) == 0
    text = capsys.readouterr().out
    assert "RSI GC applied" in text
    assert not wt.exists()
    assert "self-repair/cli-a0" not in _local_branches(repo)


def test_rsi_gc_orphan_ownership_never_touches_foreign_repo_dirs(tmp_path: Path) -> None:
    from zf.runtime.rsi_worktree_gc import _orphan_owned_by_repo

    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    _init_repo(repo_a)
    _init_repo(repo_b)
    common_a = _git(repo_a, "rev-parse", "--path-format=absolute", "--git-common-dir")

    orphan_a = tmp_path / "orphan-a"
    orphan_a.mkdir()
    (orphan_a / ".git").write_text(f"gitdir: {common_a}/worktrees/old-a\n", encoding="utf-8")

    common_b = _git(repo_b, "rev-parse", "--path-format=absolute", "--git-common-dir")
    orphan_b = tmp_path / "orphan-b"
    orphan_b.mkdir()
    (orphan_b / ".git").write_text(f"gitdir: {common_b}/worktrees/old-b\n", encoding="utf-8")

    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()

    assert _orphan_owned_by_repo(orphan_a, str(Path(common_a).resolve())) is True
    assert _orphan_owned_by_repo(orphan_b, str(Path(common_a).resolve())) is False
    assert _orphan_owned_by_repo(unrelated, str(Path(common_a).resolve())) is False


