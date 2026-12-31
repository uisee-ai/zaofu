"""HTTP responses for project removal after the Web mutation authorization check."""

from fastapi.responses import JSONResponse


def removal_response(project_id: str, default_project_id: str | None) -> JSONResponse:
    # The server's own default project is re-injected into every project
    # listing (see _workspace_projects_payload), so removing it from the
    # registry is a silent no-op. Reject it honestly instead.
    if default_project_id and project_id in {"default", default_project_id}:
        return JSONResponse({
            "ok": False,
            "status": "server_default",
            "project_id": project_id,
            "reason": (
                "cannot remove the project the server was started with; "
                "restart `zf web` (or use --workspace-only) to drop it"
            ),
        }, status_code=409)
    from zf.integrations.controller.project_admission import remove_registered_project
    try:
        removed = remove_registered_project(project_id)
    except (RuntimeError, ValueError, OSError):
        return JSONResponse({
            "ok": False, "status": "project_removal_pending",
            "reason": "Project removal could not be confirmed. Retry after active work finishes.",
        }, status_code=409)
    return JSONResponse({
        "ok": removed,
        "status": "removed" if removed else "not_found",
        "project_id": project_id,
    }, status_code=200 if removed else 404)
