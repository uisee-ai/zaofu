"""Share admission and phase folds for identical read-only page snapshots."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from threading import Lock
from weakref import ref

from zf.core.events.model import ZfEvent
from zf.runtime import run_admission, workflow_activity


class WorkflowRequestState:
    """A single decoded generation, independent of permissions and sidecars."""

    def __init__(self, events):
        self.admission = run_admission.build_run_admission_projection(events)
        self._phases: dict[str, str] = {}
        self._lock = Lock()

    def activity(self, events, run_id: str) -> tuple[str, list[dict]]:
        with self._lock:
            if run_id in self._phases:
                return self._phases[run_id], []
            activity, _ = workflow_activity.project_workflow_activity(events, run_id, admission=self.admission)
            waits = activity.get("owner_waits", [])
            # Keep only phase strings. Never retain action-bearing notices,
            # operation records or the page response between requests.
            if not waits:
                self._phases[run_id] = activity["phase"]
            return activity["phase"], waits


class _LastRead:
    def __init__(self):
        self.lock = Lock()
        self.tail: ref[ZfEvent] | None = None
        self.row_ids: tuple[int, ...] = ()
        self.state: WorkflowRequestState | None = None


@lru_cache(maxsize=4)
def _last_read(state_dir: Path) -> _LastRead:
    return _LastRead()


def workflow_request_state(state_dir: Path, events) -> WorkflowRequestState:
    """Only EventLog's read-only tuples are eligible, after normal decoding.

    EventLog shares decoded objects only for an unchanged prefix. A live
    tail object therefore pins this prefix, even if Python reuses addresses.
    Check the row identities in order as well, never IDs from the wire.
    Signed reads decode fresh objects and cannot hit this cache.
    """
    if not isinstance(events, tuple) or not events or len(events) > 100_000 or not isinstance(events[-1], ZfEvent):
        return WorkflowRequestState(events)
    slot = _last_read(state_dir.resolve())
    with slot.lock:
        row_ids = tuple(map(id, events))
        if (slot.state is not None and slot.tail is not None
                and slot.tail() is events[-1] and slot.row_ids == row_ids):
            return slot.state
        state = WorkflowRequestState(events)
        if any(entry.blocker for entry in state.admission.runs.values()):
            return state  # Blockers can contain free-form diagnostics.
        slot.tail = ref(events[-1])
        slot.row_ids = row_ids
        slot.state = state
        return state
