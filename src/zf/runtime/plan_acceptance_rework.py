"""Carry an unchanged acceptance contract into an explicitly linked gap plan."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping


_MAX_GAP_LINEAGE_DEPTH = 32


def _gap_map_lineage_contains(
    *,
    state_dir: Path,
    project_root: Path,
    ref: str,
    expected_digest: str,
) -> bool:
    """Accept a gap map only when its bounded amend chain reaches the plan map."""

    from zf.runtime.artifact_read_ledger import materialize_attempt_source_ref

    current = str(ref or "").strip()
    seen: set[str] = set()
    for _ in range(_MAX_GAP_LINEAGE_DEPTH):
        if not current or current in seen:
            return False
        seen.add(current)
        descriptor = materialize_attempt_source_ref(
            state_dir=state_dir,
            project_root=project_root,
            ref=current,
            source_id="gap-plan:lineage",
            kind="task_map",
        )
        if not descriptor:
            return False
        if descriptor.get("sha256") == expected_digest:
            return True
        path = state_dir / str(descriptor.get("ref") or "")
        try:
            import json

            body = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return False
        amend = body.get("amend") if isinstance(body, Mapping) else None
        if not isinstance(amend, Mapping):
            return False
        current = str(amend.get("supersedes_task_map_ref") or "").strip()
    return False


def rebind_inherited_gap_acceptance(
    *,
    state_dir: Path,
    project_root: Path,
    payload: Mapping[str, Any],
    workflow_run_id: str,
    flow_kind: str,
    explicit_ports: dict[str, dict[str, Any]],
    inherited: list[dict[str, Any]],
) -> bool:
    from zf.runtime.artifact_read_ledger import materialize_attempt_source_ref
    from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
    from zf.runtime.product_acceptance import (
        ProductAcceptanceError,
        validate_product_acceptance_spec,
    )
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    name = "product_acceptance_spec"
    if name in explicit_ports or payload.get("resume_scope") != "gap_tasks_only":
        return False
    port = next((p for p in inherited if p.get("logical_name") == name), None)
    if port is None:
        return False
    previous = hydrate_plan_artifact_package(state_dir, {
        "ref": port["source_package_ref"],
        "sha256": port["source_package_digest"],
    })
    prior_map = next((p for p in [*previous["produced"], *previous["inherited"]]
                      if p.get("logical_name") == "task_map"), {})
    amendment_base = materialize_attempt_source_ref(
        state_dir=state_dir, project_root=project_root,
        ref=str(payload.get("amend_of") or ""),
        source_id="gap-plan:amend-of", kind="task_map",
    ) if payload.get("amend_of") else None
    if (
        previous.get("workflow_run_id") != workflow_run_id
        or previous.get("flow_kind") != flow_kind
        or not amendment_base
        or not _gap_map_lineage_contains(
            state_dir=state_dir,
            project_root=project_root,
            ref=str(payload.get("amend_of") or ""),
            expected_digest=str(prior_map.get("sha256") or ""),
        )
        or not payload.get("supersedes_task_map_generation")
        or payload["supersedes_task_map_generation"] != previous.get("task_map_generation")
    ):
        raise ProductAcceptanceError("gap acceptance inheritance requires exact prior plan lineage")
    spec = hydrate_sidecar_ref(state_dir, port).payload
    if not isinstance(spec, dict):
        raise ProductAcceptanceError("inherited Product Acceptance spec must be an object")
    validate_product_acceptance_spec(spec, expected={
        key: previous[key]
        for key in ("workflow_run_id", "flow_kind", "plan_revision", "task_map_generation")
    })
    explicit_ports[name] = {
        **port,
        "rebound_from_ref": port["ref"],
        "rebound_from_digest": port["sha256"],
    }
    inherited.remove(port)
    return True


def rebind_copied_acceptance_owners(spec: dict[str, Any], copied_task_owners: Mapping[str, str]) -> None:
    """Apply verified owner replacements to the current, partition-rebound acceptance body."""
    def rebind(row: dict[str, Any], field: str) -> None:
        current = row.get(field)
        if isinstance(current, str) and current in copied_task_owners:
            row[field] = copied_task_owners[current]

    rebind(spec, "assembly_owner")
    for entrypoint in spec["entrypoints"]:
        if isinstance(entrypoint, dict):
            rebind(entrypoint, "owner")
    for reader in spec.get("candidate_reader_assignments", []):
        for item in reader["acceptance"]:
            rebind(item, "task_id")
    for check in spec.get("integration_checks", []):
        check["task_ids"] = [copied_task_owners.get(task, task) for task in check["task_ids"]]

    # Keep each boundary probe bound to the same criterion under its verified successor.
    # Invalid shapes are left intact for the independent policy validator.
    policy = spec.get("independent_checks")
    cases = policy.get("boundary_cases") if isinstance(policy, dict) else None
    if isinstance(cases, list):
        for case in cases:
            refs = case.get("acceptance_refs") if isinstance(case, dict) else None
            if isinstance(refs, list):
                for ref in refs:
                    if isinstance(ref, dict):
                        rebind(ref, "task_id")
