"""Read-only context for reviewing a failed verification of a frozen candidate."""

from pathlib import Path

from zf.core.config.schema import ZfConfig
from zf.core.events import ZfEvent
from zf.core.security.redaction import redact_text
from zf.runtime.candidate_infrastructure_recovery import candidate_infrastructure_failure
from zf.runtime.candidate_plan_recovery import candidate_recovery_superseded
from zf.runtime.candidate_verification_authority import frozen_candidate_for_payload
from zf.runtime.reader_failure_repair import repaired_failure_kind
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.stage_failure_replan import reader_stage_for_failure
from zf.runtime.workflow_owner_wait import run_of


def candidate_reader_retry(
    state_dir: Path, config: ZfConfig | None, events: list[ZfEvent], run_id: str,
) -> dict[str, str] | None:
    """Expose a review target only. The locked controlled action rechecks its eligibility."""
    if not run_id or not config:
        return None
    scoped = [e for e in events if e.origin == "kernel" and run_of(e) == run_id]
    failure = next((e for e in reversed(scoped) if e.type in {
        "test.failed", "verify.failed", "test.passed", "verify.passed", "candidate.ready",
    }), None)
    if (not failure or failure.type not in {"test.failed", "verify.failed"}
            or not candidate_infrastructure_failure(failure) or not failure.payload.get("stage_id")
            or failure.payload.get("status", "failed") != "failed"):
        return None
    admission = build_run_admission_projection(events).runs.get(run_id)
    if not admission or admission.status != "running":
        return None
    stage, _ = reader_stage_for_failure(config, events, failure)
    if stage is None or stage.trigger != "candidate.ready":
        return None
    starts = [e for e in scoped if e.type == "fanout.started" and e.payload.get("stage_id") == stage.id]
    fanout_id = failure.payload["fanout_id"]
    if (not starts or starts[-1].payload.get("fanout_id") != fanout_id
            or sum(e.payload.get("fanout_id") == fanout_id for e in starts) != 1):
        return None
    start = starts[-1]
    candidate = next((e for e in reversed(scoped) if e.type == "candidate.ready"), None)
    if (not candidate or start.payload.get("trigger_event_id") != candidate.id
            or not scoped.index(candidate) < scoped.index(start) < scoped.index(failure)
            or any(e.payload.get("fanout_id") == fanout_id and e.type in {
                "fanout.child.dispatched", "fanout.synth.dispatched", "fanout.aggregate.completed",
            } for e in scoped[scoped.index(failure) + 1:])):
        return None
    try:
        frozen = frozen_candidate_for_payload(events, run_id, payload={"candidate_event_id": candidate.id})
        if (not frozen or frozen.origin != "kernel" or candidate_recovery_superseded(events, frozen, run_id)
                or failure.payload.get("candidate_event_id", frozen.id) != frozen.id
                or repaired_failure_kind(state_dir, events, failure) != "infra"):
            return None
        # An aggregate may omit snapshot fields, but any fields it supplies must agree.
        for key in ("candidate_head_commit", "freeze_id", "task_map_generation", "candidate_ref"):
            expected = frozen.payload.get(key)
            if not expected or candidate.payload.get(key) != expected or failure.payload.get(key, expected) != expected:
                return None
        if failure.payload.get("target_commit", frozen.payload["candidate_head_commit"]) != frozen.payload["candidate_head_commit"]:
            return None
    except (KeyError, TypeError, ValueError, OSError):
        return None
    return {
        "run_id": run_id, "stage_id": stage.id, "failure_event_id": failure.id,
        "candidate_event_id": frozen.id, "target_commit": frozen.payload["candidate_head_commit"],
        "reason": redact_text(str(failure.payload.get("reason") or failure.payload.get("summary") or ""))[:600],
    }
