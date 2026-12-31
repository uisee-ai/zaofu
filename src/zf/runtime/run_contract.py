"""Run contract snapshot and drift diagnostics.

The run contract is a compact, deterministic launch snapshot. It does not
replace ``zf.yaml`` or runtime state; it records the config/input/skill/artifact
refs that a run was launched with so restart/resume can detect drift.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.sidecar_refs import SidecarRefError, hydrate_sidecar_ref


RUN_CONTRACT_SCHEMA = "run-contract.v1"
RUN_CONTRACT_SNAPSHOT_SCHEMA = "run-contract-snapshot.v1"
STRICT_RUN_CONTRACT_VALUES = frozenset({
    "strict",
    "full-parity",
    "full_parity",
    "release",
    "release_candidate",
})


def build_run_contract(
    config: Any,
    *,
    config_path: Path,
    project_root: Path | None = None,
    state_dir: Path | None = None,
    workflow_input_manifest_ref: str = "",
    skill_adapter_plan_ref: str = "",
    run_tag: str = "",
) -> dict[str, Any]:
    """Build a deterministic run contract preview for a loaded config."""

    config_path = config_path.expanduser().resolve(strict=False)
    project_root = (project_root or config_path.parent).expanduser().resolve(strict=False)
    if state_dir is None:
        state_raw = str(getattr(getattr(config, "project", None), "state_dir", "") or ".zf")
        state_dir = Path(state_raw).expanduser()
        if not state_dir.is_absolute():
            state_dir = project_root / state_dir
    state_dir = state_dir.expanduser().resolve(strict=False)
    from zf.core.workflow.flow_metadata import flow_metadata_for
    from zf.runtime.delivery_phase import delivery_approval_fields

    metadata = flow_metadata_for(config)
    manifest_ref = workflow_input_manifest_ref or str(
        metadata.get("workflow_input_manifest_ref") or ""
    )
    manifest = _load_json_ref(manifest_ref, project_root=project_root)
    metadata = flow_metadata_for(
        config,
        str(manifest.get("kind") or manifest.get("request_kind") or ""),
    )
    if not skill_adapter_plan_ref:
        skill_adapter_plan_ref = str(
            manifest.get("skill_adapter_plan_ref")
            or metadata.get("skill_adapter_plan_ref")
            or ""
        )
    refs = _collect_contract_refs(
        metadata=metadata,
        manifest=manifest,
        workflow_input_manifest_ref=manifest_ref,
        skill_adapter_plan_ref=skill_adapter_plan_ref,
    )
    result_protocol = (
        dict(metadata.get("result_protocol") or {})
        if isinstance(metadata.get("result_protocol"), Mapping)
        else {}
    )
    artifact_package = (
        dict(metadata.get("artifact_package") or {})
        if isinstance(metadata.get("artifact_package"), Mapping)
        else {}
    )
    artifact_package_mode = str(
        artifact_package.get("mode")
        or metadata.get("artifact_package_mode")
        or "shadow"
    ).strip().lower()
    if artifact_package_mode not in {"off", "shadow", "blocking"}:
        artifact_package_mode = "shadow"
    from zf.runtime.call_result_admission import CALL_RESULT_ADAPTER_VERSION
    from zf.runtime.call_result_envelope import CALL_RESULT_CANONICALIZATION
    from zf.runtime.workflow_operation import WORKFLOW_OPERATION_CANONICALIZATION
    from zf.runtime.execution_profiles import (
        execution_profile_catalog_projection,
    )

    required_operation_ids = _string_list(
        result_protocol.get("required_operation_ids")
        or metadata.get("required_operation_ids")
    )
    completion_profile = str(
        metadata.get("completion_profile") or "software_delivery"
    )
    generic_contract = _generic_workflow_contract(
        config,
        digest=str(
            metadata.get("generic_workflow_contract_digest") or ""
        ),
    )
    explicit_delivery_artifacts = metadata.get(
        "required_delivery_artifacts"
    )
    delivery_artifacts = (
        [
            dict(item)
            for item in explicit_delivery_artifacts
            if isinstance(item, Mapping)
        ]
        if isinstance(explicit_delivery_artifacts, list)
        else required_delivery_artifacts(
            str(metadata.get("flow_kind") or manifest.get("kind") or "")
        )
    )
    root_binding = _workflow_root_binding(
        metadata=metadata,
        manifest=manifest,
        project_root=project_root,
    )
    contract: dict[str, Any] = {
        "schema_version": RUN_CONTRACT_SCHEMA,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "run_tag": run_tag,
        "project": {
            "name": str(getattr(getattr(config, "project", None), "name", "") or ""),
            "state_dir": str(state_dir),
            "root": str(project_root),
        },
        "workflow": {
            "kind": str(metadata.get("flow_kind") or ""),
            **({"plan_review": dict(metadata["plan_review"])} if metadata.get("plan_review") else {}),
            "intent": str(metadata.get("intent") or ""),
            "template": str(metadata.get("workflow_template") or ""),
            "completion_profile": completion_profile,
            "generic_workflow_contract_digest": str(
                metadata.get("generic_workflow_contract_digest") or ""
            ),
            "generic_workflow_contract": generic_contract,
            "schema_profile": str(getattr(getattr(config, "workflow", None), "schema_profile", "") or ""),
            "quality_floor": str(metadata.get("quality_floor") or ""),
            "strictness": str(manifest.get("strictness") or metadata.get("strictness") or ""),
            "gap_loop": str(metadata.get("gap_loop") or ""),
            "post_verify_discovery": str(metadata.get("post_verify_discovery") or ""),
            "completion_threshold": str(metadata.get("completion_threshold") or ""),
            "root_binding": root_binding,
            "run_limits": {
                "timeout_seconds": float(getattr(
                    getattr(getattr(config, "workflow", None), "run_limits", None),
                    "timeout_seconds",
                    0.0,
                ) or 0.0),
                "token_budget": int(getattr(
                    getattr(getattr(config, "workflow", None), "run_limits", None),
                    "token_budget",
                    0,
                ) or 0),
                "cost_budget_usd": float(getattr(
                    getattr(getattr(config, "workflow", None), "run_limits", None),
                    "cost_budget_usd",
                    0.0,
                ) or 0.0),
                **({"max_provider_turns": int(getattr(getattr(getattr(config, "workflow", None), "run_limits", None), "max_provider_turns", 0) or 0)}
                   if int(getattr(getattr(getattr(config, "workflow", None), "run_limits", None), "max_provider_turns", 0) or 0) else {}),
                **({"max_diagnostic_runs": int(getattr(getattr(getattr(config, "workflow", None), "run_limits", None), "max_diagnostic_runs", 0) or 0)}
                   if int(getattr(getattr(getattr(config, "workflow", None), "run_limits", None), "max_diagnostic_runs", 0) or 0) else {}),
            },
        },
        "config": {
            "path": str(config_path),
            "sha256": _file_sha256(config_path),
        },
        "refs": refs,
        "digests": _ref_digests(refs, project_root=project_root),
        "required_delivery_artifacts": delivery_artifacts,
        "protocols": {
            "result_protocol": {
                "schema_version": "call-result-envelope.v1",
                "mode": str(
                    result_protocol.get("mode")
                    or metadata.get("result_protocol_mode")
                    or "shadow"
                ),
                "adapter_version": str(
                    result_protocol.get("adapter_version")
                    or CALL_RESULT_ADAPTER_VERSION
                ),
                "canonicalization_version": str(
                    result_protocol.get("canonicalization_version")
                    or CALL_RESULT_CANONICALIZATION
                ),
            },
            "workflow_operation": {
                "schema_version": "workflow-operation.v1",
                "canonicalization_version": str(
                    result_protocol.get("operation_canonicalization_version")
                    or WORKFLOW_OPERATION_CANONICALIZATION
                ),
                "required_operation_ids": required_operation_ids,
            },
            "required_read": {
                "schema_version": "input-consumption-policy.v1",
                "policy_ref": str(result_protocol.get("read_policy_ref") or ""),
                "policy_digest": str(result_protocol.get("read_policy_digest") or ""),
                **({"input_delivery_mode": result_protocol["input_delivery_mode"]}
                   if "input_delivery_mode" in result_protocol else {}),
            },
            "artifact_package": {
                "schema_version": "plan-artifact-package.v1",
                "mode": artifact_package_mode,
            },
            "execution_profile": execution_profile_catalog_projection(config),
            "goal_closure": {
                "schema_version": "goal-closure-protocol.v1",
                "authority": (
                    "admitted_artifact_delivery"
                    if completion_profile == "artifact_delivery"
                    else "admitted_thin_judge"
                ),
                "completion_profile": completion_profile,
                "delivery_policy": str(metadata.get("delivery_policy") or "report_only"),
                "approval_policy": str(metadata.get("approval_policy") or ""),
                **delivery_approval_fields(config, metadata, manifest),
                "target_ref": str(
                    getattr(getattr(getattr(config, "runtime", None), "git", None), "ship_target_branch", "")
                    or ""
                ),
                "claim_set_binding": "goal.claim_set.pinned",
                "terminal_event": "run.goal.completed",
            },
        },
    }
    contract["contract_digest"] = stable_json_sha256(_stable_contract_body(contract))
    return contract


def _workflow_root_binding(
    *,
    metadata: Mapping[str, Any],
    manifest: Mapping[str, Any],
    project_root: Path,
) -> dict[str, str]:
    kind = str(metadata.get("flow_kind") or manifest.get("kind") or "").strip()
    if kind != "refactor":
        return {}

    def _effective_value(key: str) -> str:
        configured = str(metadata.get(key) or "").strip()
        normalized = configured.lower()
        if configured and not normalized.startswith(
            ("todo:", "todo ", "<todo", "${todo")
        ):
            return configured
        return str(manifest.get(key) or "").strip()

    def _resolved(value: str) -> str:
        if not value:
            return ""
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = project_root / path
        return str(path.resolve(strict=False))

    body = {
        "schema_version": "workflow-root-binding.v1",
        "source_root": _resolved(_effective_value("source_root")),
        "target_root": _resolved(_effective_value("target_root")),
    }
    return {**body, "digest": stable_json_sha256(body)}


def write_run_contract(
    state_dir: Path,
    contract: Mapping[str, Any],
) -> Path:
    path = active_run_contract_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        dict(contract), ensure_ascii=False, indent=2, sort_keys=True
    ) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        text=True,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        Path(tmp_name).replace(path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return path


def bind_run_contract_workflow_artifacts(
    contract: Mapping[str, Any],
    *,
    proposal_ref: Mapping[str, Any] | None = None,
    proposal_digest: str = "",
    effective_config_ref: Mapping[str, Any] | None = None,
    software_program_ref: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Pin approved Proposal/config artifacts into the immutable Run contract."""

    bound = deepcopy(dict(contract))
    workflow = (
        dict(bound.get("workflow") or {})
        if isinstance(bound.get("workflow"), Mapping)
        else {}
    )
    config = (
        dict(bound.get("config") or {})
        if isinstance(bound.get("config"), Mapping)
        else {}
    )
    if software_program_ref:
        workflow["software_program_ref"] = dict(software_program_ref)
    if proposal_ref:
        workflow["proposal_ref"] = dict(proposal_ref)
    if proposal_digest:
        workflow["proposal_digest"] = str(proposal_digest)
        workflow["workflow_generation"] = str(proposal_digest)
    if effective_config_ref:
        config["effective_snapshot_ref"] = dict(effective_config_ref)
        config["effective_snapshot_digest"] = str(
            effective_config_ref.get("sha256") or ""
        )
    bound["workflow"] = workflow
    bound["config"] = config
    bound["contract_digest"] = stable_json_sha256(_stable_contract_body(bound))
    return bound


def preserve_submitted_run_contract_bindings(
    previous: Mapping[str, Any] | None,
    current: Mapping[str, Any],
) -> dict[str, Any]:
    """Carry submitted workflow bindings across an unchanged contract rebuild.

    ``zf start`` rebuilds the deterministic config/input portion of a contract.
    Proposal and effective-config bindings are added later by workflow submit,
    so an unchanged restart must reapply them before drift comparison. Real
    config, input, protocol, or manifest drift remains visible because the
    unbound contract bodies must match exactly.
    """

    rebuilt = deepcopy(dict(current))
    if not previous:
        return rebuilt
    previous_base = _without_submitted_workflow_bindings(previous)
    current_base = _without_submitted_workflow_bindings(current)
    if _stable_contract_body(previous_base) != _stable_contract_body(current_base):
        return rebuilt

    previous_workflow = (
        previous.get("workflow")
        if isinstance(previous.get("workflow"), Mapping)
        else {}
    )
    previous_config = (
        previous.get("config")
        if isinstance(previous.get("config"), Mapping)
        else {}
    )
    workflow = (
        dict(rebuilt.get("workflow") or {})
        if isinstance(rebuilt.get("workflow"), Mapping)
        else {}
    )
    config = (
        dict(rebuilt.get("config") or {})
        if isinstance(rebuilt.get("config"), Mapping)
        else {}
    )
    for key in ("proposal_ref", "proposal_digest", "workflow_generation", "software_program_ref"):
        if key in previous_workflow:
            workflow[key] = deepcopy(previous_workflow[key])
    for key in ("effective_snapshot_ref", "effective_snapshot_digest"):
        if key in previous_config:
            config[key] = deepcopy(previous_config[key])
    rebuilt["workflow"] = workflow
    rebuilt["config"] = config
    rebuilt["contract_digest"] = stable_json_sha256(_stable_contract_body(rebuilt))
    return rebuilt


def active_run_contract_path(state_dir: Path) -> Path:
    """Return the mutable compatibility view used by legacy callers."""

    return state_dir.expanduser() / "config" / "run-contract.json"


def write_run_contract_snapshot(
    state_dir: Path,
    contract: Mapping[str, Any],
    *,
    source_event_id: str = "",
) -> dict[str, Any]:
    """Persist an immutable baseline without retaining volatile timestamps."""

    payload = {
        "schema_version": RUN_CONTRACT_SNAPSHOT_SCHEMA,
        "contract_schema_version": str(
            contract.get("schema_version") or RUN_CONTRACT_SCHEMA
        ),
        "contract_digest": str(contract.get("contract_digest") or ""),
        "contract": _stable_contract_body(contract),
    }
    if not payload["contract_digest"]:
        payload["contract_digest"] = stable_json_sha256(payload["contract"])
    descriptor = write_immutable_json_sidecar(
        state_dir,
        payload,
        root="run-contracts",
        kind="run_contract",
        schema_version=RUN_CONTRACT_SNAPSHOT_SCHEMA,
        created_by="zf-runtime",
        source_event_id=source_event_id,
    )
    return {
        **descriptor,
        "contract_digest": payload["contract_digest"],
    }


def load_run_contract_snapshot(
    state_dir: Path,
    descriptor: Mapping[str, Any],
) -> dict[str, Any]:
    """Hydrate and validate one immutable run-contract descriptor."""

    hydrated = hydrate_sidecar_ref(state_dir, dict(descriptor))
    if not hydrated.ok or not isinstance(hydrated.payload, dict):
        raise SidecarRefError(
            "invalid_run_contract_snapshot",
            "run contract snapshot is not a JSON object",
            ref=str(descriptor.get("ref") or ""),
        )
    payload = dict(hydrated.payload)
    if payload.get("schema_version") != RUN_CONTRACT_SNAPSHOT_SCHEMA:
        raise SidecarRefError(
            "invalid_run_contract_snapshot_schema",
            "run contract snapshot schema mismatch",
            ref=hydrated.ref,
        )
    contract = payload.get("contract")
    if not isinstance(contract, dict):
        raise SidecarRefError(
            "invalid_run_contract_snapshot_body",
            "run contract snapshot is missing contract body",
            ref=hydrated.ref,
        )
    expected = str(payload.get("contract_digest") or "")
    actual = stable_json_sha256(contract)
    if not expected or expected != actual:
        raise SidecarRefError(
            "run_contract_snapshot_digest_mismatch",
            "run contract semantic digest does not match its body",
            ref=hydrated.ref,
        )
    return payload


def load_run_contract(state_dir: Path) -> dict[str, Any] | None:
    path = active_run_contract_path(state_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def hydrate_run_effective_config(
    state_dir: Path,
    contract: Mapping[str, Any],
) -> dict[str, Any]:
    """Hydrate the complete immutable effective config pinned by a Run."""

    config = (
        contract.get("config")
        if isinstance(contract.get("config"), Mapping)
        else {}
    )
    descriptor = config.get("effective_snapshot_ref")
    if not isinstance(descriptor, Mapping):
        raise SidecarRefError(
            "effective_config_snapshot_missing",
            "run contract has no effective config snapshot",
        )
    expected = str(config.get("effective_snapshot_digest") or "")
    if not expected or expected != str(descriptor.get("sha256") or ""):
        raise SidecarRefError(
            "effective_config_snapshot_binding_mismatch",
            "run contract effective config digest does not match its ref",
            ref=str(descriptor.get("ref") or ""),
        )
    hydrated = hydrate_sidecar_ref(state_dir, dict(descriptor))
    payload = hydrated.payload
    if not hydrated.ok or not isinstance(payload, Mapping):
        raise SidecarRefError(
            "effective_config_snapshot_invalid",
            "run effective config snapshot is unreadable",
            ref=str(descriptor.get("ref") or ""),
        )
    if str(payload.get("schema_version") or "") != "effective-config-snapshot.v1":
        raise SidecarRefError(
            "effective_config_snapshot_schema_mismatch",
            "run effective config snapshot schema is invalid",
            ref=str(descriptor.get("ref") or ""),
        )
    effective = payload.get("config")
    if not isinstance(effective, Mapping):
        raise SidecarRefError(
            "effective_config_snapshot_body_missing",
            "run effective config snapshot has no config body",
            ref=str(descriptor.get("ref") or ""),
        )
    return dict(effective)


def run_contract_drift_diagnostics(
    previous: Mapping[str, Any] | None,
    current: Mapping[str, Any],
    *,
    strict: bool = False,
) -> list[dict[str, Any]]:
    if not previous:
        return []
    diagnostics: list[dict[str, Any]] = []
    for field in ("contract_digest",):
        old = str(previous.get(field) or "")
        new = str(current.get(field) or "")
        if old and new and old != new:
            diagnostics.append(_drift(field, old, new, strict=strict))
    prev_digests = previous.get("digests") if isinstance(previous.get("digests"), dict) else {}
    curr_digests = current.get("digests") if isinstance(current.get("digests"), dict) else {}
    for key in sorted(set(prev_digests) | set(curr_digests)):
        old = str(prev_digests.get(key) or "")
        new = str(curr_digests.get(key) or "")
        if old and new and old != new:
            diagnostics.append(_drift(f"digests.{key}", old, new, strict=strict))
    return diagnostics


def evaluate_run_contract_submit_binding(
    previous: Mapping[str, Any] | None,
    current: Mapping[str, Any],
    *,
    bootstrap: Mapping[str, Any],
    strict: bool = False,
    prior_terminal_rotation: bool = False,
) -> dict[str, Any]:
    """Evaluate request binding without weakening in-run drift detection.

    A terminal Run may hand the mutable compatibility view to a distinct new
    Run.  The caller must derive ``prior_terminal_rotation`` from canonical
    run-bound and terminal events; this pure function never infers lifecycle
    state from the mutable contract itself.
    """

    previous_bound = _has_workflow_input_manifest(previous)
    current_bound = _has_workflow_input_manifest(current)
    initial_binding = bool(previous and not previous_bound and current_bound)
    comparison = bootstrap if initial_binding else current
    effective_strict = strict_run_contract_drift(
        previous,
        comparison,
        strict=strict,
    )
    diagnostics = [] if prior_terminal_rotation else run_contract_drift_diagnostics(
        previous,
        comparison,
        strict=effective_strict,
    )
    return {
        "schema_version": "run-contract.submit-binding.v1",
        "status": (
            "STOP"
            if diagnostics and effective_strict
            else "WARN" if diagnostics else "PASS"
        ),
        "strict": effective_strict,
        "initial_binding": initial_binding,
        "prior_terminal_rotation": bool(prior_terminal_rotation),
        "comparison_basis": (
            "prior_terminal_rotation"
            if prior_terminal_rotation
            else "bootstrap" if initial_binding else "current"
        ),
        "diagnostics": diagnostics,
    }


def is_strict_run_contract(contract: Mapping[str, Any] | None) -> bool:
    """Whether drift for this contract must fail closed.

    The check accepts both old and current snapshots. Restart/resume must not
    downgrade a previously strict run just because the new config omitted the
    metadata field.
    """
    if not contract:
        return False
    workflow = contract.get("workflow")
    workflow = workflow if isinstance(workflow, Mapping) else {}
    strictness = str(workflow.get("strictness") or "").strip().lower()
    if strictness in STRICT_RUN_CONTRACT_VALUES:
        return True
    quality_floor = str(workflow.get("quality_floor") or "").strip().lower()
    completion_threshold = str(workflow.get("completion_threshold") or "").strip().lower()
    return (
        quality_floor in {"release", "full-parity", "full_parity"}
        or completion_threshold in {"100%", "1.0", "full", "complete"}
    )


def strict_run_contract_drift(
    previous: Mapping[str, Any] | None,
    current: Mapping[str, Any],
    *,
    strict: bool = False,
) -> bool:
    return bool(strict or is_strict_run_contract(previous) or is_strict_run_contract(current))


def evaluate_run_contract_resume_policy(
    config: Any,
    *,
    config_path: Path,
    project_root: Path,
    state_dir: Path,
    strict: bool = False,
) -> dict[str, Any]:
    """Preview restart/resume safety without overwriting the pinned contract."""
    previous = load_run_contract(state_dir)
    current = build_run_contract(
        config,
        config_path=config_path,
        project_root=project_root,
        state_dir=state_dir,
        workflow_input_manifest_ref=_workflow_input_manifest_ref(previous),
    )
    current = preserve_submitted_run_contract_bindings(previous, current)
    effective_strict = strict_run_contract_drift(previous, current, strict=strict)
    diagnostics = run_contract_drift_diagnostics(
        previous,
        current,
        strict=effective_strict,
    )
    return {
        "schema_version": "run-contract.resume-policy.v1",
        "status": "STOP" if diagnostics and effective_strict else "WARN" if diagnostics else "PASS",
        "strict": effective_strict,
        "diagnostics": diagnostics,
        "previous_digest": str((previous or {}).get("contract_digest") or ""),
        "current_digest": str(current.get("contract_digest") or ""),
        "run_contract_ref": str(state_dir / "config" / "run-contract.json"),
    }


def required_delivery_artifacts(flow_kind: str) -> list[dict[str, str]]:
    kind = str(flow_kind or "").strip().lower()
    common = [
        {"name": "skill_adapter_plan", "required_for": "strict"},
        {"name": "acceptance_matrix", "required_for": "strict"},
        {"name": "test_matrix", "required_for": "strict"},
        {"name": "task_map", "required_for": "strict"},
    ]
    if kind == "refactor":
        return [
            {"name": "source_inventory", "required_for": "strict"},
            {"name": "capability_matrix", "required_for": "strict"},
            *common,
            {"name": "real_e2e_matrix", "required_for": "full-parity"},
        ]
    if kind == "prd":
        return [
            {"name": "product_spec", "required_for": "strict"},
            {"name": "capability_matrix", "required_for": "strict"},
            *common,
            {"name": "demo_evidence", "required_for": "release"},
        ]
    if kind == "issue":
        return [
            {"name": "issue_ref", "required_for": "standard"},
            {"name": "regression_test_matrix", "required_for": "strict"},
            *common,
        ]
    return common


def _generic_workflow_contract(
    config: Any,
    *,
    digest: str,
) -> dict[str, Any]:
    workflow = getattr(config, "workflow", None)
    contracts = getattr(workflow, "generic_workflows", []) or []
    matches = [
        dict(item)
        for item in contracts
        if isinstance(item, Mapping)
        and (
            not digest
            or str(item.get("contract_digest") or "") == digest
        )
    ]
    return matches[0] if len(matches) == 1 else {}


def stable_json_sha256(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _stable_contract_body(contract: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in contract.items()
        if key not in {"created_at", "contract_digest"}
    }


def _without_submitted_workflow_bindings(
    contract: Mapping[str, Any],
) -> dict[str, Any]:
    base = deepcopy(dict(contract))
    workflow = (
        dict(base.get("workflow") or {})
        if isinstance(base.get("workflow"), Mapping)
        else {}
    )
    config = (
        dict(base.get("config") or {})
        if isinstance(base.get("config"), Mapping)
        else {}
    )
    for key in ("proposal_ref", "proposal_digest", "workflow_generation", "software_program_ref"):
        workflow.pop(key, None)
    for key in ("effective_snapshot_ref", "effective_snapshot_digest"):
        config.pop(key, None)
    base["workflow"] = workflow
    base["config"] = config
    base["contract_digest"] = stable_json_sha256(_stable_contract_body(base))
    return base


def _collect_contract_refs(
    *,
    metadata: Mapping[str, Any],
    manifest: Mapping[str, Any],
    workflow_input_manifest_ref: str,
    skill_adapter_plan_ref: str,
) -> dict[str, list[str]]:
    fields = {
        "workflow_input_manifest": [workflow_input_manifest_ref],
        "skill_adapter_plan": [skill_adapter_plan_ref],
        "source_inventory": _ref_list(manifest, metadata, "source_inventory_ref", "source_inventory_refs"),
        "capability_matrix": _ref_list(manifest, metadata, "capability_matrix_ref", "capability_matrix_refs"),
        "acceptance_matrix": _ref_list(manifest, metadata, "acceptance_matrix_ref", "acceptance_matrix_refs"),
        "test_matrix": _ref_list(manifest, metadata, "test_matrix_ref", "test_matrix_refs"),
        "task_map": _ref_list(manifest, metadata, "task_map_ref", "task_map_refs"),
        "real_e2e_matrix": _ref_list(manifest, metadata, "real_e2e_matrix_ref", "real_e2e_matrix_refs"),
    }
    artifact_refs = _string_list(manifest.get("artifact_refs")) + _string_list(metadata.get("artifact_refs"))
    if artifact_refs:
        fields["artifact_refs"] = artifact_refs
    return {
        key: list(dict.fromkeys(value for value in refs if str(value).strip()))
        for key, refs in fields.items()
    }


def _ref_list(
    manifest: Mapping[str, Any],
    metadata: Mapping[str, Any],
    *keys: str,
) -> list[str]:
    out: list[str] = []
    for key in keys:
        out.extend(_string_list(manifest.get(key)))
        out.extend(_string_list(metadata.get(key)))
    return out


def _ref_digests(refs: Mapping[str, list[str]], *, project_root: Path) -> dict[str, str]:
    digests: dict[str, str] = {}
    for group, values in refs.items():
        for index, ref in enumerate(values):
            path = _resolve_ref(ref, project_root=project_root)
            if path is None or not path.exists() or not path.is_file():
                continue
            digests[f"{group}[{index}]"] = _file_sha256(path)
    return digests


def _load_json_ref(ref: str, *, project_root: Path) -> dict[str, Any]:
    path = _resolve_ref(ref, project_root=project_root)
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _resolve_ref(ref: str, *, project_root: Path) -> Path | None:
    if not str(ref or "").strip():
        return None
    path = Path(str(ref)).expanduser()
    if not path.is_absolute():
        path = project_root / path
    return path.resolve(strict=False)


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list | tuple | set):
        return [str(item) for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _has_workflow_input_manifest(contract: Mapping[str, Any] | None) -> bool:
    if not contract:
        return False
    refs = contract.get("refs")
    refs = refs if isinstance(refs, Mapping) else {}
    return bool(_string_list(refs.get("workflow_input_manifest")))


def _workflow_input_manifest_ref(contract: Mapping[str, Any] | None) -> str:
    if not contract:
        return ""
    refs = contract.get("refs")
    if not isinstance(refs, Mapping):
        return ""
    manifest_refs = _string_list(refs.get("workflow_input_manifest"))
    return manifest_refs[0] if manifest_refs else ""


def _drift(field: str, old: str, new: str, *, strict: bool) -> dict[str, Any]:
    return {
        "severity": "STOP" if strict else "WARN",
        "kind": "run_contract_drift",
        "field": field,
        "previous": old,
        "current": new,
        "message": f"run contract drift on {field}: {old[:12]} -> {new[:12]}",
        "safe_auto_fix": False,
    }


__all__ = [
    "RUN_CONTRACT_SCHEMA",
    "build_run_contract",
    "evaluate_run_contract_submit_binding",
    "evaluate_run_contract_resume_policy",
    "load_run_contract",
    "required_delivery_artifacts",
    "run_contract_drift_diagnostics",
    "stable_json_sha256",
    "write_run_contract",
]
