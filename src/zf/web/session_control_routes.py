"""Token-gated Web API routes for project native session discovery, manual adoption, and single-writer takeover."""

from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from zf.core.events.factory import event_log_from_project
from zf.core.events.model import ZfEvent
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.runtime.provider_home_shared import (
    adopt_manual_session_for_task,
    discover_project_native_sessions,
    effective_provider_home_scope,
    provider_home_from_config,
    resolve_claude_home,
    resolve_codex_home,
)
from zf.runtime.session_catalog import build_session_catalog
from zf.runtime.targeted_resume import execute_targeted_resume, plan_targeted_resume


MutationAuthorizer = Callable[..., dict[str, object] | None]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _authorized(
    request: Request,
    *,
    action: str,
    authorize_mutation: MutationAuthorizer,
    authorization: str | None,
    x_zf_web_token: str | None,
    read_only: bool,
) -> JSONResponse | None:
    if read_only:
        return JSONResponse(
            {"ok": False, "status": "read_only", "action": action, "reason": "server is in read-only mode"},
            status_code=403,
        )
    error = authorize_mutation(
        action,
        authorization=authorization,
        x_zf_web_token=x_zf_web_token,
        web_session_token=request.cookies.get("zf_web_session"),
    )
    if error is None:
        return None
    body = dict(error)
    status_code = int(body.pop("_status_code", 403))
    return JSONResponse(body, status_code=status_code)


def _resolve_workdirs_root(ctx: Any) -> Path | None:
    cfg = getattr(ctx, "config", None)
    runtime = getattr(cfg, "runtime", None) if cfg is not None else None
    wd = getattr(runtime, "workdirs", None) if runtime is not None else None
    raw = str(getattr(wd, "root", "") or "").strip() if wd is not None else ""
    if not raw:
        return Path(ctx.state_dir) / "workdirs"
    p = Path(raw)
    if p.is_absolute():
        return p
    if p.parts and p.parts[0] == ".zf":
        return Path(ctx.state_dir).joinpath(*p.parts[1:])
    return Path(ctx.project_root) / p


def _resume_argv_for_meta(meta: dict[str, Any]) -> list[str]:
    backend = str(meta.get("backend") or "").strip().lower()
    sid = str(meta.get("provider_session_id") or "").strip()
    if not sid:
        return []
    if backend == "codex":
        return ["codex", "resume", sid]
    if backend in {"claude", "claude-code"}:
        return ["claude", "--resume", sid]
    return []


def _lease_projection(instance_id: str, meta: dict[str, Any]) -> dict[str, Any]:
    lease = meta.get("takeover_lease") if isinstance(meta.get("takeover_lease"), dict) else {}
    write_owner = str(lease.get("write_owner") or "kernel")
    generation = int(lease.get("lease_generation") or 0)
    return {
        "role_instance": instance_id,
        "write_owner": write_owner,
        "lease_generation": generation,
        "provider": str(meta.get("backend") or ""),
        "transport": str(meta.get("transport") or ""),
        "provider_session_id": str(meta.get("provider_session_id") or ""),
        "cwd": str(meta.get("cwd") or ""),
        "resume_argv": _resume_argv_for_meta(meta),
        "reason": str(lease.get("reason") or ""),
        "task_id": str(lease.get("task_id") or ""),
        "taken_over_at": str(lease.get("taken_over_at") or ""),
    }


def _emit_audit_event(ctx: Any, event: ZfEvent) -> None:
    try:
        event_log_from_project(Path(ctx.state_dir), config=getattr(ctx, "config", None)).append(event)
    except Exception:
        pass


def build_session_control_router(
    *,
    resolve_ctx: Callable[[str], Any],
    authorize_mutation: MutationAuthorizer,
    read_only: bool = False,
) -> APIRouter:
    """Build project-scoped routes for native session discovery, adoption, and single-writer takeover."""
    router = APIRouter()

    @router.get("/api/projects/{project_id}/native-sessions")
    def list_native_sessions(
        project_id: str,
        provider: str = "",
        task_id: str = "",
    ) -> JSONResponse:
        ctx = resolve_ctx(project_id)
        state_dir = Path(ctx.state_dir)
        project_root = Path(ctx.project_root)
        workdirs_root = _resolve_workdirs_root(ctx)
        cfg_scope, service_codex, service_claude = provider_home_from_config(getattr(ctx, "config", None))
        resolved_scope = effective_provider_home_scope(cfg_scope)
        codex_home = None
        if resolved_scope == "service_shared":
            codex_home, _ = resolve_codex_home(
                state_dir=state_dir,
                role_instance_id="web-discovery",
                scope=resolved_scope,
                service_codex_home=service_codex,
            )
        claude_home, _ = resolve_claude_home(
            scope=resolved_scope,
            service_claude_config_dir=service_claude,
        )
        sessions = discover_project_native_sessions(
            project_root,
            state_dir=state_dir,
            workdirs_root=workdirs_root,
            codex_home=codex_home,
            claude_home=claude_home,
        )
        wanted = provider.strip().lower()
        if wanted:
            sessions = [s for s in sessions if str(s.get("provider") or "").lower() == wanted]

        registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root)
        bindings: list[dict[str, Any]] = []
        for key, binding in sorted(registry._task_stage_bindings.items()):
            if not isinstance(binding, dict):
                continue
            if task_id and str(binding.get("task_id") or "") != task_id:
                continue
            bindings.append({"binding_key": key, **binding})

        return JSONResponse({
            "schema_version": "project-native-sessions.v1",
            "project_id": project_id,
            "provider_home_scope": resolved_scope,
            "sessions": sessions,
            "bindings": bindings,
        })

    @router.post("/api/projects/{project_id}/tasks/{task_id}/adopt-session")
    def adopt_task_session(
        project_id: str,
        task_id: str,
        request: Request,
        data: dict[str, Any],
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = _authorized(
            request,
            action="session-adopt",
            authorize_mutation=authorize_mutation,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            read_only=read_only,
        )
        if denied is not None:
            return denied

        ctx = resolve_ctx(project_id)
        provider = str(data.get("provider") or "").strip().lower()
        session_id = str(data.get("provider_session_id") or "").strip()
        cwd = str(data.get("cwd") or "").strip()
        stage = str(data.get("stage") or "impl").strip() or "impl"
        workflow_run_id = str(data.get("workflow_run_id") or "manual").strip() or "manual"
        display_title = str(data.get("display_title") or "").strip()
        if provider not in {"codex", "claude-code"} or not session_id or not cwd:
            return JSONResponse(
                {"ok": False, "error": "provider (codex|claude-code), provider_session_id, and cwd are required"},
                status_code=400,
            )

        workdirs_root = _resolve_workdirs_root(ctx)
        try:
            adopted = adopt_manual_session_for_task(
                state_dir=Path(ctx.state_dir),
                project_root=Path(ctx.project_root),
                workflow_run_id=workflow_run_id,
                task_id=task_id,
                stage=stage,
                provider=provider,
                provider_session_id=session_id,
                cwd=cwd,
                workdirs_root=workdirs_root,
                display_title=display_title,
            )
        except ValueError as exc:
            msg = str(exc)
            status = 409 if "active write_owner" in msg else 400
            return JSONResponse({"ok": False, "error": msg}, status_code=status)

        _emit_audit_event(
            ctx,
            ZfEvent(
                type="task.session.adopted",
                actor="web-operator",
                task_id=task_id,
                payload={
                    "binding_key": adopted["binding_key"],
                    "provider": provider,
                    "provider_session_id": session_id,
                    "stage": stage,
                    "workflow_run_id": workflow_run_id,
                    "binding_source": "manual_adopted",
                    "billing_started_at": adopted["billing_started_at"],
                },
            ),
        )
        return JSONResponse({"ok": True, "binding": adopted})

    @router.get("/api/projects/{project_id}/takeover-leases")
    def list_takeover_leases(project_id: str, role_instance: str = "") -> JSONResponse:
        ctx = resolve_ctx(project_id)
        registry = RoleSessionRegistry(Path(ctx.state_dir) / "role_sessions.yaml", Path(ctx.project_root))
        leases: list[dict[str, Any]] = []
        for instance_id, meta in sorted(registry._meta.items()):
            if not isinstance(meta, dict):
                continue
            if role_instance and instance_id != role_instance:
                continue
            leases.append(_lease_projection(instance_id, meta))
        return JSONResponse({
            "schema_version": "takeover-leases.v1",
            "project_id": project_id,
            "leases": leases,
        })

    @router.post("/api/projects/{project_id}/roles/{role_instance}/takeover")
    def grant_role_takeover(
        project_id: str,
        role_instance: str,
        request: Request,
        data: dict[str, Any] | None = None,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = _authorized(
            request,
            action="session-takeover",
            authorize_mutation=authorize_mutation,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            read_only=read_only,
        )
        if denied is not None:
            return denied

        payload = data if isinstance(data, dict) else {}
        owner = str(payload.get("owner") or "human_terminal").strip() or "human_terminal"
        if owner == "kernel":
            return JSONResponse({"ok": False, "error": "kernel is a reserved owner"}, status_code=400)
        reason = str(payload.get("reason") or "").strip()
        task_id = str(payload.get("task_id") or "").strip()

        ctx = resolve_ctx(project_id)
        registry = RoleSessionRegistry(Path(ctx.state_dir) / "role_sessions.yaml", Path(ctx.project_root))
        with ExitStack() as guard:
            try:
                guard.enter_context(registry.writer_lock(role_instance))
            except TimeoutError:
                return JSONResponse(
                    {"ok": False, "error": "Role has an active writer. Wait for the turn or takeover to end."},
                    status_code=409,
                )
            guard.enter_context(registry._locked())
            if registry.path.exists():
                registry._load()
            meta = registry._meta.setdefault(role_instance, {})
            existing = meta.get("takeover_lease") if isinstance(meta.get("takeover_lease"), dict) else {}
            current_owner = str(existing.get("write_owner") or "kernel")
            if current_owner != "kernel":
                return JSONResponse(
                    {
                        "ok": False,
                        "error": f"role {role_instance!r} already taken over by {current_owner!r}",
                        "lease": _lease_projection(role_instance, meta),
                    },
                    status_code=409,
                )
            next_gen = int(existing.get("lease_generation") or 0) + 1
            meta["takeover_lease"] = {
                "write_owner": owner,
                "lease_generation": next_gen,
                "reason": reason,
                "task_id": task_id,
                "taken_over_at": _now_iso(),
            }
            registry._save()
            lease = _lease_projection(role_instance, meta)

        _emit_audit_event(
            ctx,
            ZfEvent(
                type="task.attempt.takeover.granted",
                actor="web-operator",
                task_id=task_id or None,
                payload={
                    "instance_id": role_instance,
                    "write_owner": owner,
                    "lease_generation": lease["lease_generation"],
                    "reason": reason,
                    "provider_session_id": lease["provider_session_id"],
                },
            ),
        )
        return JSONResponse({"ok": True, "lease": lease})

    @router.post("/api/projects/{project_id}/roles/{role_instance}/takeover/release")
    def release_role_takeover(
        project_id: str,
        role_instance: str,
        request: Request,
        data: dict[str, Any] | None = None,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = _authorized(
            request,
            action="session-takeover",
            authorize_mutation=authorize_mutation,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            read_only=read_only,
        )
        if denied is not None:
            return denied

        payload = data if isinstance(data, dict) else {}
        expected_gen = payload.get("expected_generation")
        if type(expected_gen) is not int or expected_gen <= 0:
            return JSONResponse(
                {"ok": False, "error": "expected_generation must be a positive integer"},
                status_code=400,
            )
        task_id = str(payload.get("task_id") or "").strip()

        ctx = resolve_ctx(project_id)
        registry = RoleSessionRegistry(Path(ctx.state_dir) / "role_sessions.yaml", Path(ctx.project_root))
        with registry._locked():
            if registry.path.exists():
                registry._load()
            meta = registry._meta.setdefault(role_instance, {})
            existing = meta.get("takeover_lease") if isinstance(meta.get("takeover_lease"), dict) else {}
            current_gen = int(existing.get("lease_generation") or 0)
            if existing.get("write_owner", "kernel") == "kernel":
                return JSONResponse(
                    {"ok": False, "error": "no active takeover", "lease": _lease_projection(role_instance, meta)},
                    status_code=409,
                )
            if expected_gen != current_gen:
                return JSONResponse(
                    {
                        "ok": False,
                        "error": f"lease_generation mismatch: expected {expected_gen}, active {current_gen}",
                        "lease": _lease_projection(role_instance, meta),
                    },
                    status_code=409,
                )
            previous_owner = str(existing.get("write_owner") or "kernel")
            meta["takeover_lease"] = {
                "write_owner": "kernel",
                "lease_generation": current_gen + 1,
                "reason": "",
                "task_id": "",
                "taken_over_at": "",
            }
            registry._save()
            lease = _lease_projection(role_instance, meta)

        _emit_audit_event(
            ctx,
            ZfEvent(
                type="task.attempt.takeover.released",
                actor="web-operator",
                task_id=task_id or None,
                payload={
                    "instance_id": role_instance,
                    "previous_owner": previous_owner,
                    "write_owner": "kernel",
                    "lease_generation": lease["lease_generation"],
                },
            ),
        )
        return JSONResponse({"ok": True, "lease": lease})

    @router.get("/api/projects/{project_id}/sessions/catalog")
    def get_session_catalog(
        project_id: str,
        scope: str = "all",
        task_id: str = "",
        active_only: bool = False,
    ) -> JSONResponse:
        ctx = resolve_ctx(project_id)
        return JSONResponse(build_session_catalog(
            Path(ctx.state_dir),
            Path(ctx.project_root),
            config=getattr(ctx, "config", None),
            scope=scope,
            task_id=task_id,
            active_only=active_only,
        ))

    @router.get("/api/projects/{project_id}/tasks/{task_id}/resume-plan")
    def get_task_resume_plan(
        project_id: str,
        task_id: str,
        stage: str = "",
        workflow_run_id: str = "",
        mode: str = "auto",
        provider: str = "",
    ) -> JSONResponse:
        ctx = resolve_ctx(project_id)
        plan = plan_targeted_resume(
            state_dir=Path(ctx.state_dir),
            project_root=Path(ctx.project_root),
            config=getattr(ctx, "config", None),
            task_id=task_id,
            stage=stage,
            workflow_run_id=workflow_run_id,
            mode=mode,
            provider_override=provider,
        )
        status = 200 if plan.get("ok") else (409 if plan.get("blocked_reason") else 400)
        return JSONResponse(plan, status_code=status)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/resume")
    def post_task_resume(
        project_id: str,
        task_id: str,
        request: Request,
        data: dict[str, Any] | None = None,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = _authorized(
            request,
            action="session-resume",
            authorize_mutation=authorize_mutation,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            read_only=read_only,
        )
        if denied is not None:
            return denied

        payload = data if isinstance(data, dict) else {}
        ctx = resolve_ctx(project_id)
        result = execute_targeted_resume(
            state_dir=Path(ctx.state_dir),
            project_root=Path(ctx.project_root),
            config=getattr(ctx, "config", None),
            task_id=task_id,
            stage=str(payload.get("stage") or "").strip(),
            workflow_run_id=str(payload.get("workflow_run_id") or "").strip(),
            role_instance=str(payload.get("role_instance") or "").strip(),
            mode=str(payload.get("mode") or "auto").strip(),
            provider_override=str(payload.get("provider") or "").strip(),
            force_takeover=bool(payload.get("force_takeover", False)),
            actor="web-operator",
        )
        if not result.get("ok"):
            status = 409 if result.get("blocked_reason") or result.get("fallback_reason") else 400
            return JSONResponse(result, status_code=status)
        return JSONResponse(result)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/worktree-followup")
    def get_task_worktree_followup(
        project_id: str,
        task_id: str,
        target_branch: str = "",
    ) -> JSONResponse:
        from zf.runtime.task_worktree_followup import inspect_task_worktree_followup

        ctx = resolve_ctx(project_id)
        return JSONResponse(inspect_task_worktree_followup(
            state_dir=Path(ctx.state_dir),
            project_root=Path(ctx.project_root),
            task_id=task_id,
            config=getattr(ctx, "config", None),
            target_branch=target_branch,
        ))

    @router.post("/api/projects/{project_id}/tasks/{task_id}/worktree-reintegrate")
    def post_task_worktree_reintegrate(
        project_id: str,
        task_id: str,
        request: Request,
        data: dict[str, Any] | None = None,
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> JSONResponse:
        denied = _authorized(
            request,
            action="task-worktree-reintegrate",
            authorize_mutation=authorize_mutation,
            authorization=authorization,
            x_zf_web_token=x_zf_web_token,
            read_only=read_only,
        )
        if denied is not None:
            return denied

        from zf.runtime.task_worktree_followup import reverify_and_reintegrate_task_worktree

        payload = data if isinstance(data, dict) else {}
        ctx = resolve_ctx(project_id)
        result = reverify_and_reintegrate_task_worktree(
            state_dir=Path(ctx.state_dir),
            project_root=Path(ctx.project_root),
            task_id=task_id,
            config=getattr(ctx, "config", None),
            target_branch=str(payload.get("target_branch") or "").strip(),
            verification_command=str(payload.get("verification_command") or "").strip(),
            commit_message=str(payload.get("commit_message") or "").strip(),
            actor="web-operator",
        )
        status = 200 if result.get("ok") else (409 if result.get("reason") else 400)
        return JSONResponse(result, status_code=status)

    return router


__all__ = ["build_session_control_router"]
