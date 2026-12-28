"""批D:light 拓扑的 kernel 侧——入口触发时机械合成单任务 task_map。

textstat 实弹:小任务走全拓扑,编排固定成本 ≈ 实际工作量 200%,且
plan 分解本身是主要缺陷源(约定分叉/依赖谎言/层级错配)。light 拓扑
把"塞得进单上下文的任务"交给单 lane goal 环:无 scan/plan agent,
task_map 由 kernel 确定性合成(单任务=整个 objective),admission/
候选集成/verify/judge 机械门全保留。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from zf.core.events.model import ZfEvent

LIGHT_TASK_SUFFIX = "DELIVER-001"


def light_flow_metadata(config: Any, *, flow_kind: str = "") -> dict[str, Any] | None:
    from zf.core.workflow.flow_metadata import flow_metadata_for

    metadata = flow_metadata_for(config, flow_kind)
    if not metadata:
        return None
    if str(metadata.get("topology") or "") != "light":
        return None
    return metadata


def light_flow_entry_triggers(config: Any) -> tuple[str, ...]:
    """Return every configured fixed light-flow entry in declaration order."""

    workflow = getattr(config, "workflow", None)
    candidates: list[Any] = [
        getattr(workflow, "flow_metadata", {}) or {},
    ]
    scoped = getattr(workflow, "flow_metadata_by_kind", {}) or {}
    if isinstance(scoped, dict):
        candidates.extend(scoped.values())
    entries: list[str] = []
    for metadata in candidates:
        if not isinstance(metadata, dict):
            continue
        if str(metadata.get("topology") or "") != "light":
            continue
        entry = str(metadata.get("light_entry_trigger") or "").strip()
        if entry and entry not in entries:
            entries.append(entry)
    return tuple(entries)


def synthesize_light_task_map(
    *,
    pdd_id: str,
    objective: str,
    prd_ref: str,
    target_root: str,
    workflow_refs: dict[str, Any] | None = None,
    verification_commands: list[str] | None = None,
    flow_kind: str = "prd",
    objective_ref: str = "",
    ready_plan_ports: list[str] | None = None,
) -> dict[str, Any]:
    root = (target_root or ".").strip().rstrip("/") or "."
    scope_root = "." if Path(root).is_absolute() else root
    task_id = f"{pdd_id.upper()}-{LIGHT_TASK_SUFFIX}" if pdd_id else LIGHT_TASK_SUFFIX
    requirement_ref = objective_ref or prd_ref
    objective_text = objective.strip() or f"Deliver the work described by {requirement_ref}"
    refs = dict(workflow_refs or {})
    ready_ports = _dedupe_strings(ready_plan_ports or [])
    matrix_refs = _ready_task_contract_matrix_refs(
        refs,
        ready_plan_ports=ready_ports,
    )
    source_refs = refs.get("source_refs") if isinstance(refs.get("source_refs"), dict) else {}
    artifact_refs = _task_contract_artifact_refs(
        refs,
        ready_matrix_refs=matrix_refs,
    )
    path_prefix = "" if scope_root == "." else f"{scope_root}/"
    flow_label = _flow_label(flow_kind)
    ownership = (
        "you own the fix and local test evidence. Candidate identity, independent Verify results, "
        "the Judge verdict and the final delivery report come from later stages. Follow"
        if flow_kind == "issue" else "you own the entire deliverable; follow"
    )
    acceptance_criteria = [
        f"All acceptance criteria in {requirement_ref} are met on the current tree.",
        "Slice tests pass; runtime evidence regenerated and committed.",
    ]
    if any(
        key in matrix_refs
        for key in (
            "acceptance_matrix_ref",
            "test_matrix_ref",
            "real_e2e_matrix_ref",
        )
    ):
        acceptance_criteria.insert(
            1,
            "Read and satisfy every ready referenced acceptance/test/real-e2e "
            "matrix before completion.",
        )
    task = {
        "task_id": task_id,
        "title": objective_text[:120],
        "description": (
            f"{objective_text}\n\nSource requirement: {requirement_ref}. "
            f"Single-lane light flow: {ownership} the {flow_label} acceptance criteria as the contract."
        ),
        "wave": 1,
        "allowed_paths": [f"{path_prefix}**", "README.md"],
        "allowed_paths_reason": "light flow single-lane deliverable owns the target root",
        "workflow_input_manifest_ref": str(refs.get("workflow_input_manifest_ref") or ""),
        "workflow_prompt_ref": str(refs.get("workflow_prompt_ref") or ""),
        "source_refs": source_refs,
        "artifact_refs": artifact_refs,
        **matrix_refs,
        "acceptance": [objective_text],
        "acceptance_criteria": acceptance_criteria,
    }
    commands = _dedupe_strings(verification_commands or [])
    if commands:
        task["verification"] = commands[0]
        task["validation"] = {
            "commands": [
                {
                    "id": f"light-verification-{index}",
                    "command": command,
                    "acceptance_ids": [],
                    "owner": "impl_self_check",
                    "tier": "task_non_smoke",
                    "deterministic": True,
                    "reusable": True,
                    "timeout_seconds": 900,
                }
                for index, command in enumerate(commands, start=1)
            ]
        }
    return {
        "schema_version": "task-map.v1",
        "workflow_input_manifest_ref": str(refs.get("workflow_input_manifest_ref") or ""),
        "workflow_prompt_ref": str(refs.get("workflow_prompt_ref") or ""),
        "source_refs": source_refs,
        "artifact_refs": artifact_refs,
        **matrix_refs,
        "required_plan_ports": _light_required_plan_ports(
            flow_kind=flow_kind,
            ready_plan_ports=ready_ports,
        ),
        "shared_conventions": {
            "test_path_prefix": f"{path_prefix}tests",
        },
        "tasks": [task],
    }


def _bound_light_task_map(
    *, config: Any, metadata: dict[str, Any], state_dir: Path, flow_kind: str, pdd_id: str,
    payload: dict[str, Any], workflow_refs: dict[str, Any], task_store: Any, task_id: str,
) -> dict[str, Any]:
    """Use identical matrix, command and Task inheritance rules at preview and entry."""
    flow_kind = str(metadata.get("flow_kind") or flow_kind)
    ready_plan_ports = _ready_matrix_plan_ports(
        workflow_refs,
        state_dir=state_dir,
    )
    objective_ref = str(
        payload.get("requirement_spec_ref")
        or payload.get("objective_ref")
        or payload.get("prd_ref")
        or payload.get("issue_ref")
        or metadata.get("objective_ref")
        or metadata.get("prd_ref")
        or metadata.get("issue_ref")
        or ""
    )
    task_map = synthesize_light_task_map(
        pdd_id=pdd_id,
        objective=str(payload.get("objective") or payload.get("reason") or ""),
        prd_ref=str(
            payload.get("prd_ref") or metadata.get("prd_ref") or ""
        ),
        objective_ref=objective_ref,
        target_root=str(
            payload.get("target_root") or metadata.get("target_root") or ""
        ),
        workflow_refs=workflow_refs,
        verification_commands=_slice_checks(config, workflow_refs, state_dir, task_store, task_id.strip()),
        flow_kind=flow_kind,
        ready_plan_ports=ready_plan_ports,
    )
    from zf.runtime.light_flow_contract import inherit_integration_requirement, inherit_light_task_contract

    source_refs = workflow_refs.get("source_refs") or {}
    if source_refs.get("integration_review") and not source_refs.get("task_contract_digest"):
        inherit_integration_requirement(task_map, state_dir=state_dir, payload=payload)
        if task_map.get("feature_id"):
            workflow_refs["feature_id"] = task_map["feature_id"]
    else:
        inherit_light_task_contract(
            task_map, task_store=task_store, flow_kind=flow_kind,
            task_id=task_id,
            source_refs=source_refs,
            request_id=str(payload.get("request_id") or workflow_refs.get("workflow_run_id") or ""),
        )
    _check_issue_writer_limits(config, flow_kind, task_map)
    return task_map


def _check_issue_writer_limits(config: Any, flow_kind: str, task_map: dict[str, Any]) -> None:
    """Apply the writer's normalization and blocking split policy before approving a single slice."""
    if flow_kind != "issue":
        return
    from zf.runtime.writer_fanout_admission import writer_task_items, writer_task_map_policy_errors

    errors = writer_task_map_policy_errors(
        writer_task_items(task_map), work_units_config=getattr(config.workflow, "work_units", None),
    )
    if errors:
        raise ValueError(
            ". ".join(errors) + ". Revise the bound Task and prepare again. Preserve all required "
            "cases when grouping related checks or choose a workflow that can split the work."
        )


def maybe_synthesize_light_task_map(
    *,
    event: ZfEvent,
    config: Any,
    state_dir: Path,
    event_writer: Any,
    events: list[ZfEvent],
    task_store: Any | None = None,
) -> ZfEvent | None:
    """入口触发 → 写 task_map + 发 task_map.ready(幂等)。"""
    payload = event.payload if isinstance(event.payload, dict) else {}
    from zf.core.workflow.flow_metadata import flow_kind_from_payload

    requested_kind = flow_kind_from_payload(payload)
    metadata = light_flow_metadata(config, flow_kind=requested_kind)
    metadata_kind = str((metadata or {}).get("flow_kind") or "").strip().lower()
    if requested_kind and metadata_kind and requested_kind != metadata_kind:
        metadata = None
    if metadata is None or event.type != str(
        metadata.get("light_entry_trigger") or ""
    ):
        if requested_kind:
            return None
        matches = []
        workflow = getattr(config, "workflow", None)
        scoped = getattr(workflow, "flow_metadata_by_kind", {}) or {}
        if isinstance(scoped, dict):
            matches = [
                dict(candidate)
                for candidate in scoped.values()
                if isinstance(candidate, dict)
                and str(candidate.get("topology") or "") == "light"
                and event.type == str(
                    candidate.get("light_entry_trigger") or ""
                )
            ]
        metadata = matches[0] if len(matches) == 1 else None
    if metadata is None:
        return None
    entry = str(metadata.get("light_entry_trigger") or "prd.requested")
    if event.type != entry:
        return None
    flow_kind = str(
        requested_kind
        or metadata.get("flow_kind")
        or "prd"
    )
    pdd_id = str(
        payload.get("pdd_id")
        or payload.get("request_id")
        or f"{flow_kind}-default"
    )
    workflow_run_id = str(
        payload.get("workflow_run_id")
        or event.correlation_id
        or f"run-light-{pdd_id}-{event.id}"
    )
    for prior in events:
        if prior.type != "task_map.ready":
            continue
        prior_payload = prior.payload if isinstance(prior.payload, dict) else {}
        if (
            prior.causation_id == event.id
            or (
                str(prior_payload.get("source") or "") == "light_flow_kernel"
                and str(prior_payload.get("workflow_run_id") or "")
                == workflow_run_id
            )
        ):
            return None  # 已合成过(幂等;重入靠 rework_of 通道)
    objective = str(payload.get("objective") or payload.get("reason") or "")
    workflow_refs = _workflow_refs_from_payload(payload, state_dir=state_dir)
    workflow_refs.setdefault("workflow_run_id", workflow_run_id)
    try:
        task_map = _bound_light_task_map(
            config=config, metadata=metadata, state_dir=state_dir, flow_kind=flow_kind, pdd_id=pdd_id,
            payload=payload, workflow_refs=workflow_refs, task_store=task_store,
            task_id=str(event.task_id or payload.get("task_id") or ""),
        )
    except ValueError as exc:
        prior = next((item for item in events if item.type == "run.goal.blocked"
                      and item.causation_id == event.id
                      and item.payload.get("failure_class") == "light_task_contract_invalid"), None)
        if prior is not None:
            return prior
        return event_writer.append(ZfEvent(
            type="run.goal.blocked", actor="zf-cli", origin="kernel",
            task_id=event.task_id or payload.get("task_id") or None,
            payload={"run_id": workflow_run_id, "workflow_run_id": workflow_run_id,
                     "status": "blocked", "failure_class": "light_task_contract_invalid",
                     "reason": str(exc)},
            causation_id=event.id, correlation_id=workflow_run_id,
        ))
    # light goal 终态闭环(2026-07-08):最简配置只开 goal.enabled、无人发
    # run.goal.started → goal 投影永远是 loop.started 兜底(run_id 空),
    # run_goal_completion_event 的 run_id 守卫正确拒发完成事件 → light 没有
    # goal 终态/停机语义。入口合成即补发真 goal(幂等),judge.passed 后由
    # _maybe_complete_run_goal 自动闭环 run.goal.completed。
    goal_enabled = bool(getattr(getattr(config, "goal", None), "enabled", False))
    if goal_enabled and not any(
        prior.type == "run.goal.started"
        and isinstance(prior.payload, dict)
        and (
            str(prior.payload.get("run_id") or "") == workflow_run_id
            or prior.causation_id == event.id
        )
        for prior in events
    ):
        event_writer.append(ZfEvent(
            type="run.goal.started",
            actor="zf-cli",
            payload={
                "run_id": workflow_run_id,
                "workflow_run_id": workflow_run_id,
                "objective": objective,
                "pdd_id": pdd_id,
                "source": "light_flow_kernel",
                "reason": "light topology: goal minted at entry synthesis",
            },
            causation_id=event.id,
            correlation_id=workflow_run_id,
        ))
    target = Path(state_dir) / "artifacts" / pdd_id / "task_map.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(task_map, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return event_writer.append(ZfEvent(
        type="task_map.ready",
        actor="zf-cli",
        payload={
            **workflow_refs,
            "task_map_ref": f"artifacts/{pdd_id}/task_map.json",
            "pdd_id": pdd_id,
            "flow_kind": flow_kind,
            "source": "light_flow_kernel",
            "reason": "light topology: kernel-synthesized single-task map",
        },
        causation_id=event.id,
        correlation_id=workflow_run_id,
    ))


_MATRIX_REF_KEYS = (
    "source_inventory_ref",
    "capability_matrix_ref",
    "acceptance_matrix_ref",
    "test_matrix_ref",
    "task_map_ref",
    "real_e2e_matrix_ref",
    "skill_adapter_plan_ref",
    "intake_json_ref",
)

_PLAN_MATRIX_REF_TO_PORT = {
    "source_inventory_ref": "source_inventory",
    "capability_matrix_ref": "capability_matrix",
    "acceptance_matrix_ref": "acceptance_matrix",
    "test_matrix_ref": "test_matrix",
    "real_e2e_matrix_ref": "real_e2e_matrix",
}


def _matrix_refs(payload: dict[str, Any]) -> dict[str, str]:
    return {
        key: str(payload.get(key) or "")
        for key in _MATRIX_REF_KEYS
        if str(payload.get(key) or "").strip()
    }


def _ready_task_contract_matrix_refs(
    payload: dict[str, Any],
    *,
    ready_plan_ports: list[str],
) -> dict[str, str]:
    ready = set(ready_plan_ports)
    return {
        ref_key: str(payload.get(ref_key) or "")
        for ref_key, port in _PLAN_MATRIX_REF_TO_PORT.items()
        if port in ready and str(payload.get(ref_key) or "").strip()
    }


def _task_contract_artifact_refs(
    payload: dict[str, Any],
    *,
    ready_matrix_refs: dict[str, str],
) -> list[Any]:
    artifacts = (
        payload.get("artifact_refs")
        if isinstance(payload.get("artifact_refs"), list)
        else []
    )
    blocked = {
        str(payload.get(key) or "").strip()
        for key in _MATRIX_REF_KEYS
        if key != "intake_json_ref"
        and key not in ready_matrix_refs
        and str(payload.get(key) or "").strip()
    }
    return [
        item
        for item in artifacts
        if not any(
            _artifact_ref_matches(item, ref)
            for ref in blocked
        )
    ]


def _artifact_ref_matches(item: Any, ref: str) -> bool:
    raw = (
        str(item.get("ref") or item.get("path") or "")
        if isinstance(item, dict)
        else str(item or "")
    ).strip().replace("\\", "/")
    expected = str(ref or "").strip().replace("\\", "/")
    return bool(
        raw
        and expected
        and (
            raw == expected
            or raw.endswith("/" + expected.lstrip("/"))
            or expected.endswith("/" + raw.lstrip("/"))
        )
    )


def _light_required_plan_ports(
    *,
    flow_kind: str,
    ready_plan_ports: list[str],
) -> list[str]:
    requirement_port = "issue_spec" if flow_kind == "issue" else "requirement_spec"
    ports = [requirement_port, "goal_claim_set", "task_map", "planning_result"]
    ports.extend(str(item).strip() for item in ready_plan_ports if str(item).strip())
    return list(dict.fromkeys(ports))


def _ready_matrix_plan_ports(
    workflow_refs: dict[str, Any],
    *,
    state_dir: Path,
) -> list[str]:
    ready: list[str] = []
    for ref_key, logical_name in _PLAN_MATRIX_REF_TO_PORT.items():
        body = _load_manifest_ref(
            str(workflow_refs.get(ref_key) or ""),
            state_dir=state_dir,
        )
        if not _matrix_body_ready(body):
            continue
        ready.append(logical_name)
    return ready


def _light_verification_commands(
    *,
    config: Any,
    workflow_refs: dict[str, Any],
    state_dir: Path,
) -> list[str]:
    matrix_ref = str(workflow_refs.get("test_matrix_ref") or "").strip()
    matrix = _load_manifest_ref(matrix_ref, state_dir=state_dir)
    if not _matrix_body_ready(matrix):
        matrix = {}
    commands: list[str] = []
    tests = matrix.get("tests") if isinstance(matrix.get("tests"), list) else []
    for test in tests:
        if not isinstance(test, dict):
            continue
        raw = test.get("commands")
        if isinstance(raw, list):
            commands.extend(str(item).strip() for item in raw)
        elif isinstance(raw, str):
            commands.append(raw.strip())
    commands = _dedupe_strings(commands)
    if commands:
        return commands

    return configured_light_checks(config)


def light_preview_scope_blockers(
    config: Any, *, requirement: dict[str, Any], flow_kind: str, state_dir: Path,
) -> list[dict[str, str]]:
    """Preflight only the single slice whose scope is already fixed by intake."""
    from zf.core.task.store import TaskStore
    from zf.runtime.light_flow_contract import inherit_light_task_contract
    from zf.runtime.task_map import verification_scope_errors

    sources = requirement.get("source_refs") or {}
    scope = requirement.get("scope")
    metadata = light_flow_metadata(config, flow_kind=flow_kind)
    if not (metadata and isinstance(sources, dict)
            and (sources.get("task_contract_digest") or sources.get("integration_review"))):
        return []
    flow_kind = str(metadata.get("flow_kind") or flow_kind)
    if not (isinstance(scope, list) and scope) and flow_kind != "issue":
        return []
    refs = _workflow_refs_from_payload(requirement, state_dir=state_dir)
    task_id = str((requirement.get("task_input_binding") or {}).get("task_id") or "")
    store = TaskStore(state_dir / "kanban.json") if task_id else None
    checks = _slice_checks(config, refs, state_dir, store, task_id)
    task_map = synthesize_light_task_map(
        pdd_id=requirement["request_id"], objective=str(requirement.get("objective") or ""),
        prd_ref="", target_root=str(requirement.get("target_root") or ""), flow_kind=flow_kind,
        verification_commands=checks,
    )
    task = task_map["tasks"][0]
    if isinstance(scope, list) and scope:
        task["allowed_paths"] = scope
    try:
        if task_id and sources.get("task_contract_digest"):
            inherit_light_task_contract(
                task_map, task_store=store, task_id=task_id, source_refs=sources,
                request_id=requirement["request_id"], flow_kind=flow_kind,
            )
        elif sources.get("integration_review") and requirement.get("acceptance"):
            task["acceptance_criteria"] = list(requirement["acceptance"])
        _check_issue_writer_limits(config, flow_kind, task_map)
    except ValueError as exc:
        return [{"kind": "light_task_contract_invalid", "severity": "STOP", "message": str(exc)}]
    blockers = []
    for check in task.get("validation", {}).get("commands", []):
        for error in verification_scope_errors(task, check["command"], payload=task_map):
            blockers.append({
                "kind": "verification_path_out_of_scope",
                "severity": "STOP",
                "message": f"{check['id']} {error}. Revise the check or confirm its read scope before approval.",
            })
    if blockers and store and metadata.get("flow_kind") == "issue":
        root = store.get(task_id)
        if root and root.contract.work_item_kind == "feat":
            blockers[0]["fix_it"] = (
                "该 Feat 当前使用 Issue Light。可调整检查后重新预览，"
                "或在项目提供标准 PRD 路线时选择该路线并重新审批。"
            )
    return blockers


def configured_light_checks(config: Any) -> list[str]:
    """Share enabled project checks across Issue and PRD entry points."""
    commands: list[str] = []
    for gate in (getattr(config, "quality_gates", None) or {}).values():
        if not getattr(gate, "enabled", True):
            continue
        commands.extend(getattr(gate, "required_checks", None) or [])
    return _dedupe_strings(commands)


def light_anchor_verification(config: Any) -> str:
    """Use the CLI fallback only for a Light anchor with no configured check."""
    checks = configured_light_checks(config)
    return checks[0] if checks else "python3 -m pytest -q"


def _slice_checks(
    config: Any, refs: dict[str, Any], state_dir: Path, task_store: Any | None, task_id: str,
) -> list[str]:
    return _dedupe_strings([
        *_workflow_task_verification_commands(task_store, task_id),
        *_light_verification_commands(config=config, workflow_refs=refs, state_dir=state_dir),
    ])


def _workflow_task_verification_commands(task_store: Any | None, task_id: str) -> list[str]:
    if task_store is None or not task_id:
        return []
    try:
        task = task_store.get(task_id)
        contract = getattr(task, "contract", None)
        if contract is None:
            return []
        from zf.runtime.verification_commands import (
            task_contract_verification_commands,
        )

        return [
            str(record.get("command") or "").strip()
            for record in task_contract_verification_commands(contract)
            if str(record.get("command") or "").strip()
        ]
    except Exception:
        return []


def light_verification_blockers(
    *, config: Any, flow_kind: str, state_dir: Path, manifest_ref: str,
) -> list[dict[str, Any]]:
    """Check the bound Task before approving commands for a single Light slice."""
    from zf.core.task.store import TaskStore
    from zf.runtime.task_map import verification_scope_errors
    from zf.runtime.verification_commands import command_digest, task_map_verification_commands

    if not manifest_ref:
        return []
    metadata = light_flow_metadata(config, flow_kind=flow_kind)
    if not metadata:
        return []
    manifest = _load_manifest_ref(manifest_ref, state_dir=state_dir)
    binding = manifest.get("task_input_binding") or {}
    task_id = binding.get("task_id") if isinstance(binding, dict) else None
    if not isinstance(task_id, str) or not task_id:
        return []
    try:
        task_map = _bound_light_task_map(
            config=config, metadata=metadata, state_dir=state_dir, flow_kind=flow_kind,
            pdd_id=manifest.get("request_id") or task_id, payload=manifest,
            workflow_refs=_workflow_refs_from_payload(manifest, state_dir=state_dir),
            task_store=TaskStore(state_dir / "kanban.json"), task_id=task_id,
        )
        task = task_map["tasks"][0]
        commands = task_map_verification_commands(task)
    except ValueError as exc:
        return [{"severity": "STOP", "kind": "light_task_contract_invalid",
                 "message": str(exc), "safe_auto_fix": False}]
    # Light has one slice, so all plan paths already belong to this task.
    return [
        {
            "severity": "STOP", "kind": "light_verification_scope", "safe_auto_fix": False,
            "message": f"Light verification command {item['id']} {error}",
            "fix_it": "Ask Agent to remove the added check in Preview, or review the bound Task scope and prepare again.",
            "command_digest": command_digest(item["command"]),
        }
        for item in commands
        for error in verification_scope_errors(task, item["command"], payload=task_map)
    ]


def _matrix_body_ready(body: dict[str, Any]) -> bool:
    if str(body.get("status") or "").strip().lower() != "ready":
        return False
    metadata = body.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    contract = metadata.get("enrichment_contract")
    return (
        isinstance(contract, dict)
        and str(contract.get("status") or "").strip().lower() == "fulfilled"
    )


def _dedupe_strings(items: list[Any]) -> list[str]:
    return list(dict.fromkeys(
        str(item).strip() for item in items if str(item or "").strip()
    ))


def _workflow_refs_from_payload(payload: dict[str, Any], *, state_dir: Path) -> dict[str, Any]:
    refs: dict[str, Any] = {}
    for key in (
        "workflow_input_manifest_ref",
        "workflow_prompt_ref",
        "workflow_run_id",
        "requirement_spec_ref",
        "requirement_spec_digest",
        "objective_ref",
        "prd_ref",
        "issue_ref",
    ):
        value = str(payload.get(key) or "").strip()
        if value:
            refs[key] = value
    source_refs = payload.get("source_refs") if isinstance(payload.get("source_refs"), dict) else {}
    artifact_refs = payload.get("artifact_refs") if isinstance(payload.get("artifact_refs"), list) else []
    refs["source_refs"] = dict(source_refs)
    refs["artifact_refs"] = list(artifact_refs)
    refs.update(_matrix_refs(payload))
    manifest_ref = str(refs.get("workflow_input_manifest_ref") or "").strip()
    manifest = _load_manifest_ref(manifest_ref, state_dir=state_dir)
    if manifest:
        refs.setdefault("workflow_run_id", str(manifest.get("workflow_run_id") or manifest.get("request_id") or ""))
        refs.setdefault("workflow_prompt_ref", str(manifest.get("workflow_prompt_ref") or manifest.get("intake_ref") or ""))
        for key in _MATRIX_REF_KEYS:
            value = str(manifest.get(key) or "").strip()
            if value:
                refs.setdefault(key, value)
        manifest_artifacts = manifest.get("artifact_refs")
        if isinstance(manifest_artifacts, list):
            merged = [*refs.get("artifact_refs", []), *manifest_artifacts]
            refs["artifact_refs"] = _dedupe_artifact_refs(merged)
    if any(bool(value) for value in refs.values()):
        return refs
    return {}


def _flow_label(flow_kind: str) -> str:
    value = str(flow_kind or "").strip().lower()
    if value == "issue":
        return "issue fix"
    if value == "refactor":
        return "refactor follow-up"
    if value == "feat":
        return "feature"
    return "product"


def _load_manifest_ref(ref: str, *, state_dir: Path) -> dict[str, Any]:
    if not ref:
        return {}
    path = Path(ref).expanduser()
    if not path.is_absolute():
        if ref.startswith(".zf/"):
            path = state_dir / ref.removeprefix(".zf/")
        else:
            path = state_dir.parent / ref
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _dedupe_artifact_refs(items: list[Any]) -> list[Any]:
    seen: set[str] = set()
    out: list[Any] = []
    for item in items:
        if isinstance(item, dict):
            key = json.dumps(item, sort_keys=True, ensure_ascii=False)
        else:
            key = str(item or "")
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


__all__ = [
    "light_flow_entry_triggers",
    "light_flow_metadata",
    "maybe_synthesize_light_task_map",
    "synthesize_light_task_map",
]
