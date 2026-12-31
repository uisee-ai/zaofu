"""Reconcile an exact native turn before retrying or retiring a Channel delivery."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
from typing import Any
from uuid import UUID

from zf.core.state.locks import locked_path
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.channel_dispatch_capacity import channel_dispatch_lock
from zf.runtime.channel_dispatch_claim import reply_claim_path
from zf.runtime.channel_projection import project_channel
from zf.runtime.channel_run_owner import provider_run_fields_for_request


def native_abort_receipt(*, session_id: str, project_root: Path, started_at: str,
                         failed_at: str, native_turn_id: str = "") -> dict[str, Any]:
    """Only a verified abort can authorize a retry of a current request."""
    return _native_terminal_receipt(session_id=session_id, project_root=project_root,
                                    started_at=started_at, failed_at=failed_at,
                                    native_turn_id=native_turn_id, retire=False)


def _native_terminal_receipt(*, session_id: str, project_root: Path, started_at: str,
                             failed_at: str, retire: bool, native_turn_id: str = "") -> dict[str, Any]:
    """Read metadata only. The caller cannot supply a transcript path or receipt.

    Older failures lack a turn id. They require exactly one native start inside
    the ledger's dispatch window and no subsequent native turn. A completed
    turn needs result reconciliation, never blind retry.
    """
    try:
        UUID(session_id)
        start, failure = datetime.fromisoformat(started_at), datetime.fromisoformat(failed_at)
    except (ValueError, TypeError) as exc:
        raise ValueError("原回复缺少可核验的 session 或派发时间，保持禁止重试。") from exc
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
    matches = list((home / "sessions").glob(f"*/*/*/rollout-*-{session_id}.jsonl"))
    if len(matches) != 1 or not matches[0].resolve().is_relative_to(home / "sessions"):
        raise ValueError("找不到唯一的原生会话回执，保持禁止重试。")
    path = matches[0]
    digest = hashlib.sha256()
    meta: dict = {}
    starts: list[dict] = []
    terminals: dict[str, dict] = {}
    ambiguous: set[str] = set()
    try:
        with path.open("rb") as stream:
            for line in stream:
                digest.update(line)
                row = json.loads(line)
                body = row.get("payload") or {}
                if row.get("type") == "session_meta":
                    meta = body
                if row.get("type") != "event_msg":
                    continue
                if body.get("type") == "task_started":
                    starts.append({"turn_id": body.get("turn_id"), "timestamp": row.get("timestamp")})
                elif body.get("type") in {"turn_aborted", "task_complete", "task_completed"}:
                    terminal_id = str(body.get("turn_id") or "")
                    if terminal_id in terminals:
                        ambiguous.add(terminal_id)
                    terminals[terminal_id] = {
                        "type": body["type"], "timestamp": row.get("timestamp"), "turn_id": body.get("turn_id")}
        if meta.get("id") != session_id or Path(str(meta.get("cwd") or "")).resolve() != project_root.resolve():
            raise ValueError("原生回执的项目或 session 不匹配。")
        candidates = [row for row in starts if start <= datetime.fromisoformat(row["timestamp"]) <= failure]
        if len(candidates) != 1 or not starts or starts[-1] != candidates[0]:
            raise ValueError("无法唯一绑定原生 turn，或会话已有后续 turn；保持禁止重试。")
        turn_id = str(candidates[0].get("turn_id") or "")
        if not turn_id or (native_turn_id and native_turn_id != turn_id):
            raise ValueError("原生 turn 与原回复不匹配。")
        terminal = terminals.get(turn_id, {})
        if turn_id in ambiguous or not terminal:
            raise ValueError("尚未取得唯一的终止回执，请稍后再核验。禁止重复投递。")
        if not retire and terminal["type"] != "turn_aborted":
            raise ValueError("原回复可能已完成，禁止重复投递。")
        if datetime.fromisoformat(terminal["timestamp"]) < datetime.fromisoformat(candidates[0]["timestamp"]):
            raise ValueError("原生终止回执时间顺序错误。")
    except (OSError, KeyError, TypeError, AttributeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("原生回执不可读或不完整；保持禁止重试。") from exc
    return {"provider_session_id": session_id, "native_turn_id": turn_id,
            "native_terminal": terminal, "transcript_sha256": digest.hexdigest()}


def reconcile_channel_reply(service: Any, *, requested: Any, payload: dict) -> dict[str, Any]:
    channel_id = str(payload.get("channel_id") or "")
    request_id = str(payload.get("reconcile_request_id") or "")
    failure_id = str(payload.get("failure_event_id") or "")
    generation = payload.get("run_generation")
    if not request_id or not failure_id or type(generation) is not int or generation < 1:
        raise ValueError("恢复必须绑定原 request、failure event 和 generation。")
    with locked_path(reply_claim_path(service.state_dir, channel_id, request_id), timeout_seconds=0.1):
        with channel_dispatch_lock(service.state_dir, channel_id):
            events = service.writer.event_log.read_all()
            channel = project_channel(service.state_dir, channel_id) or {}
            from zf.runtime.channel_owner_authority import channel_owner_authority_error
            if error := channel_owner_authority_error(channel, actor=service.actor, capability="retry_reply"):
                raise ValueError(error)
            replay = next((e for e in reversed(events) if e.type in {"channel.agent.reply.requested", "channel.agent.reply.failed"}
                           and e.payload.get("reconciles_failure_event_id") == failure_id
                           and e.payload.get("channel_id") == channel_id and e.payload.get("request_id") == request_id), None)
            if replay is not None:
                if (replay.type == "channel.agent.reply.failed"
                        and replay.payload.get("run_generation") == generation
                        and replay.payload.get("native_terminal_receipt_ref")):
                    return {"event_id": replay.id, "run_generation": generation, "replayed": True,
                            "status": "superseded",
                            "native_terminal_receipt_ref": replay.payload["native_terminal_receipt_ref"]}
                if replay.type != "channel.agent.reply.requested" or replay.payload.get("run_generation") != generation + 1:
                    raise ValueError("恢复回执与原 generation 不匹配。")
                return {"event_id": replay.id, "run_generation": replay.payload["run_generation"], "replayed": True}
            row = next((r for r in channel.get("reply_requests", []) if r.get("request_id") == request_id), {})
            if (row.get("status") != "failed" or row.get("failure_status") != "delivery_unknown"
                    or row.get("run_generation", 1) != generation or row.get("event_id") != failure_id):
                raise ValueError("原失败已变化或不属于未知投递；刷新后再操作。")
            if row.get("backend") not in {"codex", "codex-headless", "codex_headless"}:
                raise ValueError("此 Provider 尚无受支持的原生终止核验；保持禁止重试。")
            original = next((e for e in reversed(events) if e.type == "channel.agent.reply.requested"
                             and e.payload.get("channel_id") == channel_id and e.payload.get("request_id") == request_id
                             and e.payload.get("run_generation", 1) == generation), None)
            if original is None:
                raise ValueError("找不到原始投递请求。")
            from zf.runtime.channel_synthesis_lock import retired_synthesis_reply_ids
            thread_id = str(row.get("thread_id") or "main")
            retired = request_id in retired_synthesis_reply_ids(channel, thread_id)
            message = next((m for m in channel.get("messages", []) if m.get("message_id") == row.get("message_id")), {})
            synthesis_id = (message.get("refs") or {}).get("synthesis_request_id")
            if synthesis_id:
                from zf.runtime.channel_synthesis_currentness import synthesis_request_currentness
                stale = synthesis_request_currentness(events, channel_id=channel_id, thread_id=thread_id,
                    request_id=synthesis_id, session=(channel.get("discussions") or {}).get(thread_id, {}))
                retired = retired or bool(stale)
                if not retired and any(e.type == "channel.synthesis.proposed"
                                       and e.payload.get("channel_id") == channel_id
                                       and e.payload.get("request_id") == synthesis_id for e in events):
                    raise ValueError("原综合已有结果，不能重复生成 PRD。")
            identity = {
                "session_id": str(row.get("provider_session_id") or ""),
                "project_root": service.project_root,
                "started_at": str(row.get("started_at") or ""),
                "failed_at": str(row.get("ended_at") or row.get("updated_at") or ""),
                "native_turn_id": str(row.get("native_turn_id") or ""),
            }
            receipt = (_native_terminal_receipt(retire=True, **identity) if retired
                       else native_abort_receipt(**identity))
            kind = "terminal" if retired else "abort"
            schema = f"channel-native-{kind}-receipt.v1"
            descriptor = write_immutable_json_sidecar(service.state_dir, {
                "schema_version": schema, "channel_id": channel_id,
                "request_id": request_id, "failure_event_id": failure_id, "run_generation": generation,
                "run_id": row.get("run_id"), **receipt,
            }, root="channels/recovery", kind=f"channel_native_{kind}_receipt",
               schema_version=schema, created_by="channel-reconcile", source_event_id=requested.id)
            if retired:
                from zf.runtime.channel_reply_remediation import classify_channel_reply_failure

                # Keep the original failure and generation. A completed obsolete turn
                # is terminal evidence only and cannot authorize a new delivery.
                reason = "Synthesis superseded by a later discussion or revision"
                event = service.writer.emit("channel.agent.reply.failed", actor=service.actor,
                    task_id=original.task_id, causation_id=requested.id, correlation_id=channel_id,
                    payload={"channel_id": channel_id, "request_id": request_id, "thread_id": thread_id,
                             "target_member_id": row.get("target_member_id"), "message_id": row.get("message_id"),
                             **provider_run_fields_for_request(channel_id, row),
                             **classify_channel_reply_failure(status="cancelled", reason=reason),
                             "reason": reason, "reconciles_failure_event_id": failure_id,
                             "native_terminal_receipt_ref": descriptor, "source": service.surface})
                return {"event_id": event.id, "run_generation": generation, "replayed": False,
                        "status": "superseded", "native_terminal_receipt_ref": descriptor,
                        "resume_queue": any(r.get("status") in {"pending", "queued"}
                                            and r.get("target_member_id") == row.get("target_member_id")
                                            for r in channel.get("reply_requests", []))}
            body = {**original.payload, "status": "pending", "run_generation": generation + 1,
                    "reconciles_failure_event_id": failure_id, "native_abort_receipt_ref": descriptor,
                    "reason": "Owner requested retry after verified native abort", "source": service.surface}
            body.update(provider_run_fields_for_request(channel_id, body))
            event = service.writer.emit("channel.agent.reply.requested", actor=service.actor,
                task_id=original.task_id, causation_id=requested.id, correlation_id=channel_id, payload=body)
            return {"event_id": event.id, "run_generation": generation + 1,
                    "native_abort_receipt_ref": descriptor, "replayed": False}


def cancel_pending_reply(service: Any, *, requested: Any, payload: dict) -> dict[str, Any]:
    """Withdraw an unstarted turn under the dispatch claim, without signalling any provider."""
    from zf.runtime.channel_owner_authority import channel_owner_authority_error
    from zf.runtime.channel_reply_remediation import emit_channel_reply_failed

    channel_id = str(payload["channel_id"])
    request_id = str(payload.get("cancel_request_id") or "")
    generation = payload.get("run_generation")
    if not request_id or not payload.get("run_id") or type(generation) is not int or generation < 1:
        raise ValueError("Cancellation requires the current request, run and generation")
    with locked_path(reply_claim_path(service.state_dir, channel_id, request_id), timeout_seconds=0.1):
        with channel_dispatch_lock(service.state_dir, channel_id):
            channel = project_channel(service.state_dir, channel_id) or {}
            if error := channel_owner_authority_error(channel, actor=service.actor, capability="cancel_reply"):
                raise ValueError(error)
            row = next((r for r in channel.get("reply_requests", []) if r.get("request_id") == request_id), {})
            if row.get("run_id") != payload["run_id"] or row.get("run_generation") != generation:
                raise ValueError("Channel reply changed. Refresh before cancelling.")
            replay = row.get("failure_status") == "cancelled"
            if not replay:
                if row.get("status") not in {"pending", "queued"} or row.get("started_at"):
                    raise ValueError("Only an unstarted Channel reply can be withdrawn")
                emit_channel_reply_failed(writer=service.writer, request=row, request_id=request_id,
                    started_event_id=requested.id, actor=service.actor, source=service.surface, channel_id=channel_id,
                    reason="operator withdrew pending reply", provider_session_id="", failure_status="cancelled")
            return {"status": "cancelled", "request_id": request_id, "run_generation": generation,
                    "resume_queue": False, "replayed": replay}
