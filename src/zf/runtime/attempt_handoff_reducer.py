"""Replay-only projection for implementation attempts and negative handoffs.

The reducer does not emit events or mutate task truth.  It gives recovery,
completion gates, and Web projections one deterministic answer for which
feedback remains open and which handoff is waiting for delivery, a worker
claim, or independent verification.
"""

from __future__ import annotations

import hashlib
from typing import Any, Mapping

from zf.core.events.model import ZfEvent
from zf.runtime.candidate_result_binding import candidate_task_integrated_commits
from zf.runtime.task_ref_handoff_correction import verified_task_ref_correction


SCHEMA_VERSION = "attempt-handoff-snapshot.v1"
_HANDOFF_OPEN = frozenset({
    "published",
    "acknowledged",
    "resolution_claimed",
    "residual",
})
_VERIFY_SUCCESS = frozenset({
    "verify.passed",
    "test.passed",
    "review.approved",
    "lane.stage.completed",
    "module.parity.closed",
})
_VERIFY_FAILURE = frozenset({
    "verify.failed",
    "test.failed",
    "review.rejected",
    "lane.stage.failed",
})
_IMPL_SUCCESS = frozenset({
    "dev.build.done",
    "impl.child.completed",
    "fix.child.completed",
    "task.attempt.succeeded",
})


def reduce_attempt_handoffs(
    events: list[ZfEvent],
    *,
    workflow_run_id: str = "",
    _aliases: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Derive a replay-stable shadow snapshot from canonical events."""

    ledger_events = events
    ledger_event_indexes = {
        event.id: index
        for index, event in enumerate(ledger_events)
        if event.id
    }
    if workflow_run_id:
        from zf.runtime.run_scope import events_for_run

        events = events_for_run(events, run_id=workflow_run_id, _aliases=_aliases)

    handoffs: dict[str, dict[str, Any]] = {}
    findings: dict[str, dict[str, Any]] = {}
    attempts: dict[str, dict[str, Any]] = {}
    accepted_results: dict[str, dict[str, Any]] = {}
    generations: dict[str, str] = {}
    stale_claims: list[dict[str, str]] = []
    event_by_id: dict[str, ZfEvent] = {}
    seen_ids: set[str] = set()

    for event_index, event in enumerate(events):
        if event.id and event.id in seen_ids:
            continue
        if event.id:
            seen_ids.add(event.id)
            event_by_id[event.id] = event
        payload = event.payload if isinstance(event.payload, dict) else {}
        task_id = _task_id(event, payload)
        generation = str(payload.get("task_map_generation") or "").strip()
        if task_id and generation:
            generations[task_id] = generation

        if event.type == "task.rework.requested" and task_id:
            finding_ids = _finding_ids(payload, task_id=task_id)
            attempt = int(payload.get("attempt") or 0)
            failure_fingerprint = str(
                payload.get("failure_fingerprint") or ""
            ).strip()
            contract_revision = str(payload.get("contract_revision") or "")
            for prior in handoffs.values():
                if (
                    prior["task_id"] == task_id
                    and prior["status"] in _HANDOFF_OPEN
                    and _new_rework_supersedes(
                    prior,
                    finding_ids=finding_ids,
                    failure_fingerprint=failure_fingerprint,
                    contract_revision=contract_revision,
                    task_map_generation=generation,
                    attempt=attempt,
                )
                ):
                    prior["status"] = "superseded"
                    prior["last_event_id"] = event.id
                    _set_finding_status(findings, prior, "superseded", event)
            handoff = {
                "request_event_id": event.id,
                "task_id": task_id,
                "attempt": attempt,
                "dispatch_id": str(payload.get("dispatch_id") or ""),
                "delivery_mode": str(payload.get("delivery_mode") or "fresh_session"),
                "workflow_run_id": str(payload.get("workflow_run_id") or event.correlation_id or ""),
                "contract_revision": contract_revision,
                "task_map_generation": generation,
                "failure_fingerprint": failure_fingerprint,
                "feedback_id": str(payload.get("feedback_id") or ""),
                "feedback_ref": str(payload.get("rework_feedback_ref") or ""),
                "feedback_digest": str(payload.get("rework_feedback_digest") or ""),
                "finding_ids": finding_ids,
                "status": "published",
                "target_commit": "",
                "evidence_refs": [],
                "last_event_id": event.id,
            }
            handoffs[event.id] = handoff
            for finding_id in finding_ids:
                findings[finding_id] = {
                    "finding_id": finding_id,
                    "feedback_id": handoff["feedback_id"],
                    "task_id": task_id,
                    "request_event_id": event.id,
                    "status": "published",
                    "target_commit": "",
                    "last_event_id": event.id,
                }
            continue

        request_id = _request_id(event, payload, handoffs)
        if event.type in {
            "task.dispatched",
            "task.rework.continuation_injected",
        } and request_id:
            handoff = handoffs[request_id]
            if handoff["status"] == "published":
                handoff["status"] = "acknowledged"
            handoff["dispatch_id"] = str(
                payload.get("dispatch_id") or handoff["dispatch_id"]
            )
            handoff["delivery_mode"] = str(
                payload.get("delivery_mode") or handoff["delivery_mode"]
            )
            handoff["last_event_id"] = event.id
            _set_finding_status(findings, handoff, "acknowledged", event)

        if event.type == "task.dispatched" and task_id:
            attempts[task_id] = {
                "task_id": task_id,
                "dispatch_id": str(payload.get("dispatch_id") or event.id),
                "holder": str(payload.get("assignee") or payload.get("role_instance") or ""),
                "status": "active",
                "source_event_id": event.id,
            }

        # Shutdown and boot recovery release a specific unfinished dispatch.
        # A retry through a fanout has its own identity and cannot settle it.
        if event.type == "task.requeued" and event.actor == "zf-cli":
            attempt = attempts.get(task_id)
            if (
                attempt and attempt["status"] == "active"
                and payload.get("source") in {"graceful_stop_inflight_cleanup", "zf_start_boot_reconcile"}
                and payload.get("from_status") == "in_progress" and payload.get("to_status") == "backlog"
                and payload.get("from_dispatch_id") and payload["from_dispatch_id"] == attempt["dispatch_id"]
                and payload.get("from_assignee") == attempt["holder"]
            ):
                attempt["status"] = "requeued"

        if event.type in _IMPL_SUCCESS and task_id:
            handoff = _latest_handoff(handoffs, task_id, {"acknowledged"})
            if handoff is not None:
                target_commit = _target_commit(payload)
                if not target_commit:
                    _record_stale(stale_claims, event, handoff, "missing_target_commit")
                elif not _identity_matches(handoff, payload):
                    _record_stale(stale_claims, event, handoff, "identity_mismatch")
                else:
                    handoff["status"] = "resolution_claimed"
                    handoff["target_commit"] = target_commit
                    handoff["evidence_refs"] = _strings(payload.get("evidence_refs"))
                    handoff["last_event_id"] = event.id
                    _set_finding_status(
                        findings,
                        handoff,
                        "resolution_claimed",
                        event,
                        target_commit=target_commit,
                    )
            attempt = attempts.get(task_id)
            if attempt is not None and _dispatch_matches(attempt, payload):
                attempt["status"] = "reported"
                attempt["result_event_id"] = event.id
                attempt["target_commit"] = _target_commit(payload)

        if event.type == "dispatch.terminal.recorded" and task_id:
            accepted_results[task_id] = {
                "task_id": task_id,
                "dispatch_id": str(payload.get("dispatch_id") or ""),
                "event_type": str(payload.get("event_type") or ""),
                "result_event_id": str(payload.get("event_id") or event.causation_id or ""),
                "record_event_id": event.id,
            }
            attempt = attempts.get(task_id)
            if attempt is not None and _dispatch_matches(attempt, payload):
                attempt["status"] = "accepted"
                attempt["accepted_event_id"] = event.id

        explicit_status = _explicit_feedback_status(event.type)
        if explicit_status and request_id:
            handoff = handoffs[request_id]
            target_commit = _target_commit(payload)
            if explicit_status in {"resolution_claimed", "verified_closed"} and (
                not target_commit or not _identity_matches(handoff, payload)
            ):
                _record_stale(stale_claims, event, handoff, "explicit_identity_mismatch")
            else:
                handoff["status"] = explicit_status
                handoff["target_commit"] = target_commit or handoff["target_commit"]
                handoff["last_event_id"] = event.id
                _set_finding_status(
                    findings,
                    handoff,
                    explicit_status,
                    event,
                    target_commit=handoff["target_commit"],
                )

        if (
            event.type in _VERIFY_SUCCESS
            and _is_independent_verification(event, payload)
            and _verification_passed(event, payload)
        ):
            event_prefix = events[: event_index + 1]
            target_commit = _target_commit(payload) or _candidate_head_for_verification(
                event_prefix,
                event=event,
                payload=payload,
            )
            verified_task_ids = _verification_task_ids(event, payload)
            workflow_id = str(
                payload.get("workflow_run_id")
                or payload.get("run_id")
                or event.correlation_id
                or workflow_run_id
                or ""
            ).strip()
            ledger_event_index = ledger_event_indexes.get(event.id)
            binding_event_prefix = (
                ledger_events[: ledger_event_index + 1]
                if ledger_event_index is not None
                else event_prefix
            )
            integrated_commits = (
                candidate_task_integrated_commits(
                    binding_event_prefix,
                    workflow_run_id=workflow_id,
                    candidate_head_commit=target_commit,
                )
                if target_commit and workflow_id
                else {}
            )
            verified_task_ids.update(integrated_commits)
            for verified_task_id in sorted(verified_task_ids):
                matching = [
                    handoff
                    for handoff in handoffs.values()
                    if handoff["task_id"] == verified_task_id
                    and handoff["status"] == "resolution_claimed"
                ]
                for handoff in matching:
                    valid_targets = set(integrated_commits.get(verified_task_id, set()))
                    if (valid_targets and handoff["target_commit"] not in valid_targets
                            and _identity_matches(handoff, payload, require_dispatch=False)):
                        correction = verified_task_ref_correction(
                            event_by_id, handoff, event, target_commit, valid_targets,
                        )
                        if correction:
                            handoff["ref_correction"] = correction
                            handoff["target_commit"] = correction["target_commit"]
                    if target_commit:
                        valid_targets.add(target_commit)
                    if (
                        not valid_targets
                        or handoff["target_commit"] not in valid_targets
                    ):
                        _record_stale(
                            stale_claims,
                            event,
                            handoff,
                            "verification_target_mismatch",
                        )
                    elif not _identity_matches(
                        handoff,
                        payload,
                        require_dispatch=False,
                    ):
                        _record_stale(
                            stale_claims,
                            event,
                            handoff,
                            "verification_identity_mismatch",
                        )
                    else:
                        handoff["status"] = "verified_closed"
                        handoff["last_event_id"] = event.id
                        _set_finding_status(
                            findings,
                            handoff,
                            "verified_closed",
                            event,
                            target_commit=target_commit,
                        )

        if (
            event.type in _VERIFY_FAILURE
            and task_id
            and _is_independent_verification(event, payload)
            and _verification_rejected(event, payload)
        ):
            handoff = _latest_handoff(handoffs, task_id, {"resolution_claimed"})
            if handoff is not None:
                target_commit = _target_commit(payload)
                if target_commit and target_commit == handoff["target_commit"]:
                    handoff["status"] = "residual"
                    handoff["last_event_id"] = event.id
                    _set_finding_status(
                        findings,
                        handoff,
                        "residual",
                        event,
                        target_commit=target_commit,
                    )

    handoff_rows = list(handoffs.values())
    finding_rows = list(findings.values())
    open_findings = [
        row for row in finding_rows if row["status"] in _HANDOFF_OPEN
    ]
    pending_handoffs = [row for row in handoff_rows if row["status"] in _HANDOFF_OPEN]
    return {
        "schema_version": SCHEMA_VERSION,
        "is_derived_projection": True,
        "delivery_phase": _delivery_phase(
            events,
            open_findings=open_findings,
            pending_handoffs=pending_handoffs,
            accepted_results=accepted_results,
        ),
        "open_feedback_count": len(open_findings),
        "pending_handoff_count": len(pending_handoffs),
        "open_feedback": open_findings,
        "pending_handoffs": pending_handoffs,
        "handoffs": handoff_rows,
        "active_attempts": list(attempts.values()),
        "accepted_results": list(accepted_results.values()),
        "authoritative_generations": generations,
        "stale_claims": stale_claims,
    }


def _finding_ids(payload: Mapping[str, Any], *, task_id: str) -> list[str]:
    ids = _strings(payload.get("finding_ids"))
    if ids:
        return ids
    seed = "\0".join((
        task_id,
        str(payload.get("failure_fingerprint") or "legacy"),
        str(payload.get("feedback_id") or payload.get("rework_feedback_ref") or ""),
    ))
    return ["finding-legacy-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]]


def _new_rework_supersedes(
    prior: Mapping[str, Any],
    *,
    finding_ids: list[str],
    failure_fingerprint: str,
    contract_revision: str,
    task_map_generation: str,
    attempt: int,
) -> bool:
    if set(prior.get("finding_ids") or []) & set(finding_ids):
        return True
    prior_fingerprint = str(prior.get("failure_fingerprint") or "").strip()
    if (
        failure_fingerprint
        and prior_fingerprint
        and failure_fingerprint == prior_fingerprint
    ):
        return True
    if (
        task_map_generation
        and not str(prior.get("task_map_generation") or "").strip()
        and not any(
            str(prior.get(key) or "").strip()
            for key in (
                "contract_revision",
                "failure_fingerprint",
                "feedback_id",
                "feedback_ref",
                "feedback_digest",
            )
        )
    ):
        return True
    return (
        contract_revision == "legacy"
        and str(prior.get("contract_revision") or "") == "legacy"
        and attempt > int(prior.get("attempt") or 0)
    )


def _verification_task_ids(
    event: ZfEvent,
    payload: Mapping[str, Any],
) -> set[str]:
    task_ids = set(_strings(payload.get("task_ids")))
    task_id = _task_id(event, payload)
    if task_id:
        task_ids.add(task_id)
    result = payload.get("verification_result")
    if isinstance(result, Mapping):
        result_task_id = str(result.get("task_id") or "").strip()
        if result_task_id:
            task_ids.add(result_task_id)
    return task_ids


def _candidate_head_for_verification(
    events: list[ZfEvent],
    *,
    event: ZfEvent,
    payload: Mapping[str, Any],
) -> str:
    target_ref = str(
        payload.get("target_ref") or payload.get("candidate_ref") or ""
    ).strip()
    generation = str(payload.get("task_map_generation") or "").strip()
    workflow_id = str(
        payload.get("workflow_run_id")
        or payload.get("run_id")
        or event.correlation_id
        or ""
    ).strip()
    for candidate in reversed(events):
        if candidate.type != "candidate.ready":
            continue
        body = candidate.payload if isinstance(candidate.payload, dict) else {}
        candidate_run = str(
            body.get("workflow_run_id")
            or body.get("run_id")
            or candidate.correlation_id
            or ""
        ).strip()
        if workflow_id and candidate_run and workflow_id != candidate_run:
            continue
        candidate_generation = str(
            body.get("task_map_generation") or ""
        ).strip()
        if generation and candidate_generation and generation != candidate_generation:
            continue
        candidate_ref = str(body.get("candidate_ref") or "").strip()
        if target_ref and candidate_ref and target_ref != candidate_ref:
            continue
        head = str(body.get("candidate_head_commit") or "").strip()
        if head:
            return head
    return ""


def _request_id(
    event: ZfEvent,
    payload: Mapping[str, Any],
    handoffs: Mapping[str, Mapping[str, Any]],
) -> str:
    candidates = (
        payload.get("rework_request_event_id"),
        payload.get("task_rework_request_event_id"),
        payload.get("request_event_id"),
        event.causation_id,
    )
    for value in candidates:
        candidate = str(value or "").strip()
        if candidate in handoffs:
            return candidate
    # Task pipeline retries bind the request inside typed feedback instead of
    # changing dispatch causation (which still points at the admitted Plan).
    if event.type == "task.dispatched" and payload.get("task_pipeline_stage") == "impl":
        feedback = payload.get("rework_feedback")
        if isinstance(feedback, list):
            for item in feedback:
                if not isinstance(item, Mapping):
                    continue
                request_id = str(item.get("blocking_event_id") or "")
                handoff = handoffs.get(request_id)
                if (
                    handoff is not None
                    and handoff["status"] == "published"
                    and handoff["task_id"] == _task_id(event, payload)
                    and all(
                        handoff.get(key) and handoff[key] == payload.get(key)
                        for key in ("workflow_run_id", "task_map_generation")
                    )
                ):
                    return request_id
    return ""


def _latest_handoff(
    handoffs: Mapping[str, dict[str, Any]],
    task_id: str,
    statuses: set[str],
) -> dict[str, Any] | None:
    for handoff in reversed(list(handoffs.values())):
        if handoff["task_id"] == task_id and handoff["status"] in statuses:
            return handoff
    return None


def _set_finding_status(
    findings: dict[str, dict[str, Any]],
    handoff: Mapping[str, Any],
    status: str,
    event: ZfEvent,
    *,
    target_commit: str = "",
) -> None:
    for finding_id in handoff["finding_ids"]:
        finding = findings.get(finding_id)
        if finding is None or finding["request_event_id"] != handoff["request_event_id"]:
            continue
        finding["status"] = status
        finding["last_event_id"] = event.id
        if target_commit:
            finding["target_commit"] = target_commit


def _record_stale(
    rows: list[dict[str, str]],
    event: ZfEvent,
    handoff: Mapping[str, Any],
    reason: str,
) -> None:
    rows.append({
        "event_id": event.id,
        "event_type": event.type,
        "task_id": str(handoff["task_id"]),
        "request_event_id": str(handoff["request_event_id"]),
        "reason": reason,
    })


def _identity_matches(
    handoff: Mapping[str, Any],
    payload: Mapping[str, Any],
    *,
    require_dispatch: bool = True,
) -> bool:
    for key in ("workflow_run_id", "contract_revision", "task_map_generation"):
        expected = str(handoff.get(key) or "").strip()
        actual = str(payload.get(key) or "").strip()
        # Historical repair dispatches materialized a missing revision as the
        # sentinel "legacy".  It carries no identity information and must not
        # reject a later completion that has the real contract revision.
        if key == "contract_revision" and expected == "legacy":
            continue
        if expected and actual and expected != actual:
            return False
    if not require_dispatch:
        return True
    expected_dispatch = str(handoff.get("dispatch_id") or "").strip()
    actual_dispatch = str(payload.get("dispatch_id") or "").strip()
    return not (expected_dispatch and actual_dispatch and expected_dispatch != actual_dispatch)


def _dispatch_matches(attempt: Mapping[str, Any], payload: Mapping[str, Any]) -> bool:
    expected = str(attempt.get("dispatch_id") or "")
    actual = str(payload.get("dispatch_id") or "")
    return not expected or not actual or expected == actual


def _task_id(event: ZfEvent, payload: Mapping[str, Any]) -> str:
    return str(event.task_id or payload.get("task_id") or "").strip()


def _target_commit(payload: Mapping[str, Any]) -> str:
    result = payload.get("verification_result")
    result = result if isinstance(result, Mapping) else {}
    target = payload.get("target_snapshot")
    target = target if isinstance(target, Mapping) else {}
    return str(
        payload.get("target_commit")
        or payload.get("source_commit")
        or payload.get("candidate_head_commit")
        or result.get("target_commit")
        or target.get("target_commit")
        or ""
    ).strip()


def _verification_passed(event: ZfEvent, payload: Mapping[str, Any]) -> bool:
    result = payload.get("verification_result")
    if isinstance(result, Mapping):
        return (
            str(result.get("execution_status") or "completed") == "completed"
            and str(result.get("verdict") or "passed") == "passed"
        )
    return str(payload.get("failure_class") or "none") in {"", "none"}


def _verification_rejected(event: ZfEvent, payload: Mapping[str, Any]) -> bool:
    result = payload.get("verification_result")
    if isinstance(result, Mapping):
        return str(result.get("verdict") or "") == "rejected"
    return str(payload.get("failure_class") or "product_rejection") == "product_rejection"


def _is_independent_verification(
    event: ZfEvent,
    payload: Mapping[str, Any],
) -> bool:
    if event.type == "module.parity.closed":
        return True
    if event.type.startswith(("verify.", "test.", "review.")):
        return True
    if not event.type.startswith("lane.stage."):
        return False
    owner = " ".join((
        str(payload.get("verification_owner") or ""),
        str(payload.get("verification_tier") or ""),
        str(payload.get("stage_slot") or payload.get("stage_id") or ""),
        str(payload.get("role") or payload.get("role_name") or event.actor or ""),
    )).lower()
    return any(marker in owner for marker in ("verify", "test", "review", "judge"))


def _explicit_feedback_status(event_type: str) -> str:
    return {
        "rework.feedback.published": "published",
        "rework.feedback.acknowledged": "acknowledged",
        "rework.feedback.resolution_claimed": "resolution_claimed",
        "rework.feedback.verified_closed": "verified_closed",
        "rework.feedback.residual": "residual",
        "rework.feedback.rerouted": "rerouted",
    }.get(event_type, "")


def _delivery_phase(
    events: list[ZfEvent],
    *,
    open_findings: list[dict[str, Any]],
    pending_handoffs: list[dict[str, Any]],
    accepted_results: Mapping[str, Mapping[str, Any]],
) -> str:
    if any(event.type in {"ship.completed", "ship.done"} for event in events):
        return "ship_delivered"
    if any(event.type == "run.goal.completed" for event in events):
        return "goal_completed"
    if open_findings:
        statuses = {row["status"] for row in open_findings}
        if "residual" in statuses:
            return "feedback_residual"
        if "resolution_claimed" in statuses:
            return "feedback_resolution_claimed"
        if "acknowledged" in statuses:
            return "feedback_acknowledged"
        return "feedback_published"
    if pending_handoffs:
        return "handoff_pending"
    if accepted_results:
        return "result_accepted"
    if any(event.type in _IMPL_SUCCESS for event in events):
        return "result_reported"
    if any(event.type == "task.dispatched" for event in events):
        return "provider_running"
    return "not_started"


def _strings(value: Any) -> list[str]:
    source = value if isinstance(value, (list, tuple, set)) else []
    return [str(item).strip() for item in source if str(item).strip()]


__all__ = ["SCHEMA_VERSION", "reduce_attempt_handoffs"]
