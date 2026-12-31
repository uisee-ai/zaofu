"""Body-free, installation-scoped diagnostics for the most recent synchronization cycle."""

import json
import logging
import sqlite3
import time

from zf.integrations.controller.installation import private_read

log = logging.getLogger(__name__)
FILE = "sync-diagnostics.json"
WIRE_FIELDS = ("last_result", "last_attempt_at", "last_success_at", "last_error_at", "last_error",
               "last_duration_ms")
FIELDS = (*WIRE_FIELDS, "pending_records", "oldest_pending_at")


def failure_category(exc: Exception) -> str:
    import httpx2

    from zf.integrations.controller.runtime_settings import PolicyNotApplied

    if isinstance(exc, PolicyNotApplied):
        return "policy"
    if isinstance(exc, httpx2.HTTPStatusError):
        return "identity" if exc.response.status_code in (401, 403) else "http"
    if isinstance(exc, (TimeoutError, httpx2.TransportError)):
        return "transport"
    if isinstance(exc, (ValueError, KeyError)):
        return "validation"
    if isinstance(exc, (OSError, sqlite3.Error)):
        return "storage"
    return "sync"


def previous(installation, credentials) -> dict:
    try:
        stored = json.loads(private_read(installation.path / FILE))
    except FileNotFoundError:
        return {}
    except (ValueError, OSError):
        log.warning("Connector diagnostic snapshot unavailable")
        return {}
    if (not isinstance(stored, dict) or stored.get("deployment_id") != credentials["deployment_id"]
            or stored.get("generation") != credentials["generation"]):
        return {}
    # A damaged diagnostic file must never inject free text into an otherwise deliverable heartbeat.
    if stored.get("last_result") not in ("success", "partial", "failed"):
        return {}
    if stored.get("last_error") not in (None, "policy", "identity", "http", "transport", "validation", "storage",
                                        "sync", "project_delivery", "backlog", "quarantine", "health_delivery"):
        return {}
    for key in ("last_attempt_at", "last_duration_ms", "last_success_at", "last_error_at", "pending_records"):
        value = stored.get(key)
        if value is None and key not in ("last_attempt_at", "last_duration_ms"):
            continue
        if type(value) is not int or value < 0:
            return {}
    oldest = stored.get("oldest_pending_at")
    if oldest is not None and (type(oldest) not in (int, float) or oldest < 0):
        return {}
    return {k: stored[k] for k in FIELDS if stored.get(k) is not None}


def finish(installation, credentials, prior, attempt, started, *, result=None, error=None) -> None:
    snapshot = dict(prior, last_attempt_at=attempt, last_duration_ms=int((time.monotonic() - started) * 1000))
    if result is None:
        snapshot.pop("pending_records", None)
        snapshot.pop("oldest_pending_at", None)
    else:
        projects = result["projects"]
        queues = [result["deployment_outbox"], *projects]
        snapshot["pending_records"] = sum(q["pending_records"] for q in queues)
        snapshot["oldest_pending_at"] = min((q["oldest_pending"] for q in queues if q.get("oldest_pending")), default=None)
        if result.get("policy_error"):
            error = "policy"
        elif any(p["status"] == "delivery_failed" for p in projects):
            error = "project_delivery"
        elif any(p.get("collection_deferred") for p in projects):
            error = "backlog"
        elif result["status"] != "synchronized":
            error = "quarantine"
        elif result.get("health_delivery_failures"):
            error = "health_delivery"
    if error:
        snapshot.update(last_result="partial" if result is not None else "failed", last_error=error, last_error_at=int(time.time()))
        if result is not None:
            log.warning("Connector sync incomplete (%s)", error)
    else:
        snapshot.update(last_result="success", last_success_at=int(time.time()))
    try:
        installation.write(FILE, dict(snapshot, deployment_id=credentials["deployment_id"], generation=credentials["generation"]))
    except (ValueError, OSError):
        log.warning("Connector diagnostic snapshot could not be saved")
