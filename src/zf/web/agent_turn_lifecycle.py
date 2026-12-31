"""Crash reconciliation and recovery operations for durable WebChat turns."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from zf.web.agent_runtime_db import connect, dumps, loads, transaction, utc_now
from zf.web.agent_turn_contract import (
    AgentTurnConflict,
    AgentTurnNotFound,
    CONTROL_OPERATIONS,
    TURN_TERMINAL_STATES,
    decode_runtime_row,
    new_runtime_id,
)


def _live_web_owner(owner: str) -> bool:
    """Long native calls can outlast a lease. Leave a live local Web owner in charge."""
    if os.name != "posix" or not owner.startswith("web:"):
        return False
    try:
        pid = int(owner[4:])
        if pid <= 0:
            return False
        os.kill(pid, 0)
    except (ProcessLookupError, ValueError, OverflowError):
        return False
    except OSError:
        return True
    return True


class AgentTurnLifecycleMixin:
    """Lifecycle methods split from the core CAS/fence store."""

    state_dir: Path

    @staticmethod
    def _retire_provider_approvals(conn: sqlite3.Connection, attempt_id: str, now: str) -> None:
        """A native callback cannot survive the loss of its owning attempt."""
        conn.execute(
            """UPDATE webchat_interaction SET status='cancelled', updated_at=?
               WHERE attempt_id=? AND status='pending' AND kind='tool_approval'
                 AND json_extract(request_json, '$.origin')='provider_tool'""",
            (now, attempt_id),
        )

    def expire_provider_approval(self, interaction_id: str) -> dict[str, Any]:
        """Release a timed-out native call without settling the provider turn."""
        now = utc_now()
        with transaction(self.state_dir) as conn:
            conn.execute(
                """UPDATE webchat_interaction SET status = 'expired', updated_at = ?
                   WHERE interaction_id = ? AND status = 'pending' AND kind = 'tool_approval'
                     AND json_extract(request_json, '$.origin') = 'provider_tool'
                     AND expires_at != '' AND expires_at <= ?""",
                (now, interaction_id, now),
            )
            row = conn.execute("SELECT * FROM webchat_interaction WHERE interaction_id = ?",
                               (interaction_id,)).fetchone()
            if row is None:
                raise AgentTurnNotFound(interaction_id)
            if row["status"] == "expired" and loads(row["request_json"], {}).get("origin") == "provider_tool":
                conn.execute(
                    """UPDATE webchat_turn SET state='running', pending_interaction_id='',
                       updated_at=?, revision=revision+1 WHERE turn_id=? AND state='waiting_input'
                       AND pending_interaction_id=? AND current_attempt_id=?""",
                    (now, row["turn_id"], interaction_id, row["attempt_id"]),
                )
            return decode_runtime_row(row) or {}

    def queue_source(self, project_id: str, queue_id: str, *, state: str = "queued") -> dict[str, Any] | None:
        """Find a stopped source in the exact scope before trying to drain after a queue mutation."""
        with connect(self.state_dir) as conn:
            row = conn.execute(
                "SELECT t.* FROM webchat_turn t JOIN webchat_queue q ON q.source_turn_id = t.turn_id "
                "AND q.project_id = t.project_id AND q.conversation_id = t.conversation_id "
                "AND q.thread_id = t.thread_id WHERE q.project_id = ? AND q.queue_id = ? AND q.state = ?",
                (project_id, queue_id, state),
            ).fetchone()
        return decode_runtime_row(row) if row and row["state"] in TURN_TERMINAL_STATES else None

    def claim_next_queue(
        self, *, project_id: str, conversation_id: str, thread_id: str, claimed_turn_id: str,
        is_leased: Callable[[str], bool] | None = None,
    ) -> dict[str, Any] | None:
        """Serialize auto-dispatch with other drains, edit leases and native promotion."""
        scope = (project_id, conversation_id, thread_id)
        where = "project_id = ? AND conversation_id = ? AND thread_id = ?"
        with transaction(self.state_dir) as conn:
            terminal = ",".join("?" for _ in TURN_TERMINAL_STATES)
            if conn.execute(
                f"SELECT 1 FROM webchat_turn WHERE {where} AND state NOT IN ({terminal}) "
                f"UNION ALL SELECT 1 FROM webchat_queue q WHERE {where} AND (state = 'steering' "
                "OR (state = 'claimed' AND NOT EXISTS "
                "(SELECT 1 FROM webchat_turn t WHERE t.turn_id = q.claimed_turn_id))) LIMIT 1",
                (*scope, *TURN_TERMINAL_STATES, *scope),
            ).fetchone():
                return None
            row = conn.execute(
                f"SELECT queue_id FROM webchat_queue WHERE {where} AND state = 'queued' "
                "ORDER BY queue_position NULLS LAST, created_at, queue_id LIMIT 1", scope,
            ).fetchone()
            if row is None or (is_leased and is_leased(row["queue_id"])):
                return None
            conn.execute(
                "UPDATE webchat_queue SET state = 'claimed', claimed_turn_id = ?, updated_at = ? "
                "WHERE queue_id = ? AND state = 'queued'",
                (claimed_turn_id, utc_now(), row["queue_id"]),
            )
            return decode_runtime_row(conn.execute(
                "SELECT * FROM webchat_queue WHERE queue_id = ?", (row["queue_id"],),
            ).fetchone())

    @staticmethod
    def _reserve_queue_steer(
        conn: sqlite3.Connection, turn: sqlite3.Row, queue_id: str, message: str,
        is_leased: Callable[[str], bool] | None,
    ) -> None:
        item = conn.execute(
            "SELECT * FROM webchat_queue WHERE queue_id = ? AND project_id = ? "
            "AND conversation_id = ? AND thread_id = ? AND state = 'queued' AND message = ?",
            (queue_id, turn["project_id"], turn["conversation_id"], turn["thread_id"], message),
        ).fetchone()
        if item is None or (is_leased and is_leased(queue_id)):
            raise AgentTurnConflict("queued item changed or is being edited")
        queued = loads(item["request_json"], {})
        request = loads(turn["request_json"], {})
        active = request.get("payload", request)
        if (queued.get("checkout_id") or "") != (active.get("checkout_id") or "") or any(
            queued.get(field) and queued[field] != turn[field] for field in ("backend", "permission_profile")
        ):
            raise AgentTurnConflict("queued item belongs to a different checkout, provider or permission profile")
        if any(queued.get(field) for field in ("attachments", "attachment_refs", "image_inputs")):
            raise AgentTurnConflict("attachments require a new turn")
        conn.execute(
            "UPDATE webchat_queue SET state = 'steering', claimed_turn_id = ?, updated_at = ? WHERE queue_id = ?",
            (turn["turn_id"], utc_now(), queue_id),
        )

    def reconcile_queue_claims(self) -> int:
        """Requeue claims that crashed before their destination turn existed."""

        updated = 0
        now = utc_now()
        with transaction(self.state_dir) as conn:
            # A process lost during provider I/O cannot safely infer rejection or resend.
            conn.execute(
                "UPDATE webchat_control_receipt SET status = 'unknown' WHERE operation = 'steer' "
                "AND status = 'pending' AND json_extract(payload_json, '$.queue_id') IN "
                "(SELECT queue_id FROM webchat_queue WHERE state = 'steering')"
            )
            conn.execute("UPDATE webchat_queue SET state = 'unconfirmed', updated_at = ? WHERE state = 'steering'", (now,))
            rows = conn.execute(
                "SELECT queue_id, claimed_turn_id FROM webchat_queue WHERE state = 'claimed'",
            ).fetchall()
            for row in rows:
                turn = conn.execute(
                    "SELECT state FROM webchat_turn WHERE turn_id = ?",
                    (str(row["claimed_turn_id"] or ""),),
                ).fetchone()
                if turn is not None:
                    continue
                conn.execute(
                    """
                    UPDATE webchat_queue SET state = 'queued', claimed_turn_id = '', updated_at = ?
                    WHERE queue_id = ? AND state = 'claimed'
                    """,
                    (now, str(row["queue_id"])),
                )
                updated += 1
        return updated

    def record_control(
        self,
        *,
        operation: str,
        turn_id: str,
        idempotency_key: str,
        status: str,
        attempt_id: str = "",
        fallback: str = "",
        payload: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        if operation not in CONTROL_OPERATIONS:
            raise ValueError(f"unsupported control operation {operation!r}")
        with transaction(self.state_dir) as conn:
            return self._record_control(
                conn, operation=operation, turn_id=turn_id, attempt_id=attempt_id,
                idempotency_key=idempotency_key, status=status, fallback=fallback, payload=payload,
            )

    @staticmethod
    def _record_control(
        conn: sqlite3.Connection, *, operation: str, turn_id: str, attempt_id: str,
        idempotency_key: str, status: str, fallback: str, payload: dict[str, Any] | None,
    ) -> tuple[dict[str, Any], bool]:
        existing = conn.execute(
            "SELECT * FROM webchat_control_receipt WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing is not None:
            return decode_runtime_row(existing) or {}, False
        receipt_id = new_runtime_id("receipt")
        conn.execute(
            """
            INSERT INTO webchat_control_receipt(
              receipt_id, idempotency_key, operation, turn_id, attempt_id,
              status, fallback, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                receipt_id, idempotency_key, operation, turn_id, attempt_id,
                status, fallback, dumps(payload or {}), utc_now(),
            ),
        )
        row = conn.execute(
            "SELECT * FROM webchat_control_receipt WHERE receipt_id = ?", (receipt_id,),
        ).fetchone()
        assert row is not None
        return decode_runtime_row(row) or {}, True

    def settle_steer(self, receipt_id: str, status: str) -> dict[str, Any]:
        if status not in {"delivered", "unavailable", "rejected", "unknown"}:
            raise ValueError("invalid steer outcome")
        with transaction(self.state_dir) as conn:
            changed = conn.execute(
                "UPDATE webchat_control_receipt SET status = ? "
                "WHERE receipt_id = ? AND operation = 'steer' AND status = 'pending'",
                (status, receipt_id),
            )
            row = conn.execute(
                "SELECT * FROM webchat_control_receipt WHERE receipt_id = ?", (receipt_id,),
            ).fetchone()
            if row is None:
                raise AgentTurnNotFound(receipt_id)
            receipt = decode_runtime_row(row) or {}
            queue_id = receipt["payload"].get("queue_id")
            if changed.rowcount and queue_id:
                state = {"delivered": "completed", "unknown": "unconfirmed"}.get(status, "queued")
                conn.execute(
                    "UPDATE webchat_queue SET state = ?, claimed_turn_id = ?, updated_at = ? "
                    "WHERE queue_id = ? AND state = 'steering' AND claimed_turn_id = ?",
                    (state, "" if state == "queued" else receipt["turn_id"], utc_now(), queue_id, receipt["turn_id"]),
                )
            return receipt

    def list_control_receipts(
        self,
        *,
        project_id: str,
        conversation_id: str = "",
        thread_id: str = "",
        limit: int = 160,
    ) -> list[dict[str, Any]]:
        """Return bounded receipts through their owning turn scope."""

        where = ["t.project_id = ?"]
        args: list[Any] = [project_id]
        if conversation_id:
            where.append("t.conversation_id = ?")
            args.append(conversation_id)
        if thread_id:
            where.append("t.thread_id = ?")
            args.append(thread_id)
        args.append(max(1, min(int(limit), 500)))
        with connect(self.state_dir) as conn:
            rows = conn.execute(
                "SELECT r.* FROM webchat_control_receipt r "
                "JOIN webchat_turn t ON t.turn_id = r.turn_id WHERE "
                + " AND ".join(where)
                + " ORDER BY r.created_at DESC LIMIT ?",
                tuple(args),
            ).fetchall()
        return [decode_runtime_row(row) or {} for row in rows]

    def reconcile_expired(self, *, now: str | None = None, board_turn_id: str = "") -> list[dict[str, Any]]:
        """Reconcile startup or one resumed board turn. Only its board can authorize another call."""
        now = now or utc_now()
        reconciled: list[dict[str, Any]] = []
        with transaction(self.state_dir) as conn:
            rows = conn.execute(
                """
                SELECT a.*, t.state AS turn_state, t.current_attempt_id,
                       json_extract(t.request_json, '$.payload.team_board') AS board
                FROM webchat_attempt a JOIN webchat_turn t ON t.turn_id = a.turn_id
                WHERE a.state IN ('claimed', 'running') AND a.lease_expires_at <= ?
                  AND t.current_attempt_id = a.attempt_id AND (? = '' OR t.turn_id = ?)
                """,
                (now, board_turn_id, board_turn_id),
            ).fetchall()
            for row in rows:
                if board_turn_id and not row["board"]:
                    continue
                if row["board"] and _live_web_owner(row["owner"]):
                    continue
                self._retire_provider_approvals(conn, row["attempt_id"], now)
                conn.execute(
                    "UPDATE webchat_attempt SET state = 'abandoned', terminal_reason = ?, updated_at = ? WHERE attempt_id = ?",
                    ("lost_owner_lease_expired", now, str(row["attempt_id"])),
                )
                conn.execute(
                    """
                    UPDATE webchat_turn SET state = ?,
                      pending_interaction_id = CASE WHEN pending_interaction_id IN (
                          SELECT interaction_id FROM webchat_interaction
                          WHERE turn_id=webchat_turn.turn_id AND status='cancelled'
                      ) THEN '' ELSE pending_interaction_id END,
                      terminal_reason = 'lost_owner_lease_expired',
                      revision = revision + 1, updated_at = ?
                    WHERE turn_id = ? AND current_attempt_id = ?
                    """,
                    ("failed" if row["board"] else "resume_queued", now, str(row["turn_id"]), str(row["attempt_id"])),
                )
                reconciled.append(dict(row))
        return reconciled

    def fail_recovery(self, turn_id: str, *, reason: str) -> dict[str, Any]:
        """Terminalize an unclaimed recovery candidate with an owner-visible reason."""

        now = utc_now()
        with transaction(self.state_dir) as conn:
            row = conn.execute(
                "SELECT state FROM webchat_turn WHERE turn_id = ?", (turn_id,),
            ).fetchone()
            if row is None:
                raise AgentTurnNotFound(turn_id)
            if str(row["state"]) in TURN_TERMINAL_STATES:
                return self.get(turn_id)  # type: ignore[attr-defined]
            if str(row["state"]) not in {"resume_queued", "retry_wait"}:
                raise AgentTurnConflict(f"turn {turn_id} is not awaiting recovery")
            conn.execute(
                """
                UPDATE webchat_turn SET state = 'failed', terminal_reason = ?,
                  revision = revision + 1, updated_at = ? WHERE turn_id = ?
                """,
                (reason[:500], now, turn_id),
            )
        return self.get(turn_id)  # type: ignore[attr-defined]

    def attempts(self, turn_id: str) -> list[dict[str, Any]]:
        with connect(self.state_dir) as conn:
            rows = conn.execute(
                "SELECT * FROM webchat_attempt WHERE turn_id = ? ORDER BY attempt_no ASC",
                (turn_id,),
            ).fetchall()
        return [dict(row) for row in rows]


__all__ = ["AgentTurnLifecycleMixin"]
