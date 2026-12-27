"""Provider turn lifecycle reconstruction for deterministic liveness fences."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.runtime.event_window import read_runtime_events


def uses_dispatch_turn(backend: str) -> bool:
    from zf.core.config.provider_registry import target_workflow_backends

    return backend in (set(target_workflow_backends()) - {"codex"}) | {"claude"}


def heartbeat_provider_turn(runtime: Any, instance_id: str) -> dict[str, object] | None:
    """Anchor a typed reader's bounded sweep grace to its own live dispatch."""
    from zf.runtime.reader_stuck_recovery import live_reader_dispatch

    role = next((r for r in runtime.all_roles() if r.instance_id == instance_id), None)
    if role is None or role.role_kind != "reader" or not uses_dispatch_turn(role.backend):
        return runtime._active_provider_turn(instance_id)
    child = runtime._active_fanout_child_for_instance(instance_id)
    if not child or not child.get("operation_id"):
        return runtime._active_provider_turn(instance_id)

    # A PRD anchor can still be todo. Its latest dispatch may belong to a sibling.
    dispatch = live_reader_dispatch(runtime, role, child)
    if dispatch is None or not dispatch.payload.get("run_id"):
        return None
    turn = dispatch_turn(role.backend, dispatch)
    age = turn["age_s"]
    if not isinstance(age, (float, int)) or age < 0:
        return None
    return turn


def reader_activity_expiry(
    runtime: Any, row: dict, *, regular: str, observed_at: datetime | None,
) -> str:
    """Align an authenticated Reader load with its dispatch-based turn deadline."""
    backend = row.get("backend")
    if row.get("status") != "sent" or not backend or not uses_dispatch_turn(backend):
        return regular
    sent = _parse_event_ts(row.get("sent_at"))
    previous = _parse_event_ts(row.get("lease_expires_at"))
    if not sent or not previous:
        return regular
    # A shorter ordinary heartbeat must not undo a previously verified floor.
    if previous >= datetime.fromisoformat(regular):
        return row["lease_expires_at"]
    if observed_at is None or not sent <= observed_at < previous:
        return regular

    instance = row["instance_id"]
    role = runtime._find_role_by_instance(instance)
    if not role or role.role_kind != "reader" or role.backend != backend:
        return regular
    # Start at the original send. A later read or replay cannot move this bound.
    deadline = sent + timedelta(seconds=runtime._provider_turn_stuck_grace_seconds(instance))
    if deadline <= datetime.fromisoformat(regular):
        return regular
    from zf.runtime.reader_stuck_recovery import live_reader_dispatch

    child = runtime._active_fanout_child_for_instance(instance)
    if not child or child.get("operation_id") != row["operation_id"]:
        return regular
    dispatch = live_reader_dispatch(runtime, role, child)
    if not dispatch or any(dispatch.payload.get(key) != row[field] for key, field in (
        ("run_id", "dispatch_id"), ("workflow_run_id", "run_id"),
        ("task_id", "task_id"), ("lease_id", "lease_id"),
    )):
        return regular
    return deadline.isoformat()


def dispatch_turn(backend: str, dispatch: ZfEvent) -> dict[str, object]:
    """Describe the provider turn without advancing the worker's heartbeat."""
    payload = dispatch.payload if isinstance(dispatch.payload, dict) else {}
    started = _parse_event_ts(dispatch.ts)
    return {
        "provider": backend,
        "session_id": "",
        "turn_id": str(payload.get("run_id") or payload.get("dispatch_id") or dispatch.id),
        "started_at": dispatch.ts,
        "age_s": (datetime.now(timezone.utc) - started).total_seconds() if started else None,
    }


def active_codex_turn(
    event_log: EventLog,
    state_dir: Path,
    instance_id: str,
) -> dict[str, object] | None:
    """Return the newest open Codex turn for a worker, if any."""

    try:
        events = read_runtime_events(event_log, state_dir)
    except Exception:
        return None

    return active_codex_turn_from_events(events, instance_id)


def active_codex_turn_from_events(
    events: Iterable[ZfEvent], instance_id: str, *, require_unique: bool = False,
) -> dict[str, object] | None:
    """Reconstruct an open turn from an already loaded event window."""

    active: dict[tuple[str, str], ZfEvent] = {}
    recycling_turns: set[tuple[str, str]] | None = None
    cancellations: dict[str, str] = {}
    stopping_turns: dict[tuple[str, ...], set[tuple[str, str]]] = {}
    for event in events:
        if event.type == "loop.stopped":
            active.clear()
            recycling_turns = None
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if event.origin == "kernel" and event.type in {"fanout.cancelled", "run.cancelled"}:
            cancellations[event.id] = event.type
        stop_key = _confirmed_stop_key(event, instance_id, cancellations)
        if stop_key is not None:
            if payload.get("to") == "cancelling":
                stopping_turns[stop_key] = set(active)
            elif payload.get("to") == "idle" and payload.get("provider_stop_confirmed") is True:
                for key in stopping_turns.pop(stop_key, set()):
                    active.pop(key, None)
        if (
            event.type == "role.lifecycle.suspended"
            and event.origin == "kernel"
            and event.actor == "orchestrator"
            and payload.get("instance_id") == instance_id
            and payload.get("reason") == "task_stage_session_archived"
            and payload.get("preserve_session") is False
        ):
            # Terminal archival has stopped the transport and rotated its
            # session. A killed provider cannot emit the old turn's stop hook.
            active.clear()
            recycling_turns = None
            continue
        if (
            event.type == "worker.launch_artifact.written"
            and str(payload.get("instance_id") or "") == instance_id
        ):
            active.clear()
            recycling_turns = None
            continue
        if (
            event.type == "role.lifecycle.dormant"
            and str(payload.get("instance_id") or "") == instance_id
        ):
            active.clear()
            recycling_turns = None
            continue
        if event.actor != instance_id:
            continue
        if event.type not in {
            "codex.hook.user_prompt_submit",
            "codex.hook.stop",
            "provider.turn.closed",
            "worker.respawned",
            "worker.recycling",
            "worker.recycled",
        }:
            continue
        if event.type == "worker.respawned":
            active.clear()
            recycling_turns = None
            continue
        if event.type == "worker.recycling":
            recycling_turns = set(active)
            continue
        if event.type == "worker.recycled":
            if recycling_turns is None:
                active.clear()
            else:
                for key in recycling_turns:
                    active.pop(key, None)
            recycling_turns = None
            continue
        session_id = str(payload.get("session_id") or "").strip()
        turn_id = str(payload.get("turn_id") or "").strip()
        if event.type == "provider.turn.closed":
            if str(payload.get("backend") or "") != "codex" or not turn_id:
                continue
            for key in list(active):
                if key[1] == turn_id:
                    active.pop(key, None)
            continue
        if not session_id:
            continue
        if event.type == "codex.hook.user_prompt_submit":
            if turn_id:
                active[(session_id, turn_id)] = event
            continue
        if turn_id:
            active.pop((session_id, turn_id), None)
        else:
            for key in list(active):
                if key[0] == session_id:
                    active.pop(key, None)

    if not active or (require_unique and len(active) != 1):
        return None

    latest_key, latest_event = max(
        active.items(),
        key=lambda item: _parse_event_ts(item[1].ts)
        or datetime.min.replace(tzinfo=timezone.utc),
    )
    started_at = _parse_event_ts(latest_event.ts)
    age_s = None
    if started_at is not None:
        age_s = (datetime.now(timezone.utc) - started_at).total_seconds()
    return {
        "session_id": latest_key[0],
        "turn_id": latest_key[1],
        "started_at": latest_event.ts,
        "age_s": age_s,
    }


def _confirmed_stop_key(
    event: ZfEvent, instance_id: str, cancellations: dict[str, str],
) -> tuple[str, ...] | None:
    """Pair only kernel cancellation receipts; preserve turns born during stop."""
    p = event.payload if isinstance(event.payload, dict) else {}
    if (event.type != "worker.state.changed" or event.origin != "kernel"
            or event.actor != instance_id or p.get("instance_id") != instance_id):
        return None
    sources = {
        "superseded_reader_fanout_closeout": ("fanout_cancelled_event_id", "fanout.cancelled"),
        "run_cancel_reconciliation": ("run_cancelled_event_id", "run.cancelled"),
    }
    source = p.get("source")
    if not isinstance(source, str) or source not in sources:
        return None
    cancel_key, cancel_type = sources[source]
    fields = ("dispatch_id", "operation_id", "request_hash", "active_attempt_id", cancel_key)
    values = tuple(p.get(key) for key in fields)
    if (not all(isinstance(value, str) and value for value in values)
            or cancellations.get(values[-1]) != cancel_type):
        return None
    return (source, *values)


def _parse_event_ts(value: object) -> datetime | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


__all__ = [
    "active_codex_turn", "active_codex_turn_from_events", "dispatch_turn",
    "heartbeat_provider_turn", "uses_dispatch_turn",
]
