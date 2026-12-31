"""Plan 审核 + operator inbox / plan preview Web API(B15,doc 93 §7)。

只读投影路由(sibling,server oversized 纪律);approve/reject 动作走
server 既有统一 action 入口(token gate 上游统一)。
(contract-health 投影已退役 2026-07-09:纯展示不 gate,全绿为噪音,
唯一出口 Inbox 已移除。)
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse


def build_plan_health_router(
    *,
    resolve_ctx: Callable[[str], Any],
) -> APIRouter:
    router = APIRouter()
    from zf.web.plan_document_routes import build_plan_document_router
    from zf.web.plan_material_routes import build_plan_material_router

    router.include_router(build_plan_document_router(resolve_ctx))
    router.include_router(build_plan_material_router(resolve_ctx))

    @router.get("/api/projects/{project_id}/plan/pending")
    def plan_pending(project_id: str, workflow_run_id: str | None = None) -> dict:
        ctx = resolve_ctx(project_id)
        if ctx is None:
            raise HTTPException(status_code=404, detail="unknown project")
        from zf.cli.plan_approval import _pending, review_advice
        from zf.core.events.factory import event_log_from_project
        from zf.runtime.plan_preview_artifacts import preview_artifact_path

        events = list(
            event_log_from_project(ctx.state_dir, config=ctx.config).read_all_readonly()
        )
        items = []
        for item in _pending(events, workflow_run_id):
            ref = str(item.get("task_map_ref") or "")
            entry = dict(item)
            if ref:
                try:
                    path = preview_artifact_path(
                        ref, state_dir=ctx.state_dir,
                        project_root=getattr(ctx, "project_root", None),
                    )
                    advice = review_advice(path)
                except (OSError, ValueError) as exc:
                    advice = {
                        "advice": "reject", "binding": False,
                        "note": "Advice is non-binding; the operator makes the decision.",
                        "checklist_warnings": [f"[X] task_map unavailable: {exc}"],
                    }
                entry["checklist_warnings"] = advice["checklist_warnings"]
                entry["advice"] = advice
            items.append(entry)
        return {"schema_version": "plan-pending.v1", "pending": items}

    @router.get("/api/projects/{project_id}/operator/inbox")
    def project_inbox(project_id: str, request: Request) -> Response:
        from zf.web.projections.page_sync import page_response

        ctx = resolve_ctx(project_id)
        view = request.headers.get("x-zf-view")
        data = operator_inbox(ctx, foreground=view in {"v1", "count"})
        if view == "count":
            from fastapi.responses import JSONResponse
            # The separate session-scoped decisions use these IDs to avoid
            # counting an approval that already appears in the project inbox.
            return JSONResponse({"summary": data["summary"],
                                 "ids": [row["id"] for row in data["items"]
                                         if row["id"].startswith("agent-review:")]},
                                headers={"Cache-Control": "private, no-store"})
        return page_response(request, ctx.state_dir, "inbox", data)

    def operator_inbox(ctx, *, foreground: bool = False) -> dict:
        if ctx is None:
            raise HTTPException(status_code=404, detail="unknown project")
        from zf.web.projections import read_model

        # A badge poll and a panel read can overlap a large task projection.
        # Reuse the canonical read-only snapshot instead of hydrating thousands
        # of SQLite rows and seeking into the same ledger on each request.
        # Signed logs verify every byte on a full read, so keep indexed reads
        # for them when the index is current.
        signing = getattr(getattr(ctx.config, "security", None), "event_signing", None)
        if not foreground or (signing and signing.enabled):
            try:
                status = read_model.projection_status(ctx.state_dir) if foreground else None
                if status is None or (status["projection_state"] == "ready" and not status["tail_behind"]):
                    projected = read_model.operator_inbox(
                        ctx.state_dir, config=ctx.config, project_root=getattr(ctx, "project_root", None),
                    )
                    if projected is not None:
                        return projected
            except Exception:
                pass
        from zf.web.projections.page_sync import page_events
        from zf.runtime.operator_inbox import build_operator_inbox

        snapshot = page_events(ctx)
        return build_operator_inbox(
            ctx.state_dir,
            read_model.inbox_snapshot_events(snapshot) if foreground else snapshot,
            project_root=getattr(ctx, "project_root", None),
        )

    @router.get("/api/operator/inbox")
    def default_operator_inbox() -> dict:
        return operator_inbox(resolve_ctx("default"))

    @router.get("/api/projects/{project_id}/plans/{plan_id}/preview/summary")
    def plan_preview_summary(project_id: str, plan_id: str, response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        ctx = resolve_ctx(project_id)
        if ctx is None:
            raise HTTPException(404, "unknown project")
        from zf.core.events.factory import event_log_from_project
        from zf.runtime.plan_preview_summary import build_plan_preview_summary

        preview = build_plan_preview_summary(ctx.state_dir,
            list(event_log_from_project(ctx.state_dir, config=ctx.config).read_all_readonly()),
            plan_id=plan_id, project_root=getattr(ctx, "project_root", None))
        if preview.get("ok") is False:
            raise HTTPException(404, preview["reason"])
        return preview

    @router.get("/api/projects/{project_id}/plans/{plan_id}/preview")
    def plan_preview(project_id: str, plan_id: str) -> dict:
        ctx = resolve_ctx(project_id)
        if ctx is None:
            raise HTTPException(status_code=404, detail="unknown project")
        from zf.core.events.factory import event_log_from_project
        from zf.runtime.operator_plan_preview import build_plan_preview

        events = list(
            event_log_from_project(ctx.state_dir, config=ctx.config).read_all_readonly()
        )
        preview = build_plan_preview(
            ctx.state_dir,
            events,
            plan_id=plan_id,
            project_root=getattr(ctx, "project_root", None),
        )
        if preview.get("ok") is False:
            raise HTTPException(status_code=404, detail=str(preview.get("reason") or "plan not found"))
        return preview

    @router.get("/api/plans/{plan_id}/preview")
    def default_plan_preview(plan_id: str) -> dict:
        return plan_preview("default", plan_id)

    @router.get("/api/projects/{project_id}/plans/{plan_id}/artifacts/{name}/version")
    def plan_artifact_version(project_id: str, plan_id: str, name: str, response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        # Legacy authority refs have no published digest. Snapshot only the selected
        # source; later chapter reads must match this observed version.
        ctx = resolve_ctx(project_id)
        if ctx is None:
            raise HTTPException(404, "unknown project")
        import hashlib
        from zf.core.events.factory import event_log_from_project
        from zf.runtime.plan_preview_sources import bound_plan_source, PlanSourceError
        from zf.runtime.plan_preview_artifacts import read_preview_artifact
        try:
            item = bound_plan_source(ctx.state_dir,
                list(event_log_from_project(ctx.state_dir, config=ctx.config).read_all_readonly()),
                plan_id=plan_id, name=name, project_root=ctx.project_root)
            body = read_preview_artifact(item["ref"], state_dir=ctx.state_dir,
                project_root=ctx.project_root, digest=item["sha256"]).encode()
            return {"name": name, "sha256": hashlib.sha256(body).hexdigest(),
                    "size_bytes": len(body), "binding": item.get("version_origin", "declared" if item["sha256"] else "observed")}
        except PlanSourceError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except (OSError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/api/projects/{project_id}/plans/{plan_id}/artifacts/{name}")
    def plan_artifact(project_id: str, plan_id: str, name: str,
                      sha256: str = Query("", pattern=r"^$|^[a-f0-9]{64}$")) -> PlainTextResponse:
        ctx = resolve_ctx(project_id)
        if ctx is None:
            raise HTTPException(status_code=404, detail="unknown project")
        from zf.core.events.factory import event_log_from_project
        from zf.runtime.operator_plan_preview import read_plan_preview_attachment
        from zf.runtime.plan_preview_sources import PlanSourceError

        try:
            content = read_plan_preview_attachment(
                ctx.state_dir,
                list(event_log_from_project(ctx.state_dir, config=ctx.config).read_all_readonly()),
                plan_id=plan_id, name=name, project_root=getattr(ctx, "project_root", None),
            )
        except PlanSourceError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if sha256:
            import hashlib

            if hashlib.sha256(content.encode()).hexdigest() != sha256:
                raise HTTPException(409, "source version changed; reload the preview")
        return PlainTextResponse(content, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @router.get("/api/projects/{project_id}/plans/{plan_id}/input-review")
    def plan_input_review(project_id: str, plan_id: str, task: str = "", offset: int = 0, limit: int = 5) -> dict:
        ctx = resolve_ctx(project_id)
        if ctx is None:
            raise HTTPException(404, "unknown project")
        from zf.core.events.factory import event_log_from_project
        from zf.runtime.plan_preview_sources import bound_plan_sources, PlanSourceError
        from zf.runtime.plan_preview_artifacts import read_preview_artifact
        from zf.runtime.plan_input_review import inspect_plan_inputs, PORTS
        import json
        try:
            events = list(event_log_from_project(ctx.state_dir, config=ctx.config).read_all_readonly())
            _, bindings, _ = bound_plan_sources(ctx.state_dir, events, plan_id=plan_id, project_root=ctx.project_root)
            artifacts = {row["name"]: json.loads(read_preview_artifact(row["ref"], state_dir=ctx.state_dir,
                project_root=ctx.project_root, digest=row["sha256"])) for row in bindings if row["name"] in PORTS}
            report = inspect_plan_inputs(artifacts, task_id=task, offset=offset, limit=limit, bindings=bindings, plan_id=plan_id)
            return report
        except PlanSourceError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except (OSError, ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    return router
