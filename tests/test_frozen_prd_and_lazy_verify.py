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
