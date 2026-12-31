from __future__ import annotations

import subprocess
from pathlib import Path

from zf.runtime import launch_artifact
from zf.runtime.launch_artifact import _harness_source_summary


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_harness_source_summary_binds_checkout_revision(tmp_path: Path) -> None:
    repo = tmp_path / "zaofu-source"
    module = repo / "src" / "zf" / "runtime" / "launch_artifact.py"
    module.parent.mkdir(parents=True)
    module.write_text("# source\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "add", "src/zf/runtime/launch_artifact.py")
    _git(repo, "commit", "-qm", "fixture")

    summary = _harness_source_summary(
        source_file=module,
        cli_command=str(repo / ".venv" / "bin" / "zf"),
    )

    assert summary["kind"] == "git_checkout"
    assert summary["git_root"] == str(repo)
    assert summary["commit"] == _git(repo, "rev-parse", "HEAD")
    assert summary["branch"]
    assert summary["dirty"] is False
    assert summary["cli_command"].endswith("/.venv/bin/zf")


def test_launches_read_fresh_checkout_identity_without_redundant_git_calls(tmp_path, monkeypatch):
    repo = tmp_path / "checkout with spaces"
    module = repo / "src" / "worker.py"
    module.parent.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "release")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    unborn = _harness_source_summary(source_file=module)
    assert (unborn["commit"], unborn["branch"], unborn["dirty"]) == ("", "release", False)
    module.write_text("# source\n", encoding="utf-8")
    _git(repo, "add", "--", "src/worker.py")
    _git(repo, "commit", "-qm", "fixture")
    initial = _git(repo, "rev-parse", "HEAD")

    calls = []
    original = launch_artifact._git_output

    def record(cwd, *args):
        calls.append(args)
        return original(cwd, *args)

    monkeypatch.setattr(launch_artifact, "_git_output", record)
    (repo / "untracked").touch()
    summary = _harness_source_summary(source_file=module)
    assert (summary["commit"], summary["branch"], summary["dirty"]) == (initial, "release", True)
    assert len(calls) == 2

    (repo / "untracked").unlink()
    _git(repo, "checkout", "-q", "--detach")
    _git(repo, "commit", "-qm", "next", "--allow-empty")
    detached = _harness_source_summary(source_file=module)
    assert detached["commit"] == _git(repo, "rev-parse", "HEAD") != initial
    assert detached["branch"] == ""
    assert detached["dirty"] is False
    assert len(calls) == 4

    module.write_text("# edited\n", encoding="utf-8")
    dirty = _harness_source_summary(source_file=module)
    assert dirty["dirty"] is True

    def unavailable_combined_query(cwd, *args):
        return "" if "--abbrev-ref" in args else original(cwd, *args)

    monkeypatch.setattr(launch_artifact, "_git_output", unavailable_combined_query)
    assert _harness_source_summary(source_file=module) == dirty


def test_harness_source_summary_marks_non_git_install(tmp_path: Path) -> None:
    module = tmp_path / "site-packages" / "zf" / "runtime" / "launch_artifact.py"
    module.parent.mkdir(parents=True)
    module.write_text("# installed\n", encoding="utf-8")

    summary = _harness_source_summary(source_file=module)

    assert summary["kind"] == "installed"
    assert summary["git_root"] == ""
    assert summary["commit"] == ""
    assert summary["dirty"] is None
