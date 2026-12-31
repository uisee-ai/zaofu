"""Per-worker launch artifact projection."""

from __future__ import annotations

import json
import os
import re
import subprocess
from importlib import metadata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from zf.core.config.schema import RoleConfig
from zf.core.safety import write_workdir_owner_marker
from zf.core.safety.path_guard import WORKDIR_OWNER_MARKER
from zf.core.state.atomic_io import atomic_write_text


_SENSITIVE_KEY_RE = re.compile(
    r"(api[_-]?key|token|secret|password|passwd|credential|auth|bearer|cookie)",
    re.IGNORECASE,
)
_SENSITIVE_VALUE_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{12,}|xox[baprs]-[A-Za-z0-9-]{10,}|gh[pousr]_[A-Za-z0-9_]{12,})"
)
_ENV_PREFIXES = (
    "ZF_",
    "CODEX_",
    "CLAUDE_",
    "OPENAI_",
    "ANTHROPIC_",
    "GITHUB_",
    "GH_",
    "FEISHU_",
)


def write_launch_artifact(
    *,
    state_dir: Path,
    project_root: Path,
    role: RoleConfig,
    argv: list[str],
    cwd: Path,
    session_id: str | None,
    is_resume: bool,
    transport: object | None = None,
    config: object | None = None,
) -> Path:
    """Write latest + attempt launch artifacts for one worker spawn."""

    workdir_root = None
    project_name = project_root.name
    if config is not None:
        from zf.runtime.workdirs import WorkdirManager

        workdir_root = WorkdirManager(
            state_dir=state_dir,
            project_root=project_root,
            config=config,
        ).root
        project_name = config.project.name
    role_workdir = (workdir_root or state_dir / "workdirs") / role.instance_id
    marker = role_workdir / WORKDIR_OWNER_MARKER
    if not marker.exists():
        existing = (
            {path.name for path in role_workdir.iterdir()}
            if role_workdir.exists()
            else set()
        )
        if not existing - {".claude", ".codex", "codex-home", "runtime"}:
            write_workdir_owner_marker(
                role_workdir,
                project_name=project_name or project_root.name,
                instance_id=role.instance_id,
                project_root=project_root,
                created_by="zf-launch-artifact",
            )
    runtime_dir = role_workdir / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    attempt = _next_attempt(runtime_dir)
    payload = {
        "schema_version": "worker-launch.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "attempt": attempt,
        "role": role.name,
        "instance_id": role.instance_id,
        "backend": role.backend,
        "cwd": str(cwd),
        "project_root": str(project_root),
        "state_dir": str(state_dir),
        "session_id": session_id or "",
        "is_resume": is_resume,
        "skills": list(role.skills),
        "instructions_ref": str(state_dir / "instructions" / f"{role.instance_id}.md"),
        "skills_manifest_ref": str(runtime_dir / "skills-manifest.json"),
        "transport": _transport_summary(transport),
        "argv": [_redact_arg(arg) for arg in argv],
        "env": _env_summary(),
        "harness_source": _harness_source_summary(),
    }
    latest_path = runtime_dir / "launch.json"
    attempt_path = runtime_dir / f"launch-attempt-{attempt}.json"
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    atomic_write_text(attempt_path, text)
    atomic_write_text(latest_path, text)
    return latest_path


def _next_attempt(runtime_dir: Path) -> int:
    attempts = []
    for path in runtime_dir.glob("launch-attempt-*.json"):
        stem = path.stem.rsplit("-", 1)[-1]
        if stem.isdigit():
            attempts.append(int(stem))
    return max(attempts, default=0) + 1


def _harness_source_summary(
    *,
    source_file: Path | None = None,
    cli_command: str | None = None,
) -> dict[str, Any]:
    """Describe the ZaoFu code checkout that produced this worker launch."""

    module_ref = (source_file or Path(__file__)).resolve()
    summary: dict[str, Any] = {
        "kind": "unresolved",
        "module_ref": str(module_ref),
        "cli_command": _redact_arg(
            cli_command if cli_command is not None else os.environ.get("ZF_CLI_CMD", "")
        ),
        "package_version": _package_version(),
        "git_root": "",
        "commit": "",
        "branch": "",
        "dirty": None,
    }
    # Read each launch afresh. HEAD, the branch or local edits can change between spawns.
    identity = _git_output(
        module_ref.parent, "rev-parse", "--show-toplevel", "--revs-only", "HEAD", "--abbrev-ref", "HEAD", "--",
    ).rsplit("\n", 2)
    if len(identity) == 3 and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", identity[1]):
        root, commit, branch = identity
        if branch == "HEAD":  # detached checkout
            branch = ""
    else:
        # An unborn branch has a checkout root and a name, but no commit yet.
        root = _git_output(module_ref.parent, "rev-parse", "--show-toplevel")
        if not root:
            summary["kind"] = "installed"
            return summary
        commit = _git_output(Path(root), "rev-parse", "HEAD")
        branch = _git_output(Path(root), "symbolic-ref", "--short", "-q", "HEAD")
    git_root = Path(root).resolve()
    summary.update({
        "kind": "git_checkout",
        "git_root": str(git_root),
        "commit": commit,
        "branch": branch,
        "dirty": bool(_git_output(git_root, "status", "--porcelain")),
    })
    return summary


def _git_output(cwd: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def _package_version() -> str:
    try:
        return metadata.version("zaofu")
    except metadata.PackageNotFoundError:
        return ""


def _transport_summary(transport: object | None) -> dict[str, str]:
    if transport is None:
        return {}
    summary: dict[str, str] = {"type": type(transport).__name__}
    session_name = getattr(transport, "session_name", "")
    if session_name:
        summary["session_name"] = str(session_name)
    dry_run = getattr(transport, "dry_run", None)
    if dry_run is not None:
        summary["dry_run"] = str(bool(dry_run)).lower()
    return summary


def _env_summary() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for key in sorted(os.environ):
        if not _include_env_key(key):
            continue
        value = os.environ.get(key, "")
        rows.append({
            "key": key,
            "value": _redact_value(key, value),
        })
    return rows


def _include_env_key(key: str) -> bool:
    if key.startswith(_ENV_PREFIXES):
        return True
    return bool(_SENSITIVE_KEY_RE.search(key))


def _redact_arg(arg: str) -> str:
    if "=" in arg:
        key, value = arg.split("=", 1)
        return f"{key}={_redact_value(key, value)}"
    if _SENSITIVE_VALUE_RE.search(arg):
        return _SENSITIVE_VALUE_RE.sub("<redacted>", arg)
    return arg


def _redact_value(key: str, value: Any) -> str:
    text = str(value)
    if _SENSITIVE_KEY_RE.search(key):
        return "<redacted>" if text else ""
    if _SENSITIVE_VALUE_RE.search(text):
        return _SENSITIVE_VALUE_RE.sub("<redacted>", text)
    return text
