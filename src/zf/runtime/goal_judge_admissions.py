"""Follow a Goal's successful Candidate and Discovery publications to their admitted inputs."""
from typing import Mapping, Sequence

from zf.core.events import ZfEvent
from zf.core.events.module_parity import is_module_parity_scan_completed_event
from zf.runtime.candidate_reader_report import reader_fanout_trigger
from zf.runtime.candidate_result_binding import same_task_map_generation
from zf.runtime.goal_candidate_batch import bind_goal_candidate_batch, discovery_follows_publication
from zf.runtime.goal_verification import current_goal_candidate


class JudgeAdmissionError(ValueError):
    """A declared batch cannot be bound to this closure's evidence."""


def current_judge_admissions(events: list[ZfEvent], source: ZfEvent, *, run: str,
                             candidate_ref: str, target: str, generation: str,
                             required_specialists: tuple[dict, ...] = (),
                             advisory_specialists: tuple[dict, ...] = ()) -> dict | None:
    scoped = [e for e in events if (e.payload.get("workflow_run_id") or e.correlation_id) == run]
    by_id = {e.id: e for e in scoped}
    candidate = current_goal_candidate(scoped, candidate_ref=candidate_ref, target_commit=target)
    batch = bind_goal_candidate_batch(scoped, candidate, {
        "candidate_ref": candidate_ref, "target_commit": target, "task_map_generation": generation,
    }) if candidate else None
    if required_specialists and (not batch or source.type != "flow.discovery.completed"):
        raise JudgeAdmissionError("required Judge specialist opinions lack current Discovery publication")
    if batch is None:
        # A missing declaration cannot turn signed batch Reader votes into legacy independent Verify.
        for e in scoped:
            if e.type != "workflow.call.result.admitted" or e.origin != "kernel":
                continue
            vote = by_id.get(e.payload.get("source_event_id"))
            if (vote and vote.type in {"verify.child.completed", "verify.child.failed"}
                    and vote.payload.get("output_profile_id") == "candidate-verify"
                    and vote.payload.get("semantic_submit_admission_event_id") == e.id
                    and vote.payload.get("target_commit") == target
                    and (vote.payload.get("candidate_ref") or vote.payload.get("target_ref")) == candidate_ref
                    and same_task_map_generation(vote.payload.get("task_map_generation") or "", generation)):
                raise JudgeAdmissionError("signed Candidate Reader votes lack their declared batch")
        return None
    if batch.status != "exact" or source.origin != "kernel" or source.id not in by_id:
        raise JudgeAdmissionError("current Candidate Reader batch is incomplete or ambiguous")
    readers = [
        by_id[by_id[child].causation_id].payload["semantic_submit_admission_event_id"]
        for child in batch.verification_member_event_ids
    ]
    discovery = []
    advisory = []
    if source.id != batch.verification_batch_event_id:
        request_type = "flow.discovery.requested" if source.type == "flow.discovery.completed" else ""
        if is_module_parity_scan_completed_event(source.type):
            request_type = "verify.parity_scan.requested"
        fanout = source.payload.get("fanout_id")
        request = reader_fanout_trigger(scoped, by_id, fanout)
        if not discovery_follows_publication(scoped, by_id, request, request_type, batch.verification_batch_event_id):
            raise JudgeAdmissionError("Discovery does not follow the current Candidate publication")
        discovery = _discovery_admissions(scoped, by_id, source, request, fanout, required_specialists)
        if advisory_specialists:
            advisory = _advisory_admissions(scoped[:scoped.index(source)], request, advisory_specialists,
                                            candidate_ref=candidate_ref, target=target, generation=generation)
    explicit_refs = {ref for key in ("artifact_refs", "evidence_refs", "regression_refs", "test_refs", "e2e_refs")
                     for ref in source.payload.get(key) or [] if isinstance(ref, str)}
    supporting = [e.id for e in scoped if e.origin == "kernel" and e.type == "workflow.call.result.admitted"
                  and any((e.payload.get(k) or {}).get("ref") in explicit_refs
                          for k in ("control_result_ref", "envelope_ref"))]
    return {"candidate_event_id": batch.candidate_event_id, "publication": batch.verification_batch_event_id,
            "readers": readers, "discovery": discovery, "supporting": supporting,
            **({"advisory": advisory} if advisory else {})}


def admitted_parity_bridge(
    events: Sequence[ZfEvent], by_id: Mapping[str, ZfEvent], request: ZfEvent, publication: str,
) -> bool:
    """Prove the single admitted Refactor Verify bridge between the batch and the parity request."""
    batch = by_id.get(publication)
    bridge = by_id.get(request.causation_id)
    if (not batch or batch.type != "test.passed" or batch.origin != "kernel"
            or not bridge or bridge.type != "verify.passed" or bridge.origin != "kernel"
            or request.payload.get("source_event_id") != bridge.id
            or bridge.payload.get("stage_id") != "flow-verify-bridge"
            or bridge.payload.get("child_count") != 1 or bridge.payload.get("status") != "completed"):
        return False
    identity = ("candidate_ref", "candidate_head_commit", "target_commit",
                "task_map_generation", "plan_artifact_package_digest")
    run = batch.payload.get("workflow_run_id") or batch.correlation_id
    for edge in (bridge, request):
        if (not run or (edge.payload.get("workflow_run_id") or edge.correlation_id) != run
                or any(not batch.payload.get(k) or batch.payload[k] != edge.payload.get(k) for k in identity)):
            return False
    fanout = bridge.payload.get("fanout_id")
    starts = [e for e in events if e.type == "fanout.started" and e.origin == "kernel"
              and e.payload.get("fanout_id") == fanout]
    if not fanout or len(starts) != 1:
        return False
    start = starts[0]
    config = start.payload.get("aggregate") or {}
    if (not events.index(batch) < events.index(start) < events.index(bridge) < events.index(request)
            or start.causation_id != batch.id or start.payload.get("trigger_event_id") != batch.id
            or start.payload.get("stage_id") != "flow-verify-bridge"
            or start.payload.get("topology") != "fanout_reader" or config.get("mode") != "wait_for_all"
            or config.get("success_event") != bridge.type
            or config.get("child_success_event") != "verify.bridge.child.completed"):
        return False
    try:
        return len(_discovery_admissions(events, by_id, bridge, batch, fanout, ())) == 1
    except JudgeAdmissionError:
        return False


def _discovery_admissions(events: Sequence[ZfEvent], by_id: Mapping[str, ZfEvent], source: ZfEvent,
                          request: ZfEvent, fanout: str, required_specialists: tuple[dict, ...]) -> list[str]:
    aggregate = by_id.get(source.causation_id)
    if (not aggregate or aggregate.origin != "kernel" or aggregate.type != "fanout.aggregate.completed"
            or aggregate.payload.get("fanout_id") != fanout or aggregate.payload.get("status") != "completed"
            or aggregate.payload.get("success_event") != source.type
            or events.index(aggregate) >= events.index(source)):
        raise JudgeAdmissionError("Discovery publication lacks its completed aggregate")
    prior = [e for e in events[:events.index(aggregate)] if e.origin == "kernel" and e.payload.get("fanout_id") == fanout]
    starts = [e for e in prior if e.type == "fanout.started" and e.payload.get("trigger_event_id") == request.id]
    if len(starts) != 1:
        raise JudgeAdmissionError("Discovery roster is missing or ambiguous")
    start = starts[0]
    children = start.payload.get("expected_children") or []
    roster = {c["child_id"]: c.get("role_instance") for c in children if isinstance(c, dict) and c.get("child_id")}
    terminals = {e.payload.get("child_id"): e for e in prior[prior.index(start)+1:]
                 if e.type in {"fanout.child.dispatched", "fanout.child.completed", "fanout.child.failed"}}
    if not roster or len(roster) != len(children) or set(terminals) != set(roster) or not all(roster.values()):
        raise JudgeAdmissionError("Discovery is missing a declared child")
    if required_specialists:
        obligations = [(c.get("role_instance"), (c.get("payload") or {}).get("stage_obligation"))
                       for c in children]
        if len(roster) != len(required_specialists) + 1 or len(set(roster.values())) != len(roster) or any(
            (member["role"], member) not in obligations for member in required_specialists
        ):
            raise JudgeAdmissionError("Discovery lacks a required Judge specialist obligation")
    ids = []
    for child, terminal in terminals.items():
        admission = _signed_opinion(by_id, terminal, fanout, child, roster[child],
                                    (start.payload.get("aggregate") or {}).get("child_success_event"))
        if not admission:
            raise JudgeAdmissionError("Discovery child lacks its admitted result")
        ids.append(admission.id)
    return ids


def _signed_opinion(by_id, terminal, fanout, child, role, success_event):
    vote = by_id.get(terminal.causation_id)
    admission = by_id.get(vote.payload.get("semantic_submit_admission_event_id")) if vote else None
    if (terminal.type != "fanout.child.completed" or terminal.payload.get("role_instance") != role
            or not vote or vote.type != success_event or vote.payload.get("role_instance") != role
            or vote.payload.get("operation_id") != terminal.payload.get("operation_id")
            or vote.payload.get("fanout_id") != fanout or vote.payload.get("child_id") != child
            or not admission or admission.type != "workflow.call.result.admitted" or admission.origin != "kernel"
            or admission.payload.get("source_event_id") != vote.id or not admission.payload.get("envelope_ref")
            or terminal.payload.get("admitted_call_result_ref") != admission.payload["envelope_ref"]
            or not terminal.payload.get("operation_id")
            or terminal.payload["operation_id"] != admission.payload.get("operation_id")):
        return None
    return admission


def _advisory_admissions(prior, request, members, *, candidate_ref, target, generation):
    # Freeze advisory availability at the required Discovery publication. A late opinion cannot reopen a Judge.
    starts = [e for e in prior if e.type == "fanout.started" and e.origin == "kernel"
              and e.payload.get("stage_id") == "prd-judge-advisory" and e.payload.get("trigger_event_id") == request.id]
    if len(starts) != 1:
        return []
    start = starts[0]
    fanout = start.payload.get("fanout_id")
    by_id = {e.id: e for e in prior}
    roster = {c.get("child_id"): c for c in start.payload.get("expected_children") or [] if isinstance(c, dict)}
    terminals = {e.payload.get("child_id"): e for e in prior[prior.index(start)+1:] if e.origin == "kernel"
                 and e.payload.get("fanout_id") == fanout and e.type in {
                     "fanout.child.dispatched", "fanout.child.completed", "fanout.child.failed"}}
    signed = []
    for child, row in roster.items():
        member = (row.get("payload") or {}).get("stage_obligation")
        role = row.get("role_instance")
        terminal = terminals.get(child)
        if not terminal or member not in members or member["role"] != role:
            continue
        admission = _signed_opinion(by_id, terminal, fanout, child, role, "workflow.child.completed")
        if admission:
            vote = by_id[terminal.causation_id].payload
            if ((vote.get("candidate_ref") or vote.get("target_ref")) == candidate_ref
                    and vote.get("target_commit") == target
                    and same_task_map_generation(vote.get("task_map_generation") or "", generation)):
                signed.append(admission.id)
    return signed
