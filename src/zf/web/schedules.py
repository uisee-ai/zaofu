"""Read projections and operator-bound mutations for the project schedule center."""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from threading import Event, Lock, Thread

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from zf.core.workspace import WorkspaceRegistry
from zf.runtime.automation_projection import REPORT_HISTORY_DAYS, report_history
from zf.runtime.call_result_envelope import canonical_json_sha256 as digest
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.project_schedules import ProjectSchedules
from zf.runtime.schedule_ledger import ScheduleViewIndex, read_body, write_body
from zf.runtime.schedule_worker import availability, configured, serve
from zf.runtime.workflow_schedule import valid_definitions


def register_schedules(app, resolve, auth_error, cookie, *, default_id, default_state, read_only):
    path = "/api/projects/{project_id}/schedules"

    @lru_cache(maxsize=8)
    def view_index(project_id: str, state: Path):
        return ScheduleViewIndex(state)

    def allowed(request):
        return not read_only and not auth_error(
            "schedule-control",
            authorization=request.headers.get("authorization"),
            x_zf_web_token=request.headers.get("x-zf-web-token"),
            web_session_token=cookie(request),
        )

    def open_project(pid):
        ctx = resolve(pid)
        if not ctx.config:
            raise HTTPException(409, "configured project required")
        return ProjectSchedules(
            ctx.project_root, ctx.state_dir, ctx.config, default_id if pid == "default" else pid
        )

    @app.get(path + "/report-history")
    def recorded_reports(project_id: str):
        from zf.web.projections.events import events_read_days

        ctx = resolve(project_id)
        pid = default_id if project_id == "default" else project_id
        # Archive selection uses UTC dates. Include the partial day at the start of the rolling window.
        events = events_read_days(ctx.state_dir, REPORT_HISTORY_DAYS + 1, config=ctx.config)
        return JSONResponse(
            {"project_id": pid, "runs": report_history(events, project_id=pid)},
            headers={"Cache-Control": "no-store"},
        )

    @app.get(path)
    def schedule_view(
        project_id: str,
        request: Request,
        occurrence: str = "",
        follow_task: str = "",
        notices: bool = False,
        q: str = "",
        job_id: str = "",
        status: str = "",
        since: str = "",
        until: str = "",
    ):
        writable = allowed(request)
        s = open_project(project_id)
        try:
            if notices:
                if not writable:
                    raise HTTPException(403, "operator access required for schedule notifications")
                from zf.runtime.schedule_inbox import notifications

                return JSONResponse(notifications(s.ledger.read()), headers={"Cache-Control": "no-store"})
            if follow_task:
                if not writable:
                    raise HTTPException(403, "operator access required for task follow-up")
                from zf.runtime.schedule_follow import choices, projection

                return JSONResponse(
                    {"targets": choices(s, follow_task), "policy": s.grant,
                     "follows": [f for f in projection(s) if f["task_id"] == follow_task]},
                    headers={"Cache-Control": "no-store"},
                )
            if occurrence:
                if not writable:
                    raise HTTPException(403, "operator access required for evidence")
                history = s.ledger.read()
                row = history.runs.get(occurrence)
                if not row:
                    raise HTTPException(404, "unknown occurrence")
                from zf.runtime.schedule_executors import evidence

                result = evidence(s, history, row)
                return JSONResponse(
                    {"run": row, "job": read_body(s.state, row["definition_ref"]), "result": result},
                    headers={"Cache-Control": "no-store"},
                )
            view = s.view(
                index=view_index(s.project_id, s.state.resolve()),
                query=q, status=status, since=since, until=until, job_id=job_id,
            )
            legacy, errors = valid_definitions(s.config)
            view["bound"] = [
                {
                    k: d.get(k)
                    for k in (
                        "id",
                        "revision",
                        "action",
                        "owner",
                        "enabled",
                        "workflow_run_id",
                        "deadline",
                        "cron",
                        "timezone",
                    )
                }
                for d in legacy
            ]
            view.update(
                writable=writable,
                policy=s.grant,
                scheduler=availability(s.state),
                project_id=s.project_id,
            )
            view["errors"].update(errors)
            if not writable:
                for j in view["jobs"]:
                    for key in ("prompt", "assets", "target", "profile", "policy", "agent", "agent_digest", "remaining_runs"):
                        j.pop(key, None)
                view.update(
                    task_grants=False,
                    follows=[],
                    profiles=[],
                    draft_profile="",
                    routes=[],
                    templates=[t for t in view["templates"] if t.get("kind") == "report"],
                )
                for row in view["runs"]:
                    for key in ("definition_ref", "result_ref", "approval_ref", "submission_ref", "receipt_ref",
                                "review_ref", "submitting_task", "downstream_refs", "run_ids", "agent_digest"):
                        row.pop(key, None)
            return JSONResponse(view, headers={"Cache-Control": "no-store"})
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(422, "schedule data unavailable: " + type(exc).__name__) from exc
        finally:
            s.close()

    @app.post(path)
    def schedule_request(project_id: str, request: Request, body: dict):
        if not allowed(request):
            raise HTTPException(403, "operator access required")
        s = open_project(project_id)
        try:
            if body.get("operation") == "preview":
                return s.preview(body.get("job"), datetime.now(timezone.utc))
            if len(str(body).encode()) > 65536:
                raise HTTPException(413, "schedule request too large")
            action = "schedule-control"
            payload = {"input_ref": write_body(s.state, body, "schedule_input")}
            requested = s.writer.emit(
                "web.action.requested",
                actor="web",
                payload={
                    "action": action,
                    "project_id": s.project_id,
                    "request_hash": digest(payload),
                    "request": {"operation": str(body.get("operation", ""))[:32], **payload},
                },
            )
            response = ControlledActionService(
                s.state,
                s.writer,
                config=s.config,
                project_root=s.root,
                actor="web",
                source="automation",
                surface="web",
            ).execute(action=action, requested_action=action, requested=requested, payload=payload)
            return JSONResponse(
                response,
                status_code=response.pop("_status_code", 200),
                headers={"Cache-Control": "no-store"},
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            s.close()

    def scopes():
        from zf.integrations.controller.binding import managed_config

        ids = {default_id} if default_id and configured(default_state) else set()
        cloud = managed_config()
        registry = WorkspaceRegistry(workspace=cloud.workspace if cloud else "default")
        for p in registry.list_projects():
            if p.state_dir_hint and configured(Path(p.state_dir_hint)):
                ids.add(p.project_id)
        return ids

    if read_only:
        return
    guard = Lock()
    clients = 0
    thread = None
    stopped = None

    def startup():
        nonlocal clients, thread, stopped
        with guard:
            if not clients:
                stopped = Event()
                thread = Thread(
                    target=serve, args=(scopes, resolve, stopped), daemon=True, name="project-timers"
                )
                thread.start()
            clients += 1

    def shutdown():
        nonlocal clients
        with guard:
            clients -= 1
            if not clients and thread and stopped:
                stopped.set()
                thread.join(timeout=2)

    app.router.add_event_handler("startup", startup)
    app.router.add_event_handler("shutdown", shutdown)
