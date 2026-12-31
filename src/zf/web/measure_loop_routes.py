"""Measure Loop Web API routes."""

from __future__ import annotations

from datetime import datetime, timezone
from threading import Lock
from typing import Any, Callable
from weakref import WeakValueDictionary

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from zf.core.events.factory import event_log_from_project
from zf.runtime.dispatch_diagnostics import build_dispatch_diagnostics
from zf.runtime.loop_projection import build_loop_projection
from zf.runtime.measure_loop_projection import build_measure_loop_projection
from zf.runtime.run_scope import run_aliases
from zf.runtime.stage_loop_projection import (
    LOOP_VIEW_CACHE_REVISION,
    build_loop_view,
)
from zf.web.projections.loop_evidence import attach_loop_evidence
from zf.web.projections.loop_view_source import (
    LOOP_VIEW_SOURCE_FIELD,
    loop_view_source_fingerprint,
    read_stable_loop_view_source,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_measure_loop_router(*, resolve_ctx: Callable[[str], Any]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/projects/{project_id}/measure/loops")
    def measure_loops(project_id: str, feature_id: str = "", lens: str = "all") -> JSONResponse:
        ctx = resolve_ctx(project_id)
        source_seq = 0
        cache_key = f"measure-loop:{project_id}:{feature_id or '-'}:{lens or 'all'}"
        try:
            from zf.web.projections import read_model

            source_seq = read_model.current_projected_seq(ctx.state_dir, config=ctx.config)
            cached = read_model.get_cached_projection(
                ctx.state_dir,
                cache_key,
                source_seq=source_seq,
            )
            if cached is not None:
                return JSONResponse(cached)
        except Exception:
            source_seq = 0
        events = list(enumerate(event_log_from_project(ctx.state_dir, config=ctx.config).read_all_readonly()))
        generated_at = _now()
        loop_projection = build_loop_projection(events=events, generated_at=generated_at, project_id=project_id)
        dispatch = build_dispatch_diagnostics(
            ctx.state_dir,
            config=ctx.config,
            project_root=ctx.project_root,
        )
        projection = build_measure_loop_projection(
            ctx.state_dir,
            config=ctx.config,
            project_root=ctx.project_root,
            project_id=project_id,
            feature_id=feature_id,
            lens=lens,
            generated_at=generated_at,
            events=events,
            loop_projection=loop_projection,
            dispatch_diagnostics=dispatch,
        )
        if source_seq:
            try:
                from zf.web.projections import read_model

                read_model.set_cached_projection(
                    ctx.state_dir,
                    cache_key,
                    kind="measure-loop",
                    source_seq=source_seq,
                    payload=projection,
                )
            except Exception:
                pass
        return JSONResponse(projection)

    def cached_loop_view(ctx: Any, cache_key: str) -> JSONResponse | None:
        source_fingerprint = loop_view_source_fingerprint(
            ctx.state_dir,
            config=ctx.config,
            project_root=ctx.project_root,
        )
        if source_fingerprint:
            try:
                from zf.web.projections import read_model

                cached = read_model.get_cached_projection(ctx.state_dir, cache_key)
                if cached is not None:
                    cached_fingerprint = str(cached.pop(LOOP_VIEW_SOURCE_FIELD, ""))
                    verified_fingerprint = loop_view_source_fingerprint(
                        ctx.state_dir,
                        config=ctx.config,
                        project_root=ctx.project_root,
                    )
                    if (
                        cached_fingerprint == source_fingerprint
                        and verified_fingerprint == source_fingerprint
                    ):
                        return JSONResponse(cached)
            except Exception:
                pass
        return None

    def rebuild_loop_view(ctx: Any, project_id: str, cache_key: str) -> JSONResponse:
        source = read_stable_loop_view_source(
            ctx.state_dir,
            config=ctx.config,
            project_root=ctx.project_root,
        )
        if not source.cacheable:
            raise HTTPException(status_code=503, detail="Loop sources unavailable or changing; retry")
        aliases = run_aliases(event for _, event in source.events)
        projection = build_loop_view(
            ctx.state_dir,
            config=ctx.config,
            project_root=ctx.project_root,
            project_id=project_id,
            events=source.events,
            aliases=aliases,
            generated_at=_now(),
        )
        attach_loop_evidence(projection, source.events, aliases=aliases)
        if source.cacheable:
            try:
                from zf.web.projections import read_model

                if loop_view_source_fingerprint(
                    ctx.state_dir,
                    config=ctx.config,
                    project_root=ctx.project_root,
                ) != source.fingerprint:
                    raise HTTPException(status_code=503, detail="Loop sources changed; retry")
                else:
                    read_model.set_cached_projection(
                        ctx.state_dir,
                        cache_key,
                        kind="loop-view",
                        source_seq=source.source_seq,
                        payload={
                            **projection,
                            LOOP_VIEW_SOURCE_FIELD: source.fingerprint,
                        },
                    )
            except HTTPException:
                raise
            except Exception:
                pass
        return JSONResponse(projection)

    # Only cold reads for the same state directory should wait on each other.
    # Waiters revalidate the cache with their own context (including signer).
    builds = WeakValueDictionary()
    guard = Lock()

    @router.get("/api/projects/{project_id}/loop-view")
    def loop_view(project_id: str) -> JSONResponse:
        ctx = resolve_ctx(project_id)
        cache_key = f"loop-view:{LOOP_VIEW_CACHE_REVISION}:{project_id}"
        cached = cached_loop_view(ctx, cache_key)
        if cached is not None:
            return cached
        with guard:
            build_lock = builds.setdefault(ctx.state_dir, Lock())
        with build_lock:
            cached = cached_loop_view(ctx, cache_key)
            if cached is not None:
                return cached
            return rebuild_loop_view(ctx, project_id, cache_key)

    return router
