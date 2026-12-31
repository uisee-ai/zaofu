"""Projections layer: request_util (moved verbatim from web/server.py)."""
from __future__ import annotations

from datetime import datetime
from datetime import timezone
from fastapi import Request
from fastapi.responses import JSONResponse
from pathlib import Path
from starlette.requests import HTTPConnection
from urllib.parse import urlsplit
from zf.core.events.segments import list_event_segments
from zf.core.security.redaction import redact_event
from zf.core.security.redaction import redact_obj
from zf.core.state.locks import locked_path
import json
import os
import secrets
from zf.web.projections.common import _append_jsonl, _line_stats, _read_jsonl_dicts

_CORS_SAFELISTED_MEDIA_TYPES = frozenset({
    "text/plain",
    "application/x-www-form-urlencoded",
    "multipart/form-data",
})


async def _request_json(request: Request) -> dict:
    try:
        raw = await request.body()
    except Exception:
        return {}
    if not raw or not raw.strip():
        return {}
    media_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if media_type and media_type != "application/json" and not media_type.endswith("+json"):
        return {}
    try:
        payload = json.loads(raw)
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _same_origin_url(raw_url: str, *, expected_scheme: str, expected_host: str) -> bool:
    if not expected_host:
        return False
    try:
        parsed = urlsplit(raw_url.strip())
    except ValueError:
        return False
    return (
        parsed.scheme.lower() == expected_scheme.lower()
        and bool(parsed.netloc)
        and parsed.netloc.lower() == expected_host.lower()
    )


class StandaloneCsrfMiddleware:
    """Block cross-origin and simple-request CSRF on standalone Web mutations."""

    def __init__(self, app: object) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: object, send: object) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)  # type: ignore[operator]
            return
        method = str(scope.get("method") or "GET").upper()
        if method in {"GET", "HEAD", "OPTIONS"} or "zf.access" in scope:
            await self.app(scope, receive, send)  # type: ignore[operator]
            return
        from zf.web.local_login import current_grant

        if current_grant.get() is not None:
            await self.app(scope, receive, send)  # type: ignore[operator]
            return
        conn = HTTPConnection(scope)
        configured_token = os.environ.get("ZF_WEB_ACTION_TOKEN", "")
        supplied = conn.headers.get("x-zf-web-token") or _bearer_token(
            conn.headers.get("authorization"),
        )
        if configured_token and supplied and secrets.compare_digest(supplied, configured_token):
            await self.app(scope, receive, send)  # type: ignore[operator]
            return

        expected_scheme = "https" if scope.get("scheme") == "https" else "http"
        host = conn.headers.get("host", "")
        origin = conn.headers.get("origin", "").strip()
        reason = ""
        if origin:
            trimmed = origin.rstrip("/")
            if not _same_origin_url(trimmed, expected_scheme=expected_scheme, expected_host=host):
                reason = "cross-origin mutation blocked"
            else:
                parsed = urlsplit(trimmed)
                if trimmed.lower() != f"{parsed.scheme.lower()}://{parsed.netloc.lower()}":
                    reason = "cross-origin mutation blocked"
        if not reason:
            fetch_site = conn.headers.get("sec-fetch-site", "").strip().lower()
            if fetch_site and fetch_site not in {"same-origin", "none"}:
                reason = "cross-site mutation blocked"
        if not reason and not origin:
            referer = conn.headers.get("referer", "").strip()
            if referer and not _same_origin_url(
                referer, expected_scheme=expected_scheme, expected_host=host,
            ):
                reason = "cross-origin referer blocked"
        if not reason:
            media_type = (conn.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
            if media_type in _CORS_SAFELISTED_MEDIA_TYPES:
                reason = "CORS-safelisted content-type rejected for state-changing request"

        if reason:
            resp = JSONResponse(
                {"ok": False, "status": "csrf_blocked", "reason": reason},
                status_code=403,
            )
            await resp(scope, receive, send)  # type: ignore[arg-type]
            return
        await self.app(scope, receive, send)  # type: ignore[operator]


def _idempotency_path(state_dir: Path) -> Path:
    return state_dir / "web-actions" / "idempotency.jsonl"


def _reserve_idempotency_key(
    state_dir: Path,
    *,
    key: str,
    action: str,
    payload_hash: str,
) -> dict:
    if not key:
        return {"status": "none"}
    path = _idempotency_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with locked_path(path):
        records = _read_jsonl_dicts(path)
        matches = [record for record in records if record.get("key") == key]
        if matches:
            latest = matches[-1]
            if latest.get("action") != action or latest.get("payload_hash") != payload_hash:
                return {"status": "conflict", "record": latest}
            if latest.get("state") == "completed" and isinstance(latest.get("response"), dict):
                return {
                    "status": "replayed",
                    "record": latest,
                    "response": latest["response"],
                }
            return {"status": "pending", "record": latest}
        _append_jsonl(path, {
            "key": key,
            "action": action,
            "payload_hash": payload_hash,
            "state": "pending",
            "ts": datetime.now(timezone.utc).isoformat(),
        })
    return {"status": "reserved"}


def _complete_idempotency_key(
    state_dir: Path,
    *,
    key: str,
    action: str,
    payload_hash: str,
    response: dict,
) -> None:
    if not key:
        return
    path = _idempotency_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    stored_response = redact_obj(dict(response))
    with locked_path(path):
        _append_jsonl(path, {
            "key": key,
            "action": action,
            "payload_hash": payload_hash,
            "state": "completed",
            "ts": datetime.now(timezone.utc).isoformat(),
            "response": stored_response,
        })


def reconcile_pending_idempotency_keys(state_dir: Path) -> int:
    """Turn pre-restart pending reservations into explicit replayable failures."""
    path = _idempotency_path(state_dir)
    if not path.exists():
        return 0
    with locked_path(path):
        records = _read_jsonl_dicts(path)
        latest: dict[str, dict] = {}
        for record in records:
            key = str(record.get("key") or "")
            if key:
                latest[key] = record
        pending = [
            record
            for record in latest.values()
            if record.get("state") == "pending"
        ]
        for record in pending:
            action = str(record.get("action") or "")
            _append_jsonl(path, {
                "key": str(record.get("key") or ""),
                "action": action,
                "payload_hash": str(record.get("payload_hash") or ""),
                "state": "completed",
                "ts": datetime.now(timezone.utc).isoformat(),
                "response": {
                    "ok": False,
                    "status": "interrupted_by_server_restart",
                    "action": action,
                    "reason": (
                        "the prior server stopped before this controlled action "
                        "recorded a terminal response"
                    ),
                },
            })
    return len(pending)


def _web_passcode_configured() -> bool:
    return bool(os.environ.get("ZF_WEB_PASSCODE", ""))


def _request_client_id(request: Request) -> str:
    return request.client.host if request.client is not None else "unknown"


def _web_unlock_rate_limit() -> tuple[int, int]:
    raw_limit = os.environ.get("ZF_WEB_PASSCODE_MAX_ATTEMPTS", "").strip()
    raw_window = os.environ.get("ZF_WEB_PASSCODE_WINDOW_SECONDS", "").strip()
    try:
        limit = int(raw_limit) if raw_limit else 8
    except ValueError:
        limit = 8
    try:
        window = int(raw_window) if raw_window else 60
    except ValueError:
        window = 60
    return max(1, min(limit, 100)), max(10, min(window, 3600))


def _web_trusted_session_enabled() -> bool:
    from zf.integrations.controller.access import request_authority
    if request_authority.get() is not None:
        return request_authority.get() is True
    return os.environ.get("ZF_WEB_TRUSTED_SESSION", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "local_trusted",
    }


def _web_trusted_session_nonloopback_override() -> bool:
    return os.environ.get(
        "ZF_WEB_TRUSTED_SESSION_ALLOW_NONLOOPBACK", "",
    ).strip().lower() in {"1", "true", "yes"}


def _bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    prefix = "Bearer "
    if authorization.startswith(prefix):
        return authorization[len(prefix):]
    return None


def _sse_event(seq: int, event: object) -> bytes:
    safe_event = redact_event(event)  # type: ignore[arg-type]
    return f"id: {seq}\ndata: {safe_event.to_json()}\n\n".encode("utf-8")


def _sse_gap(*, cursor: int, current: int) -> bytes:
    payload = {
        "type": "stream.gap",
        "payload": {
            "cursor": cursor,
            "current": current,
            "reason": "cursor is outside active replay window",
        },
    }
    return (
        f"id: {current}\n"
        "event: stream.gap\n"
        f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
    ).encode("utf-8")


def _record_sse_gap_projection(state_dir: Path, *, cursor: int, current: int) -> None:
    """Best-effort SSE diagnostics that cannot interrupt a reconnect."""

    try:
        from zf.runtime.observability_alerts import record_sse_gap

        record_sse_gap(state_dir=state_dir, cursor=cursor, current=current)
    except Exception:
        return


def _active_event_seq_window(state_dir: Path, active_path: Path) -> tuple[int, int, int]:
    """Return archived count, current sequence and active committed byte offset."""

    active_base = sum(
        _line_stats(segment.path)[0]
        for segment in list_event_segments(state_dir)
        if segment.kind == "archive"
    )
    count, end, _ = _line_stats(active_path)
    return active_base, active_base + count, end


def _parse_cursor(value: str | None) -> int | None:
    if value in (None, ""):
        return None
    try:
        parsed = int(value)
    except ValueError:
        return None
    return parsed if parsed >= 0 else None
