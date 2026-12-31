"""Kernel recovery of external provider failures without accepting a worker result."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
from typing import Any

from zf.core.events import ZfEvent
from zf.core.state.locks import locked_path
from zf.core.state.task_attempts import TaskAttemptStore
from zf.runtime.antigravity_outcome import NativeOutcome, latest_outcome
from zf.runtime.antigravity_session_observer import parse_iso_epoch
from zf.runtime.pause_lifecycle import is_dispatch_paused
from zf.runtime.provider_failure import ProviderFailure, from_prompt
from zf.runtime.provider_gate_projection import Hold, ProviderGates
from zf.runtime.provider_interactive_prompt import provider_interactive_prompt_marker
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.task_pipeline_attempt_recovery import is_task_pipeline_attempt, task_attempt_identity


def _native(row: dict, gates: ProviderGates, sessions: dict) -> NativeOutcome | None:
    if row.get("backend") != "antigravity":
        return None
    usage = gates.usage.get(row["attempt_id"])
    session = sessions.get(row["instance_id"], {})
    session_id = ""
    if usage and usage.payload.get("backend") == "antigravity":
        session_id = usage.payload.get("provider_session_id")
    if session.get("backend") == "antigravity" and not session.get("session_id_synthetic"):
        resident = session.get("provider_session_id")
        if resident and session_id and resident != session_id:
            return None
        session_id = resident or session_id
    return latest_outcome(row, session_id) if isinstance(session_id, str) else None


def _sessions(state_dir: Path) -> dict:
    from zf.runtime.pane_probe import _role_session_meta

    return _role_session_meta(state_dir)


def _screen(runtime: Any, row: dict) -> str:
    instance = row["instance_id"]
    try:
        if runtime.transport.is_alive(instance):
            return str(runtime.transport.capture_log(instance, lines=0) or "")
    except Exception:
        pass
    return ""


def _event(row: dict, suffix: str, source: str, **extra: Any) -> ZfEvent:
    return ZfEvent(
        type=f"provider.failure.{suffix}", origin="kernel", task_id=row["task_id"],
        actor="web" if suffix == "recheck_requested" else "orchestrator",
        correlation_id=row["run_id"], causation_id=source,
        payload={**task_attempt_identity(row), "instance_id": row["instance_id"], **extra},
    )


def _detect(runtime: Any, row: dict, gates: ProviderGates, failure: ProviderFailure,
            native: NativeOutcome | None) -> None:
    config = getattr(getattr(runtime.config, "runtime", None), "provider_recovery", None)
    key = row["attempt_id"]
    usage = gates.usage.get(key)
    alias = getattr(config, "account_aliases", {}).get(row["instance_id"])
    if not alias and usage and usage.payload.get("backend") == row["backend"]:
        alias = usage.payload.get("account_alias")
    scope = f"account:{alias}" if alias else f"instance:{row['instance_id']}"
    if failure.kind == "quota":
        scope += ":" + str(usage.payload.get("model") if usage else row["instance_id"])
    eligible = bool(native and is_task_pipeline_attempt(row) and failure.reusable and failure.kind in {
        "verification", "authentication", "quota", "network",
    })
    auto = bool(eligible and failure.kind == "quota" and failure.reset_at
                and getattr(config, "auto_resume_quota", False) and key not in gates.retried)
    runtime.event_writer.append(_event(
        row, "detected", gates.sent[key].id, backend=row["backend"], kind=failure.kind,
        code=failure.code, retryable=failure.retryable, reusable=failure.reusable,
        reset_at=failure.reset_at, auto_retry=auto, can_verify=bool(failure.verification_url),
        can_recheck=eligible, account_scope=hashlib.sha256(scope.encode()).hexdigest(),
        conversation=native.conversation if native else "", step=native.index if native else -1,
        fingerprint=native.fingerprint if native else "",
    ))


def _same_error(native: NativeOutcome | None, p: dict) -> bool:
    return bool(native and native.failure and native.failure.code == p["code"]
                and native.conversation == p["conversation"] and native.index == p["step"]
                and native.fingerprint == p.get("fingerprint"))


def _current(row: dict | None, gates: ProviderGates) -> bool:
    return bool(row and gates.bound(row)
                and parse_iso_epoch(row.get("lease_expires_at")) > datetime.now(timezone.utc).timestamp())


def _retry(runtime: Any, store: TaskAttemptStore, row: dict, hold: Hold) -> int:
    """Claim once before transport. A crash after claim never replays external input."""
    from zf.runtime.provider_interactive_prompt import authorized_recheck, idle_prompt
    from zf.runtime.task_attempt_continuation import validate_task_continuation
    from zf.runtime.transport import DispatchContext

    instance = row["instance_id"]
    run = row["run_id"]
    key = row["attempt_id"]
    with locked_path(store.path.parent / "provider_recovery"):
        events = runtime.event_log.read_all()
        gates = ProviderGates(events)
        current = gates.active.get(key)
        entry = build_run_admission_projection(events).runs.get(run)
        if (not current or current.event.id != hold.event.id or current.state != hold.state
                or not entry or entry.status != "running"
                or is_dispatch_paused(store.path.parent, events=events)):
            return 0
        row = store.current_for_attempt(task_id=row["task_id"], attempt_id=key)
        if not _current(row, gates) or row["attempt_id"] != key:
            return 0
        p = hold.event.payload
        native = _native(row, gates, _sessions(store.path.parent))
        if not _same_error(native, p):
            return 0
        screen = _screen(runtime, row)
        if not idle_prompt(screen, p["code"]):
            return 0
        task = runtime.task_store.get(row["task_id"])
        role = runtime._find_role_by_instance(instance)
        if not role or not task or not is_task_pipeline_attempt(row):
            return 0
        try:
            validate_task_continuation(runtime, instance, DispatchContext(
                run_id=run, task_id=task.id, dispatch_id=row["dispatch_id"], operation_id=row["operation_id"],
                attempt_id=key, lease_id=row["lease_id"], instance_id=instance, continuation=True,
            ))
        except RuntimeError:
            return 0
        claim = _event(row, "retry_started", hold.event.id, automatic=hold.state == "waiting")
        runtime.event_writer.append(claim)
    try:
        with authorized_recheck(instance, screen):
            runtime._request_terminal_completion_nudge(
                role=role, task=task, dispatch_id=row["dispatch_id"], reason="provider_recheck",
                causation_id=claim.id, correlation_id=run,
            )
    except Exception:
        # The transport outcome may be ambiguous. Never repeat the send.
        pass
    if not any(e.type == "worker.stuck.recovered" and e.origin == "kernel"
               and e.causation_id == claim.id and e.payload.get("prompt_injected") is True
               for e in runtime.event_log.read_all()):
        runtime.event_writer.append(_event(row, "retry_failed", hold.event.id))
    return 1


def reconcile_provider_failures(runtime: Any, store: TaskAttemptStore, events: list[ZfEvent]) -> int:
    """Detect before expiry. Waiting does not emit a heartbeat or advance workflow state."""
    from zf.runtime.task_attempt_runtime import _lease_expiry

    rows = [r for r in store.current_rows() if r.get("status") == "sent"
            and r.get("backend") in {"antigravity", "codex", "claude", "claude-code"}]
    if not rows:
        return 0
    gates = ProviderGates(events)
    rows = [r for r in rows if _current(r, gates)]
    if not rows:
        return 0
    admission = None
    sessions = _sessions(store.path.parent) if any(r["backend"] == "antigravity" for r in rows) else {}
    changed = 0
    now = datetime.now(timezone.utc)
    for row in rows:
        key = row["attempt_id"]
        hold = gates.active.get(key)
        native = _native(row, gates, sessions)
        failure = native.failure if native else None
        if not native and (not hold or not hold.event.payload["conversation"]):
            screen = _screen(runtime, row)
            failure = from_prompt(provider_interactive_prompt_marker(screen, backend=row["backend"]))
        if not hold and not failure:
            continue
        admission = admission or build_run_admission_projection(events)
        entry = admission.runs.get(row["run_id"])
        if not entry or entry.status not in {"running", "paused"}:
            continue
        try:
            if not runtime.transport.is_alive(row["instance_id"]):
                continue
        except Exception:
            continue
        expires = _lease_expiry(runtime, now)
        if parse_iso_epoch(row["lease_expires_at"]) - now.timestamp() < (parse_iso_epoch(expires) - now.timestamp()) / 2:
            store.renew_lease(key, updated_at=now.isoformat(), lease_expires_at=expires)
        if failure and (not hold or (native and not _same_error(native, hold.event.payload))):
            _detect(runtime, row, gates, failure, native)
            changed += 1
            continue
        if not hold:
            continue
        p = hold.event.payload
        usage = gates.usage.get(key)
        # A delayed usage receipt from before the failure cannot clear a screen-only warning.
        progressed = (not p["conversation"] and not failure and usage
                      and usage.payload.get("backend") == row["backend"]
                      and parse_iso_epoch(usage.payload.get("usage_timestamp")) > parse_iso_epoch(hold.event.ts))
        if progressed or (native and native.resumed(p)):
            runtime.event_writer.append(_event(row, "resolved", hold.event.id))
            changed += 1
        elif (p["can_recheck"] and _same_error(native, p) and (
                hold.state == "requested" or (hold.state == "waiting" and p["auto_retry"]
                and key not in gates.retried and 0 < parse_iso_epoch(p["reset_at"]) <= now.timestamp()))):
            changed += _retry(runtime, store, row, hold)
    return changed


def provider_action(state_dir: Path, log: Any, writer: Any, action: str, payload: dict) -> dict:
    """A browser can request revalidation but cannot complete the hold or send input."""
    stale = {"ok": False, "_status_code": 409, "status": "provider_wait_changed"}
    with locked_path(state_dir / "provider_recovery"):
        events = log.read_all()
        gates = ProviderGates(events)
        run = payload.get("run_id")
        hold = next((item for item in gates.active.values()
                     if item.event.id == payload.get("event_id") and item.event.correlation_id == run), None)
        if not hold:
            return stale
        entry = build_run_admission_projection(events).runs.get(run)
        if not entry or entry.status not in {"running", "paused"}:
            return stale
        p = hold.event.payload
        store = TaskAttemptStore(state_dir / "task_attempts.json")
        row = store.current_for_attempt(task_id=p["task_id"], attempt_id=p["attempt_id"])
        if not _current(row, gates) or row["attempt_id"] != p["attempt_id"]:
            return stale
        native = _native(row, gates, _sessions(state_dir))
        if not _same_error(native, p):
            return stale
        if action == "provider-verification-link":
            if p["can_verify"] and native.failure.verification_url:
                return {"ok": True, "status": "available", "verification_url": native.failure.verification_url}
            return stale
        if (action != "provider-recheck" or not p["can_recheck"] or entry.status != "running"
                or is_dispatch_paused(state_dir, events=events)):
            return stale
        if p["kind"] == "quota" and parse_iso_epoch(p["reset_at"]) > datetime.now(timezone.utc).timestamp():
            return {"ok": False, "_status_code": 409, "status": "quota_not_reset"}
        if hold.state == "waiting":
            writer.append(_event(row, "recheck_requested", hold.event.id))
        return {"ok": True, "status": "requested" if hold.state == "waiting" else hold.state}


def provider_blocks_success(state_dir: Path, events: list[ZfEvent], run: str, operation: str) -> bool:
    """Cover both replay and the window before the next scheduler poll."""
    if not run or not operation:
        return False
    rows = [row for row in TaskAttemptStore(state_dir / "task_attempts.json").current_rows()
            if row.get("status") == "sent" and row.get("run_id") == run and row.get("operation_id") == operation]
    if not rows:
        return False
    gates = ProviderGates(events)
    for row in rows:
        if not gates.bound(row):
            continue
        native = _native(row, gates, _sessions(state_dir)) if row.get("backend") == "antigravity" else None
        hold = gates.active.get(row["attempt_id"])
        if native and native.failure:
            return True
        if hold and not (native and native.resumed(hold.event.payload)):
            return True
    return False
