"""Shared Provider Home lifecycle, cross-process locks, and project session adoption.

Implements ZF-SPEC-006 (H1-H5, A1, A3, A5, A6, A9) safeguards discovered by the
T10 empirical probes:
1. Cross-process locked + atomic updates for ~/.claude.json trust & session purge
   (prevents the 90% lost-update / 20% corruption race under concurrent spawns).
2. Serialized cold-start SQLite warm-up lock for shared CODEX_HOME (prevents
   the 23/24 concurrent `_sqlx_migrations` crash on a fresh shared home).
3. Dual deployment scope resolution (`legacy_private`, `user_shared`,
   `service_shared`) using direct full-directory sharing without SQLite symlinks.
4. Authorized project-scoped native session discovery and explicit manual-to-task
   adoption with billing boundary tracking.
"""

from __future__ import annotations

import json
import os
import subprocess
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import locked_path
from zf.core.state.role_sessions import RoleSessionRegistry


PROVIDER_HOME_SCOPES = frozenset({"legacy_private", "user_shared", "service_shared"})


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def resolve_claude_config_path(
    *,
    claude_config: Path | None = None,
    claude_config_dir: Path | None = None,
) -> Path:
    if claude_config is not None:
        return Path(claude_config).expanduser()
    if claude_config_dir is not None:
        return Path(claude_config_dir).expanduser() / ".claude.json"
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    if config_dir:
        return Path(config_dir).expanduser() / ".claude.json"
    return Path.home() / ".claude.json"


def ensure_claude_workspace_trusted(
    cwd: Path | None,
    *,
    claude_config: Path | None = None,
    claude_config_dir: Path | None = None,
) -> bool:
    """Safely mark ``cwd`` trusted in ~/.claude.json under a cross-process file lock."""
    if cwd is None:
        return False
    try:
        target = str(Path(cwd).resolve())
    except (OSError, RuntimeError):
        return False
    config_path = resolve_claude_config_path(
        claude_config=claude_config,
        claude_config_dir=claude_config_dir,
    )
    config_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with locked_path(config_path):
            if config_path.exists():
                data = json.loads(config_path.read_text(encoding="utf-8"))
            else:
                data = {}
            if not isinstance(data, dict):
                return False
            projects = data.setdefault("projects", {})
            if not isinstance(projects, dict):
                return False
            entry = projects.get(target)
            if not isinstance(entry, dict):
                entry = {}
            if entry.get("hasTrustDialogAccepted") is True:
                return True
            entry["hasTrustDialogAccepted"] = True
            entry.setdefault("allowedTools", [])
            entry.setdefault("hasClaudeMdExternalIncludesApproved", True)
            entry.setdefault("hasClaudeMdExternalIncludesWarningShown", True)
            projects[target] = entry
            atomic_write_text(
                config_path,
                json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            )
            return True
    except (OSError, json.JSONDecodeError):
        return False


def purge_claude_session_entries_locked(
    session_id: str,
    *,
    claude_config: Path | None = None,
) -> list[str]:
    """Atomically clear stale session ID references from ~/.claude.json under lock."""
    cleared_keys: list[str] = []
    if not session_id:
        return cleared_keys
    config_path = resolve_claude_config_path(claude_config=claude_config)
    if not config_path.exists():
        return cleared_keys
    try:
        with locked_path(config_path):
            if not config_path.exists():
                return cleared_keys
            data = json.loads(config_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return cleared_keys
            projects = data.get("projects")
            if not isinstance(projects, dict):
                return cleared_keys
            for path_key, proj in projects.items():
                if not isinstance(proj, dict):
                    continue
                for field in ("lastSessionId", "lastHintSessionId"):
                    if proj.get(field) == session_id:
                        proj[field] = ""
                        cleared_keys.append(f"{path_key}.{field}")
            if cleared_keys:
                atomic_write_text(
                    config_path,
                    json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                )
    except (OSError, json.JSONDecodeError):
        return []
    return cleared_keys


def provider_home_from_config(config: Any | None) -> tuple[str | None, Path | None, Path | None]:
    """Read (scope, service_codex_home, service_claude_config_dir) from ZfConfig.

    Explicit env `ZF_PROVIDER_HOME_MODE` still takes precedence over zf.yaml so
    operators can override a run temporarily without editing tracked config.
    """
    env_override = os.environ.get("ZF_PROVIDER_HOME_MODE", "").strip().lower()
    runtime = getattr(config, "runtime", None) if config is not None else None
    ph = getattr(runtime, "provider_home", None) if runtime is not None else None
    cfg_mode = str(getattr(ph, "mode", "") or "").strip().lower() if ph is not None else ""
    scope = env_override or cfg_mode or None
    raw_codex = str(getattr(ph, "service_codex_home", "") or "").strip() if ph is not None else ""
    raw_claude = str(getattr(ph, "service_claude_config_dir", "") or "").strip() if ph is not None else ""
    return (
        scope,
        Path(raw_codex).expanduser() if raw_codex else None,
        Path(raw_claude).expanduser() if raw_claude else None,
    )


def codex_project_trust_args(
    config: Any, project_root: Path, state_dir: Path, cwd: Path, codex_home: Path,
) -> list[str]:
    """Bind operator consent to one Codex launch, never to the shared config."""
    grant = os.environ.get("ZF_CODEX_TRUSTED_PROJECT_ROOT")
    if not grant or provider_home_from_config(config)[0] != "user_shared":
        return []
    root = project_root.resolve()
    if grant != str(root) or root == root.parent or not root.is_dir():
        return []
    try:
        if cwd != root:
            from zf.runtime.workdirs import WorkdirManager

            # Readers may reuse the frozen candidate outside the worker pool.
            # Both locations require Git registration in the approved repository.
            if config is None or not (cwd / ".git").is_file():
                return []
            manager = WorkdirManager(state_dir=state_dir, project_root=root, config=config)
            candidate = cwd.name == "worktree" and cwd.parent.parent == state_dir.resolve() / "candidates"
            if not candidate and not cwd.is_relative_to(manager.root.resolve()):
                return []
            registered = subprocess.check_output(
                ["git", "worktree", "list", "--porcelain", "-z"], cwd=root,
                stderr=subprocess.DEVNULL, timeout=5,
            ).split(b"\0")
            if b"worktree " + os.fsencode(cwd) not in registered:
                return []
        path = codex_home / "config.toml"
        if path.exists() or path.is_symlink():
            with path.open("rb") as stream:
                projects = tomllib.load(stream).get("projects", {})
            if not isinstance(projects, dict) or any(str(key) in projects for key in (root, cwd)):
                return []
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return []
    # CLI dotted keys split paths containing dots. Encode the exact root as a
    # quoted TOML inline-table key. Never grant the worker path separately.
    return ["-c", 'projects={' + json.dumps(grant, ensure_ascii=False) + '={trust_level="trusted"}}']


def resolve_claude_home(
    *,
    scope: str | None = None,
    service_claude_config_dir: Path | None = None,
) -> tuple[Path | None, str]:
    """Resolve effective CLAUDE_CONFIG_DIR for single-user or service-shared modes."""
    resolved_scope = effective_provider_home_scope(scope)
    if resolved_scope == "service_shared":
        if service_claude_config_dir is not None:
            return Path(service_claude_config_dir).expanduser().resolve(strict=False), resolved_scope
        env_service = os.environ.get("ZF_SERVICE_CLAUDE_CONFIG_DIR", "").strip()
        if env_service:
            return Path(env_service).expanduser().resolve(strict=False), resolved_scope
        return (Path.home() / ".claude").resolve(strict=False), resolved_scope
    if resolved_scope == "user_shared":
        env_dir = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
        if env_dir:
            return Path(env_dir).expanduser().resolve(strict=False), resolved_scope
        return (Path.home() / ".claude").resolve(strict=False), resolved_scope
    return None, "legacy_private"


def effective_provider_home_scope(explicit_scope: str | None = None) -> str:
    raw = str(
        explicit_scope
        or os.environ.get("ZF_PROVIDER_HOME_MODE", "")
        or "legacy_private"
    ).strip().lower()
    if raw not in PROVIDER_HOME_SCOPES:
        return "legacy_private"
    return raw


def resolve_codex_home(
    *,
    state_dir: Path,
    role_instance_id: str,
    scope: str | None = None,
    service_codex_home: Path | None = None,
) -> tuple[Path, str]:
    """Resolve effective CODEX_HOME path and scope without SQLite symlinks."""
    resolved_scope = effective_provider_home_scope(scope)
    if resolved_scope == "user_shared":
        env_home = os.environ.get("CODEX_HOME", "").strip()
        target = Path(env_home).expanduser() if env_home else (Path.home() / ".codex")
        return target.resolve(strict=False), resolved_scope
    if resolved_scope == "service_shared":
        if service_codex_home is not None:
            return Path(service_codex_home).expanduser().resolve(strict=False), resolved_scope
        env_service = os.environ.get("ZF_SERVICE_CODEX_HOME", "").strip()
        if env_service:
            return Path(env_service).expanduser().resolve(strict=False), resolved_scope
        return (Path.home() / ".codex").resolve(strict=False), resolved_scope
    return (Path(state_dir) / "workdirs" / role_instance_id / "codex-home"), "legacy_private"


def _codex_sqlite_ready(codex_home: Path) -> bool:
    if not codex_home.is_dir():
        return False
    return any(codex_home.glob("state_*.sqlite"))


def _default_codex_bootstrap(codex_home: Path) -> bool:
    """Initialize Codex SQLite runtime via one serialized `codex app-server` handshake."""
    env = os.environ.copy()
    env["CODEX_HOME"] = str(codex_home)
    init_req = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "clientInfo": {"name": "zaofu-home-warmup", "version": "0.1.0"},
            "capabilities": {"experimentalApi": True},
        },
    })
    inited = json.dumps({"jsonrpc": "2.0", "method": "initialized"})
    try:
        proc = subprocess.run(
            ["codex", "app-server", "--listen", "stdio://"],
            input=f"{init_req}\n{inited}\n",
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 or _codex_sqlite_ready(codex_home)


def ensure_shared_codex_home_warm(
    codex_home: Path,
    *,
    initializer: Callable[[Path], bool] | None = None,
) -> dict[str, Any]:
    """Serialize cold-start Codex SQLite bootstrap so concurrent lanes do not race."""
    target = Path(codex_home).expanduser().resolve(strict=False)
    target.mkdir(parents=True, exist_ok=True)
    if _codex_sqlite_ready(target):
        return {"codex_home": str(target), "warmed": False, "already_ready": True, "ok": True}
    lock_file = target / ".zf-codex-home-init.lock"
    with locked_path(lock_file):
        if _codex_sqlite_ready(target):
            return {"codex_home": str(target), "warmed": False, "already_ready": True, "ok": True}
        fn = initializer or _default_codex_bootstrap
        ok = bool(fn(target))
        return {"codex_home": str(target), "warmed": True, "already_ready": False, "ok": ok}


def _cwd_belongs_to_project(
    cwd_text: str,
    *,
    project_root: Path,
    workdirs_root: Path | None,
) -> bool:
    raw = str(cwd_text or "").strip()
    if not raw:
        return False
    try:
        resolved = Path(raw).expanduser().resolve(strict=False)
    except OSError:
        return False
    roots = [project_root.resolve(strict=False)]
    if workdirs_root is not None:
        roots.append(workdirs_root.resolve(strict=False))
    return any(resolved == base or resolved.is_relative_to(base) for base in roots)


def _read_codex_rollout_meta(rollout: Path) -> dict[str, str] | None:
    try:
        with rollout.open("r", encoding="utf-8", errors="replace") as handle:
            for _ in range(16):
                line = handle.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    continue
                if obj.get("type") == "session_meta":
                    payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
                    sid = str(payload.get("id") or "").strip()
                    cwd = str(payload.get("cwd") or "").strip()
                    if sid:
                        return {"session_id": sid, "cwd": cwd}
    except (OSError, json.JSONDecodeError):
        return None
    return None


def _read_claude_session_meta(session_file: Path) -> dict[str, str] | None:
    try:
        with session_file.open("r", encoding="utf-8", errors="replace") as handle:
            for _ in range(16):
                line = handle.readline()
                if not line:
                    break
                stripped = line.strip()
                if not stripped:
                    continue
                obj = json.loads(stripped)
                if not isinstance(obj, dict):
                    continue
                sid = str(obj.get("sessionId") or obj.get("session_id") or session_file.stem).strip()
                cwd = str(obj.get("cwd") or "").strip()
                if sid and cwd:
                    return {"session_id": sid, "cwd": cwd}
    except (OSError, json.JSONDecodeError):
        return None
    return None


def discover_project_native_sessions(
    project_root: Path,
    *,
    state_dir: Path,
    codex_home: Path | None = None,
    claude_home: Path | None = None,
    workdirs_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Discover Codex & Claude Code sessions scoped strictly to project_root or its registered workdirs."""
    effective_w = workdirs_root or (Path(state_dir) / "workdirs")
    registry = RoleSessionRegistry(Path(state_dir) / "role_sessions.yaml", project_root)
    bound_by_sid: dict[str, tuple[str, dict[str, Any]]] = {}
    for key, binding in registry._task_stage_bindings.items():
        sid = str(binding.get("provider_session_id") or "").strip()
        if sid:
            bound_by_sid[sid] = (key, dict(binding))

    discovered: list[dict[str, Any]] = []
    resolved_home = codex_home or Path(os.environ.get("CODEX_HOME", "") or (Path.home() / ".codex"))
    sessions_dir = resolved_home.expanduser() / "sessions"
    if sessions_dir.is_dir():
        for rollout in sorted(sessions_dir.rglob("rollout-*.jsonl")):
            meta = _read_codex_rollout_meta(rollout)
            if not meta:
                continue
            if not _cwd_belongs_to_project(
                meta["cwd"],
                project_root=project_root,
                workdirs_root=effective_w,
            ):
                continue
            sid = meta["session_id"]
            bound_entry = bound_by_sid.get(sid)
            discovered.append({
                "provider": "codex",
                "provider_session_id": sid,
                "cwd": meta["cwd"],
                "rollout_path": str(rollout),
                "binding_source": (
                    str(bound_entry[1].get("binding_source") or "kernel_dispatch")
                    if bound_entry is not None
                    else "discoverable_manual"
                ),
                "bound_key": bound_entry[0] if bound_entry is not None else "",
            })

    resolved_claude = claude_home or Path(os.environ.get("CLAUDE_CONFIG_DIR", "") or (Path.home() / ".claude"))
    claude_projects = resolved_claude.expanduser() / "projects"
    if claude_projects.is_dir():
        for session_file in sorted(claude_projects.rglob("*.jsonl")):
            meta = _read_claude_session_meta(session_file)
            if not meta:
                continue
            if not _cwd_belongs_to_project(
                meta["cwd"],
                project_root=project_root,
                workdirs_root=effective_w,
            ):
                continue
            sid = meta["session_id"]
            bound_entry = bound_by_sid.get(sid)
            discovered.append({
                "provider": "claude-code",
                "provider_session_id": sid,
                "cwd": meta["cwd"],
                "rollout_path": str(session_file),
                "binding_source": (
                    str(bound_entry[1].get("binding_source") or "kernel_dispatch")
                    if bound_entry is not None
                    else "discoverable_manual"
                ),
                "bound_key": bound_entry[0] if bound_entry is not None else "",
            })
    return discovered


def adopt_manual_session_for_task(
    *,
    state_dir: Path,
    project_root: Path,
    workflow_run_id: str,
    task_id: str,
    stage: str,
    provider: str,
    provider_session_id: str,
    cwd: str,
    workdirs_root: Path | None = None,
    provider_home_scope: str = "user_shared",
    display_title: str = "",
) -> dict[str, Any]:
    """Explicitly adopt an authorized manual CLI session into task_stage_bindings."""
    effective_w = workdirs_root or (Path(state_dir) / "workdirs")
    if not _cwd_belongs_to_project(cwd, project_root=project_root, workdirs_root=effective_w):
        raise ValueError("session cwd is outside authorized project_root/workdirs_root")
    sid = str(provider_session_id or "").strip()
    if not sid:
        raise ValueError("provider_session_id is required")
    key = f"{workflow_run_id}:{task_id}:{stage}"
    registry = RoleSessionRegistry(Path(state_dir) / "role_sessions.yaml", project_root)
    with registry._locked():
        if registry.path.exists():
            registry._load()
        for existing_key, existing in registry._task_stage_bindings.items():
            if existing_key != key and str(existing.get("provider_session_id") or "") == sid:
                if str(existing.get("write_owner") or "") not in {"", "none"}:
                    raise ValueError(
                        f"session {sid} already has active write_owner under {existing_key}"
                    )
        now = _now_iso()
        record = {
            "provider": str(provider or "codex"),
            "provider_session_id": sid,
            "provider_home_scope": effective_provider_home_scope(provider_home_scope),
            "cwd": str(Path(cwd).expanduser().resolve(strict=False)),
            "binding_source": "manual_adopted",
            "write_owner": "kernel",
            "billing_started_at": now,
            "adopted_at": now,
            "display_title": str(display_title or ""),
            "updated_at": now,
        }
        registry._task_stage_bindings[key] = record
        registry._save()
    return {"binding_key": key, **record}


__all__ = [
    "PROVIDER_HOME_SCOPES",
    "adopt_manual_session_for_task",
    "discover_project_native_sessions",
    "effective_provider_home_scope",
    "ensure_claude_workspace_trusted",
    "ensure_shared_codex_home_warm",
    "provider_home_from_config",
    "purge_claude_session_entries_locked",
    "resolve_claude_config_path",
    "resolve_claude_home",
    "resolve_codex_home",
]
