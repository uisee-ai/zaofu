"""Targeted cold-restart recovery planner and executor by Task or Role instance.

Combines four proven patterns aligned with Orca, T3 Code, Herdr, and Paseo:
1. Primary recovery anchor is `(workflow_run_id, task_id, stage)` in RoleSessionRegistry
   (falling back to role instance_meta), so a task survives lane reassignment across reboots.
2. Lazy, targeted recovery: revive one specified Task or Role without booting idle lanes.
3. Permission-baseline preservation (Herdr lesson): carry forward original role permission
   and model flags so restored autonomous workers never stall on interactive approval prompts.
4. Auto-degradation with split-column handoff (T3 Code + Paseo lesson): when native history
   is missing or the operator switches providers, rotate to a fresh session carrying a
   persisted handoff packet with physically separated Kernel Facts vs non-authoritative Agent Notes.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from zf.core.config.schema import RoleConfig, ZfConfig
from zf.core.events.factory import event_log_from_project
from zf.core.events.model import ZfEvent
from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.handoff_summary import project_handoff_summary
from zf.runtime.provider_home_shared import (
    effective_provider_home_scope,
    provider_home_from_config,
    resolve_claude_home,
    resolve_codex_home,
)

VALID_RESUME_MODES = frozenset({"auto", "native", "handoff"})


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_slug(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(raw or "").strip()).strip("-")
    return cleaned or "target"


def _find_role_config(
    config: ZfConfig | None,
    *,
    role_instance: str = "",
    stage: str = "",
) -> RoleConfig | None:
    if config is None:
        return None
    roles = list(getattr(config, "roles", ()) or ())
    if role_instance:
        for role in roles:
            if role.instance_id == role_instance:
                return role
        base = role_instance.split("-lane-", 1)[0]
        for role in roles:
            if role.name == base:
                return role
    stage_norm = stage.strip().lower()
    if stage_norm in {"impl", "rework", "dev"}:
        for role in roles:
            if role.role_kind == "writer" or role.name in {"dev", "impl"}:
                return role
    if stage_norm in {"verify", "review", "judge"}:
        for role in roles:
            if role.name == stage_norm or role.role_kind == "reader":
                return role
    return roles[0] if roles else None


def _normalize_provider_name(provider: str) -> str:
    raw = str(provider or "").strip().lower()
    if "claude" in raw:
        return "claude-code"
    if "codex" in raw:
        return "codex"
    if "antigravity" in raw or raw == "agy":
        return "antigravity"
    return raw


def _permission_flags_for(provider: str, role: RoleConfig | None) -> list[str]:
    norm = _normalize_provider_name(provider)
    perm = str(getattr(role, "permission_mode", "bypass") or "bypass").strip().lower()
    model = str(getattr(role, "model", "") or "").strip()
    ps = getattr(role, "provider_session", None)
    sandbox = str(getattr(ps, "sandbox", "") or "").strip() if ps is not None else ""
    constraints = getattr(role, "constraints", None)
    allowed_paths = list(getattr(constraints, "allowed_paths", []) or []) if constraints is not None else []
    allowed_tools = list(getattr(role, "allowed_tools", []) or [])
    flags: list[str] = []
    if norm == "codex":
        if sandbox in {"workspace-write", "read-only"}:
            flags.extend(["--sandbox", sandbox, "--ask-for-approval", "never"])
            if sandbox == "read-only":
                for path in allowed_paths:
                    flags.extend(["--add-dir", path])
        elif perm == "bypass":
            flags.append("--dangerously-bypass-approvals-and-sandbox")
        if model:
            flags.extend(["-m", model])
    elif norm == "claude-code":
        if perm == "bypass":
            flags.append("--dangerously-skip-permissions")
        if sandbox == "read-only":
            disallowed = (
                ["Write", "NotebookEdit"]
                if "Edit" in allowed_tools
                else ["Write", "Edit", "NotebookEdit"]
            )
            flags.extend(["--disallowedTools", *disallowed])
        if model:
            flags.extend(["--model", model])
    elif norm == "antigravity":
        if perm == "bypass":
            flags.append("--dangerously-skip-permissions")
        if model:
            flags.extend(["--model", model])
    return flags


def _build_launch_argv(
    *,
    provider: str,
    mode: str,
    session_id: str,
    permission_flags: list[str],
) -> list[str]:
    norm = _normalize_provider_name(provider)
    if norm == "codex":
        if mode == "native" and session_id:
            return ["codex", "resume", session_id, *permission_flags]
        return ["codex", *permission_flags]
    if norm == "claude-code":
        if mode == "native" and session_id:
            return ["claude", "--resume", session_id, *permission_flags]
        if session_id:
            return ["claude", "--session-id", session_id, *permission_flags]
        return ["claude", *permission_flags]
    if norm == "antigravity":
        if mode == "native" and session_id:
            return ["agy", "--resume", session_id, *permission_flags]
        return ["agy", *permission_flags]
    return []


def _resolve_homes(
    *,
    state_dir: Path,
    config: ZfConfig | None,
    role_instance: str,
) -> tuple[Path, Path]:
    cfg_scope, svc_codex, svc_claude = provider_home_from_config(config)
    scope = effective_provider_home_scope(cfg_scope)
    if scope in {"user_shared", "service_shared"}:
        codex_home, _ = resolve_codex_home(
            state_dir=state_dir,
            role_instance_id=role_instance or "targeted-resume",
            scope=scope,
            service_codex_home=svc_codex,
        )
    else:
        legacy = state_dir / "workdirs" / (role_instance or "dev") / "codex-home"
        codex_home = legacy if legacy.exists() else Path(os.environ.get("CODEX_HOME", "") or (Path.home() / ".codex"))
    claude_home, _ = resolve_claude_home(scope=scope, service_claude_config_dir=svc_claude)
    if claude_home is None:
        claude_home = Path(os.environ.get("CLAUDE_CONFIG_DIR", "") or (Path.home() / ".claude"))
    return codex_home.expanduser(), claude_home.expanduser()


def _native_history_exists(
    *,
    provider: str,
    session_id: str,
    codex_home: Path,
    claude_home: Path,
    rollout_path: str = "",
) -> tuple[bool, str]:
    sid = str(session_id or "").strip()
    if not sid:
        return False, ""
    if rollout_path:
        rp = Path(rollout_path).expanduser()
        if rp.is_file() or rp.is_dir():
            return True, str(rp)
    if provider == "codex":
        sessions_dir = codex_home / "sessions"
        if sessions_dir.is_dir():
            for path in sessions_dir.rglob(f"*{sid}*.jsonl"):
                if path.is_file():
                    return True, str(path)
    elif provider == "claude-code":
        projects_dir = claude_home / "projects"
        if projects_dir.is_dir():
            for path in projects_dir.rglob(f"{sid}.jsonl"):
                if path.is_file():
                    return True, str(path)
    elif provider == "antigravity":
        from zf.runtime.antigravity_session_observer import ANTIGRAVITY_CLI_HOME, ANTIGRAVITY_SUMMARIES_DB
        import sqlite3

        brain_dir = ANTIGRAVITY_CLI_HOME / "brain" / sid
        if brain_dir.is_dir():
            return True, str(brain_dir)
        if ANTIGRAVITY_SUMMARIES_DB.is_file():
            try:
                conn = sqlite3.connect(f"file:{ANTIGRAVITY_SUMMARIES_DB}?mode=ro", uri=True, timeout=2.0)
                try:
                    row = conn.execute(
                        "SELECT 1 FROM conversation_summaries WHERE conversation_id = ? LIMIT 1",
                        (sid,),
                    ).fetchone()
                    if row is not None:
                        return True, str(ANTIGRAVITY_SUMMARIES_DB)
                finally:
                    conn.close()
            except sqlite3.Error:
                pass
    return False, ""


def _binding_stage_priority(stage: str) -> int:
    normalized = str(stage or "").strip().lower()
    if normalized in {"impl", "dev", "execute", "build", "work"}:
        return 3
    if normalized in {"verify", "review", "acceptance_review", "qa", "test"}:
        return 2
    return 1


def _select_task_binding(
    registry: RoleSessionRegistry,
    *,
    task_id: str,
    stage: str = "",
    workflow_run_id: str = "",
) -> tuple[str, dict[str, Any]] | tuple[None, None]:
    matches: list[tuple[int, int, str, str, dict[str, Any]]] = []
    req_stage = str(stage or "").strip().lower()
    for key, binding in registry._task_stage_bindings.items():
        if not isinstance(binding, dict):
            continue
        if str(binding.get("task_id") or "") != task_id:
            continue
        b_stage = str(binding.get("stage") or "").strip().lower()
        if req_stage and b_stage != req_stage:
            continue
        if workflow_run_id and str(binding.get("workflow_run_id") or "") != workflow_run_id:
            continue
        has_sid = 1 if str(binding.get("provider_session_id") or binding.get("session_id") or "").strip() else 0
        stage_rank = 0 if req_stage else _binding_stage_priority(b_stage)
        ts = str(binding.get("updated_at") or "")
        matches.append((has_sid, stage_rank, ts, key, dict(binding)))
    if not matches:
        return None, None
    matches.sort(key=lambda item: (item[0], item[1], item[2], item[3]), reverse=True)
    _, _, _, best_key, best_binding = matches[0]
    return best_key, best_binding


def _infer_task_dispatch_from_runtime(
    state_path: Path,
    *,
    task_id: str,
    stage: str = "",
    config: ZfConfig | None = None,
) -> tuple[str, str, str]:
    """Infer (role_instance, workflow_run_id, stage) from events.jsonl / kanban.json when no explicit binding exists."""
    stage_norm = stage.strip().lower()
    roles_by_id = {r.instance_id: r for r in (getattr(config, "roles", None) or [])}
    events_path = state_path / "events.jsonl"
    candidates: list[tuple[str, str, str]] = []
    if events_path.is_file():
        try:
            for raw in events_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                raw = raw.strip()
                if not raw or task_id not in raw:
                    continue
                ev = json.loads(raw)
                if ev.get("task_id") != task_id or ev.get("type") != "task.dispatched":
                    continue
                payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
                inst = str(payload.get("role_instance") or payload.get("role") or payload.get("assignee") or "").strip()
                run_id = str(payload.get("workflow_run_id") or payload.get("run_id") or ev.get("correlation_id") or "").strip()
                ev_stage = str(payload.get("stage") or "").strip().lower()
                if not ev_stage and inst in roles_by_id:
                    r = roles_by_id[inst]
                    r_stages = [str(s).lower() for s in (getattr(r, "stages", None) or [])]
                    if r.role_kind == "writer" or any(s in {"implement", "impl", "dev"} for s in r_stages):
                        ev_stage = "impl"
                    elif r_stages:
                        ev_stage = r_stages[0]
                if inst:
                    candidates.append((inst, run_id, ev_stage or "impl"))
        except Exception:
            pass

    if candidates:
        if stage_norm:
            stage_aliases = {
                "impl": {"impl", "implement", "dev", "build", "rework"},
                "review": {"review", "reviewer"},
                "test": {"test", "testing", "qa", "verify"},
            }
            accepted = stage_aliases.get(stage_norm, {stage_norm})
            matching = [c for c in candidates if c[2] in accepted]
            if matching:
                return matching[-1]
        # Default: prefer the latest implementation writer dispatch if any, else latest overall
        impl_matches = [c for c in candidates if c[2] in {"impl", "implement", "dev", "build"}]
        return impl_matches[-1] if impl_matches else candidates[-1]

    kanban_path = state_path / "kanban.json"
    if kanban_path.is_file():
        try:
            raw_k = json.loads(kanban_path.read_text(encoding="utf-8"))
            items = raw_k if isinstance(raw_k, list) else (raw_k.get("tasks") if isinstance(raw_k, dict) else [])
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and str(item.get("id") or "") == task_id:
                        assigned = str(item.get("assigned_to") or "").strip()
                        if assigned:
                            return assigned, "", stage_norm or "impl"
        except Exception:
            pass
    return "", "", stage_norm or "impl"


def plan_targeted_resume(
    *,
    state_dir: Path,
    project_root: Path,
    config: ZfConfig | None = None,
    task_id: str = "",
    stage: str = "",
    workflow_run_id: str = "",
    role_instance: str = "",
    mode: str = "auto",
    provider_override: str = "",
    force_takeover: bool = False,
) -> dict[str, Any]:
    """Compute a deterministic cold-restart recovery plan for one Task or Role."""
    req_mode = str(mode or "auto").strip().lower()
    if req_mode not in VALID_RESUME_MODES:
        return {"ok": False, "error": f"invalid resume mode {req_mode!r}; expected auto|native|handoff"}
    if not task_id and not role_instance:
        return {"ok": False, "error": "either task_id or role_instance is required"}

    state_path = Path(state_dir)
    proj_path = Path(project_root).resolve(strict=False)
    registry = RoleSessionRegistry(state_path / "role_sessions.yaml", proj_path)

    binding_key: str | None = None
    binding: dict[str, Any] = {}
    resolved_role_instance = role_instance.strip()
    resolved_stage = stage.strip()
    resolved_run = workflow_run_id.strip()

    if task_id:
        binding_key, found = _select_task_binding(
            registry, task_id=task_id, stage=resolved_stage, workflow_run_id=resolved_run,
        )
        if not found and resolved_stage:
            binding_key, found = _select_task_binding(
                registry, task_id=task_id, stage="", workflow_run_id=resolved_run,
            )
            if found:
                resolved_stage = str(found.get("stage") or resolved_stage)
        if found:
            binding = found
            resolved_role_instance = resolved_role_instance or str(binding.get("bound_role_instance") or binding.get("current_role_instance") or "")
            resolved_stage = resolved_stage or str(binding.get("stage") or "impl")
            resolved_run = resolved_run or str(binding.get("workflow_run_id") or "manual")
        else:
            inferred_role, inferred_run, inferred_stage = _infer_task_dispatch_from_runtime(
                state_path, task_id=task_id, stage=resolved_stage, config=config,
            )
            resolved_role_instance = resolved_role_instance or inferred_role
            resolved_stage = resolved_stage or inferred_stage or "impl"
            resolved_run = resolved_run or inferred_run or "manual"

    role_meta = dict(registry._meta.get(resolved_role_instance, {})) if resolved_role_instance else {}
    role_cfg = _find_role_config(config, role_instance=resolved_role_instance, stage=resolved_stage)
    if not resolved_role_instance and role_cfg is not None:
        resolved_role_instance = role_cfg.instance_id
        role_meta = dict(registry._meta.get(resolved_role_instance, {}))

    # Fail closed if an active human takeover lease holds write ownership
    lease = role_meta.get("takeover_lease") if isinstance(role_meta.get("takeover_lease"), dict) else {}
    write_owner = str(lease.get("write_owner") or "kernel")
    if write_owner != "kernel" and not force_takeover:
        return {
            "ok": False,
            "error": f"role {resolved_role_instance!r} is locked by active takeover lease ({write_owner})",
            "blocked_reason": "active_takeover_lease",
            "write_owner": write_owner,
            "role_instance": resolved_role_instance,
            "task_id": task_id,
        }

    stored_provider = _normalize_provider_name(str(
        binding.get("provider")
        or role_meta.get("backend")
        or (role_cfg.backend if role_cfg is not None else "")
        or "codex"
    ))
    supported_providers = {"codex", "claude-code", "antigravity"}
    target_provider = _normalize_provider_name(provider_override or stored_provider)
    if target_provider not in supported_providers:
        target_provider = stored_provider if stored_provider in supported_providers else "codex"
    provider_switched = bool(provider_override and target_provider != stored_provider)

    stored_sid = str(
        binding.get("provider_session_id")
        or role_meta.get("provider_session_id")
        or (registry.get_native_session_id(resolved_role_instance) if resolved_role_instance else "")
        or (registry.get(resolved_role_instance) if resolved_role_instance else "")
        or ""
    ).strip()
    default_wt = state_path / "workdirs" / resolved_role_instance / "project" if resolved_role_instance else None
    stored_cwd = str(
        binding.get("cwd")
        or role_meta.get("cwd")
        or (str(default_wt) if default_wt is not None and default_wt.is_dir() else str(proj_path))
    ).strip()
    cwd_path = Path(stored_cwd).expanduser()
    cwd_exists = cwd_path.is_dir()
    effective_cwd = str(cwd_path if cwd_exists else proj_path)

    codex_home, claude_home = _resolve_homes(
        state_dir=state_path, config=config, role_instance=resolved_role_instance,
    )
    history_found, history_path = _native_history_exists(
        provider=stored_provider,
        session_id=stored_sid,
        codex_home=codex_home,
        claude_home=claude_home,
        rollout_path=str(
            binding.get("rollout_path")
            or role_meta.get("rollout_path")
            or role_meta.get("session_path")
            or ""
        ),
    )

    fallback_reason = ""
    if req_mode == "handoff":
        resolved_mode = "handoff"
        fallback_reason = "explicit_handoff_requested"
    else:
        native_problem = ""
        if provider_switched:
            native_problem = "provider_switched"
        elif not stored_sid:
            native_problem = "no_persisted_session"
        elif not history_found:
            native_problem = "native_history_missing"
        elif not cwd_exists:
            native_problem = "worktree_cwd_missing"

        if not native_problem:
            resolved_mode = "native"
        elif req_mode == "native":
            return {
                "ok": False,
                "error": f"native resume unavailable: {native_problem}",
                "fallback_reason": native_problem,
                "requested_mode": req_mode,
                "provider": target_provider,
                "stored_provider": stored_provider,
                "provider_session_id": stored_sid,
                "cwd": effective_cwd,
                "cwd_exists": cwd_exists,
                "native_history_found": history_found,
                "role_instance": resolved_role_instance,
                "task_id": task_id,
                "binding_key": binding_key or "",
            }
        else:
            resolved_mode = "handoff"
            fallback_reason = native_problem

    effective_role = role_cfg
    if effective_role is not None and config is not None:
        from zf.core.workflow.runner_policy import apply_reader_provider_readonly_policy

        effective_role = apply_reader_provider_readonly_policy(
            config, effective_role, state_dir=state_path.resolve(),
        )
    permission_flags = _permission_flags_for(target_provider, effective_role)
    planned_sid = stored_sid if resolved_mode == "native" else (
        str(uuid.uuid4()) if target_provider == "claude-code" else ""
    )
    resume_argv = _build_launch_argv(
        provider=target_provider,
        mode=resolved_mode,
        session_id=planned_sid,
        permission_flags=permission_flags,
    )

    handoff_columns: dict[str, Any] = {}
    if task_id:
        try:
            summary = project_handoff_summary(state_path, task_id)
            if isinstance(summary, dict) and isinstance(summary.get("handoff_columns"), dict):
                handoff_columns = dict(summary["handoff_columns"])
        except Exception:
            handoff_columns = {}

    return {
        "ok": True,
        "schema_version": "targeted-resume-plan.v1",
        "target_kind": "task" if task_id else "role",
        "task_id": task_id,
        "stage": resolved_stage,
        "workflow_run_id": resolved_run,
        "binding_key": binding_key or (f"{resolved_run}:{task_id}:{resolved_stage}" if task_id else ""),
        "role_instance": resolved_role_instance,
        "requested_mode": req_mode,
        "resolved_mode": resolved_mode,
        "fallback_reason": fallback_reason,
        "provider": target_provider,
        "stored_provider": stored_provider,
        "provider_session_id": planned_sid,
        "previous_session_id": stored_sid,
        "native_history_found": history_found,
        "native_history_path": history_path,
        "cwd": effective_cwd,
        "cwd_exists": cwd_exists,
        "permission_mode": str(getattr(role_cfg, "permission_mode", "bypass") or "bypass"),
        "permission_flags": permission_flags,
        "resume_argv": resume_argv,
        "handoff_columns": handoff_columns,
    }


def execute_targeted_resume(
    *,
    state_dir: Path,
    project_root: Path,
    config: ZfConfig | None = None,
    task_id: str = "",
    stage: str = "",
    workflow_run_id: str = "",
    role_instance: str = "",
    mode: str = "auto",
    provider_override: str = "",
    force_takeover: bool = False,
    actor: str = "zf-cli",
) -> dict[str, Any]:
    """Persist recovery binding/handoff packet and emit an audited `task.resume.targeted` event."""
    plan = plan_targeted_resume(
        state_dir=state_dir,
        project_root=project_root,
        config=config,
        task_id=task_id,
        stage=stage,
        workflow_run_id=workflow_run_id,
        role_instance=role_instance,
        mode=mode,
        provider_override=provider_override,
        force_takeover=force_takeover,
    )
    if not plan.get("ok"):
        return plan

    state_path = Path(state_dir)
    proj_path = Path(project_root).resolve(strict=False)
    now = _now_iso()
    handoff_packet_ref = ""

    if plan["resolved_mode"] == "handoff":
        packet_dir = state_path / "artifacts" / "task-handoffs"
        packet_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        packet_path = packet_dir / f"resume-{_safe_slug(task_id or role_instance)}-{stamp}.json"
        packet_payload = {
            "schema_version": "targeted-resume-handoff.v1",
            "created_at": now,
            "task_id": plan["task_id"],
            "stage": plan["stage"],
            "workflow_run_id": plan["workflow_run_id"],
            "role_instance": plan["role_instance"],
            "fallback_reason": plan["fallback_reason"],
            "previous_provider": plan["stored_provider"],
            "previous_session_id": plan["previous_session_id"],
            "next_provider": plan["provider"],
            "next_session_id": plan["provider_session_id"],
            "cwd": plan["cwd"],
            "handoff_columns": plan.get("handoff_columns") or {},
        }
        atomic_write_text(packet_path, json.dumps(packet_payload, ensure_ascii=False, indent=2) + "\n")
        handoff_packet_ref = str(packet_path)

    registry = RoleSessionRegistry(state_path / "role_sessions.yaml", proj_path)
    with registry._locked():
        if registry.path.exists():
            registry._load()
        if plan["binding_key"]:
            b = registry._task_stage_bindings.setdefault(plan["binding_key"], {})
            b["workflow_run_id"] = plan["workflow_run_id"]
            b["task_id"] = plan["task_id"]
            b["stage"] = plan["stage"]
            b["provider"] = plan["provider"]
            b["cwd"] = plan["cwd"]
            if plan["role_instance"]:
                b["bound_role_instance"] = plan["role_instance"]
            if plan["resolved_mode"] == "handoff":
                b["previous_provider_session_id"] = plan["previous_session_id"]
                b["provider_session_id"] = plan["provider_session_id"]
                b["resume_generation"] = int(b.get("resume_generation") or 0) + 1
                b["handoff_packet_ref"] = handoff_packet_ref
            elif plan["provider_session_id"] and not b.get("provider_session_id"):
                b["provider_session_id"] = plan["provider_session_id"]
                b["session_id"] = plan["provider_session_id"]
            b["last_resume_mode"] = plan["resolved_mode"]
            b["last_resumed_at"] = now
            b["resume_count"] = int(b.get("resume_count") or 0) + 1
            b["updated_at"] = now
        if plan["role_instance"]:
            meta = registry._meta.setdefault(plan["role_instance"], {})
            meta["backend"] = plan["provider"]
            meta["cwd"] = plan["cwd"]
            if plan["provider_session_id"]:
                meta["provider_session_id"] = plan["provider_session_id"]
            meta["last_resume_mode"] = plan["resolved_mode"]
            meta["last_resumed_at"] = now
            meta["resume_count"] = int(meta.get("resume_count") or 0) + 1
        registry._save()

    try:
        event_log_from_project(state_path, config=config).append(ZfEvent(
            type="task.resume.targeted",
            actor=actor,
            task_id=plan["task_id"] or None,
            payload={
                "target_kind": plan["target_kind"],
                "binding_key": plan["binding_key"],
                "role_instance": plan["role_instance"],
                "requested_mode": plan["requested_mode"],
                "resolved_mode": plan["resolved_mode"],
                "fallback_reason": plan["fallback_reason"],
                "provider": plan["provider"],
                "provider_session_id": plan["provider_session_id"],
                "cwd": plan["cwd"],
                "permission_flags": plan["permission_flags"],
                "handoff_packet_ref": handoff_packet_ref,
            },
        ))
    except Exception:
        pass

    result = dict(plan)
    result["handoff_packet_ref"] = handoff_packet_ref
    result["resumed_at"] = now
    return result


def resume_by_session_id(
    *,
    state_dir: Path,
    project_root: Path,
    session_ref: str,
    config: ZfConfig | None = None,
    mode: str = "auto",
    provider_override: str = "",
    force_takeover: bool = False,
    dry_run: bool = False,
    actor: str = "zf-cli",
) -> dict[str, Any]:
    """Resolve any session ID across Workflow, ZaoFu Agent, and Web Terminal and build/execute recovery."""
    from zf.runtime.session_catalog import build_session_catalog, resolve_catalog_session

    catalog = build_session_catalog(state_dir, project_root, config=config, scope="all")
    entry, err = resolve_catalog_session(catalog, session_ref)
    if entry is None:
        return {"ok": False, "error": err, "session_ref": session_ref}

    kind = str(entry.get("entry_kind") or "")
    if kind == "workflow_retired" or str(entry.get("status") or "") == "retired":
        return {
            "ok": False,
            "error": f"session {entry.get('zf_session_key')!r} is retired and cannot be resumed",
            "session_ref": session_ref,
            "entry_kind": kind,
        }

    runner = plan_targeted_resume if dry_run else execute_targeted_resume
    extra = {} if dry_run else {"actor": actor}

    if kind == "workflow_task":
        res = runner(
            state_dir=state_dir,
            project_root=project_root,
            config=config,
            task_id=str(entry.get("task_id") or ""),
            stage=str(entry.get("stage") or ""),
            workflow_run_id=str(entry.get("workflow_run_id") or ""),
            role_instance=str(entry.get("slot_instance") or ""),
            mode=mode,
            provider_override=provider_override,
            force_takeover=force_takeover,
            **extra,
        )
        res["zf_session_key"] = entry["zf_session_key"]
        return res

    if kind == "workflow_resident":
        res = runner(
            state_dir=state_dir,
            project_root=project_root,
            config=config,
            role_instance=str(entry.get("slot_instance") or ""),
            mode=mode,
            provider_override=provider_override,
            force_takeover=force_takeover,
            **extra,
        )
        res["zf_session_key"] = entry["zf_session_key"]
        return res

    # Web Terminal or ZaoFu/Kanban Agent session recovery plan
    provider = str(provider_override or entry.get("provider") or "codex").strip().lower()
    norm_provider = _normalize_provider_name(provider)
    sid = str(entry.get("provider_session_id") or "").strip()
    cwd = str(entry.get("cwd") or project_root)
    perm_flags = _permission_flags_for(norm_provider, None)
    argv = _build_launch_argv(
        provider=norm_provider,
        mode="native" if (sid and mode != "handoff" and not provider_override) else "handoff",
        session_id=sid,
        permission_flags=perm_flags,
    )
    resolved_mode = "native" if (sid and mode != "handoff" and not provider_override) else "handoff"
    result = {
        "ok": True,
        "schema_version": "targeted-resume-plan.v1",
        "target_kind": kind,
        "zf_session_key": entry["zf_session_key"],
        "task_id": str(entry.get("task_id") or ""),
        "binding_key": str(entry.get("linked_binding_key") or entry.get("raw_key") or ""),
        "role_instance": str(entry.get("slot_instance") or ""),
        "requested_mode": mode,
        "resolved_mode": resolved_mode,
        "fallback_reason": (
            "provider_switched"
            if provider_override and norm_provider != entry.get("provider")
            else ("" if resolved_mode == "native" else "no_persisted_session")
        ),
        "provider": norm_provider,
        "stored_provider": str(entry.get("provider") or ""),
        "provider_session_id": sid,
        "cwd": cwd,
        "cwd_exists": Path(cwd).is_dir(),
        "permission_mode": "bypass",
        "permission_flags": perm_flags,
        "resume_argv": argv,
        "link_mode": str(entry.get("link_mode") or ""),
        "provider_sessions": entry.get("provider_sessions") or {},
        "synced_cursors": entry.get("synced_cursors") or {},
    }
    if not dry_run:
        try:
            event_log_from_project(Path(state_dir), config=config).append(ZfEvent(
                type="task.resume.targeted",
                actor=actor,
                task_id=result["task_id"] or None,
                payload={
                    "target_kind": kind,
                    "zf_session_key": entry["zf_session_key"],
                    "resolved_mode": resolved_mode,
                    "provider": norm_provider,
                    "provider_session_id": sid,
                    "cwd": cwd,
                },
            ))
        except Exception:
            pass
    return result


__all__ = [
    "VALID_RESUME_MODES",
    "execute_targeted_resume",
    "plan_targeted_resume",
    "resume_by_session_id",
]
