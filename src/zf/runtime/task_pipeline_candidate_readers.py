"""Bind frozen Task Pipeline candidates to configured candidate reader roles."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from zf.core.config.schema import FanoutAssignmentConfig, WorkflowStageConfig
from zf.core.events.model import ZfEvent
from zf.runtime.task_pipeline_contexts import CANDIDATE_FREEZE_RECEIPT_SCHEMA
from zf.runtime.task_pipeline_reconciler import task_pipeline_blocking


def candidate_reader_stages(runtime: Any, event: ZfEvent) -> list[WorkflowStageConfig]:
    from zf.runtime.stage_definition_binding import bound_stage

    if event.type == "candidate.ready":
        from zf.runtime.software_program_wait import reconcile
        if not reconcile(runtime,candidate=event):
            return []
    frozen = bound_stage(runtime, event.payload or {})
    if frozen is not None:
        stages = [frozen] if frozen.trigger == event.type else []
    else:
        stages = [
            frozen_candidate_reader_stage(runtime, stage, event)
            for stage in runtime.config.workflow.stages
            if stage.topology == "fanout_reader" and stage.trigger == event.type
            and runtime._fanout_stage_matches_trigger_event(stage, event)
        ]
    selected = []
    for stage in stages:
        try:
            selected.append(_assigned_reader_stage(runtime, stage, event))
        except ValueError as exc:
            reject_candidate_assignment(runtime, event, stage.id, str(exc))
    return selected


def reject_candidate_assignment(runtime: Any, source: ZfEvent, stage_id: str, error: str) -> None:
    events = runtime.event_log.read_all()
    if any(e.type == "task.fanout.rejected" and e.causation_id == source.id
           and e.payload.get("stage_id") == stage_id for e in events):
        return
    runtime.event_writer.append(ZfEvent(
        type="task.fanout.rejected", actor="zf-cli", origin="kernel", task_id=source.task_id,
        causation_id=source.id, correlation_id=source.correlation_id,
        payload={"reason": "invalid_candidate_reader_assignment", "error": error,
                 "stage_id": stage_id, "source_event_id": source.id,
                 "workflow_run_id": source.payload.get("workflow_run_id") or source.correlation_id,
                 "recovery_owner": "run_manager", "diagnosis_status": "required"},
    ))


def _refactor_review_roles(runtime: Any) -> set[str]:
    """Validate the compiled post-verification chain before assigning candidate readers."""
    chain = (
        ("flow-verify-bridge", "test.passed", "verify.bridge.child.completed", "verify.passed"),
        ("flow-module-parity-scan", "verify.parity_scan.requested", "module.parity.child.completed",
         "module.parity.scan.completed"),
        ("flow-final-judge", "module.parity.closed", "judge.child.completed", "goal.closure.synthesized"),
    )
    roles = set()
    for name, trigger, child_success, success in chain:
        stage = next((s for s in runtime.config.workflow.stages if s.id == name), None)
        if (stage is None or stage.trigger != trigger or stage.topology != "fanout_reader"
                or stage.children or stage.assignment.strategy != "static_index"
                or stage.aggregate.mode != "wait_for_all" or stage.aggregate.child_success_event != child_success
                or stage.aggregate.success_event != success):
            return set()
        readers = runtime._fanout_roles(stage.roles)
        if len(readers) != 1 or readers[0].instance_id in roles:
            return set()
        roles.add(readers[0].instance_id)
    return roles


def _assigned_reader_stage(runtime: Any, stage: WorkflowStageConfig, event: ZfEvent) -> WorkflowStageConfig:
    from zf.core.workflow.flow_metadata import flow_metadata_for
    from zf.runtime.candidate_reader_assignments import assigned_spec
    from zf.runtime.call_result_admission import result_protocol_mode

    if (event.type != "candidate.ready" or stage.topology != "fanout_reader"
            or stage.aggregate.success_event not in {"test.passed", "verify.passed"}):
        return stage
    metadata = flow_metadata_for(runtime.config, payload=event.payload)
    teams = metadata.get("stage_teams") or {}
    strategy = teams.get("candidate_verify")
    body = event.payload
    if body.get("candidate_snapshot_event_id"):
        from zf.runtime.candidate_verification_authority import frozen_candidate_for_payload

        native = frozen_candidate_for_payload(runtime.event_log.read_all(),
            str(body.get("workflow_run_id") or event.correlation_id or ""), payload=body)
        if native is None:
            raise ValueError("Candidate Reader retrigger lacks its frozen candidate")
        body = native.payload
    if body.get("schema_version") != CANDIDATE_FREEZE_RECEIPT_SCHEMA:
        if strategy:
            raise ValueError("approved Candidate team requires a frozen Task Pipeline receipt")
        return stage
    spec = assigned_spec(Path(runtime.state_dir), body)
    if not spec:
        if strategy:
            raise ValueError("frozen candidate lacks the required Candidate Reader assignments")
        return stage
    if not strategy and any("stage_obligation" in row for row in spec["candidate_reader_assignments"]):
        raise ValueError("frozen Candidate evidence owners lack the approved team strategy")
    if strategy and len(spec["candidate_reader_assignments"]) != strategy["width"]:
        raise ValueError("frozen Candidate Reader roster differs from approved verification width")
    kind = spec["flow_kind"]
    discovery = next((s for s in runtime.config.workflow.stages if s.id == f"{kind}-post-verify-discovery"
                      and s.trigger == "flow.discovery.requested" and s.topology == "fanout_reader"
                      and s.aggregate.child_success_event == "flow.discovery.child.completed"
                      and s.aggregate.success_event == "flow.discovery.completed"), None)
    discovery_roles = runtime._fanout_roles(discovery.roles) if discovery else []
    specialists = [m for m in (teams.get("judge") or {}).get("members", []) if not m.get("disposition")]
    required_roles = {row["role"] for row in specialists if row.get("required", True)}
    discovery_ids = {r.instance_id for r in discovery_roles}
    surface_skips_discovery = bool(
        metadata.get("discovery_skipped_by_surface")
        or str(metadata.get("change_surface") or "").strip().lower() in {"library", "backend_library"}
    )
    discovery_profiles = {"product_completeness"}
    if kind == "issue" and metadata.get("controller_profile") == "issue-flow-v4-task-pipeline":
        # IssueFlow compiles its independent post-verify reader for regression impact.
        discovery_profiles.add("regression_impact")
    if kind == "refactor":
        discovery_ids = _refactor_review_roles(runtime)
        if (not discovery_ids or metadata.get("flow_kind") != kind
                or metadata.get("controller_profile") != "refactor-flow-v4-task-pipeline"
                or metadata.get("post_verify_discovery") != "module_parity"
                or stage.id != "flow-lanes-verify" or stage.aggregate.success_event != "test.passed"
                or stage.aggregate.mode != "wait_for_all" or stage.children
                or stage.aggregate.review_strategy not in {"", "all_approve_or_one_rejects"}
                or not required_roles <= discovery_ids):
            raise ValueError("assigned Refactor readers require independent verification, module parity and final judge")
        discovery_valid = True
    elif surface_skips_discovery and discovery is None and not str(metadata.get("post_verify_discovery") or "").strip():
        discovery_valid = (
            kind in {"prd", "issue"}
            and metadata.get("flow_kind") == kind
            and not stage.children
            and stage.aggregate.review_strategy in {"", "all_approve_or_one_rejects"}
            and stage.aggregate.mode == "wait_for_all"
        )
    else:
        discovery_valid = not (
            kind not in {"prd", "issue"} or metadata.get("flow_kind") != kind
            or metadata.get("post_verify_discovery") not in discovery_profiles or discovery is None
            or stage.children or (discovery.children and not specialists) or discovery.assignment.strategy != "static_index"
            or stage.aggregate.review_strategy not in {"", "all_approve_or_one_rejects"}
            or stage.aggregate.mode != "wait_for_all" or not required_roles <= discovery_ids
            or len(discovery_ids) != 1 + len(required_roles)
        )
    if not discovery_valid:
        expected = " or ".join(sorted(discovery_profiles))
        raise ValueError(f"assigned Candidate readers require wait_for_all and a wired independent {expected} Reader")
    submit_modes = (metadata.get("result_protocol") or {}).get("semantic_submit_profiles") or {}
    if (result_protocol_mode(runtime.config, body) != "blocking"
            or any(submit_modes.get(profile) != "blocking" for profile in ("candidate-verify", "workflow-read"))):
        raise ValueError("assigned Candidate readers require blocking Candidate and product discovery result admission")
    if stage.assignment.strategy == "affinity_stage_slots":
        eligible = {r.instance_id for _, r in runtime._fanout_affinity_lane_roles(stage)}
    else:
        eligible = {r.instance_id for r in runtime._fanout_roles(stage.roles)}
    if strategy:
        from zf.runtime.candidate_reader_assignments import approved_roster_ref, bind_reader_obligations
        bind_reader_obligations(spec, strategy, frozen=True)
        binding = approved_roster_ref(Path(runtime.state_dir), runtime.event_log.read_all(), body, spec)
        if body.get("candidate_reader_approval") != binding:
            raise ValueError("Candidate Reader approval differs from the frozen decision")
        pool = metadata["task_pipeline"]["pools"]["verify"]["role_instances"]
        eligible = {r.instance_id for r in runtime.config.roles if r.role_kind == "reader" and r.instance_id in pool}
    roles = [r["role_instance"] for r in spec["candidate_reader_assignments"]]
    if set(roles) - eligible or (discovery_ids | {m["role"] for m in specialists}).intersection(roles):
        raise ValueError("assigned Candidate Reader requires a configured seat and independent discovery")
    return replace(stage, roles=roles, assignment=FanoutAssignmentConfig())


def frozen_candidate_reader_stage(
    runtime: Any, stage: WorkflowStageConfig, event: ZfEvent,
) -> WorkflowStageConfig:
    """Use the frozen candidate, not the planning fanout, as reader scope.

    Task Pipeline already verified each task before integration. The candidate
    receipt's fanout_id names planning provenance, not legacy writer children.
    Retain the configured reader pool and all result/target gates; only the
    per-task lane-affinity derivation is inapplicable to this aggregate target.
    """
    payload = event.payload if isinstance(event.payload, dict) else {}
    if not (
        event.type == "candidate.ready"
        and payload.get("schema_version") == CANDIDATE_FREEZE_RECEIPT_SCHEMA
        and payload.get("status") == "frozen"
        and payload.get("generation_id")
        and payload.get("candidate_head_commit")
        and stage.assignment.strategy == "affinity_stage_slots"
        and task_pipeline_blocking(runtime.config, flow_kind=str(
            payload.get("flow_kind") or payload.get("request_kind") or "",
        ))
    ):
        return stage
    roles = [role.instance_id for _lane, role in runtime._fanout_affinity_lane_roles(stage)]
    return replace(
        stage, roles=list(dict.fromkeys(roles)), assignment=FanoutAssignmentConfig(),
    )
