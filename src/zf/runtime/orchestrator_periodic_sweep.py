"""Ordered periodic housekeeping groups for the kernel Orchestrator."""

from __future__ import annotations

from typing import Any, Iterable

from zf.core.events.model import ZfEvent


def run_replay_sweep(
    runtime: Any,
    *,
    events: Iterable[ZfEvent] | None,
) -> None:
    from zf.runtime.event_replay import ReplayBatch

    batch = ReplayBatch(runtime, events or ())
    if batch.required:
        runtime._safe_housekeeping("event_replay", batch.drain)


def run_context_sweep(runtime: Any) -> None:
    runtime._safe_housekeeping(
        "context_thresholds",
        runtime._check_context_thresholds,
    )
    runtime._safe_housekeeping(
        "pending_recycles",
        lambda: _recover_provider_lifecycle(runtime),
    )


def _recover_provider_lifecycle(runtime: Any) -> None:
    """Run existing recycle recovery plus taskless OA operation liveness."""

    try:
        runtime._check_pending_recycles()
    finally:
        from zf.runtime.orchestrator_agent_recovery import (
            reconcile_orchestrator_agent_operation_liveness,
        )

        reconcile_orchestrator_agent_operation_liveness(runtime)


def run_post_dispatch_sweep(
    runtime: Any,
    *,
    events: Iterable[ZfEvent] | None,
    periodic_sweep: bool,
) -> None:
    channel_reply_failed = any(
        event.type == "channel.agent.reply.failed" for event in (events or [])
    )
    if periodic_sweep or any(e.type == "workflow.board.posted" for e in (events or [])):
        from zf.runtime.workflow_board import deliver_mentions

        runtime._safe_housekeeping("workflow_board", lambda: deliver_mentions(runtime))
    if periodic_sweep:
        from zf.runtime.durable_mailbox import reconcile_mailbox
        from zf.runtime.workflow_schedule import reconcile_schedules

        runtime._safe_housekeeping("durable_mailbox", lambda: reconcile_mailbox(runtime))

        runtime._safe_housekeeping("workflow_schedules", lambda: reconcile_schedules(runtime))
        runtime._safe_housekeeping("orphaned_tasks", runtime._check_orphaned_tasks)
        runtime._safe_housekeeping(
            "unclaimed_new_tasks",
            runtime._check_unclaimed_new_tasks,
        )
        runtime._safe_housekeeping("drift", runtime._check_drift)
        runtime._safe_housekeeping("refresh", runtime._check_refresh_triggers)
    if periodic_sweep or channel_reply_failed:
        runtime._safe_housekeeping(
            "channel_reply_remediation",
            runtime._check_channel_reply_remediation,
        )
    if periodic_sweep or any(
        event.type == "candidate.ready" for event in (events or [])
    ):
        runtime._safe_housekeeping(
            "fanout_timeouts",
            runtime._check_fanout_timeouts,
        )
