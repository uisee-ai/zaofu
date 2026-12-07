"""T06 tests: digest-frozen single-copy PRD bundles, lazy Verify workdirs, zero-checkout Judge."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from zf.core.config.schema import (
    ProjectConfig,
    RoleConfig,
    RoleLifecycleConfig,
    RuntimeConfig,
    WorkdirConfig,
    ZfConfig,
)
from zf.runtime.frozen_prd_bundle import (
    attach_frozen_prd_readonly,
    freeze_prd_directory,
    role_is_pure_report_judge,
    should_defer_eager_workdir,
)
from zf.runtime.workdirs import WorkdirManager


def _init_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t06@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "T06"], cwd=root, check=True)
    (root / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)


def test_freeze_prd_directory_stores_single_copy_across_16_lanes(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    prd_src = tmp_path / "docs" / "prd"
    (prd_src / "images").mkdir(parents=True)
    (prd_src / "PRD.md").write_text("# AutoDataLoop\n![arch](images/arch.png)\n", encoding="utf-8")
    (prd_src / "images" / "arch.png").write_bytes(b"\x89PNG\r\n" + b"A" * 4096)

    first = freeze_prd_directory(state_dir, prd_src, bundle_name="autodataloop")
    assert first["reused"] is False
    assert first["file_count"] == 2

    # Re-freezing identical PRD reuses the exact single digest directory
    second = freeze_prd_directory(state_dir, prd_src, bundle_name="autodataloop")
    assert second["reused"] is True
    assert second["digest"] == first["digest"]
    assert second["content_root"] == first["content_root"]

    # Attach to 16 lane workdirs via read-only symlink without duplicating file copies
    bundle_dirs = list((state_dir / "artifacts" / "prd-bundles" / "autodataloop").iterdir())
    real_dirs = [p for p in bundle_dirs if p.is_dir()]
    assert len(real_dirs) == 1

    for idx in range(16):
        link = attach_frozen_prd_readonly(
            Path(first["content_root"]),
            state_dir / "workdirs" / f"dev-lane-{idx}" / "project" / "docs" / "prd",
        )
        assert link.is_symlink()
        assert (link / "PRD.md").read_text(encoding="utf-8").startswith("# AutoDataLoop")
        assert (link / "images" / "arch.png").read_bytes().startswith(b"\x89PNG")


def test_lazy_verify_defers_eager_checkout_and_pure_report_judge_uses_zero_checkout(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    state_dir = repo / ".zf"
    state_dir.mkdir()

    lazy_verify = RoleConfig(
        name="verify",
        instance_id="verify-lane-1",
        role_kind="reader",
        backend="mock",
        lifecycle=RoleLifecycleConfig(mode="on_demand", preserve_session=True, idle_seconds=60),
    )
    judge = RoleConfig(
        name="judge",
        instance_id="judge",
        role_kind="reader",
        backend="mock",
    )
    assert should_defer_eager_workdir(lazy_verify, eager_startup=True) is True
    assert should_defer_eager_workdir(lazy_verify, eager_startup=False) is False
    assert role_is_pure_report_judge(judge) is True

    cfg = ZfConfig(
        project=ProjectConfig(name="t06"),
        runtime=RuntimeConfig(workdirs=WorkdirConfig(enabled=True, mode="worktree", root=".zf/workdirs")),
        roles=[lazy_verify, judge],
    )
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg)

    # Eager startup skips creating git checkout for on_demand Verify
    verify_plan = mgr.prepare(lazy_verify, eager_startup=True)
    assert not Path(verify_plan.project_path).exists()
    meta = json.loads((Path(verify_plan.workdir) / "meta.json").read_text(encoding="utf-8"))
    assert meta["git_worktree_created"] is False

    # Pure-report Judge with require_checkout=False creates zero git checkout
    judge_plan = mgr.prepare(judge, require_checkout=False)
    assert not Path(judge_plan.project_path).exists()
    judge_meta = json.loads((Path(judge_plan.workdir) / "meta.json").read_text(encoding="utf-8"))
    assert judge_meta["git_worktree_created"] is False


def test_workdir_manager_attaches_declared_frozen_input_dirs_readonly(tmp_path: Path) -> None:
    """runtime.workdirs.frozen_input_dirs freezes untracked PRD once and mounts read-only into worktrees."""
    from zf.core.config.loader import load_config

    repo = tmp_path / "repo"
    repo.mkdir()
    prd_dir = repo / "docs" / "source" / "prd"
    prd_dir.mkdir(parents=True)
    (prd_dir / "spec.md").write_text("# Frozen PRD\n", encoding="utf-8")

    cfg_path = repo / "zf.yaml"
    cfg_path.write_text(
        (
            'version: "1.0"\n'
            "project:\n"
            "  name: frozen-dirs\n"
            "runtime:\n"
            "  workdirs:\n"
            "    enabled: true\n"
            "    mode: worktree\n"
            "    frozen_input_dirs:\n"
            "      - docs/source/prd\n"
            "roles:\n"
            "  - name: dev\n"
            "    backend: mock\n"
        ),
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    assert cfg.runtime.workdirs.frozen_input_dirs == ["docs/source/prd"]

    state_dir = repo / ".zf"
    state_dir.mkdir()
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg)

    wt1 = state_dir / "workdirs" / "dev-1" / "project"
    wt2 = state_dir / "workdirs" / "dev-2" / "project"
    wt1.mkdir(parents=True)
    wt2.mkdir(parents=True)
    mgr._attach_frozen_input_dirs(wt1)
    mgr._attach_frozen_input_dirs(wt2)

    link1 = wt1 / "docs" / "source" / "prd"
    link2 = wt2 / "docs" / "source" / "prd"
    assert link1.is_symlink() and link2.is_symlink()
    assert link1.resolve() == link2.resolve()
    assert (link1 / "spec.md").read_text(encoding="utf-8") == "# Frozen PRD\n"


def test_frozen_input_dirs_survive_git_status_and_writer_clean_reset(tmp_path: Path) -> None:
    """Real git worktree must ignore frozen PRD symlinks in git status and preserve them across reset/clean."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    prd_dir = repo / "docs" / "source" / "prd-brief"
    prd_dir.mkdir(parents=True)
    (prd_dir / "prd.md").write_text("# Live Frozen PRD\n", encoding="utf-8")

    role = RoleConfig(name="dev-codex", instance_id="dev-codex", role_kind="writer", backend="mock")
    cfg = ZfConfig(
        project=ProjectConfig(name="frozen-reset"),
        runtime=RuntimeConfig(
            workdirs=WorkdirConfig(
                enabled=True,
                mode="worktree",
                root=".zf/workdirs",
                frozen_input_dirs=["docs/source/prd-brief"],
            )
        ),
        roles=[role],
    )
    state_dir = repo / ".zf"
    state_dir.mkdir()
    mgr = WorkdirManager(state_dir=state_dir, project_root=repo, config=cfg)

    plan = mgr.prepare(role)
    wt = Path(plan.project_path)
    link = wt / "docs" / "source" / "prd-brief"
    assert link.is_symlink()
    assert (link / "prd.md").read_text(encoding="utf-8") == "# Live Frozen PRD\n"

    # git status must stay completely clean (no false dirty detection or orphan-stashing)
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=wt,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert status.strip() == ""

    # _clean_managed_worktree and sync_writer_to_source_ref must preserve the frozen symlink
    mgr._clean_managed_worktree(wt)
    assert link.is_symlink()
    mgr.sync_writer_to_source_ref(role)
    assert link.is_symlink()
    assert (link / "prd.md").read_text(encoding="utf-8") == "# Live Frozen PRD\n"
