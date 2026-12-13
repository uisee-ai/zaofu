"""Ordered periodic housekeeping groups for the kernel Orchestrator."""

from __future__ import annotations

from typing import Any, Iterable

from zf.core.events.model import ZfEvent


def run_replay_sweep(
    runtime: Any,
    *,
    events: Iterable[ZfEvent] | None,
) -> None:
    event_batch = list(events or [])
    from zf.runtime.pause_lifecycle import RESUME_EVENT_TYPES

    resumed = any(event.type in RESUME_EVENT_TYPES or event.type == "run.resumed" for event in event_batch)
    if not event_batch or resumed or any(event.type == "run.goal.updated" for event in event_batch):
        from zf.runtime.fanout_aggregate_recovery import reconcile_pending_aggregate_rebuilds

        runtime._safe_housekeeping(
            "aggregate_rebuild_replay", lambda: reconcile_pending_aggregate_rebuilds(runtime),
        )
    if not event_batch:
        from zf.runtime.candidate_continuation_runtime import recover_pending_continuations

        runtime._safe_housekeeping(
            "candidate_continuation_replay", lambda: recover_pending_continuations(runtime),
        )
        from zf.runtime.channel_prd_evaluation_reactor import reconcile_channel_prd_evaluations

        runtime._safe_housekeeping(
            "channel_prd_evaluations", lambda: reconcile_channel_prd_evaluations(runtime),
        )
    if not event_batch or any(
        event.type in {
            "task_map.ready",
            "product.delivery.wave.ready",
            "candidate.ready",
        }
        for event in event_batch
    ):
        runtime._safe_housekeeping(
            "writer_fanout_task_bindings",
            runtime._recover_writer_fanout_task_bindings,
        )
    provider_turn_closed = any(
        event.type == "provider.turn.closed" for event in event_batch
    )
    repair_wake = any(event.type in {
        "workflow.call.result.repair.requested", "codex.hook.stop",
        "claude.hook.stop", "claude.hook.stop_failure",
    } for event in event_batch)
    if event_batch and not (provider_turn_closed or repair_wake or resumed):
        return
    if not event_batch:
        runtime._safe_housekeeping(
            "writer_fanout_result_replay",
            runtime._recover_unrecorded_writer_fanout_results,
        )
        runtime._safe_housekeeping(
            "reader_fanout_trigger_replay",
            runtime._reconcile_reader_fanout_triggers,
        )
    runtime._safe_housekeeping(
        "reader_fanout_result_replay",
        lambda: _recover_reader_results_and_goal(
            runtime, replay_readers=not event_batch or provider_turn_closed or resumed,
        ),
    )

    from zf.runtime.completed_turn_continuation import reconcile_completed_turns

    runtime._safe_housekeeping("completed_turn_continuation", lambda: reconcile_completed_turns(runtime))


def _recover_reader_results_and_goal(runtime: Any, *, replay_readers: bool = True) -> None:
    from zf.runtime.call_result_repair_reconciliation import reconcile_call_result_repairs

    try:
        # The submitting turn must stop before its bound correction can be sent.
        reconcile_call_result_repairs(runtime)
    finally:
        if replay_readers:
            runtime._recover_unrecorded_reader_fanout_results()
            runtime._reconcile_run_goal_completion()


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
