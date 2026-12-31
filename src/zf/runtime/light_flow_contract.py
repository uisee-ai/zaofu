"""Preserve canonical Task constraints when light delivery synthesizes one slice."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping

from zf.runtime.task_workflow_plans import task_workflow_binding_digest
from zf.runtime.verification_commands import task_contract_verification_commands


def inherit_integration_requirement(
    task_map: dict[str, Any], *, state_dir: Path, payload: dict[str, Any],
) -> None:
    """Use the approved requirement for tracker entries without a root Task."""
    from zf.runtime.workflow_requests import hydrate_workflow_requirement

    refs = task_map["source_refs"]
    request_id = refs["integration_review"]
    requirement = hydrate_workflow_requirement(state_dir, {
        "request_id": request_id,
        "revision": payload.get("request_revision"),
        "requirement_spec_ref": payload.get("requirement_spec_ref"),
        "requirement_spec_digest": payload.get("requirement_spec_digest"),
    })
    source = requirement.get("source_refs") or {}
    if (
        requirement.get("confirmed") is not True or source.get("integration_review") != request_id
        or not requirement.get("scope") or not requirement.get("acceptance")
        or source.get("feature_id") != refs.get("feature_id")
    ):
        raise ValueError("Missing or mismatched confirmed integration requirement")
    task = task_map["tasks"][0]
    task["allowed_paths"] = list(requirement["scope"])
    task["allowed_paths_reason"] = "Confirmed integration requirement scope"
    task["acceptance_criteria"] = list(requirement["acceptance"])
    task_map.get("shared_conventions", {}).pop("test_path_prefix", None)
    if source.get("feature_id"):
        task["feature_id"] = task_map["feature_id"] = source["feature_id"]


def inherit_light_task_contract(
    task_map: dict[str, Any], *, task_store: Any, task_id: str,
    source_refs: Mapping[str, Any], request_id: str = "", flow_kind: str = "",
) -> None:
    expected = str(source_refs.get('task_contract_digest') or '')
    task = task_store.get(task_id) if task_store is not None and task_id else None
    if task is not None and task.contract is None:
        raise ValueError("approved root Task contract is missing or changed")
    if expected and (task is None or task_workflow_binding_digest(task) != expected):
        raise ValueError('approved root Task contract is missing or changed')
    if task is None:
        return  # Legacy entry without a tracked Task keeps its existing contract.
    source = task.contract
    if flow_kind == "issue":
        from zf.runtime.task_contract_snapshot import VERIFICATION_OWNERS

        # Light has no Plan stage to repair a role name mistakenly used as an AC owner.
        for index, criterion in enumerate(source.acceptance_criteria or []):
            if not isinstance(criterion, Mapping) or "verification_owner" not in criterion:
                continue
            owner = str(criterion["verification_owner"]).strip()
            if owner not in VERIFICATION_OWNERS:
                raise ValueError(
                    f"Issue Light acceptance_criteria[{index}] has unsupported verification_owner {owner!r}. "
                    "Keep local checks under task_verify and put workflow reporting obligations in contract.constraints."
                )
    target = task_map['tasks'][0]
    if source.handoff_snapshot_ref:
        if not expected or not request_id:
            raise ValueError("IssueFlow requires a bound root task and run")
        target["source_refs"] = {**source_refs, "issue_handoff_task": task.id,
                                 "issue_handoff_request": request_id}
    if source.scope:
        target['allowed_paths'] = list(source.scope)
        target['allowed_paths_reason'] = 'single slice inherits the canonical root Task write scope'
        # The approved single-slice scope owns layout; do not add a guessed
        # tests/ convention that rejects existing root-level product tests.
        task_map.get('shared_conventions', {}).pop('test_path_prefix', None)
    for key in ('exclusions', 'explicit_non_goals', 'acceptance_criteria', 'goal_claim_ids'):
        value = getattr(source, key, None)
        if value:
            target[key] = deepcopy(value)
    if source.acceptance and source.acceptance != 'exit_code=0':
        target['acceptance'] = [source.acceptance]
    validation = source.validation
    if not isinstance(validation, dict) or not validation.get('commands'):
        return
    # Preserve IDs/owners/timeouts and AC links; retain additional configured
    # checks without duplicating the canonical commands under generated IDs.
    inherited = deepcopy(validation)
    commands = task_contract_verification_commands(source)
    inherited['commands'] = commands
    known_commands = {str(item.get('command') or '') for item in commands}
    known_ids = {str(item.get('id') or '') for item in commands}
    for extra in target.get('validation', {}).get('commands', []):
        if extra.get('command') in known_commands:
            continue
        item = deepcopy(extra)
        while item['id'] in known_ids:
            item['id'] += '-extra'
        commands.append(item)
        known_commands.add(item['command'])
        known_ids.add(item['id'])
    target['validation'] = inherited


TASK_CHECKS_ONLY = "Use only the approved Task verification commands for Light workflow synthesis."


def bind_light_checks(
    parameters: Mapping[str, Any], requirement: Mapping[str, Any], state_dir: Path,
) -> Mapping[str, Any]:
    """Bind a pinned Task check list before sealing the selected controller spec."""
    if TASK_CHECKS_ONLY not in (requirement.get("constraints") or []):
        return parameters
    from zf.core.task.store import TaskStore

    task_id = (requirement.get("task_input_binding") or {}).get("task_id")
    digest = (requirement.get("source_refs") or {}).get("task_contract_digest")
    task = TaskStore(state_dir / "kanban.json").get(task_id) if task_id else None
    if not task or task_workflow_binding_digest(task) != digest or TASK_CHECKS_ONLY not in task.contract.constraints:
        raise ValueError("Light verification requires the approved Task contract")
    checks = [item["command"] for item in task_contract_verification_commands(task.contract)]
    if not checks or checks != [task.contract.verification.strip()]:
        raise ValueError("The approved Task verification and validation must agree")
    return {**parameters, "verification_commands": checks}
