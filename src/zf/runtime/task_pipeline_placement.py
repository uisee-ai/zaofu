"""Select eligible Task Pipeline workers, preserving a proven unsent placement."""

from __future__ import annotations

from typing import Any, Mapping


def with_gate_evidence(attempts, operations, events):
    """Recognize pre-upgrade attempts from the kernel wait following their request."""
    requested = {op["operation_id"]: op for op in operations
                 if op.get("operation_type") == "task-stage" and op.get("status") == "requested"}
    if not requested:
        return list(attempts)
    positions = {event.id: i for i, event in enumerate(events)}
    result = []
    for row in attempts:
        op = requested.get(row.get("operation_id"))
        if op and row.get("status") == "prepared" and not row.get("unsent_external_gate"):
            start = positions.get(op.get("last_event_id"), len(events))
            for event in reversed(events[start + 1:]):
                if (event.type == "task.pipeline.stage.waiting" and event.origin == "kernel"
                        and event.actor == "orchestrator"
                        and all(op.get(k) and op[k] == event.payload.get(k) for k in (
                            "workflow_run_id", "task_id", "task_map_generation",
                            "operation_generation", "task_pipeline_stage"))):
                    if event.payload.get("detail") == "provider input not sent":
                        row = {**row, "unsent_external_gate": event.payload.get("reason")}
                    break
        result.append(row)
    return result


def pending_placements(operations, active_attempts):
    """Keep occupied lanes exclusive, including when a second worker is idle."""
    result = {}
    for op in operations:
        if op.get("operation_type") != "task-stage" or op.get("status") != "requested":
            continue
        rows = [a for a in active_attempts if a.get("operation_id") == op.get("operation_id")]
        if not rows:
            continue
        key = (op.get("task_id"), op.get("task_pipeline_stage"), int(op.get("operation_generation") or 1))
        # A claimed or ambiguous request cannot move to another idle worker.
        result[key] = {}
        row = rows[0]
        if (len(rows) == 1 and row.get("status") == "prepared"
                and not any(row.get(k) for k in ("sent_at", "delivery_claimed_at", "superseded_by", "terminal_event_id"))
                and str(row.get("unsent_external_gate")).startswith("provider_interactive:")
                and int(row.get("placement_epoch") or 0) > 0
                and all(row.get(k) and row[k] == op.get(target) for k, target in (
                    ("attempt_id", "active_attempt_id"), ("task_id", "task_id"),
                    ("run_id", "workflow_run_id"), ("instance_id", "role_instance"),
                    ("placement_epoch", "placement_epoch"), ("task_stage_session_binding", "task_stage_session_binding")))
                and sum(a.get("instance_id") == row["instance_id"] for a in active_attempts) == 1):
            result[key] = row
    return result


def _select_role(
    pool: Mapping[str, Any],
    *,
    reservation: Mapping[str, Any] | None = None,
    required_capabilities: list[str],
    used_roles: set[str],
    preferred_role: str = "",
    delegation: Mapping[str, Any] | None = None,
) -> str:
    # Preserve the declaration order from the effective YAML policy.  A flow
    # may provide explicit, namespaced role instances (for example
    # ``prd-dev-lane-0``) while the compiler also appends legacy defaults
    # (``dev-lane-0``).  Sorting the merged set selects the legacy alias first
    # and leaves the real runtime role absent, producing a misleading
    # ``waiting_for_capability`` stall.
    roles = list(dict.fromkeys(
        str(item) for item in pool.get("role_instances", []) if str(item)
    ))
    profiles = {
        str(item.get("role") or ""): set(
            str(value) for value in item.get("capabilities", []) if str(value)
        )
        for item in pool.get("worker_profiles", [])
        if isinstance(item, Mapping)
    }
    pool_capabilities = set(
        str(item) for item in pool.get("capabilities", []) if str(item)
    )
    required = set(required_capabilities)
    oa_preferred = list(delegation.get("preferred_roles") or []) if delegation else []
    if delegation is not None:
        roles = [role for role in roles if role in delegation.get("eligible_roles", [])]
    ordered_roles = [
        role
        for role in [*oa_preferred, preferred_role, *roles]
        if role and role in roles
    ]
    ordered_roles = list(dict.fromkeys(ordered_roles))
    for role in ordered_roles:
        if reservation is not None:
            if role != reservation.get("instance_id"):
                continue
        elif role in used_roles:
            continue
        capabilities = profiles.get(role, pool_capabilities)
        if not required or required <= capabilities:
            return role
    return ""
