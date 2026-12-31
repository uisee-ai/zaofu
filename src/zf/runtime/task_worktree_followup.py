"""Inspect and controlled re-verify / re-integrate follow-up edits in a task worktree.

When a user resumes a completed task in Web Terminal or Kanban Agent and makes
additional edits inside `.zf/workdirs/tasks/<run>/<task>/gN/project`, those
edits live in the isolated task worktree until explicitly verified and
integrated back onto the project's target branch (`dev` / `main`).
"""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path
from typing import Any

from zf.core.events.factory import event_log_from_project
from zf.core.events.model import ZfEvent
from zf.web.task_worktree_cwd import resolve_task_handoff_cwd


def _git(cwd: Path, *args: str, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _default_target_branch(project_root: Path, config: Any = None) -> str:
    git_cfg = getattr(getattr(config, "runtime", None), "git", None)
    configured = str(getattr(git_cfg, "ship_target_branch", "") or "").strip()
    if configured:
        check = _git(project_root, "rev-parse", "--verify", f"refs/heads/{configured}")
        if check.returncode == 0:
            return configured
    head = _git(project_root, "rev-parse", "--abbrev-ref", "HEAD")
    if head.returncode == 0 and head.stdout.strip() and head.stdout.strip() != "HEAD":
        return head.stdout.strip()
    return configured or "main"


def _task_verification_command(state_dir: Path, task_id: str) -> str:
    kanban_path = Path(state_dir) / "kanban.json"
    if not kanban_path.is_file():
        return ""
    try:
        from zf.core.task.store import TaskStore

        task = TaskStore(kanban_path).get(task_id)
        if task is not None:
            contract = getattr(task, "contract", None)
            cmd = str(getattr(contract, "verification", "") or "").strip()
            if cmd:
                return cmd
    except Exception:
        pass
    try:
        import json

        raw = json.loads(kanban_path.read_text(encoding="utf-8"))
        items = raw if isinstance(raw, list) else (raw.get("tasks") if isinstance(raw, dict) else [])
        if isinstance(items, dict):
            items = list(items.values())
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict) or str(item.get("id") or item.get("task_id") or "") != task_id:
                    continue
                contract = item.get("contract") if isinstance(item.get("contract"), dict) else {}
                cmd = str(contract.get("verification") or item.get("verification") or "").strip()
                if cmd:
                    return cmd
                validation = item.get("validation") if isinstance(item.get("validation"), dict) else {}
                cmds = validation.get("commands") if isinstance(validation.get("commands"), list) else []
                for c in cmds:
                    if isinstance(c, dict) and str(c.get("command") or "").strip():
                        return str(c["command"]).strip()
    except Exception:
        pass
    return ""


def _parse_porcelain_files(stdout: str) -> list[str]:
    files: list[str] = []
    for line in stdout.splitlines():
        if len(line) < 4:
            continue
        rel = line[3:].strip()
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip()
        if not rel or rel.startswith(".zf") or "__pycache__" in rel or rel.endswith(".pyc"):
            continue
        files.append(rel)
    return files


def inspect_task_worktree_followup(
    *,
    state_dir: Path,
    project_root: Path,
    task_id: str,
    config: Any = None,
    target_branch: str = "",
) -> dict[str, Any]:
    """Detect uncommitted edits or unintegrated commits in a task's worktree."""
    state_path = Path(state_dir)
    proj_path = Path(project_root).resolve(strict=False)
    resolved = resolve_task_handoff_cwd(
        state_dir=state_path,
        project_root=proj_path,
        scope="task",
        task_id=task_id,
    )
    branch = str(target_branch or "").strip() or _default_target_branch(proj_path, config)
    ver_cmd = _task_verification_command(state_path, task_id)
    if not resolved.is_worktree or not (resolved.path / ".git").exists():
        return {
            "ok": True,
            "task_id": task_id,
            "has_worktree": False,
            "worktree_path": "",
            "target_branch": branch,
            "dirty_files": [],
            "ahead_commits": [],
            "has_changes": False,
            "verification_command": ver_cmd,
        }
    status_proc = _git(resolved.path, "status", "--porcelain")
    dirty_files = _parse_porcelain_files(status_proc.stdout) if status_proc.returncode == 0 else []
    ahead_commits: list[str] = []
    # Patch-ID deduplication skips commits already cherry-picked onto target_branch during ship.
    ahead_proc = _git(
        resolved.path,
        "rev-list",
        "--cherry-pick",
        "--right-only",
        "--no-merges",
        f"{branch}...HEAD",
    )
    if ahead_proc.returncode == 0:
        ahead_commits = [line.strip() for line in ahead_proc.stdout.splitlines() if line.strip()]
    return {
        "ok": True,
        "task_id": task_id,
        "has_worktree": True,
        "worktree_path": str(resolved.path),
        "target_branch": branch,
        "dirty_files": dirty_files,
        "ahead_commits": ahead_commits,
        "has_changes": bool(dirty_files or ahead_commits),
        "verification_command": ver_cmd,
    }


def reverify_and_reintegrate_task_worktree(
    *,
    state_dir: Path,
    project_root: Path,
    task_id: str,
    config: Any = None,
    target_branch: str = "",
    verification_command: str = "",
    commit_message: str = "",
    actor: str = "web-operator",
) -> dict[str, Any]:
    """Verify follow-up changes in a task worktree, commit them, and cherry-pick onto target_branch."""
    state_path = Path(state_dir)
    proj_path = Path(project_root).resolve(strict=False)
    info = inspect_task_worktree_followup(
        state_dir=state_path,
        project_root=proj_path,
        task_id=task_id,
        config=config,
        target_branch=target_branch,
    )
    if not info["has_worktree"]:
        return {**info, "ok": False, "error": f"task {task_id!r} has no active task worktree"}
    if not info["has_changes"]:
        return {**info, "ok": False, "error": f"task {task_id!r} worktree has no dirty files or ahead commits to integrate"}

    wt = Path(info["worktree_path"])
    branch = info["target_branch"]
    effective_ver = str(verification_command or info["verification_command"] or "").strip()

    # 1. Fail closed if verification command fails inside the task worktree
    ver_result: dict[str, Any] = {"command": effective_ver, "ran": False, "exit_code": 0}
    if effective_ver:
        proc = subprocess.run(
            ["bash", "-lc", effective_ver],
            cwd=wt,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
            env={**os.environ, "ZF_TASK_ID": task_id, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        ver_result = {
            "command": effective_ver,
            "ran": True,
            "exit_code": proc.returncode,
            "stdout_tail": (proc.stdout or "")[-2000:],
            "stderr_tail": (proc.stderr or "")[-2000:],
        }
        if proc.returncode != 0:
            return {
                **info,
                "ok": False,
                "error": f"verification failed (exit {proc.returncode}); re-integration aborted",
                "reason": "verification_failed",
                "verification": ver_result,
            }

    # 2. Commit dirty tracked/untracked source files inside the task worktree
    created_commit = ""
    if info["dirty_files"]:
        add_proc = _git(wt, "add", "--", *info["dirty_files"])
        if add_proc.returncode != 0:
            return {"ok": False, "error": f"git add failed: {add_proc.stderr.strip()}", "verification": ver_result}
        msg = str(commit_message or "").strip() or f"fix({task_id}): follow-up changes from resumed session"
        commit_proc = _git(wt, "commit", "-m", msg)
        if commit_proc.returncode != 0:
            return {"ok": False, "error": f"git commit failed: {commit_proc.stderr.strip()}", "verification": ver_result}
        sha_proc = _git(wt, "rev-parse", "HEAD")
        created_commit = sha_proc.stdout.strip() if sha_proc.returncode == 0 else ""

    # 3. Collect genuinely unintegrated commits ahead of target_branch in chronological order
    rev_proc = _git(
        wt,
        "rev-list",
        "--reverse",
        "--cherry-pick",
        "--right-only",
        "--no-merges",
        f"{branch}...HEAD",
    )
    commits_to_pick = [line.strip() for line in rev_proc.stdout.splitlines() if line.strip()] if rev_proc.returncode == 0 else []
    if not commits_to_pick:
        return {"ok": False, "error": "no commits found ahead of target branch after staging", "verification": ver_result}

    # 4. Ensure project_root tracked tree is clean and on target_branch before cherry-picking
    #    (untracked runtime dirs like .codex/, artifacts/, docs/intake/ must not block cherry-pick).
    cur_branch_proc = _git(proj_path, "rev-parse", "--abbrev-ref", "HEAD")
    cur_branch = cur_branch_proc.stdout.strip() if cur_branch_proc.returncode == 0 else ""
    if cur_branch != branch:
        return {
            "ok": False,
            "reason": "target_branch_not_checked_out",
            "error": f"project_root is on {cur_branch!r}, expected target branch {branch!r}",
            "commits_ready": commits_to_pick,
            "verification": ver_result,
        }
    root_status = _git(proj_path, "status", "--porcelain", "--untracked-files=no")
    root_dirty = _parse_porcelain_files(root_status.stdout) if root_status.returncode == 0 else []
    if root_dirty:
        return {
            "ok": False,
            "reason": "project_root_dirty",
            "error": f"project_root has uncommitted changes ({', '.join(root_dirty[:5])}); clean before re-integrating",
            "commits_ready": commits_to_pick,
            "verification": ver_result,
        }

    pick_proc = _git(proj_path, "cherry-pick", *commits_to_pick)
    if pick_proc.returncode != 0:
        _git(proj_path, "cherry-pick", "--abort")
        return {
            "ok": False,
            "reason": "cherry_pick_conflict",
            "error": f"cherry-pick conflict on {branch}: {(pick_proc.stderr or pick_proc.stdout).strip()}",
            "commits_ready": commits_to_pick,
            "verification": ver_result,
        }

    integrated_head = _git(proj_path, "rev-parse", "HEAD").stdout.strip()
    try:
        event_log_from_project(state_path, config=config).append(ZfEvent(
            type="task.worktree.reintegrated",
            actor=actor,
            task_id=task_id,
            payload={
                "task_id": task_id,
                "worktree_path": str(wt),
                "target_branch": branch,
                "source_commits": commits_to_pick,
                "created_commit": created_commit,
                "integrated_commit": integrated_head,
                "verification": ver_result,
            },
        ))
    except Exception:
        pass

    return {
        "ok": True,
        "task_id": task_id,
        "worktree_path": str(wt),
        "target_branch": branch,
        "source_commits": commits_to_pick,
        "created_commit": created_commit,
        "integrated_commit": integrated_head,
        "verification": ver_result,
    }


__all__ = [
    "inspect_task_worktree_followup",
    "reverify_and_reintegrate_task_worktree",
]
