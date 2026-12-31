"""Provision gitignored runtime env (venv, node_modules) into git worktrees.

Git worktrees share `.git` but not working-tree files; gitignored build
artifacts (`.venv`, `node_modules`) present in the main checkout are absent in
fresh worktrees. Gate/verify commands that need them (run_tests.sh, tsc, npm)
then fail with "no virtualenv found" / "tsc not found" — not a worker defect,
just an unprovisioned environment.

Symlinking each declared non-Python env path from the source root into the
worktree lets those commands run natively. For Python `.venv` with
`bootstrap_uv_dev=True`, Zaofu prefers a worktree-local `uv sync --extra dev`
so editable installs point at the worker's current `src/` tree. The targets
are gitignored, so they never show up in `git status`/`diff` and cannot pollute
a commit. A declared path that cannot be provisioned is skipped — that surfaces
later as a normal gate failure, not a crash here.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import threading
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from zf.core.security.redaction import redact_text
from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import lock_path_for, locked_path
from zf.runtime.environment_preparation import declared_setup_identity, environment_preparation_dir
from zf.runtime.environment_usage import (
    EnvironmentInUse, EnvironmentResourceBusy, environment_in_use, environment_mutation,
)
from zf.runtime.environment_resources import register_environment_resources
from zf.runtime.environment_readiness import (
    setup_environment_matches, invalidate_setup_environment, record_setup_environment,
)
from zf.runtime.required_environment import RequiredEnvironmentError, python_bootstrap_error
from zf.runtime.setup_execution import (
    MiddleTruncationLog,
    build_setup_env,
    copy_worktree_path,
    evaluate_setup_trust,
    run_process_group_command,
)


Runner = Callable[..., subprocess.CompletedProcess[str]]

# project.scripts.setup 的幂等标记(内容 = 脚本 sha256)。worktree 本地、
# 未跟踪;脚本变更即 digest 不匹配 → 重跑。
SETUP_MARKER = ".zf-setup.done"

_SETUP_INPUT_NAMES = {
    ".node-version",
    ".python-version",
    ".tool-versions",
    "Cargo.lock",
    "Cargo.toml",
    "Gemfile",
    "Gemfile.lock",
    "bun.lock",
    "bun.lockb",
    "composer.json",
    "composer.lock",
    "go.mod",
    "go.sum",
    "package-lock.json",
    "package.json",
    "pdm.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "pyproject.toml",
    "requirements-dev.txt",
    "requirements.txt",
    "uv.lock",
    "yarn.lock",
}

_SETUP_SCAN_EXCLUDES = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    ".zf",
    "build",
    "dist",
    "node_modules",
}


@dataclass(frozen=True)
class ProjectSetupResult:
    ran: bool
    ok: bool
    exit_code: int | None = None
    detail: str = ""
    waiting_for_resources: bool = False
    truncated: bool = False
    timed_out: bool = False
    cancelled: bool = False
    enospc: bool = False
    approval_required: bool = False
    steps: tuple[dict[str, object], ...] = field(default_factory=tuple)
    diagnostics: dict = field(default_factory=dict)


def _setup_digest(worktree: Path, script: str, setup_inputs: list[str] | None = None) -> str:
    """Bind setup readiness to the script and tracked dependency surfaces.

    A newly scaffolded project can add its package manifests after role
    worktrees were minted. Script-only markers would keep the earlier no-op
    result forever, leaving later verifier checkouts without dependencies.
    """
    digest = hashlib.sha256()
    digest.update(script.encode("utf-8"))
    if setup_inputs:
        digest.update(declared_setup_identity(worktree, setup_inputs).encode())
    inputs: list[Path] = []
    try:
        for root, dirs, files in os.walk(worktree):
            dirs[:] = [name for name in dirs if name not in _SETUP_SCAN_EXCLUDES]
            root_path = Path(root)
            inputs.extend(root_path / name for name in files if name in _SETUP_INPUT_NAMES)
    except OSError:
        inputs = []
    for path in sorted(inputs, key=lambda item: item.relative_to(worktree).as_posix()):
        relative = path.relative_to(worktree).as_posix()
        digest.update(b"\0path\0")
        digest.update(relative.encode("utf-8"))
        try:
            digest.update(b"\0body\0")
            digest.update(path.read_bytes())
        except OSError:
            digest.update(b"\0unreadable\0")
    return digest.hexdigest()


def run_project_setup(
    worktree: Path,
    script: str,
    *,
    marker_dir: Path | None = None,
    timeout_s: int = 600,
    runner: Runner | None = None,
    force: bool = False,
    setup_inputs: list[str] | None = None,
    required_paths: list[str] | None = None,
    setup_scope: str = "workspace",
    project_root: Path | None = None,
    state_dir: Path | None = None,
    workspace_kind: str = "workspace",
    target_ref: str = "",
    setup_steps: list[str] | None = None,
    cancel_event: threading.Event | None = None,
    on_progress: Callable[[dict[str, object]], None] | None = None,
    untrusted_source: bool = False,
    trust_policy: str = "trust",
    local_setup_script: str = "",
) -> ProjectSetupResult:
    """Execute the project-declared setup script inside a fresh worktree.

    项目在 `project.scripts.setup` 声明如何把 checkout 变成可运行状态
    (pnpm install / uv sync ...),宿主在 worktree 铸造时执行。与
    `_bootstrap_uv_dev_env`(无声明时的 Python fallback)不同,声明了
    setup 即为项目合约,失败必须上浮给调用方 fail-closed,不能静默降级。
    """
    raw_steps = [s.strip() for s in (setup_steps or []) if str(s or "").strip()]
    script = (script or "").strip() or "\n".join(raw_steps)
    trust = evaluate_setup_trust(
        state_dir,
        script,
        untrusted_source=untrusted_source,
        policy=trust_policy,
        local_setup_script=local_setup_script,
    )
    if not trust.allowed:
        return ProjectSetupResult(
            ran=False,
            ok=False,
            detail=trust.reason,
            approval_required=True,
        )
    if trust.used_local_override:
        script = trust.effective_script
        raw_steps = [script] if script else []
    elif not raw_steps and script:
        raw_steps = [script]

    if setup_scope not in {"workspace", "shared_resources"}:
        raise ValueError('invalid setup_scope')
    if setup_scope == 'shared_resources' and not (script and setup_inputs and required_paths):
        raise ValueError('shared setup requires script, setup_inputs and required_paths')
    try:
        register_environment_resources(worktree, required_paths or [])
    except EnvironmentResourceBusy as exc:
        return ProjectSetupResult(ran=False, ok=False, detail=str(exc), waiting_for_resources=True,
                                  diagnostics=exc.diagnostics)
    except (OSError, ValueError) as exc:
        return ProjectSetupResult(ran=False, ok=False, detail=f'environment declaration unavailable: {exc}')
    if not script:
        return ProjectSetupResult(ran=False, ok=True, detail="no setup declared")
    marker = (marker_dir or worktree) / SETUP_MARKER
    try:
        if not force:
            # Read-only reuse may coexist with workers; mutation still needs
            # the exclusive lock and rechecks inputs after acquiring it.
            with environment_in_use(worktree):
                from zf.runtime.shared_environment_setup import shared_setup_matches
                try:
                    digest = _setup_digest(worktree, script, setup_inputs)
                except (OSError, ValueError):
                    digest = ""  # Recheck/invalidate under the mutation lock below.
                if digest and setup_scope == 'shared_resources' and shared_setup_matches(
                        worktree, digest):
                    record_setup_environment(worktree, marker)
                    atomic_write_text(marker, digest + '\n')
                    return ProjectSetupResult(ran=False, ok=True, detail='shared setup receipt matches')
                try:
                    if (digest and setup_scope == "workspace"
                            and marker.read_text(encoding="utf-8").strip() == digest
                            and setup_environment_matches(worktree, marker)):
                        return ProjectSetupResult(ran=False, ok=True, detail="setup marker matches")
                except (OSError, ValueError):
                    pass
        with environment_mutation(worktree):
            with ExitStack() as locks:
                try:
                    locks.enter_context(locked_path(marker, timeout_seconds=0))
                except TimeoutError:
                    return ProjectSetupResult(
                        ran=False, ok=False, detail="setup already in progress; retry after holders exit",
                        waiting_for_resources=True,
                        diagnostics={"resource_paths": [str(worktree)], "holder_pids": [],
                                     "holder_reasons": [], "lock_path": str(lock_path_for(marker))},
                    )
                result = _run_locked_setup(
                    worktree,
                    script,
                    marker,
                    timeout_s,
                    runner,
                    force,
                    setup_inputs,
                    project_root=project_root,
                    state_dir=state_dir,
                    workspace_kind=workspace_kind,
                    target_ref=target_ref,
                    steps=raw_steps,
                    cancel_event=cancel_event,
                    on_progress=on_progress,
                )
                if result.ok and setup_scope == 'shared_resources':
                    from zf.runtime.shared_environment_setup import record_shared_setup
                    record_shared_setup(worktree, _setup_digest(worktree, script, setup_inputs))
                return result
    except (EnvironmentResourceBusy, EnvironmentInUse) as exc:
        return ProjectSetupResult(
            ran=False, ok=False, detail="environment in use or setup already in progress; retry after holders exit",
            waiting_for_resources=True, diagnostics=exc.diagnostics,
        )
    except (OSError, ValueError) as exc:
        return ProjectSetupResult(ran=False, ok=False, detail=f"setup readiness unavailable: {exc}")


def _run_locked_setup(
    worktree: Path, script: str, marker: Path, timeout_s: int,
    runner: Runner | None, force: bool, setup_inputs: list[str] | None,
    *,
    project_root: Path | None = None,
    state_dir: Path | None = None,
    workspace_kind: str = "workspace",
    target_ref: str = "",
    steps: list[str] | None = None,
    cancel_event: threading.Event | None = None,
    on_progress: Callable[[dict[str, object]], None] | None = None,
) -> ProjectSetupResult:
    try:
        digest = _setup_digest(worktree, script, setup_inputs)
    except (ValueError, OSError) as exc:
        marker.unlink(missing_ok=True)
        return ProjectSetupResult(ran=False, ok=False, detail=str(exc))
    try:
        if (
            not force
            and marker.exists()
            and marker.read_text(encoding="utf-8").strip() == digest
            and setup_environment_matches(worktree, marker)
        ):
            return ProjectSetupResult(ran=False, ok=True, detail="setup marker matches")
    except OSError:
        pass
    # An interrupted rebuild must not leave a previous readiness claim usable.
    try:
        marker.unlink(missing_ok=True)
        invalidate_setup_environment(worktree, marker)
    except OSError as exc:
        return ProjectSetupResult(ran=False, ok=False, detail=f"cannot invalidate setup readiness: {exc}")

    env = build_setup_env(
        project_root=project_root or worktree,
        worktree=worktree,
        state_dir=state_dir,
        workspace_kind=workspace_kind,
        target_ref=target_ref,
    )
    ordered_steps = [s for s in (steps or [script]) if s.strip()]
    step_records: list[dict[str, object]] = []

    for idx, step_cmd in enumerate(ordered_steps, start=1):
        if on_progress is not None:
            try:
                on_progress({
                    "stage": "setup_step_started",
                    "step_index": idx,
                    "step_total": len(ordered_steps),
                    "command": step_cmd,
                })
            except Exception:
                pass
        if runner is not None:
            try:
                result = runner(
                    ["bash", "-c", step_cmd],
                    cwd=str(worktree),
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    check=False,
                )
            except (FileNotFoundError, OSError, subprocess.TimeoutExpired) as exc:
                return ProjectSetupResult(
                    ran=True,
                    ok=False,
                    detail=f"setup did not run: {exc}",
                    timed_out=isinstance(exc, subprocess.TimeoutExpired),
                    steps=tuple(step_records),
                )
            log = MiddleTruncationLog()
            log.append((result.stdout or "") + (result.stderr or ""))
            rendered = log.render()
            step_records.append({
                "index": idx,
                "command": step_cmd,
                "exit_code": result.returncode,
                "ok": result.returncode == 0,
            })
            if result.returncode != 0:
                return ProjectSetupResult(
                    ran=True,
                    ok=False,
                    exit_code=result.returncode,
                    detail=rendered,
                    truncated=log.truncated,
                    steps=tuple(step_records),
                )
        else:
            try:
                cmd_res = run_process_group_command(
                    ["bash", "-c", step_cmd],
                    cwd=worktree,
                    env=env,
                    timeout_s=float(timeout_s),
                    cancel_event=cancel_event,
                )
            except (TimeoutError, subprocess.TimeoutExpired):
                return ProjectSetupResult(
                    ran=True, ok=False, detail=f"setup step {idx} timed out", timed_out=True,
                    steps=tuple(step_records),
                )
            step_records.append({
                "index": idx,
                "command": step_cmd,
                "exit_code": cmd_res.exit_code,
                "duration_ms": cmd_res.duration_ms,
                "ok": cmd_res.ok,
                "timed_out": cmd_res.timed_out,
                "cancelled": cmd_res.cancelled,
            })
            if on_progress is not None:
                try:
                    on_progress({
                        "stage": "setup_step_completed",
                        "step_index": idx,
                        "step_total": len(ordered_steps),
                        "exit_code": cmd_res.exit_code,
                        "duration_ms": cmd_res.duration_ms,
                        "ok": cmd_res.ok,
                    })
                except Exception:
                    pass
            if not cmd_res.ok:
                return ProjectSetupResult(
                    ran=True,
                    ok=False,
                    exit_code=cmd_res.exit_code,
                    detail=cmd_res.output,
                    truncated=cmd_res.truncated,
                    timed_out=cmd_res.timed_out,
                    cancelled=cmd_res.cancelled,
                    enospc=cmd_res.enospc,
                    steps=tuple(step_records),
                )
    try:
        current_digest = _setup_digest(worktree, script, setup_inputs)
    except (ValueError, OSError) as exc:
        return ProjectSetupResult(ran=True, ok=False, exit_code=0, detail=str(exc), steps=tuple(step_records))
    if current_digest != digest:
        return ProjectSetupResult(
            ran=True,
            ok=False,
            exit_code=0,
            detail="setup inputs changed during preparation; readiness not published",
            steps=tuple(step_records),
        )
    try:
        record_setup_environment(worktree, marker)
        atomic_write_text(marker, digest + "\n")
    except OSError as exc:
        return ProjectSetupResult(
            ran=True,
            ok=False,
            exit_code=0,
            detail=f"setup readiness could not be persisted: {exc}",
            steps=tuple(step_records),
        )
    return ProjectSetupResult(ran=True, ok=True, exit_code=0, steps=tuple(step_records))


def _linked_dependencies(
    worktree: Path, source_root: Path, paths: list[str], copy_paths: list[str],
) -> dict[str, tuple[Path, int, int]]:
    """Identify existing, unchanged links that provisioning only reads."""
    linked = {}
    root = worktree.resolve()
    for name in dict.fromkeys([*paths, *copy_paths]):
        target = worktree / name
        if not target.parent.resolve().is_relative_to(root):
            raise RequiredEnvironmentError(
                f"environment destination parent escapes the workspace: {name}", resource_path=name,
            )
        if name in copy_paths or Path(name).parts[0] == ".venv":
            continue
        if not target.is_symlink():
            continue
        source = source_root / name
        if not source.is_dir():
            continue
        resolved = source.resolve()
        if (target.parent.resolve() != root / Path(name).parent
                or target.resolve() != resolved):
            raise RequiredEnvironmentError(
                f"environment link differs from the configured source: {name}; check the workspace",
                resource_path=name,
            )
        identity = resolved.stat()
        linked[name] = (resolved, identity.st_dev, identity.st_ino)
    return linked


def provision_worktree_env(
    worktree: Path,
    source_root: Path,
    paths: list[str],
    *,
    bootstrap_uv_dev: bool = False,
    runner: Runner | None = None,
    copy_paths: list[str] | None = None,
    copy_max_bytes: int = 512 * 1024 * 1024,
    python_extras: list[str] | None = None,
    state_dir: Path | None = None,
    workspace_kind: str = "workspace",
    target_ref: str = "",
    cancel_event: threading.Event | None = None,
) -> list[str]:
    """Symlink declared paths, CoW-copy mutable paths, and bootstrap local Python .venv."""
    all_paths = list(dict.fromkeys([*(paths or []), *(copy_paths or [])]))
    if not all_paths:
        return []
    register_environment_resources(worktree, all_paths)
    if source_root.exists():
        register_environment_resources(source_root, all_paths)
    # Use the same logical names as the resource manifest while preserving declaration order.
    paths = list(dict.fromkeys(str(Path(name)) for name in paths or []))
    copy_paths = list(dict.fromkeys(str(Path(name)) for name in copy_paths or []))
    linked = _linked_dependencies(worktree, source_root, paths, copy_paths)

    def validate_links() -> None:
        current = _linked_dependencies(worktree, source_root, paths, copy_paths)
        if current != linked:
            changed = next(key for key in linked.keys() | current.keys() if linked.get(key) != current.get(key))
            raise RequiredEnvironmentError(
                f"environment link changed during preparation: {changed}; retry from the current source",
                resource_path=changed,
            )

    try:
        with environment_mutation(worktree, read_only_paths=list(linked)):
            validate_links()
            return _provision_locked(
                worktree,
                source_root,
                paths,
                bootstrap_uv_dev=bootstrap_uv_dev,
                runner=runner,
                validate_links=validate_links,
                copy_paths=copy_paths,
                copy_max_bytes=copy_max_bytes,
                python_extras=python_extras,
                state_dir=state_dir,
                workspace_kind=workspace_kind,
                target_ref=target_ref,
                cancel_event=cancel_event,
            )
    except EnvironmentResourceBusy as busy:
        # A worker may hold the environment while another role reuses it.
        # Prove that no mutation is needed; unknown readiness still waits.
        try:
            with environment_in_use(worktree):
                validate_links()
                reused = _reuse_provisioned_env(
                    worktree,
                    source_root,
                    paths,
                    bootstrap_uv_dev,
                    copy_paths=copy_paths,
                    python_extras=python_extras,
                )
        except EnvironmentInUse:
            raise busy
        if reused is not None:
            return reused
        raise


def _uv_bootstrap_digest_key(python_extras: list[str] | None) -> str:
    extras = [e.strip() for e in (python_extras if python_extras is not None else ["dev"]) if e.strip()]
    if extras == ["dev"]:
        return "uv sync --extra dev; fallback uv sync"
    return "uv sync " + " ".join(f"--extra {e}" for e in extras) + "; fallback uv sync"


def _reuse_provisioned_env(
    worktree: Path,
    source_root: Path,
    paths: list[str],
    bootstrap_uv_dev: bool,
    *,
    copy_paths: list[str] | None = None,
    python_extras: list[str] | None = None,
) -> list[str] | None:
    reused: list[str] = []
    for relative in [*paths, *(copy_paths or [])]:
        if relative == ".venv" and bootstrap_uv_dev and (worktree / "pyproject.toml").exists():
            failure = python_bootstrap_error(worktree, python_extras)
            if failure:
                if failure.failure_class == "environment_install_failed":
                    raise failure
                return None
            reused.append(relative)
        elif (source_root / relative).exists():
            target = worktree / relative
            if not target.exists():
                return None
    return reused


def _provision_locked(
    worktree: Path,
    source_root: Path,
    paths: list[str],
    *,
    validate_links: Callable[[], None],
    bootstrap_uv_dev: bool,
    runner: Runner | None,
    copy_paths: list[str] | None = None,
    copy_max_bytes: int = 512 * 1024 * 1024,
    python_extras: list[str] | None = None,
    state_dir: Path | None = None,
    workspace_kind: str = "workspace",
    target_ref: str = "",
    cancel_event: threading.Event | None = None,
) -> list[str]:
    bootstrapped: set[str] = set()
    local_python_required = bootstrap_uv_dev and (worktree / "pyproject.toml").exists()
    if bootstrap_uv_dev and ".venv" in paths:
        if _bootstrap_uv_dev_env(
            worktree,
            runner=runner,
            python_extras=python_extras,
            workspace_root=source_root,
            state_dir=state_dir,
            workspace_kind=workspace_kind,
            target_ref=target_ref,
            cancel_event=cancel_event,
        ):
            bootstrapped.add(".venv")
        validate_links()  # The installer can change the destination of subsequent writes.

    provisioned: list[str] = []
    excluded_paths: list[str] = []
    copied: set[str] = set()
    symlink_fallback = set(paths)
    for rel in (copy_paths or []):
        src = source_root / rel
        dst = worktree / rel
        if rel == ".venv" and local_python_required:
            continue
        try:
            did_copy = copy_worktree_path(src, dst, max_bytes=copy_max_bytes)
        except RuntimeError:
            if rel in symlink_fallback:
                continue
            raise
        if did_copy:
            provisioned.append(rel)
            excluded_paths.append(rel)
            copied.add(rel)

    for rel in paths:
        if rel in copied:
            continue
        src = source_root / rel
        dst = worktree / rel
        if rel in bootstrapped:
            provisioned.append(rel)
            excluded_paths.append(rel)
            continue
        if rel == ".venv" and local_python_required:
            continue  # A failed local bootstrap must not inherit another checkout's editable install.
        if not src.exists():
            continue
        if dst.exists() or dst.is_symlink():
            if dst.is_symlink():
                excluded_paths.append(rel)
            continue
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.symlink_to(src.resolve(), target_is_directory=src.is_dir())
        except OSError:
            continue
        provisioned.append(rel)
        excluded_paths.append(rel)
    if excluded_paths:
        _ensure_worktree_git_excludes(worktree, excluded_paths)
    return provisioned


def _discover_egg_info_rel_paths(project_root: Path) -> set[str]:
    """Find top-level and src-level *.egg-info directories in a checkout."""
    found: set[str] = set()
    for base in (project_root, project_root / "src"):
        if not base.is_dir():
            continue
        try:
            for entry in base.iterdir():
                if entry.name.endswith(".egg-info") and entry.is_dir():
                    found.add(entry.relative_to(project_root).as_posix())
        except OSError:
            continue
    return found


def _ensure_worktree_git_excludes(worktree: Path, rel_paths: list[str]) -> None:
    """Add untracked provisioned paths to git info/exclude without trailing slash.

    In git, ``node_modules/`` in ``.gitignore`` ignores only real directories, not
    symlinks created by ``provision_worktree_env``. Writing ``/web/node_modules``
    to ``info/exclude`` keeps linked worktrees clean for ``git status --porcelain``
    without touching any tracked file or ``.gitignore``.
    """
    normalized = [
        str(item or "").strip().strip("/")
        for item in rel_paths
        if str(item or "").strip().strip("/")
    ]
    if not normalized:
        return
    try:
        res = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "--git-path", "info/exclude"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return
    if res.returncode != 0:
        return
    raw_exclude = (res.stdout or "").strip()
    if not raw_exclude:
        return
    exclude_path = Path(raw_exclude)
    if not exclude_path.is_absolute():
        exclude_path = (worktree / exclude_path).resolve()
    untracked: list[str] = []
    for rel in dict.fromkeys(normalized):
        try:
            tracked = subprocess.run(
                ["git", "-C", str(worktree), "ls-files", "--error-unmatch", "--", rel],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if tracked.returncode == 0:
                continue
        except (OSError, subprocess.SubprocessError):
            continue
        untracked.append(rel)
    if not untracked:
        return
    try:
        exclude_path.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
        existing_lines = {line.strip() for line in existing.splitlines() if line.strip()}
        to_add = [
            f"/{rel}"
            for rel in untracked
            if f"/{rel}" not in existing_lines and rel not in existing_lines
        ]
        if to_add:
            prefix = "" if (not existing or existing.endswith("\n")) else "\n"
            with exclude_path.open("a", encoding="utf-8") as fh:
                fh.write(prefix + "\n".join(to_add) + "\n")
    except OSError:
        return


def _record_bootstrap_failure(
    receipt: Path, digest: str, *, detail: str, exit_code: int | None = None,
    cancelled: bool = False, invalid_target: bool = False,
) -> None:
    unready = invalid_target or cancelled or exit_code == 0
    failure = "environment_not_ready" if unready else "environment_install_failed"
    body = {
        "status": "failed", "digest": digest, "failure_class": failure,
        "resource_path": ".venv", "step": "uv sync", "exit_code": exit_code,
        "cancelled": cancelled, "detail": redact_text(re.sub(r"(?i)https?://[^\s]+", "[URL]", detail)),
    }
    atomic_write_text(receipt, json.dumps(body) + "\n")
    logging.getLogger(__name__).warning(
        "%s: uv sync for .venv (exit %s); inspect %s and retry setup", failure, exit_code, receipt,
    )


def _bootstrap_uv_dev_env(
    project_root: Path,
    *,
    runner: Runner | None = None,
    python_extras: list[str] | None = None,
    workspace_root: Path | None = None,
    state_dir: Path | None = None,
    workspace_kind: str = "workspace",
    target_ref: str = "",
    cancel_event: threading.Event | None = None,
) -> bool:
    """Best-effort worktree-local bootstrap for verification.

    Product-standard E2E uses fresh `/tmp` worktrees where `.venv` is absent
    before the first worker runs. When `.venv` is explicitly listed in
    `runtime.workdirs.provision_paths`, create a worktree-local env so editable
    installs point at that worktree, including newly added `src/` modules.
    Failure diagnostics are persisted in uv-bootstrap.json for inspection.
    """
    if not (project_root / "pyproject.toml").exists():
        return False
    receipt = environment_preparation_dir(project_root) / "uv-bootstrap.json"
    digest_key = _uv_bootstrap_digest_key(python_extras)
    digest = _setup_digest(project_root, digest_key)

    def redirected() -> bool:
        return (project_root / ".venv").is_symlink() or (project_root / "uv.lock").is_symlink()

    if redirected():
        return False  # Never modify dependencies or a lockfile outside the checkout.
    previous = {}
    if receipt.exists():
        try:
            previous = json.loads(receipt.read_text())
        except (OSError, ValueError):
            return False  # Unknown preparation evidence never becomes ready by existence.
        if not isinstance(previous, dict):
            return False
    if (project_root / ".venv").exists():
        if (previous.get("status") == "ready" and previous.get("digest") == digest
                and previous.get("environment") and previous["environment"] == _local_venv_identity(project_root)):
            return True
        if previous.get("status") not in ("preparing", "failed") or previous.get("digest") != digest:
            return False  # Preserve externally managed/in-use environments; no implicit rebuild.
    atomic_write_text(receipt, json.dumps({"status": "preparing", "digest": digest}) + "\n")
    extras = [e.strip() for e in (python_extras if python_extras is not None else ["dev"]) if e.strip()]
    attempts: list[list[str]] = []
    if extras:
        cmd = ["uv", "sync"]
        for extra in extras:
            cmd.extend(["--extra", extra])
        attempts.append(cmd)
    attempts.append(["uv", "sync"])

    env = build_setup_env(
        project_root=workspace_root or project_root,
        worktree=project_root,
        state_dir=state_dir,
        workspace_kind=workspace_kind,
        target_ref=target_ref,
    )
    # Ignore outer uv project selectors. Keep the package cache and offline policy.
    for key in ("UV_PROJECT", "UV_DIRECTORY", "UV_WORKING_DIRECTORY"):
        env.pop(key, None)
    env["UV_PROJECT_ENVIRONMENT"] = str(project_root.resolve() / ".venv")
    had_uv_lock = (project_root / "uv.lock").exists()
    pre_egg_infos = _discover_egg_info_rel_paths(project_root)
    last_detail = ""
    last_exit_code: int | None = None
    for argv in attempts:
        if redirected():
            _record_bootstrap_failure(receipt, digest, detail="local install target changed", invalid_target=True)
            return False
        if runner is not None:
            try:
                result = runner(
                    argv,
                    cwd=str(project_root),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=180,
                    check=False,
                )
            except (FileNotFoundError, OSError, subprocess.TimeoutExpired) as exc:
                _record_bootstrap_failure(receipt, digest, detail=str(exc))
                return False
            log = MiddleTruncationLog()
            log.append((result.stdout or "") + (result.stderr or ""))
            ok = result.returncode == 0
            last_exit_code = result.returncode
            last_detail = log.render()
        else:
            try:
                cmd_res = run_process_group_command(
                    argv,
                    cwd=project_root,
                    env=env,
                    timeout_s=180.0,
                    cancel_event=cancel_event,
                )
            except (TimeoutError, subprocess.TimeoutExpired):
                _record_bootstrap_failure(receipt, digest, detail="uv sync timed out")
                return False
            ok = cmd_res.ok
            last_exit_code = cmd_res.exit_code
            last_detail = cmd_res.output
            if cmd_res.cancelled:
                _record_bootstrap_failure(receipt, digest, detail=last_detail, cancelled=True)
                return False
        if redirected():
            _record_bootstrap_failure(receipt, digest, detail="local install target changed", invalid_target=True)
            return False
        if not had_uv_lock:
            transient_lock = project_root / "uv.lock"
            if transient_lock.is_file():
                try:
                    transient_lock.unlink()
                except OSError:
                    pass
        new_egg_infos = sorted(_discover_egg_info_rel_paths(project_root) - pre_egg_infos)
        if new_egg_infos:
            _ensure_worktree_git_excludes(project_root, new_egg_infos)
        environment = _local_venv_identity(project_root)
        if (ok and environment
                and _setup_digest(project_root, digest_key) == digest):
            atomic_write_text(receipt, json.dumps({"status": "ready", "digest": digest,
                "command": argv, "environment": environment}) + "\n")
            return True
    _record_bootstrap_failure(receipt, digest, exit_code=last_exit_code, detail=last_detail)
    return False


def _local_venv_identity(project_root: Path) -> dict[str, object] | None:
    path = project_root / ".venv"
    if path.is_symlink() or not path.is_dir():
        return None
    stat = path.stat()
    return {"path": str(path.resolve()), "device": stat.st_dev, "inode": stat.st_ino}
