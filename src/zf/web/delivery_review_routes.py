"""Project-scoped projection and authenticated delivery checkpoints."""

from contextlib import closing

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from zf.core.events.factory import event_log_from_project
from zf.core.security.redaction import redact_obj
from zf.runtime.delivery_review import DeliveryReview


def delivery_review_router(resolve, auth_response, read_only):
    router = APIRouter()
    path = "/api/projects/{project_id}/workflow-delivery-review"

    @router.get(path)
    def snapshot(project_id: str, run_id: str):
        ctx = resolve(project_id)
        with closing(event_log_from_project(ctx.state_dir, config=ctx.config)) as log:
            result = DeliveryReview(ctx, log).snapshot(run_id)
            if read_only:
                result.pop("action", None)
            return JSONResponse(redact_obj(result), headers={"Cache-Control": "no-store"})

    @router.post(path)
    def apply(project_id: str, request: Request, data: dict, authorization: str | None = Header(default=None),
              x_zf_web_token: str | None = Header(default=None)):
        if read_only:
            return JSONResponse({"ok": False, "reason": "read_only"}, 403)
        denied = auth_response("workflow-delivery-review", request, authorization, x_zf_web_token)
        if denied is not None:
            return denied
        ctx = resolve(project_id)
        with closing(event_log_from_project(ctx.state_dir, config=ctx.config)) as log:
            try:
                result = DeliveryReview(ctx, log).apply(data)
            except (ValueError, KeyError, OSError) as exc:
                return JSONResponse(redact_obj({"ok": False, "reason": str(exc)}), 409)
            return {"ok": True, **redact_obj(result)}

    return router
