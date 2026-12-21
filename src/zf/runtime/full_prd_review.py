"""Review a registered full PRD controller when a single Light task cannot fit."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from zf.core.task.store import TaskStore
from zf.core.workflow.flow_metadata import flow_metadata_for
from zf.runtime.light_prd_admission import blocking_writer_limits, light_prd_limits, task_light_conflict
from zf.runtime.prd_review import APPROVED, prd_review_state
from zf.runtime.task_workflow_plans import task_workflow_binding_digest
from zf.runtime.workflow_anchor import workflow_task_request_binding
from zf.runtime.workflow_task_request_rotation import terminal_task_request_rotation_context


def _blocked_light_run(state_dir: Path, task: Any, events: list, rotation: dict, config: Any) -> bool:
    """Only a proven, unchanged, pre-dispatch Light policy failure is replaceable."""
    from zf.runtime.light_flow import LIGHT_TASK_SUFFIX
    from zf.runtime.workflow_requests import hydrate_workflow_requirement, load_workflow_request
    from zf.runtime.writer_fanout_admission import WriterTaskMapPolicyError, writer_task_map_policy_errors

    if not rotation or rotation["prior_request_revision"] != rotation["current_request_revision"]:
        return False
    run_id = rotation["prior_run_id"]
    run = [e for e in events if e.payload.get("workflow_run_id") == run_id]
    if any(e.type == "fanout.child.dispatched" for e in run):
        return False
    if not any(e.type == "workflow.invoke.accepted" and e.origin == "kernel" and e.task_id == task.id
               and e.payload.get("request_id") == rotation["prior_request_id"]
               and e.payload.get("topology") == "light" and e.payload.get("flow_kind") == "prd"
               for e in run):
        return False
    terminal = next((e for e in run if e.id == rotation["prior_terminal_event_id"]), None)
    if (not terminal or terminal.type != "run.goal.blocked" or terminal.origin != "kernel"
            or terminal.payload.get("failure_class") != "plan_admission_failed"):
        return False
    prior = load_workflow_request(state_dir, rotation["prior_request_id"])
    binding = hydrate_workflow_requirement(state_dir, prior).get("task_input_binding") or {}
    if binding.get("task_id") != task.id or binding.get("task_contract_digest") != task_workflow_binding_digest(task):
        return False
    # Historical terminals only recorded the policy exception as text. Match the whole failure.
    item = {"task_id": f"{run_id.upper()}-{LIGHT_TASK_SUFFIX}", "allowed_paths": task.contract.scope,
            "acceptance_criteria": task.contract.acceptance_criteria}
    errors = writer_task_map_policy_errors([item], work_units_config=config.workflow.work_units)
    return bool(errors and str(terminal.payload.get("detail") or "").endswith(str(WriterTaskMapPolicyError(errors, [item]))))


def _review_context(state_dir: Path, config: Any, task_id: str, *, applied: bool = False) -> tuple[dict, dict, dict]:
    limits = blocking_writer_limits(config) if applied else light_prd_limits(config)
    if not limits:
        return {}, {}, {}
    task = TaskStore(state_dir / "kanban.json").get(task_id)
    conflict = task_light_conflict(limits, task)
    if not conflict or task.status not in {"todo", "ready", "blocked", "backlog"}:
        return {}, {}, {}
    if task.active_dispatch_id or task.contract.handoff_snapshot_ref or task.contract.source_mode == "channel_prd":
        return {}, {}, {}
    from zf.core.events.factory import event_log_from_project

    log = event_log_from_project(state_dir, config=config)
    try:
        events = log.read_all()
    finally:
        log.close()
    approval = next((e.payload for e in reversed(events)
                     if e.type == APPROVED and e.origin in ("", "kernel") and e.task_id == task.id), {})
    if not approval and not (task.contract.source_ref and task.contract.product_contract_ref):
        return {}, {}, {}
    if prd_review_state(events, task.id)["prd_blocker"]:
        return {}, {}, {}
    rotation = {}
    bound = workflow_task_request_binding(task)
    if task.status == "blocked":
        rotation = terminal_task_request_rotation_context(state_dir, bound)
        if not _blocked_light_run(state_dir, task, events, rotation, config):
            return {}, {}, {}
    elif bound:
        return {}, {}, {}
    digest = task_workflow_binding_digest(task)
    prior = rotation.get("prior_terminal_event_id", "")
    request_id = "full-" + hashlib.sha256(f"{task.id}/{digest}/{prior}".encode()).hexdigest()[:32]
    return {
        **conflict, "task_id": task.id, "task_contract_digest": digest,
        "prior_terminal_event_id": prior, "request_id": request_id,
    }, approval, rotation


def full_prd_review(state_dir: Path, config: Any, task_id: str) -> dict:
    from zf.runtime.workflow_requests import load_workflow_request

    review = _review_context(state_dir, config, task_id)[0]
    if review:
        prior = load_workflow_request(state_dir, review["request_id"])
        review["prepared"] = bool(prior and prior.get("status") == "proposed")
    return review


def prepare_full_prd(service: Any, payload: dict) -> dict:
    """Rebuild inputs under the mutation lock. No caller-supplied config, origin or scope."""
    from zf.runtime.workflow_prepare import task_preparation_payload

    if set(payload) - {"task_id", "task_contract_digest", "prior_terminal_event_id", "prepare_full_prd",
                       "prepare_workflow", "project_id", "actor"}:
        raise ValueError("Use the reviewed PRD task without additional route or configuration overrides")
    task_id = str(payload.get("task_id") or "")
    review, approval, rotation = _review_context(service.state_dir, service.config, task_id)
    if (not review or payload.get("task_contract_digest") != review["task_contract_digest"]
            or payload.get("prior_terminal_event_id", "") != review["prior_terminal_event_id"]):
        raise ValueError("The PRD task or blocked run changed. Reopen the task before replanning.")
    root = str(service.project_root.resolve())
    prepared = task_preparation_payload(service.state_dir, {
        "task_id": task_id, "task_contract_digest": review["task_contract_digest"],
        "kind": "prd", "target_root": root, "source_root": root,
        "prepare_full_prd": True, "intake_in_state_dir": True,
    })
    prepared["request_id"] = review["request_id"]
    if rotation:
        prepared.update(fresh_request=True, **rotation)
    elif approval:
        prepared.update(project_id=approval["project_id"], conversation_id=approval["conversation_id"],
                        thread_key=approval["thread_id"])
    return prepared


def prd_candidate(base: Path, state_dir: Path, request: dict, parameters: dict) -> Path:
    """Use the approved controller assembly and config-change path, never apply during review."""
    from zf.core.config.loader import load_config
    from zf.runtime.light_flow import configured_light_checks, light_anchor_verification
    from zf.runtime.workflow_controller_candidate import materialize_controller_candidate
    from zf.runtime.workflow_registered_controller import controller_catalog
    from zf.runtime.workflow_requests import hydrate_workflow_requirement

    requirement = {}
    if parameters.get("prepare_full_prd") is True:
        config = load_config(base)
        metadata = flow_metadata_for(config, "prd")
        requirement = hydrate_workflow_requirement(state_dir, request)
        choices = [entry for entry in controller_catalog().values()
                   if entry["flow_family"] == "PrdFlow" and entry["topology"] == "fanout"
                   and entry["tier"] == "standard" and entry["version"] == "5.2.0"
                   and entry["completion_profile"]["delivery_policy"] == metadata.get("delivery_policy")]
        if len(choices) != 1:
            raise ValueError("Full PRD requires one compatible registered 5.2 planning controller")
        entry = choices[0]
        parameters = {
            "controller_id": entry["id"], "controller_digest": entry["digest"],
            "verification_commands": configured_light_checks(config) or [light_anchor_verification(config)],
            "plan_mode": "full",
        }
    return materialize_controller_candidate(
        base_path=base.resolve(), request_id=request["request_id"], requirement=requirement,
        short_spec={"flow_family": "PrdFlow", "parameters": parameters},
    )


def reviewed_replacement(state_dir: Path, previous: Any, candidate: Any, proposal: Any) -> tuple[str, str]:
    """Identify only the terminal and parent replaced by this exact, approved proposal."""
    from zf.runtime.workflow_requests import hydrate_workflow_requirement, load_workflow_request
    from zf.runtime.workflow_task_binding import project_request_task_id

    rid = str(proposal.get("request_id") or "")
    if (not rid.startswith("full-") or proposal.get("flow_family") != "prd"
            or (flow_metadata_for(candidate, "prd").get("task_pipeline") or {}).get("mode") != "blocking"
            or flow_metadata_for(candidate, "prd").get("plan_mode") != "full"):
        return "", ""
    request = load_workflow_request(state_dir, rid)
    if not request or request.get("kind") != "prd":
        return "", ""
    task_id = project_request_task_id(state_dir, request)
    if not task_id:
        return "", ""
    review, _, rotation = _review_context(state_dir, previous or candidate, task_id, applied=previous is None)
    if (not rotation or review.get("request_id") != rid
            or request.get("origin_binding") != rotation["origin_binding"]
            or request.get("requirement_spec_digest") != proposal.get("requirement_spec_digest")):
        return "", ""
    req = hydrate_workflow_requirement(state_dir, request)
    if (req.get("task_input_binding") or {}).get("task_contract_digest") != review["task_contract_digest"]:
        return "", ""
    return task_id, rotation["prior_terminal_event_id"]


def superseded_terminals(events: list) -> set[str]:
    """A submitted replacement retires only its own former Light terminal."""
    from zf.runtime.workflow_anchor import WORKFLOW_TASK_REQUEST_ROTATION_SOURCE

    rotations = {}
    retired = set()
    for event in events:
        if event.origin != "kernel":
            continue
        data = event.payload
        rid = str(data.get("request_id") or "")
        if not rid.startswith("full-") or not event.task_id:
            continue
        key = (event.task_id, rid, data.get("request_revision"))
        if event.type == "task.contract.update" and data.get("source") == WORKFLOW_TASK_REQUEST_ROTATION_SOURCE:
            if data.get("prior_terminal_type") == "run.goal.blocked" and data.get("prior_terminal_event_id"):
                rotations[key] = data["prior_terminal_event_id"]
        if event.type == "workflow.invoke.accepted" and data.get("flow_kind") == "prd" and key in rotations:
            retired.add(rotations[key])
    return retired
