"""Read-only summary of the shipment bound to a completed workflow."""

from __future__ import annotations

from zf.core.events import ZfEvent


def shipped_commit(events: list[ZfEvent], terminal: ZfEvent | None, run_id: str) -> dict[str, str]:
    if not run_id or not terminal or terminal.type != "run.goal.completed" or terminal.origin != "kernel":
        return {}
    goal = terminal.payload or {}
    if (goal.get("run_id") != run_id or goal.get("delivery_status") != "settled"
            or not goal.get("claim_id") or not goal.get("target_commit")):
        return {}
    delivery = next((event for event in reversed(events)
                     if event.id == goal.get("delivery_event_id") and event.type == "run.delivery.settled"), None)
    # Older controlled retries may omit the origin. The kernel completion
    # must still bind that exact settlement, never a worker's own report.
    if not delivery or delivery.origin not in {"kernel", ""}:
        return {}
    data = delivery.payload or {}
    ship = data.get("ship_result")
    if (data.get("ship_event_type") != "ship.completed" or not isinstance(ship, dict)
            or any(data.get(key) != goal[key] for key in ("run_id", "claim_id", "target_commit"))
            or ship.get("source_commit") != goal["target_commit"]):
        return {}
    fields = ("target_branch", "final_commit")
    if not all(isinstance(ship.get(key), str) and ship[key].strip() for key in fields):
        return {}
    return {key: ship[key] for key in fields}
