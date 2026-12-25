"""Bind on-demand Task Verify bodies to the Judge's admitted Candidate cohort."""

from pathlib import Path

from zf.core.events import ZfEvent
from zf.runtime.call_result_envelope import hydrate_call_result_envelope
from zf.runtime.candidate_plan_recovery import current_frozen_reader_inputs
from zf.runtime.candidate_result_binding import candidate_task_source_commits
from zf.runtime.fanout_retrigger_guard import is_stall_trigger_copy
from zf.runtime.goal_judge_admissions import JudgeAdmissionError
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def _locator(descriptor: dict) -> dict:
    if (not isinstance(descriptor, dict) or descriptor.get("access_scope")
            or not descriptor.get("ref") or not descriptor.get("sha256")):
        raise ValueError("not a shareable result reference")
    return {key: descriptor[key] for key in ("ref", "sha256")}


def candidate_report_locator(
    state: Path, admission: ZfEvent, envelope: dict, *, run: str, generation: str, target: str,
) -> dict[str, str]:
    """Grant an optional body read for a selected, shareable Candidate vote only."""
    admitted = admission.payload
    try:
        if (admission.origin != "kernel" or admitted.get("admission_status") != "admitted"
                or admitted.get("workflow_run_id") != run or admitted.get("semantic_verdict") != "passed"
                or admitted.get("control_result_schema") != "verification-result.v1"
                or admitted["source_event_id"] not in envelope["source_event_ids"]):
            return {}
        _locator(admitted["envelope_ref"])
        control = _locator(admitted["control_result_ref"])
        if control != _locator(envelope["control_result"]):
            return {}
        report = hydrate_sidecar_ref(state, admitted["control_result_ref"]).payload
        if (not isinstance(report, dict) or report.get("verification_owner") != "candidate_verify"
                or report.get("schema_version") != "verification-result.v1" or report.get("verdict") != "passed"):
            return {}
        expected = {"workflow_run_id": run, "task_map_generation": generation, "target_commit": target}
        expected.update({k: admitted[k] for k in ("operation_id", "attempt_id", "request_hash", "dispatch_id")})
        if not all(expected.values()) or any(
            source.get(k) != value for source in (envelope["identity"], report) for k, value in expected.items()
        ):
            return {}
        return control
    except (ValueError, OSError, TypeError, KeyError):
        # Legacy and unreadable evidence cannot extend the Judge's read scope.
        return {}


def _member_result(state: Path, by_id: dict, member: dict, *, run: str, freeze: str,
                   publication_type: str = "task.pipeline.verify.completed") -> dict:
    publication = by_id[member["verification_event_id"]]
    published = publication.payload
    if publication.type != publication_type or publication.task_id != member["task_id"]:
        raise ValueError("wrong Task Verify publication")
    admission = by_id[published["semantic_submit_admission_event_id"]]
    admitted = admission.payload
    control = _locator(admitted["control_result_ref"])
    envelope_ref = _locator(admitted["envelope_ref"])
    if (admission.task_id != member["task_id"] or admission.type != "workflow.call.result.admitted" or admission.origin != "kernel"
            or admitted.get("admission_status") != "admitted" or admitted.get("semantic_verdict") != "passed"
            or admitted.get("control_result_schema") != "verification-result.v1" or admitted.get("source_event_id") != publication.id
            or admitted.get("workflow_run_id") != run or member["workflow_run_id"] != run
            or control != {"ref": member["verification_result_ref"], "sha256": member["verification_result_digest"]}
            or control != _locator(published["control_result_ref"]) or envelope_ref != _locator(published["call_result_envelope_ref"])):
        raise ValueError("Task Verify publication differs from frozen admission")
    envelope = hydrate_call_result_envelope(state, admitted["envelope_ref"])
    if publication.id not in envelope["source_event_ids"] or _locator(envelope["control_result"]) != control:
        raise ValueError("Task Verify envelope differs from its admitted result")
    body = hydrate_sidecar_ref(state, admitted["control_result_ref"]).payload
    expected = {key: member[key] for key in (
        "workflow_run_id", "task_id", "task_map_generation", "target_commit",
        "contract_snapshot_ref", "contract_snapshot_digest", "target_snapshot_ref", "target_snapshot_digest",
    )}
    if publication_type == "verify.child.completed":
        expected["plan_artifact_package_digest"] = member["plan_artifact_package_digest"]
        if not isinstance(body, dict) or body.get("candidate_ref") != member["candidate_ref"]:
            raise ValueError("Light verification belongs to a different candidate")
    invocation = {key: admitted[key] for key in ("operation_id", "request_hash", "attempt_id", "dispatch_id")}
    if (not isinstance(body, dict) or not all(invocation.values()) or not all(expected.values())
            or any(row.get(key) != value for key, value in (expected | invocation).items()
                   for row in (published, envelope["identity"], body))
            or body.get("verification_owner") != "task_verify" or body.get("verdict") != "passed"
            or body.get("schema_version") != "verification-result.v1" or body.get("role_instance") != publication.actor
            or envelope["identity"].get("producer_role") != publication.actor):
        raise ValueError("Task Verify result identity differs from its frozen Task")
    return {"source_id": "task-verify-" + member["task_id"], "task_id": member["task_id"],
            "candidate_event_id": freeze, "target_commit": member["target_commit"], "verification_event_id": publication.id,
            "admitted_event_id": admission.id, **invocation, "envelope": envelope_ref, "control_result": control}


def light_review_candidate(events: list[ZfEvent], batch: dict, run: str, generation: str, target: str) -> ZfEvent | None:
    """Resolve a Light integration for read-only review, never as a native freeze receipt."""
    plan = package = candidate = None
    for event in events:
        data = event.payload
        if (data.get("workflow_run_id") or event.correlation_id) != run:
            continue
        if event.type == "task_map.ready":
            if (plan and package and event.origin == "kernel" and data.get("source") == "run_manager_candidate_rework"
                    and data.get("rework_of") and data["rework_of"] == event.causation_id
                    and data.get("task_map_generation") == generation
                    and data.get("plan_artifact_package_digest") == package.payload.get("package_digest")
                    and all(data.get(k) and data[k] == plan.payload.get(k) for k in ("flow_kind", "pdd_id", "task_map_ref"))):
                # An unchanged, already admitted Light map may be retried. Require a fresh candidate.
                plan, candidate = event, None
                continue
            plan = event if (event.origin == "kernel" and data.get("source") == "light_flow_kernel"
                             and data.get("flow_kind") in {"issue", "prd"}) else None
            package = candidate = None
        elif event.type == "plan.artifact_package.admitted" and data.get("package_slot") == "execution_plan":
            package = event if (plan and event.origin == "kernel" and data.get("source_event_id") == plan.id
                                and data.get("task_map_generation") == generation) else None
            candidate = None
        elif event.type in {"candidate.started", "candidate.integration.started", "candidate.updated"}:
            candidate = None
        elif event.type == "candidate.ready":
            candidate = None
            if (plan and package and event.origin == "kernel" and event.id == batch.get("candidate_event_id")
                    and data.get("workflow_run_id") == run and not data.get("schema_version")
                    and data.get("flow_kind") == plan.payload["flow_kind"]
                    and data.get("status") == "completed" and data.get("candidate_ref")
                    and target and data.get("commit") == data.get("candidate_head_commit") == target
                    and generation and data.get("task_map_generation") == generation
                    and data.get("plan_artifact_package_digest")
                    and data["plan_artifact_package_digest"] == package.payload.get("package_digest")):
                candidate = event
    return candidate


def _light_task_results(state: Path, events: list[ZfEvent], by_id: dict, batch: dict, candidate: ZfEvent,
                        task_ids: set[str] | None) -> list[dict]:
    """Light task readers validate the integrated head directly after candidate.ready."""
    head = candidate.payload
    run = head["workflow_run_id"]
    publication = events[-1].payload
    pins = {k: head[k] for k in ("task_map_generation", "plan_artifact_package_digest", "candidate_ref")}
    pins["target_commit"] = head["candidate_head_commit"]
    if any(publication.get(k) != v for k, v in pins.items()):
        return []
    after = {e.id for e in events[events.index(candidate) + 1:]}
    results = {}
    for reader_id in batch["readers"]:
        try:
            admission = by_id[reader_id]
            vote = by_id[admission.payload["source_event_id"]]
            task = vote.task_id
            if (reader_id not in after or vote.id not in after or not task
                    or task not in head.get("completed_task_ids", [])
                    or (task_ids is not None and task not in task_ids)
                    or vote.payload.get("semantic_submit_admission_event_id") != reader_id
                    or vote.payload.get("status") != "completed"
                    or any(vote.payload.get(k) != v for k, v in pins.items())):
                continue
            control = _locator(admission.payload["control_result_ref"])
            member = {**vote.payload, "task_id": task, "verification_event_id": vote.id,
                      "verification_result_ref": control["ref"], "verification_result_digest": control["sha256"]}
            row = _member_result(state, by_id, member, run=run, freeze=candidate.id,
                                 publication_type="verify.child.completed")
        except (KeyError, ValueError, OSError, TypeError):
            continue
        if task in results and results[task] != row:
            raise JudgeAdmissionError("Light readers disagree on Task Verify evidence: " + task)
        results[task] = row
    return [results[k] for k in sorted(results)]


def judge_task_verify_evidence(state: Path, events: list[ZfEvent], *, batch: dict | None,
                               run: str, generation: str, target: str, task_ids: set[str] | None = None) -> list[dict]:
    """Return exact addressable results. Unproven legacy or external grants remain absent."""
    if not batch:
        return []
    end = next((i for i, e in enumerate(events) if e.id == batch.get("publication")), None)
    if end is None:
        return []
    before = events[:end + 1]
    by_id = {e.id: e for e in before}
    publication = before[-1]
    if (publication.origin != "kernel" or publication.type not in {"test.passed", "verify.passed"}
            or publication.payload.get("workflow_run_id") != run):
        return []
    light = light_review_candidate(before, batch, run, generation, target)
    if light:
        return _light_task_results(state, before, by_id, batch, light, task_ids)
    members_by_task = {}
    native = None
    for reader_id in batch["readers"]:
        try:
            reader = by_id[reader_id]
            a = reader.payload
            if (reader.origin != "kernel" or reader.type != "workflow.call.result.admitted"
                    or a.get("workflow_run_id") != run or a.get("semantic_verdict") != "passed"
                    or a.get("control_result_schema") != "verification-result.v1"):
                continue
            result = hydrate_sidecar_ref(state, a["control_result_ref"]).payload
            if not isinstance(result, dict) or result.get("verification_owner") != "candidate_verify":
                continue
            candidate, trigger, contract = current_frozen_reader_inputs(state, before, result)
            original = by_id.get(batch["candidate_event_id"])
            same_trigger = trigger.id == batch["candidate_event_id"] or (
                original is not None and original.origin == trigger.origin == "kernel"
                and original in before[:before.index(trigger)] and is_stall_trigger_copy(trigger, original))
            if (not same_trigger or candidate.id != publication.payload.get("candidate_snapshot_event_id")
                    or candidate.payload.get("task_map_generation") != generation or candidate.payload.get("candidate_head_commit") != target):
                continue
            source = contract["source_refs"]
            if (source["freeze_receipt_ref"] != candidate.payload["freeze_receipt_ref"]["ref"]
                    or source["freeze_receipt_digest"] != candidate.payload["freeze_receipt_digest"]):
                continue
            members = contract.get("child_authorities", [])
            if not {m["task_id"] for m in members}.issubset(candidate.payload["completed_task_ids"]):
                continue
        except (ValueError, OSError, KeyError, TypeError):
            continue
        native = candidate
        for member in members:
            task = member["task_id"]
            if task in members_by_task and members_by_task[task] != member:
                raise JudgeAdmissionError("current Readers disagree on Task Verify evidence: " + task)
            members_by_task[task] = member
    if not native or not members_by_task:
        return []
    freeze_history = before[:before.index(native) + 1]
    commits = candidate_task_source_commits(freeze_history, workflow_run_id=run, candidate_head_commit=target)
    task_events = {e.id: e for e in freeze_history}
    rows = []
    for task, member in sorted(members_by_task.items()):
        if task_ids is not None and task not in task_ids:
            continue
        if not commits.get(task) or member.get("target_commit") != commits[task]:
            continue
        try:
            rows.append(_member_result(state, task_events, member, run=run, freeze=native.id))
        except (ValueError, OSError, KeyError, TypeError):
            # Invalid or pre-admission historical evidence grants no new access.
            continue
    return rows
