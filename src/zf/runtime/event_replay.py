"""Drive recovery from one ordered work set per Orchestrator wake."""

from __future__ import annotations

from functools import partial
from typing import Any, Callable, Iterable, Iterator

from zf.core.events.model import ZfEvent
from zf.runtime.event_window import select_runtime_events
from zf.runtime.pause_lifecycle import RESUME_EVENT_TYPES
from zf.runtime.reader_fanout_recovery_snapshot import event_log_snapshot_token


_BIND = {"task_map.ready", "product.delivery.wave.ready", "candidate.ready"}
_REPAIR = {"workflow.call.result.repair.requested", "codex.hook.stop",
           "claude.hook.stop", "claude.hook.stop_failure"}
_TURN = {"provider.turn.closed", "worker.continuation.prepared"}


class ReplayBatch:
    """Share one ledger index and session window until a write invalidates them.

    The batch is scoped to the current loop lock. Never cache across ticks,
    including when a deadline or a manifest changes without an event.
    """

    def __init__(self, runtime: Any, events: Iterable[ZfEvent]) -> None:
        self.runtime = runtime
        wake = {event.type for event in events}
        self.idle = not wake
        resume = "run.resumed" in wake or bool(wake.intersection(RESUME_EVENT_TYPES))
        self.rebuild = self.idle or resume or "run.goal.updated" in wake
        self.bind = self.idle or bool(_BIND & wake)
        self.readers = self.idle or resume or "provider.turn.closed" in wake
        self.repair = self.readers or bool(_REPAIR & wake)
        self.required = self.rebuild or self.bind or self.repair
        self._token: tuple[object, ...] | None = None
        self._window: list[ZfEvent] | None = None

    def _refresh(self) -> None:
        log = self.runtime.event_log
        token = event_log_snapshot_token(log) if hasattr(log, "path") else None
        if token is not None and token == self._token:
            return
        self._history = log.read_all()
        self._kinds = {event.type for event in self._history}
        self._window = None
        # A concurrent append during read must force another read before
        # the next consumer. Pin the token taken before reading.
        self._token = token

    @property
    def window(self) -> list[ZfEvent]:
        if self._window is None:
            self._window = select_runtime_events(self._history, self.runtime.state_dir)
        return self._window

    def _work(self) -> Iterator[tuple[str, Callable[[], object]]]:
        """Only yield eligible work, consulting the refreshed index after each yield."""
        runtime = self.runtime
        if self.rebuild and "fanout.aggregate.rebuild.requested" in self._kinds:
            from zf.runtime.fanout_aggregate_recovery import reconcile_pending_aggregate_rebuilds

            yield "aggregate_rebuild_replay", partial(
                reconcile_pending_aggregate_rebuilds, runtime, events=self._history,
            )
        if self.idle and "workflow.invoke.requested" in self._kinds:
            from zf.runtime.candidate_continuation_runtime import recover_pending_continuations

            yield "candidate_continuation_replay", partial(
                recover_pending_continuations, runtime, events=self._history,
            )
        if self.idle and "channel.prd_evaluation.requested" in self._kinds:
            from zf.runtime.channel_prd_evaluation_reactor import reconcile_channel_prd_evaluations

            yield "channel_prd_evaluations", partial(
                reconcile_channel_prd_evaluations, runtime, events=self._history,
            )

        # A crash can leave a manifest before the first fanout event.
        manifests = runtime.state_dir / "fanouts"
        if self.bind and manifests.exists():
            yield "writer_fanout_task_bindings", partial(
                runtime._recover_writer_fanout_task_bindings, events=self._history,
            )
        if self.idle:
            if manifests.exists() or any(kind.startswith("fanout.") for kind in self._kinds):
                yield "writer_fanout_result_replay", partial(
                    runtime._recover_unrecorded_writer_fanout_results, events=self.window,
                )
            if self.window:
                yield "reader_fanout_trigger_replay", partial(
                    runtime._reconcile_reader_fanout_triggers, events=self.window,
                )

        if not self.repair:
            return
        if "workflow.call.result.repair.requested" in self._kinds:
            from zf.runtime.call_result_repair_reconciliation import reconcile_call_result_repairs

            yield "call_result_repair", partial(reconcile_call_result_repairs, runtime, events=self.window)
        if self.readers:
            yield "reader_fanout_result_replay", self._recover_readers
        if _TURN & self._kinds:
            from zf.runtime.completed_turn_continuation import reconcile_completed_turns

            # Reconcile receipts under their own lock with a fresh read.
            yield "completed_turn_continuation", partial(reconcile_completed_turns, runtime)

    def _recover_readers(self) -> None:
        self.runtime._recover_unrecorded_reader_fanout_results(events=self.window)
        self.runtime._reconcile_run_goal_completion()

    def drain(self) -> None:
        """Visit each eligible consumer at most once, preserving producer order."""
        self._refresh()
        for name, consume in self._work():
            try:
                consume()
            except Exception as exc:
                self.runtime._emit_housekeeping_failure(name, exc)
            self._refresh()
