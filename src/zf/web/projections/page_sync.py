"""Resume a redacted page by content, independently of the global SSE offset."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

from zf.core.events.factory import event_log_from_project
from zf.web.projections import read_model


@lru_cache(maxsize=128)
def _read_lock(state_dir: Path):
    return threading.Lock()


def page_events(context):
    """Serialize cold decodes per project. EventLog owns freshness and signing."""
    log = event_log_from_project(context.state_dir, config=context.config)
    with _read_lock(context.state_dir.resolve()):
        return log.read_all_readonly()


def _digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _split_times(value: dict) -> tuple[dict, dict]:
    """Separate only projection timestamps, never dates in business payloads."""
    body = dict(value)
    times = {"generated_at": body.pop("generated_at")}
    for name in ("operations", "workflow_operations"):
        rows = value.get(name)
        if isinstance(rows, list) and rows and all(
            isinstance(row, dict) and isinstance(row.get("generated_at"), str) for row in rows
        ):
            times[name] = [row["generated_at"] for row in rows]
            body[name] = [{k: v for k, v in row.items() if k != "generated_at"} for row in rows]
    return body, times


def _signature(value: Any) -> str | list[str] | dict[str, str]:
    if isinstance(value, list) and all(isinstance(row, dict) for row in value):
        return [_digest(row) for row in value]
    if isinstance(value, dict) and isinstance(value.get("generated_at"), str):
        body, times = _split_times(value)
        return {"body": _digest([body, list(times)]), "times": _digest(times)}
    return _digest(value)


def _manifest(data: dict) -> dict:
    # Do not persist bodies, action tokens or user-supplied row identifiers.
    return {key: _signature(value) for key, value in data.items()}


def _patch(data: dict, current: dict, previous: dict) -> dict:
    """The new field set and list order describe deletions and moves, too."""
    keep, changed, lists, times = [], {}, {}, {}
    for key, signature in current.items():
        old = previous.get(key)
        if signature == old:
            keep.append(key)
        elif isinstance(signature, dict) and isinstance(old, dict) and signature["body"] == old.get("body"):
            times[key] = _split_times(data[key])[1]
        elif isinstance(signature, list) and isinstance(old, list):
            positions = {digest: index for index, digest in enumerate(old)}
            lists[key] = [positions.get(digest, row) for digest, row in zip(signature, data[key])]
        else:
            changed[key] = data[key]
    return {"keep": keep, "changed": changed, "lists": lists, **({"times": times} if times else {})}


def page_response(request: Request, state_dir: Path, kind: str, data: dict) -> JSONResponse:
    """Always project with current permissions before comparing representations.

    The latest digest manifest per view survives Web restarts. A missing or
    competing checkpoint only costs a full response. No event position is
    inferred from a filtered page, and a cursor never authorizes an action.
    """
    if request.headers.get("x-zf-view") != "v1":
        return JSONResponse(data)
    headers = {"Cache-Control": "private, no-store", "Vary": "X-ZF-View, X-ZF-After"}
    scope = [kind, request.url.path, request.url.query, str(state_dir.resolve())]
    current = _manifest(data)
    cursor = _digest([scope, current])
    after = request.headers.get("x-zf-after", "")
    key = f"page-v1:{kind}"
    previous = None
    try:
        saved = read_model.get_cached_projection(state_dir, key) or {}
        old = saved.get("manifest")
        if isinstance(old, dict) and after and _digest([scope, old]) == after:
            previous = old
        if current != old:
            read_model.set_cached_projection(state_dir, key, kind="page-v1", source_seq=0,
                                             payload={"manifest": current}, timeout=0.025)
    except (OSError, sqlite3.Error, ValueError, TypeError):
        # A disposable projection must not prevent a canonical read.
        return JSONResponse(data, headers=headers)
    headers["X-ZF-Cursor"] = cursor
    if previous is not None:
        headers["X-ZF-Base"] = after
        return JSONResponse(_patch(data, current, previous), headers=headers)
    return JSONResponse(data, headers=headers)
