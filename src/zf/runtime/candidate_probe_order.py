"""Resolve an explicit Candidate probe sequence against the admitted matrix and frozen Reader."""

from __future__ import annotations

from zf.runtime.verification_commands import command_digest


def matrix_order(matrix) -> list[dict[str, str]]:
    """Expose only a complete, explicitly declared sequence to both approval and execution."""
    if "command_order" not in matrix:
        return []
    rows = matrix.get("commands")
    if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
        raise ValueError("command_order requires test_matrix.commands")
    ids = [row.get("command_id", row.get("id")) for row in rows]
    if (any(not isinstance(key, str) or not key.strip() for key in ids)
            or len(set(ids)) != len(ids) or matrix["command_order"] != ids
            or any(row.get("id", key) != key for key, row in zip(ids, rows))
            or any(not isinstance(row.get("command"), str) or not row["command"].strip() for row in rows)):
        raise ValueError("command_order must list every unique test_matrix command ID in execution order")
    return [{"id": key, "command": row["command"]} for key, row in zip(ids, rows)]


def ordered_probes(matrix, commands, authorized) -> list[str]:
    """Map matrix IDs to the frozen Candidate IDs without changing authority."""
    if not matrix_order(matrix):
        return []
    rows = matrix["commands"]
    by_text = {row["command"]: row for row in commands}
    texts = [row["command"] for row in rows]
    if len(by_text) != len(commands) or len(set(texts)) != len(rows) or set(texts) != by_text.keys():
        raise ValueError("Assign every ordered command exactly once to the same frozen Candidate Reader")
    if not by_text.keys() <= set(authorized):
        raise ValueError("Ordered verification conflicts with the exact owner-authorized command list")
    result = []
    for row in rows:
        cmd = by_text[row["command"]]
        if (cmd["command_digest"] != command_digest(row["command"])
                or row.get("task_id") and row["task_id"] not in cmd["source_task_ids"]
                or row.get("tier") and row["tier"] != cmd.get("tier")):
            raise ValueError("Ordered verification command differs from its frozen identity")
        result.append(cmd["command_id"])
    return result


def frozen_probe_order(state, contract, policy) -> list[str]:
    from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    if contract.get("authority_scope") != "candidate":
        return []
    ref = contract.get("plan_artifact_package_ref")
    matrix = {}
    if ref:
        package = hydrate_plan_artifact_package(state, {
            "ref": ref, "sha256": contract["plan_artifact_package_digest"],
        }, validate_ports=False)
        if any(package[key] != contract[key] for key in ("workflow_run_id", "task_map_generation")):
            raise ValueError("Candidate order belongs to a different run or task map")
        ports = [p for p in [*package["produced"], *package["inherited"]] if p["logical_name"] == "test_matrix"]
        if ports:
            port, = ports
            matrix = hydrate_sidecar_ref(state, port).payload
    return ordered_probes(matrix, contract["verification_commands"], policy.commands)


def next_probe(order: list[str], receipts: dict, events) -> str:
    """A later or inverted receipt cannot stand in for an unfinished predecessor."""
    if not receipts:
        return order[0]
    by_hash = {ref["sha256"]: key for key, ref in receipts.items()}
    observed = []
    starts = {}
    last_completion = -1
    for index, event in enumerate(events):
        if event.origin != "kernel" or event.type not in (
                "runtime.action.attempt.started", "runtime.action.attempt.completed"):
            continue
        p = event.payload
        if p.get("action") != "task-host-assist" or p.get("kind") != "verify":
            continue
        key = tuple(p.get(field) for field in (
            "workflow_run_id", "operation_id", "dispatch_id", "request_hash", "manifest_digest"))
        if event.type == "runtime.action.attempt.started":
            starts[key] = index if key not in starts else -1
            continue
        receipt = (p.get("receipt_ref") or {}).get("sha256")
        if receipt in by_hash:
            if not all(key) or starts.get(key, -1) <= last_completion:
                raise ValueError("Ordered probes require distinct sequential kernel starts and completions")
            observed.append(by_hash[receipt])
            last_completion = index
    if len(by_hash) != len(receipts) or observed != order[:len(receipts)]:
        raise ValueError("Frozen Candidate receipts do not form the approved command prefix")
    return order[len(receipts)] if len(receipts) < len(order) else ""
