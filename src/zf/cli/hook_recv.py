"""zf hook-recv — bridge Claude Code hooks into zaofu events.jsonl.

Invoked by Stop / PreToolUse / PostToolUse hooks configured in
``.zf/hooks/settings.json``. Reads the hook JSON payload from stdin,
resolves the session_id back to the zaofu instance_id via
RoleSessionRegistry, and appends a ZfEvent.

LH-3 hardening:
  * **T2 — dead_letter + write_failed**: when EventLog.append raises
    (disk full / permission / corruption), the payload is persisted to
    .zf/hooks/dead_letter.jsonl. A `hook.write_failed` marker is queued
    in .zf/hooks/write_failed_queue.jsonl and flushed into events.jsonl
    by the next successful append so the orchestrator sees the outage.
  * **T3 — causation_id**: the new event inherits the id of the actor's
    most recent active dispatch so trace commands can follow the chain.
    Bound idle/post-terminal roles remain taskless telemetry; only an
    unresolved provider session emits a deduplicated `hook.orphan_event`.

Design notes:
  - Short-lived subprocess per hook invocation; keep deps small.
  - Failures must NEVER abort the hook (a hook exit != 0 blocks the
    Claude turn). All exceptions → log + exit 0.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from pathlib import Path

from zf.core.config.loader import ConfigError
from zf.core.config.project_context import resolve_project_context
from zf.core.config.schema import ZfConfig
from zf.core.events.factory import EventSigningConfigError, event_log_from_project
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.cli.hook_dispatch_context import (
    _fanout_key, _fanout_terminal_keys, _latest_active_dispatch_for_actor,
)
from zf.cli.hook_reader_guard import (
    evaluate_reader_readonly_guard as _evaluate_reader_readonly_guard,
    evaluate_runtime_write_guard as _evaluate_runtime_write_guard,
    resolve_non_codex_hook_actor as _resolve_non_codex_hook_actor,
)
from zf.cli.hook_workdir_guard import (
    bash_command_looks_mutating as _bash_command_looks_mutating,
    workdir_scope_frames as _workdir_scope_frames,
    evaluate_workdir_write_guard as _evaluate_workdir_write_guard,
    is_authorized_result_scratch_target as _is_authorized_result_scratch_target,
    runtime_write_guard_text as _runtime_write_guard_text,
    tool_input_digest as _tool_input_digest,
    write_target_operations as _write_target_operations,
    write_target_paths as _write_target_paths,
)
from zf.runtime.provider_stop import classify_provider_stop
from zf.cli.hook_context_events import HookEventWriter, hook_context_events
from zf.runtime.result_submit import authorized_operation_workdir_write_scopes as _operation_write_scopes


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "hook-recv",
        help=(
            "Bridge a Claude Code hook to zaofu events.jsonl. "
            "Reads hook JSON from stdin."
        ),
    )
    parser.add_argument(
        "--event",
        required=True,
        help="Event type to emit (e.g. orchestrator.round.complete).",
    )
    parser.add_argument(
        "--state-dir",
        default=None,
        help="Path to zaofu state dir. Default project.state_dir from zf.yaml, else .zf.",
    )
    parser.add_argument(
        "--backend",
        default="",
        choices=["", "claude-code", "codex", "dsh", "qoder", "antigravity"],
        help=(
            "Backend origin of this hook (claude-code / codex / dsh / qoder / antigravity). "
            "Selects the payload-field extractor and native session binding."
        ),
    )
    parser.add_argument(
        "--require-env-token",
        action="store_true",
        default=False,
        help="Stateless shared-home shim mode: silently exit 0 when ZF_HOOK_TOKEN/ZF_STATE_DIR are absent.",
    )
    parser.set_defaults(func=run)


def _tool_response_threshold_bytes() -> int:
    import os
    from zf.runtime.ledger_slimming import DEFAULT_HOOK_TOOL_RESPONSE_THRESHOLD_BYTES

    raw = os.environ.get("ZF_HOOK_TOOL_RESPONSE_THRESHOLD_BYTES", "").strip()
    try:
        parsed = int(raw)
    except ValueError:
        return DEFAULT_HOOK_TOOL_RESPONSE_THRESHOLD_BYTES
    return parsed if parsed > 0 else DEFAULT_HOOK_TOOL_RESPONSE_THRESHOLD_BYTES


def _log_error(state_dir: Path, message: str) -> None:
    """Structured JSON log line to .zf/hooks/errors.log (never raises)."""
    try:
        logs = state_dir / "hooks"
        logs.mkdir(parents=True, exist_ok=True)
        entry = {"ts": time.time(), "message": message}
        with (logs / "errors.log").open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _dead_letter(state_dir: Path, event_type: str, payload: dict,
                 reason: str) -> None:
    """T2: persist the would-be event to dead_letter when append fails."""
    try:
        hooks_dir = state_dir / "hooks"
        hooks_dir.mkdir(parents=True, exist_ok=True)
        with (hooks_dir / "dead_letter.jsonl").open("a") as f:
            f.write(json.dumps({
                "ts": time.time(),
                "event_type": event_type,
                "payload": payload,
                "reason": reason,
            }, ensure_ascii=False) + "\n")
    except Exception:
        pass


_WRITE_FAILED_QUEUE = "write_failed_queue.jsonl"


def _queue_write_failed(state_dir: Path, reason: str) -> None:
    """T2: record a pending hook.write_failed to flush on next success."""
    try:
        hooks_dir = state_dir / "hooks"
        hooks_dir.mkdir(parents=True, exist_ok=True)
        with (hooks_dir / _WRITE_FAILED_QUEUE).open("a") as f:
            f.write(json.dumps(
                {"ts": time.time(), "reason": reason},
                ensure_ascii=False,
            ) + "\n")
    except Exception:
        pass


def _flush_write_failed_queue(state_dir: Path, event_writer: EventWriter) -> None:
    """T2: append queued hook.write_failed markers once writing works
    again. On re-failure the queue stays — will try again next hook."""
    q = state_dir / "hooks" / _WRITE_FAILED_QUEUE
    if not q.exists():
        return
    lines = [l for l in q.read_text().splitlines() if l.strip()]
    if not lines:
        try:
            q.unlink()
        except Exception:
            pass
        return
    survived: list[str] = []
    for line in lines:
        try:
            entry = json.loads(line)
            event_writer.append(ZfEvent(
                type="hook.write_failed",
                actor="zf-cli",
                payload={"reason": entry.get("reason", ""),
                         "queued_at": entry.get("ts", 0)},
            ))
        except Exception:
            survived.append(line)
    if survived:
        q.write_text("\n".join(survived) + "\n")
    else:
        try:
            q.unlink()
        except Exception:
            pass


_ORCHESTRATOR_ACTORS = frozenset({"unknown", "zf-cli", "orchestrator"})


def _should_check_causation(actor: str) -> bool:
    """Only worker / unresolved-worker hooks need task causation lookup.

    orchestrator / zf-cli / "unknown" hooks never carry a dispatched
    task context, so skip the scan (and skip orphan flagging) for them.
    ``unresolved:<prefix>`` does try — the actor was supposed to be a
    worker but the registry didn't match, which itself is useful orphan
    signal.
    """
    if not actor:
        return False
    if actor in _ORCHESTRATOR_ACTORS:
        return False
    return True


def _codex_actor_from_transcript_path(
    state_dir: Path,
    payload: dict,
) -> tuple[str, Path] | None:
    """Resolve Codex hook actor from role-local transcript_path.

    Codex hook payloads include the runtime ``transcript_path``. In ZaoFu that
    path should be under ``<state_dir>/workdirs/<instance>/codex-home``. This
    is stronger evidence than a registry lookup during early turns because the
    background Codex session observer may not have cached the UUID yet.
    """
    raw_path = payload.get("transcript_path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    transcript_path = Path(raw_path)
    if not transcript_path.is_absolute():
        return None
    state_root = state_dir if state_dir.is_absolute() else Path.cwd() / state_dir
    try:
        relative = transcript_path.relative_to(state_root / "workdirs")
    except ValueError:
        return None
    parts = relative.parts
    if len(parts) < 3 or parts[1] != "codex-home":
        return None
    instance_id = parts[0]
    if not instance_id or instance_id in {".", ".."}:
        return None
    return instance_id, transcript_path


def _resolve_hook_actor(
    *,
    state_dir: Path,
    project_root: Path,
    event_type: str,
    payload: dict,
    session_id: str,
) -> str:
    actor = "unknown"
    registry: RoleSessionRegistry | None = None
    if session_id:
        try:
            registry = RoleSessionRegistry(
                state_dir / "role_sessions.yaml",
                project_root=str(project_root),
            )
            resolved = registry.get_instance_by_uuid(session_id)
            actor = resolved or f"unresolved:{session_id[:8]}"
        except Exception as e:
            _log_error(state_dir, f"hook-recv: registry lookup failed: {e}")

    if event_type.startswith("codex.hook."):
        import os

        transcript_actor = _codex_actor_from_transcript_path(state_dir, payload)
        bind_path: Path | None = None
        if transcript_actor is not None:
            actor, bind_path = transcript_actor
        else:
            env_instance = str(os.environ.get("ZF_ROLE_INSTANCE") or os.environ.get("ZF_HOOK_TOKEN") or "").strip()
            if env_instance:
                actor = env_instance
                raw_tp = payload.get("transcript_path")
                if isinstance(raw_tp, str) and raw_tp.strip() and Path(raw_tp).is_absolute():
                    bind_path = Path(raw_tp)
        if session_id and (transcript_actor is not None or (actor not in {"", "unknown"} and not actor.startswith("unresolved:"))):
            try:
                registry = registry or RoleSessionRegistry(
                    state_dir / "role_sessions.yaml",
                    project_root=str(project_root),
                )
                registry.bind_codex_session(
                    actor,
                    session_id,
                    session_path=bind_path,
                    observed_from="hook",
                )
            except Exception as e:
                _log_error(
                    state_dir,
                    f"hook-recv: codex hook session bind failed: {e}",
                )

    if event_type.startswith(("claude.hook.", "provider.hook.", "dsh.hook.", "qoder.hook.")):
        actor = _resolve_non_codex_hook_actor(state_dir=state_dir, payload=payload, actor=actor)
    elif actor == "unknown" or actor.startswith("unresolved:"):
        import os

        env_instance = str(os.environ.get("ZF_ROLE_INSTANCE") or os.environ.get("ZF_HOOK_TOKEN") or "").strip()
        if env_instance:
            actor = env_instance

    return actor


def _resolve_causation(
    state_dir: Path, actor: str, event_log: EventLog,
) -> str | None:
    """T3: find the most recent active dispatch event for this actor
    and return its id as the new event's causation_id.

    Hot path under Codex: hundreds of hooks per worker turn each call
    this. Prefer the EventLog's in-process index when available so we
    don't replay the full log per hook. Fall back to a reverse scan
    only when the index has not observed the actor yet (cold start /
    external writer) or when the latest indexed dispatch is a fanout
    child whose terminal state must be checked against later events.
    """
    if not _should_check_causation(actor):
        return None
    index = getattr(event_log, "index", None)
    if index is not None:
        cached = index.latest_dispatch_event_for_actor(actor)
        if cached is not None:
            if cached.type == "task.pipeline.stage.dispatched":
                return _latest_active_dispatch_for_actor(hook_context_events(event_log), actor)
            if cached.type == "task.dispatched":
                return cached.id
            if cached.type == "fanout.child.dispatched":
                try:
                    events = hook_context_events(event_log)
                except Exception:
                    return cached.id
                if _fanout_dispatch_is_active(events, cached):
                    return cached.id
                return _latest_active_dispatch_for_actor(events, actor)
            if cached.type == "fanout.synth.dispatched":
                # B3 (R25 ISSUE-005): synth hooks resolved no causation
                # because this type was unknown here — every synth hook
                # went orphan and the synth looked dead for 40min.
                try:
                    events = hook_context_events(event_log)
                except Exception:
                    return cached.id
                if _synth_dispatch_is_active(events, cached):
                    return cached.id
                return _latest_active_dispatch_for_actor(events, actor)
    try:
        return _latest_active_dispatch_for_actor(hook_context_events(event_log), actor)
    except Exception:
        return None
    return None


def _hook_context_state(
    *,
    actor: str,
    causation_id: str | None,
    completed_tail_quiesced: bool,
) -> str:
    if causation_id:
        return "active_task"
    if completed_tail_quiesced:
        return "post_terminal"
    if actor.startswith("unresolved:"):
        return "unresolved"
    if actor in _ORCHESTRATOR_ACTORS:
        return "control_plane"
    return "bound_idle"


def _orphan_already_recorded(event_log: EventLog, *, session_id: str) -> bool:
    if not session_id:
        return False
    try:
        for event in reversed(hook_context_events(event_log)):
            if event.type != "hook.orphan_event":
                continue
            payload = event.payload if isinstance(event.payload, dict) else {}
            if str(payload.get("session_id") or "") == session_id:
                return True
    except Exception:
        return False
    return False


def _synth_dispatch_is_active(
    events: list[ZfEvent],
    dispatch: ZfEvent,
) -> bool:
    """B3: a synth dispatch stays active until its fanout's synth or
    aggregate completes (mirrors _fanout_dispatch_is_active for children)."""
    payload = dispatch.payload if isinstance(dispatch.payload, dict) else {}
    fanout_id = str(payload.get("fanout_id") or "")
    if not fanout_id:
        return True
    for event in reversed(events):
        if event.id == dispatch.id:
            break
        if event.type not in {"fanout.synth.completed", "fanout.aggregate.completed"}:
            continue
        event_payload = event.payload if isinstance(event.payload, dict) else {}
        if str(event_payload.get("fanout_id") or "") == fanout_id:
            return False
    return True


def _fanout_dispatch_is_active(
    events: list[ZfEvent],
    dispatch: ZfEvent,
) -> bool:
    payload = dispatch.payload if isinstance(dispatch.payload, dict) else {}
    target_key = _fanout_key(payload)
    if not target_key[0] or not target_key[1]:
        return True
    seen_dispatch = False
    for event in reversed(events):
        if event.id == dispatch.id:
            seen_dispatch = True
            break
        event_payload = event.payload if isinstance(event.payload, dict) else {}
        if event.type in {"fanout.child.completed", "fanout.child.failed"}:
            if target_key in _fanout_terminal_keys(event_payload):
                return False
            if (target_key[0], target_key[1], "") in _fanout_terminal_keys(
                event_payload
            ):
                return False
        elif event.type == "fanout.timed_out":
            fanout_id = str(event_payload.get("fanout_id") or "")
            pending = {str(item or "") for item in event_payload.get("pending_children", []) or []}
            if target_key[0] == fanout_id and target_key[1] in pending:
                return False
    return seen_dispatch


def _evaluate_stop_guard(
    state_dir: Path,
    event_log,
    actor: str,
) -> int:
    """ZF-PWF-STOP-GUARD-001 helper: evaluate stop gates for the
    worker's currently active task and return the hook exit code.

    Exit codes follow Claude Code's hook convention:
    - ``0``: allow stop (no gates missing, or no active task at all)
    - ``2``: block stop (advice printed to stderr)

    Looks up the active task via TaskStore and consults events.jsonl
    for matching success events. On any lookup failure, allows the
    stop (post-hoc kernel discriminator still enforces).
    """
    try:
        from zf.core.task.store import TaskStore
        from zf.runtime.stop_guard import evaluate_stop_gates
    except Exception:
        return 0

    try:
        task_store = TaskStore(state_dir / "kanban.json")
        tasks = task_store.list_all()
    except Exception:
        return 0

    # Find the task currently assigned to this actor / role instance.
    target = None
    for task in tasks:
        if task.assigned_to == actor and task.status == "in_progress":
            target = task
            break
    if target is None:
        return 0

    def _has_success_event(task_id: str, event_type: str) -> bool:
        try:
            for ev in event_log.query(event_type=event_type, task_id=task_id):
                return True
        except Exception:
            return False
        return False

    result = evaluate_stop_gates(target, has_success_event=_has_success_event)
    if not result.blocked:
        return 0
    # Block: print continue advice to stderr per Claude Code Stop hook
    # convention (Codex hook surface is similar).
    print(result.advice, file=sys.stderr)
    return 2


def _active_task_id_for_actor(event_log: EventLog, actor: str) -> str:
    try:
        events = hook_context_events(event_log)
        active_event_id = _latest_active_dispatch_for_actor(events, actor)
        if not active_event_id:
            return ""
        for event in reversed(events):
            if event.id != active_event_id:
                continue
            payload = event.payload if isinstance(event.payload, dict) else {}
            return str(event.task_id or payload.get("task_id") or "")
    except Exception:
        return ""
    return ""


def _active_task_scope(state_dir: Path, task_id: str) -> list[str]:
    """The active task's contract scope (allowed_paths); empty when undefined."""
    try:
        from zf.core.task.store import TaskStore

        task = TaskStore(state_dir / "kanban.json").get(task_id)
    except Exception:
        return []
    if task is None or getattr(task, "contract", None) is None:
        return []
    return [str(p).strip() for p in (task.contract.scope or []) if str(p).strip()]


def _evaluate_allowed_paths_guard(
    *,
    config: ZfConfig | None = None,
    project_root: Path | None = None,
    state_dir: Path,
    event_type: str,
    actor: str,
    event_payload: dict,
    event_log: EventLog,
    event_writer: EventWriter,
    causation_id: str | None,
) -> int:
    """Block a worker write to a file outside its active task's allowed_paths.

    Turns ``allowed_paths`` from a soft briefing convention into a hard mechanism:
    a dev agent that builds ``app/src/api.js`` when the task scopes ``app/server.js``
    is stopped at write time (recoverable — the advice steers the retry) instead of
    only being caught post-hoc at verify/quality after the fanout is already spent.
    Task contract paths and kernel-pinned operation artifact paths are combined.
    Fails open only when neither source defines a scope or targets cannot be parsed.
    """
    if not event_type.endswith(".pre_tool_use"):
        return 0
    if not _should_check_causation(actor):
        return 0
    tool_input = event_payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return 0
    tool_name = str(event_payload.get("tool_name") or "").strip()
    operations = _write_target_operations(
        tool_name, tool_input, cwd=str(event_payload.get("cwd") or "")
    )
    if not operations:
        return 0
    task_id = _active_task_id_for_actor(event_log, actor)
    task_scope = _active_task_scope(state_dir, task_id) if task_id else []
    operation_scope = _operation_write_scopes(
        state_dir, event_log, role_instance=actor, task_id=task_id,
    )
    scope = list(dict.fromkeys([*task_scope, *operation_scope]))
    if not scope:
        return 0

    from zf.runtime.task_refs import _path_allowed_by_scope

    scratch_update_operations = {
        "update", "write", "edit", "multiedit", "notebookedit",
    }

    frames = _workdir_scope_frames(
        state_dir, event_log, actor, [target for _, target in operations],
        str(event_payload.get("cwd") or ""),
        config=config, project_root=project_root, operation_scope=operation_scope,
    )
    offending = sorted({
        target
        for operation, target in operations
        if operation != "mkdir"
        and not (frames[target] is not None and _path_allowed_by_scope(frames[target], scope))
        and not (
            operation in scratch_update_operations
            and _is_authorized_result_scratch_target(
                state_dir,
                event_log=event_log,
                actor=actor,
                target=target,
                cwd=str(event_payload.get("cwd") or ""),
            )
        )
    })
    if not offending:
        return 0
    try:
        event_writer.append(ZfEvent(
            type="worker.scope_write.rejected",
            actor="zf-cli",
            task_id=task_id or None,
            payload={
                "worker": actor,
                "origin_event": event_type,
                "tool_name": tool_name,
                "tool_input_digest": _tool_input_digest(tool_input),
                "command_class": (
                    "mutating_shell"
                    if tool_name.lower() in {"bash", "shell"}
                    else "provider_write"
                ),
                "offending_paths": offending[:10],
                "allowed_paths": scope[:20],
            },
            causation_id=causation_id,
        ))
    except Exception:
        pass
    print(
        "ZaoFu blocked this write: "
        + ", ".join(offending[:5])
        + f" is outside task {task_id or 'operation'} allowed_paths. Write ONLY within: "
        + ", ".join(scope[:20])
        + ". Follow the task file-structure contract exactly.",
        file=sys.stderr,
    )
    return 2


def run(args: argparse.Namespace) -> int:
    import os

    env_state_dir = os.environ.get("ZF_STATE_DIR", "").strip()
    env_hook_token = os.environ.get("ZF_HOOK_TOKEN", "").strip()
    if getattr(args, "require_env_token", False) and (not env_hook_token or not (getattr(args, "state_dir", None) or env_state_dir)):
        return 0
    explicit_state_dir = getattr(args, "state_dir", None) or env_state_dir or None
    config: ZfConfig | None = None
    try:
        context = resolve_project_context(
            explicit_state_dir=explicit_state_dir,
            load_config_with_explicit=True,
        )
        state_dir = context.state_dir
        project_root = context.project_root
        config = context.config
    except ConfigError:
        fallback = explicit_state_dir or ".zf"
        state_dir = Path(fallback)
        if not state_dir.is_absolute():
            state_dir = Path.cwd() / state_dir
        project_root = state_dir.parent

    # 1. Read hook input from stdin (JSON).
    raw = ""
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as e:
        _log_error(state_dir, f"hook-recv: bad stdin JSON: {e}; "
                               f"raw={raw[:200]!r}")
        return 0

    session_id = payload.get("session_id") or ""
    actor = _resolve_hook_actor(
        state_dir=state_dir,
        project_root=project_root,
        event_type=args.event,
        payload=payload,
        session_id=session_id,
    )

    # 2. Build event payload. Keep small — copy only fields reactors use.
    event_payload: dict = {
        "session_id": session_id,
        "hook_event": payload.get("hook_event_name", ""),
    }
    launch_nonce = os.environ.get("ZF_LAUNCH_NONCE", "").strip()
    if launch_nonce:
        event_payload["launch_nonce"] = launch_nonce
    raw_tool_input = payload.get("tool_input") if "tool_input" in payload else None
    for k in ("tool_name", "cwd"):
        if k in payload:
            event_payload[k] = payload[k]
    if "tool_input" in payload:
        from zf.runtime.ledger_slimming import slim_hook_tool_input
        event_payload["tool_input"] = slim_hook_tool_input(raw_tool_input)
    if "tool_response" in payload:
        raw_resp = payload["tool_response"]
        if isinstance(raw_resp, (dict, list)):
            raw_resp = json.dumps(raw_resp, ensure_ascii=False)
        # doc 106 D axis: NEVER head-truncate — pytest/green markers live at
        # the TAIL and the reactor green-check reads them. Oversized responses
        # are externalized to a sidecar ref (head+tail preview stays inline);
        # the truncation fallback below also keeps the tail.
        text = str(raw_resp)
        try:
            from zf.core.security.redaction import redact_obj
            from zf.runtime.agent_session_output import apply_agent_output_contract

            event_payload["tool_response"] = redact_obj(text)
            event_payload = apply_agent_output_contract(
                state_dir,
                event_payload,
                text_keys=("tool_response",),
                threshold_bytes=_tool_response_threshold_bytes(),
                metadata={
                    "source": f"hook:{args.event}",
                    "producer": actor,
                    "run_id": str(payload.get("turn_id") or session_id or "hook"),
                    "part_id": "tool-response",
                    "kind": "tool_response",
                    "message_type": "tool_response",
                },
            )
            refs = event_payload.get("refs")
            raw_ref = refs.get("raw_output") if isinstance(refs, dict) else None
            if isinstance(raw_ref, dict):
                # The complete redacted output remains in the sidecar. Keep a
                # single byte-bounded head/tail preview in the occurrence log.
                encoded = str(event_payload["tool_response"]).encode("utf-8")
                half = max(1, _tool_response_threshold_bytes() // 2)
                if len(encoded) > 2 * half:
                    event_payload["tool_response"] = (
                        encoded[:half].decode("utf-8", errors="ignore")
                        + "\n[... output stored in sidecar ...]\n"
                        + encoded[-half:].decode("utf-8", errors="ignore")
                    )
                for key in ("preview", "head", "tail"):
                    raw_ref.pop(key, None)
        except Exception:
            threshold = _tool_response_threshold_bytes()
            if len(text) > threshold:
                half = max(threshold // 2, 200)
                text = f"{text[:half]}\n[... truncated ...]\n{text[-half:]}"
            event_payload["tool_response"] = text
    if "stop_hook_active" in payload:
        event_payload["stop_hook_active"] = payload["stop_hook_active"]

    # 1202-T2: Codex hook payloads carry extra fields (turn_id,
    # transcript_path, permission_mode) that Claude's do not. Select
    # the extractor by --event namespace (canonical) rather than the
    # --backend hint so payload extraction still works if --backend
    # is omitted by an older hooks.json.
    if args.event.startswith(("codex.hook.", "provider.hook.", "dsh.hook.", "qoder.hook.")):
        for k in ("turn_id", "transcript_path", "permission_mode", "conversation_id"):
            if k in payload:
                event_payload[k] = payload[k]
    backend_arg = str(getattr(args, "backend", "") or "")
    if backend_arg and backend_arg not in {"claude-code", "codex"}:
        event_payload["backend"] = backend_arg
        opaque_sid = str(payload.get("session_id") or payload.get("conversation_id") or "").strip()
        if opaque_sid and actor and actor != "unknown" and not actor.startswith("unresolved:"):
            try:
                from zf.core.state.role_sessions import RoleSessionRegistry
                reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root)
                tp = Path(str(payload["transcript_path"])) if payload.get("transcript_path") else None
                reg.bind_provider_session(actor, opaque_sid, backend=backend_arg, session_path=tp, observed_from="hook")
            except Exception:
                pass
    if args.event == "codex.hook.user_prompt_submit" and isinstance(payload.get("prompt"), str):
        import hashlib
        event_payload["submitted_prompt_sha256"] = hashlib.sha256(payload["prompt"].encode()).hexdigest()
    if args.event.endswith((".stop", ".stop_failure")):
        if args.event.endswith(".stop_failure"):
            for err_key in ("error", "error_details", "stop_reason", "reason", "message"):
                if err_key in payload and payload[err_key] is not None:
                    event_payload[err_key] = payload[err_key]
            event_payload["provider_status"] = "failed"
            event_payload["backend"] = str(getattr(args, "backend", "") or "claude-code")
        event_payload["provider_stop_reason"] = classify_provider_stop(
            event_payload | payload,
            status="failed" if args.event.endswith(".stop_failure") else "",
        )

    try:
        event_log = event_log_from_project(state_dir, config=config)
    except EventSigningConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    event_writer = HookEventWriter(event_log)
    completed_tail_quiesced = _completed_tail_quiesced(event_log)
    if completed_tail_quiesced and args.event == "provider.stop.check":
        return 0

    # T3: causation_id from the latest active dispatch for this actor. A known
    # role without one is idle/post-terminal, not an unresolved provider hook.
    causation_id = _resolve_causation(state_dir, actor, event_log)
    context_state = _hook_context_state(
        actor=actor,
        causation_id=causation_id,
        completed_tail_quiesced=completed_tail_quiesced,
    )
    event_payload["context_state"] = context_state
    orphan = context_state == "unresolved"

    # 3. Emit the main hook event. On failure → dead_letter + queue
    # write_failed marker; do NOT raise (hook must never fail Claude turn).
    try:
        active_tid = _active_task_id_for_actor(event_log, actor) if args.event == "claude.hook.stop_failure" else None
        emitted_hook = event_writer.append(ZfEvent(
            type=args.event,
            origin="kernel" if args.event == "codex.hook.user_prompt_submit" else "",
            actor=actor,
            task_id=active_tid,
            payload=event_payload,
            causation_id=causation_id,
        ))
        if args.event == "claude.hook.stop_failure":
            event_writer.append(ZfEvent(
                type="provider.turn.closed",
                origin="kernel",
                actor=actor,
                task_id=active_tid,
                payload={
                    "backend": str(event_payload.get("backend") or "claude-code"),
                    "provider_status": "failed",
                    "provider_stop_reason": str(event_payload.get("provider_stop_reason") or "transport_error"),
                    "session_id": session_id,
                    "source_hook_event": args.event,
                },
                causation_id=emitted_hook.id,
            ))
    except Exception as e:
        _log_error(
            state_dir,
            f"hook-recv: emit failed: {e}\n{traceback.format_exc()}",
        )
        _dead_letter(state_dir, args.event, {
            "actor": actor,
            "payload": event_payload,
            "causation_id": causation_id,
        }, reason=str(e))
        _queue_write_failed(state_dir, reason=str(e))
        return 0

    # 4. Flush any queued hook.write_failed markers (T2): now that we
    # know append works, surface the prior outage to the orchestrator.
    try:
        _flush_write_failed_queue(state_dir, event_writer)
    except Exception:
        pass

    # 5. Emit one orphan marker per genuinely unresolved provider session.
    if (
        orphan
        and not _orphan_already_recorded(event_log, session_id=session_id)
    ):
        try:
            event_writer.append(ZfEvent(
                type="hook.orphan_event",
                actor=actor,
                payload={"session_id": session_id,
                         "origin_event": args.event,
                         "context_state": context_state},
            ))
        except Exception:
            pass

    # Ledger compaction must never remove inputs used for policy decisions.
    # Keep the original arguments in memory and persist the slim projection only.
    guard_payload = (
        {**event_payload, "tool_input": raw_tool_input}
        if "tool_input" in payload
        else event_payload
    )
    guard_exit = _evaluate_runtime_write_guard(
        state_dir=state_dir,
        event_type=args.event,
        actor=actor,
        event_payload=guard_payload,
        event_log=event_log,
        event_writer=event_writer,
        causation_id=causation_id,
        should_check_actor=_should_check_causation,
        active_task_id_for_actor=_active_task_id_for_actor,
    )
    if guard_exit:
        return guard_exit

    reader_guard_exit = _evaluate_reader_readonly_guard(
        config=config, state_dir=state_dir, project_root=project_root,
        event_type=args.event, actor=actor, event_payload=guard_payload,
        event_log=event_log, event_writer=event_writer, causation_id=causation_id,
        should_check_actor=_should_check_causation, active_task_id_for_actor=_active_task_id_for_actor,
    )
    if reader_guard_exit:
        return reader_guard_exit

    workdir_guard_exit = _evaluate_workdir_write_guard(
        state_dir=state_dir,
        project_root=project_root,
        event_type=args.event,
        actor=actor,
        event_payload=guard_payload,
        event_log=event_log,
        event_writer=event_writer,
        causation_id=causation_id,
        should_check_actor=_should_check_causation,
        active_task_id_for_actor=_active_task_id_for_actor,
    )
    if workdir_guard_exit:
        return workdir_guard_exit

    scope_guard_exit = _evaluate_allowed_paths_guard(
        config=config, project_root=project_root,
        state_dir=state_dir,
        event_type=args.event,
        actor=actor,
        event_payload=guard_payload,
        event_log=event_log,
        event_writer=event_writer,
        causation_id=causation_id,
    )
    if scope_guard_exit:
        return scope_guard_exit

    # CD-03: detect consecutive identical tool calls & readonly spin streaks.
    try:
        from zf.runtime.hook_loop_detector import observe_hook_tool_call

        observe_hook_tool_call(
            state_dir=state_dir,
            event_writer=event_writer,
            event_type=args.event,
            actor=actor,
            event_payload=guard_payload,
            causation_id=causation_id,
            task_id=_active_task_id_for_actor(event_log, actor),
        )
    except Exception:
        pass

    # 6. ZF-PWF-STOP-GUARD-001 (doc 41 §4.5): for `provider.stop.check`
    # events, evaluate task gates and return exit 2 (block) when
    # required gates are missing. Audit event was already emitted in
    # step 3; the non-zero exit code tells the provider hook to
    # surface the continue advice and NOT to actually stop.
    if args.event == "provider.stop.check":
        try:
            return _evaluate_stop_guard(state_dir, event_log, actor)
        except Exception as e:
            _log_error(
                state_dir,
                f"hook-recv: stop-guard evaluation failed: {e}",
            )
            # Defensive: on evaluator failure, allow the stop rather
            # than blocking forever — the kernel discriminator still
            # provides post-hoc enforcement.
            return 0

    if args.event in {
        "worker.context.precompact",
        "worker.context.postcompact",
        "codex.hook.session_start",
        "claude.hook.session_start",
    }:
        from zf.runtime.compaction_continuity import emit_compaction_continuity_output

        emit_compaction_continuity_output(
            state_dir=state_dir,
            event_type=args.event,
            actor=actor,
            raw_payload=payload,
            task_id=_active_task_id_for_actor(event_log, actor),
        )

    return 0


def _completed_tail_quiesced(event_log: EventLog) -> bool:
    try:
        from zf.autoresearch.failure_signals import completed_run_quiesced

        return completed_run_quiesced(hook_context_events(event_log))
    except Exception:
        return False
