"""Project-scoped FastAPI routes for Design 219 continuous delivery workbench.

Exposes:
- ``GET /api/projects/{project_id}/deliveries``: cursor-paginated List/Table,
  Board focus, and noise-suppressed Needs You attention queries backed by the
  rebuildable SQLite read projection cache.
- ``GET /api/projects/{project_id}/board``: clean project-scoped board view
  excluding archived tasks and hiding cancelled/superseded by default.
- ``GET /api/projects/{project_id}/deliveries/metrics``: anti-vanity delivery
  metrics (background spend isolation, abandoned PR sunk cost, human touchpoints,
  revert rate).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from zf.web.projections.workbench_cache import WorkbenchProjectionCache


def _parse_bool_query(value: str | None) -> bool | None:
    if value is None or value == "":
        return None
    low = value.strip().lower()
    if low in {"1", "true", "yes"}:
        return True
    if low in {"0", "false", "no"}:
        return False
    return None


def build_delivery_workbench_router(*, resolve_ctx: Callable[[str], Any]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/projects/{project_id}/deliveries")
    def project_deliveries(
        project_id: str,
        scope: str = Query(default="active"),
        view: str = Query(default="list"),
        detail: str = Query(default="delivery"),
        iteration: str = Query(default=""),
        work_type: str = Query(default=""),
        source_key: str = Query(default=""),
        receipt_stale: str | None = Query(default=None),
        swimlane: str = Query(default="none"),
        include_hidden: bool = Query(default=False),
        cursor: str = Query(default=""),
        limit: int = Query(default=50, ge=1, le=200),
        board_soft_cap: int = Query(default=30, ge=1, le=200),
    ) -> JSONResponse:
        ctx = resolve_ctx(project_id)
        if work_type.strip().lower() == "direct":
            return JSONResponse(
                {
                    "ok": False,
                    "reason": "L1 direct threads belong to Agent Threads (/main-bot/overview), not L3 deliveries",
                },
                status_code=400,
            )
        cache = WorkbenchProjectionCache(ctx.state_dir)
        data = cache.query_deliveries(
            scope=scope,
            view=view,
            detail=detail,
            iteration=iteration,
            work_type=work_type,
            source_key=source_key,
            receipt_stale=_parse_bool_query(receipt_stale),
            swimlane=swimlane,
            include_hidden=include_hidden,
            cursor=cursor,
            limit=limit,
            board_soft_cap=board_soft_cap,
        )
        return JSONResponse({"project_id": project_id, **data})

    @router.get("/api/projects/{project_id}/board")
    def project_board(
        project_id: str,
        iteration: str = Query(default=""),
        work_type: str = Query(default=""),
        detail: str = Query(default="delivery"),
        swimlane: str = Query(default="none"),
        include_hidden: bool = Query(default=False),
        board_soft_cap: int = Query(default=30, ge=1, le=200),
    ) -> JSONResponse:
        ctx = resolve_ctx(project_id)
        cache = WorkbenchProjectionCache(ctx.state_dir)
        data = cache.query_deliveries(
            scope="active",
            view="board",
            detail=detail,
            iteration=iteration,
            work_type=work_type,
            swimlane=swimlane,
            include_hidden=include_hidden,
            limit=200,
            board_soft_cap=board_soft_cap,
        )
        return JSONResponse({"project_id": project_id, **data})

    @router.get("/api/projects/{project_id}/deliveries/metrics")
    def project_delivery_metrics(project_id: str) -> JSONResponse:
        ctx = resolve_ctx(project_id)
        from zf.web.projections.delivery_metrics import compute_delivery_metrics

        metrics = compute_delivery_metrics(ctx.state_dir, config=ctx.config)
        return JSONResponse({"project_id": project_id, **metrics})

    return router


__all__ = ["build_delivery_workbench_router"]
