"""Bind browser request handles to existing action receipts without storing another message."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from zf.web.agent_runtime_db import database_path, digest_json, transaction
from zf.web.local_login import current_grant
from zf.web.projections.common import _action_payload, _payload_hash, _read_jsonl_dicts
from zf.web.projections.request_util import _idempotency_path

_ACTIONS = {
    "chat-orchestrator": "send", "workflow-request": "dispatch", "create-task": "dispatch",
    "worker-followup": "dispatch", "workflow-config-apply": "start", "workflow-submit": "start",
    "workflow-start": "start", "task-workflow-start": "start", "service-start": "service",
    "queue": "queue", "steer": "steer",
}
_IDS = re.compile(r"[a-f0-9]{32}")


def _owner(request: Request) -> str:
    client = request.headers.get("x-zf-client-id", "")
    if not _IDS.fullmatch(client):
        raise HTTPException(403, "Browser binding required.")
    access = request.scope.get("zf.access") or {}
    grant = current_grant.get()
    identity = (
        access.get("sub") or (grant.binding if grant and grant.binding != "api" else "")
        or request.headers.get("x-zf-web-token") or request.headers.get("authorization")
        or request.cookies.get("zf_web_session") or "local"
    )
    return digest_json([access.get("workspace_id"), identity, client])


def _journal(state: Path, key: str) -> dict:
    return next((row for row in reversed(_read_jsonl_dicts(_idempotency_path(state)))
                 if row.get("key") == key), {})


def _runtime_row(db: sqlite3.Connection, kind: str, key: str) -> sqlite3.Row | None:
    if kind == "queue":
        return db.execute(
            "SELECT queue_id, project_id, thread_id, state, claimed_turn_id FROM webchat_queue WHERE idempotency_key=?",
            (key,),
        ).fetchone()
    return db.execute(
        """SELECT c.status, c.turn_id, t.project_id, t.thread_id, t.state FROM webchat_control_receipt c
           JOIN webchat_turn t ON t.turn_id=c.turn_id WHERE c.idempotency_key=? AND c.operation='steer'""",
        (key,),
    ).fetchone()


def _expected_journal(action: str, payload: dict) -> str:
    from zf.web.operator_contract import CANONICAL_ACTIONS
    from zf.web.run_workflow_command import workflow_command

    if action in {"queue", "steer"}:
        return ""
    if action == "service-start":
        return digest_json(["chat-checkout-service", _payload_hash(payload)])
    if action == "worker-followup":
        action = "chat-orchestrator"
    try:
        translated = workflow_command(action, payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if translated:
        action, payload = "workflow-request", translated[0]
    return digest_json([CANONICAL_ACTIONS.get(action, action), _payload_hash(
        _action_payload(payload, preserve_request_id=True),
    )])


def bind_action_receipt(request: Request, state: Path, project: str, action: str, envelope: dict,
                        key: str | None, authorize, session: str) -> JSONResponse | None:
    denied = authorize(
        action, authorization=request.headers.get("authorization"),
        x_zf_web_token=request.headers.get("x-zf-web-token"), web_session_token=session,
    )
    if denied is not None:
        return JSONResponse(denied, status_code=int(denied.pop("_status_code", 403)))
    fields = envelope["payload"]
    bind_receipt(
        request, state, project, action, str(key or envelope.get("idempotency_key") or ""), fields,
        thread=str(fields.get("thread_key") or fields.get("thread_id") or ""),
    )
    return None


def bind_receipt(request: Request, state: Path, project: str, action: str, key: str,
                 payload: dict, *, thread: str = "") -> str:
    """Called after authorization and before dispatch. Old clients need no extra headers."""
    handle = request.headers.get("x-zf-receipt-id", "")
    if not handle:
        return ""
    owner = _owner(request)
    origin = unquote(request.headers.get("x-zf-receipt-thread", ""))
    if (not _IDS.fullmatch(handle) or action not in _ACTIONS or not key or len(key) > 4096
            or not origin or len(origin) > 512 or (thread and origin != thread)):
        raise HTTPException(409, "Receipt scope does not match the request.")
    if action in {"workflow-submit", "workflow-config-apply"} and payload.get("request_id"):
        from zf.runtime.workflow_requests import load_workflow_request
        try:
            workflow = load_workflow_request(state, str(payload["request_id"]))
        except (ValueError, OSError) as exc:
            raise HTTPException(409, "Review the original workflow request.") from exc
        binding = workflow.get("origin_binding") or {}
        if binding.get("thread_key") and binding["thread_key"] != origin:
            raise HTTPException(409, "Review the workflow in its original thread.")
    signature = digest_json([owner, project, origin, action, payload])
    expected = _expected_journal(action, payload)
    with transaction(state) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS main_bot_receipt (
            handle TEXT PRIMARY KEY, owner TEXT NOT NULL, project TEXT NOT NULL, thread TEXT NOT NULL,
            operation TEXT NOT NULL, request_key TEXT NOT NULL, signature TEXT NOT NULL,
            expected TEXT NOT NULL, rejected INTEGER NOT NULL DEFAULT 0)""")
        db.execute("CREATE INDEX IF NOT EXISTS mb_receipt_request ON main_bot_receipt(request_key)")
        old = db.execute(
            "SELECT handle, request_key, signature FROM main_bot_receipt WHERE handle=? OR request_key=?",
            (handle, key),
        ).fetchall()
        if any(row["signature"] != signature or row["request_key"] != key for row in old):
            raise HTTPException(409, "Request key already used in another scope or with different input.")
        if not old:
            # A caller cannot claim someone else's pre-existing unbound key.
            exists = (_runtime_row(db, action, key) if action in {"queue", "steer"} else _journal(state, key))
            if exists:
                raise HTTPException(409, "No ownership proof for this earlier request.")
        db.execute("""INSERT OR IGNORE INTO main_bot_receipt
                   (handle, owner, project, thread, operation, request_key, signature, expected) VALUES (?,?,?,?,?,?,?,?)""",
                   (handle, owner, project, origin, action, key, signature, expected))
    return handle


def reject_receipt(state: Path, handle: str) -> None:
    if handle:
        with transaction(state) as db:
            db.execute("UPDATE main_bot_receipt SET rejected=1 WHERE handle=?", (handle,))


def _reference(value: object) -> str:
    return value if isinstance(value, str) and re.fullmatch(r"[\w.:/-]{1,256}", value) else ""


def _admitted_submission(events, invoke_id: str, request_id: str) -> str:
    """A delayed startup can be acknowledged only by its exact kernel admission."""
    if not invoke_id or not request_id:
        return ""
    invokes = [e for e in events if e.id == invoke_id and e.type == "workflow.invoke.requested"]
    if len(invokes) != 1:
        return ""
    original = invokes[0]
    run = _reference(original.payload.get("workflow_run_id"))
    if not run or original.payload.get("request_id") != request_id or original.actor != "web":
        return ""
    admissions = [e for e in events[events.index(original) + 1:]
                  if e.type == "run.admission.admitted" and e.origin == "kernel"
                  and e.causation_id == invoke_id and e.payload.get("source_event_id") == invoke_id
                  and e.payload.get("request_id") == request_id and e.payload.get("workflow_run_id") == run
                  and e.payload.get("task_id") == original.payload.get("task_id")]
    return run if len(admissions) == 1 else ""


def _resolve(db: sqlite3.Connection, state: Path, item: sqlite3.Row, *, config=None) -> dict[str, Any]:
    action, key = item["operation"], item["request_key"]
    if action in {"steer", "queue"}:
        row = _runtime_row(db, action, key)
        if not row and item["rejected"]:
            return {"status": "rejected"}
        if not row or row["project_id"] != item["project"] or row["thread_id"] != item["thread"]:
            return {"status": "unknown"}
        if action == "queue":
            return {"status": "queued", "queue_id": row["queue_id"], "turn_id": row["claimed_turn_id"],
                    "state": row["state"]}
        status = {"pending": "pending", "delivered": "provider_received",
                  "unavailable": "rejected", "rejected": "rejected", "queued_fallback": "queued"}
        return {"status": status.get(row["status"], "unknown"), "turn_id": row["turn_id"], "state": row["state"]}

    record = _journal(state, key)
    if digest_json([record.get("action"), record.get("payload_hash")]) != item["expected"]:
        return {"status": "unknown"}
    if record.get("state") == "pending":
        return {"status": "pending"}
    response = record.get("response") or {}
    if (record.get("state") != "completed" or not isinstance(response, dict)
            or response.get("status") == "interrupted_by_server_restart"):
        return {"status": "unknown"}
    refs = {field: _reference(response[field]) for field in (
        "turn_id", "request_id", "run_id", "workflow_run_id", "task_id", "service_id",
    ) if _reference(response.get(field))}
    if "turn_id" in refs:
        turn = db.execute("SELECT project_id, thread_id, state FROM webchat_turn WHERE turn_id=?",
                          (refs["turn_id"],)).fetchone()
        if turn:
            if turn["project_id"] != item["project"] or turn["thread_id"] != item["thread"]:
                return {"status": "unknown"}
            return {"status": "accepted", "state": turn["state"], **refs}
    if response.get("ok") is True:
        return {"status": "accepted", **refs}
    if (config is not None and action == "workflow-submit" and response.get("ok") is False
            and response.get("workflow_invoke_status") == "pending_consumer" and refs.get("request_id")):
        from zf.core.events.factory import event_log_from_project

        try:
            run = _admitted_submission(event_log_from_project(state, config=config).read_all(),
                                       _reference(response.get("workflow_invoke_event_id")), refs["request_id"])
        except (ValueError, OSError):
            run = ""
        if run and refs.get("workflow_run_id", run) == refs.get("run_id", run) == run:
            return {"status": "accepted", "state": "admitted", **refs, "workflow_run_id": run}
    if response.get("ok") is False and not refs:
        return {"status": "rejected"}
    return {"status": "unknown", **refs}


def lookup_receipt(state: Path, project: str, thread: str, handle: str, owner: str, *, config=None) -> dict:
    path = database_path(state)
    if not _IDS.fullmatch(handle) or not path.is_file():
        return {"status": "unknown"}
    # connect() can initialize schema. This read must never repair or create a DB.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='main_bot_receipt'").fetchone():
            return {"status": "unknown"}
        item = db.execute(
            "SELECT * FROM main_bot_receipt WHERE handle=? AND owner=? AND project=? AND thread=?",
            (handle, owner, project, thread),
        ).fetchone()
        if not item:
            return {"status": "unknown"}
        return {"kind": _ACTIONS[item["operation"]], **_resolve(db, state, item, config=config)}


def build_receipt_router(*, resolve_ctx, mutation_auth_error, session_cookie) -> APIRouter:
    router = APIRouter()

    @router.get("/api/projects/{project_id}/main-bot/threads/{thread_id}/receipts/{handle}")
    def check(project_id: str, thread_id: str, handle: str, request: Request) -> JSONResponse:
        denied = mutation_auth_error(
            "chat-orchestrator", authorization=request.headers.get("authorization"),
            x_zf_web_token=request.headers.get("x-zf-web-token"), web_session_token=session_cookie(request),
        )
        if denied is not None:
            return JSONResponse(denied, status_code=int(denied.pop("_status_code", 403)))
        context = resolve_ctx(project_id)
        result = lookup_receipt(context.state_dir, project_id, thread_id, handle, _owner(request), config=context.config)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    return router
