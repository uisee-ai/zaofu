"""Identify historical integrated tasks replaced by verified current tasks."""

from pathlib import Path

from zf.core.events.model import ZfEvent
from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_contract_snapshot import hydrate_task_contract_snapshot
from zf.runtime.task_map_successor import (
    successor_base_errors,
    task_map_successor_base_commit,
    task_map_supersedes_task_ids,
)


def dependency_anchors(rows: dict, plan: dict, amendment: dict) -> set[str]:
    """An unselected read-only dependency can preserve an old DAG identifier."""
    selected = set(plan.get("task_ids") or [])
    anchors = set()
    for key in (set(amendment.get("superseded_task_ids") or []) & rows.keys()) - selected:
        row = rows[key]
        children = [tid for tid, item in rows.items() if key in task_map_supersedes_task_ids(item)]
        if (len(children) == 1 and children[0] in selected
                and task_map_supersedes_task_ids(rows[children[0]]) == [key]
                and row.get("write_free") is True and row.get("allowed_paths") == []
                and row.get("blocked_by") == children and not task_map_supersedes_task_ids(row)):
            anchors.add(key)
    return anchors


def verified_predecessors(
    state_dir: Path,
    candidate: ZfEvent,
    history: list[ZfEvent],
    children: list[dict],
    *,
    generation_events: list[ZfEvent] | None = None,
) -> set[str]:
    """Require the pinned Plan, a prior freeze, and all current replacement Verifies."""
    frozen = candidate.payload
    if (
        candidate.origin != "kernel"
        or not children
        or not all(
            frozen.get(key)
            for key in (
                "plan_artifact_package_ref",
                "plan_artifact_package_digest",
                "task_map_ref",
                "task_map_digest",
            )
        )
    ):
        return set()
    package = hydrate_plan_artifact_package(
        state_dir,
        {
            "ref": frozen["plan_artifact_package_ref"],
            "sha256": frozen["plan_artifact_package_digest"],
        },
        validate_ports=False,
    )
    if any(
        package.get(key) != frozen.get(key)
        for key in ("workflow_run_id", "task_map_generation")
    ):
        return set()
    if not any(
        port["logical_name"] == "task_map"
        and port["ref"] == frozen["task_map_ref"]
        and port["sha256"] == frozen["task_map_digest"]
        for port in [*package["produced"], *package["inherited"]]
    ):
        return set()
    task_map = hydrate_sidecar_ref(
        state_dir,
        {
            "ref": frozen["task_map_ref"],
            "sha256": frozen["task_map_digest"],
        },
    ).payload
    rows = task_map.get("tasks", []) if isinstance(task_map, dict) else []
    if not isinstance(rows, list):
        return set()
    historical: dict[str, set[str]] = {}
    for event in history:
        prior = event.payload
        if (
            event.type == "candidate.ready"
            and event.origin == "kernel"
            and prior.get("schema_version") == "candidate-freeze-receipt.v1"
            and prior.get("workflow_run_id") == frozen["workflow_run_id"]
            and prior.get("task_map_generation") != frozen["task_map_generation"]
            and prior.get("candidate_ref") == frozen.get("candidate_ref")
            and prior.get("freeze_receipt_digest")
        ):
            historical.setdefault(
                str(prior.get("candidate_head_commit") or ""), set()
            ).update(prior.get("completed_task_ids") or [])

    verified = {}
    verify_ids = {child["task_id"]: child.get("verification_event_id") for child in children}
    for child in children:
        task_id = child["task_id"]
        verified[task_id] = hydrate_task_contract_snapshot(
            state_dir,
            {
                "ref": child["contract_snapshot_ref"],
                "sha256": child["contract_snapshot_digest"],
            },
            expected={
                "workflow_run_id": frozen["workflow_run_id"],
                "task_id": task_id,
                "task_map_generation": frozen["task_map_generation"],
            },
        )

    current_ids: set[str] = set()
    replaced: set[str] = set()
    unresolved: set[str] = set()
    for row in rows:
        if isinstance(row, str):
            current_ids.add(row)
            continue
        if not isinstance(row, dict):
            return set()
        task_id = str(row.get("task_id") or row.get("id") or "")
        current_ids.add(task_id)
        predecessors = set(task_map_supersedes_task_ids(row))
        if not predecessors:
            continue
        successor = verified.get(task_id, {})
        base = task_map_successor_base_commit(row)
        if (
            not base
            or successor.get("plan_artifact_package_digest")
            != frozen["plan_artifact_package_digest"]
            or successor_base_errors(row, task_id=task_id)
            or (successor.get("base_commit") != base and not _integrated_dependency_base(
                state_dir, candidate, generation_events, row, successor, verify_ids.get(task_id)))
        ):
            unresolved.update(predecessors)
            continue
        base_tasks = historical.get(base, set())
        replaced.update(predecessors & base_tasks)
        unresolved.update(predecessors - base_tasks)
    if candidate.type == "task.pipeline.generation.admitted" and generation_events:
        current_ids -= dependency_anchors(
            {r["task_id"]: r for r in rows if isinstance(r, dict) and r.get("task_id")},
            frozen, task_map.get("amend") or {},
        )
    return replaced - current_ids - unresolved


def _integrated_dependency_base(state, admission, events, row, snapshot, verify_id):
    """Prove a composed dispatch base using the ordered, independently verified integrations."""
    from zf.runtime.candidate_continuation import _json
    from zf.runtime.candidate_verification_authority import _latest_task_verification
    from zf.runtime.plan_completion_reuse import _native_proof

    if (not events or events[0].id != admission.id or admission.type != "task.pipeline.generation.admitted"
            or not verify_id or not isinstance(row.get("blocked_by"), list)):
        return False
    plan = admission.payload
    run, generation = plan["workflow_run_id"], plan["task_map_generation"]
    child = snapshot["task_id"]
    head = task_map_successor_base_commit(row)
    pending = set(row["blocked_by"]) & set(plan["task_ids"])
    if (not pending or child in pending or child not in plan["task_ids"]
            or (plan.get("task_dispatch_base_commits") or {}).get(child) != head):
        return False
    from zf.runtime.candidate_gap_dependencies import admitted_gap_dependencies

    # A workspace starts at the latest linear Candidate, including verified
    # siblings. Integrations after that exact base belong to a later workspace.
    owner = {tid: plan for tid in plan["task_ids"]}
    integrated = set()
    latest, start = plan, 0
    for index, event in enumerate(events[1:], 1):
        p = event.payload
        if event.id == verify_id:
            return (not pending and event.type == "task.pipeline.verify.completed" and event.origin in {"", "kernel"}
                    and event.task_id == child and p.get("workflow_run_id") == run
                    and p.get("task_map_generation") == generation
                    and p.get("base_commit") == head == snapshot["base_commit"])
        if event.origin != "kernel" or p.get("workflow_run_id") != run:
            continue
        if event.type == "task.pipeline.generation.admitted":
            dependencies = admitted_gap_dependencies(state, events[start:index], latest, event, child)
            if owner.keys() & set(p["task_ids"]):
                return False
            owner.update({tid: p for tid in p["task_ids"]})
            pending = (set(dependencies) & owner.keys()) - integrated
            latest, start = p, index
            continue
        if event.type != "task.done" or head == snapshot["base_commit"]:
            continue
        binding = owner.get(event.task_id)
        if (not binding or event.task_id in integrated or event.task_id == child
                or p.get("task_map_generation") != binding["task_map_generation"]):
            return False
        receipt = _json(state, p.get("integration_receipt_ref") or {})
        if (receipt.get("schema_version") != "task-integration-receipt.v1"
                or "refs/heads/" + str(receipt.get("candidate_branch")) != plan["candidate_ref"]
                or any(receipt.get(k) != head for k in (
                    "expected_candidate_head", "previous_candidate_head", "integration_base_head"))
                or not receipt.get("new_candidate_head")):
            return False
        prior = events[:index]
        verify = _latest_task_verification(prior, workflow_run_id=run, task_id=event.task_id,
            task_map_generation=binding["task_map_generation"], target_commit=receipt.get("task_commit"))
        if not verify or verify.payload.get("plan_artifact_package_digest") != binding["plan_artifact_package_digest"]:
            return False
        _native_proof(state, prior, event, verify)
        head = receipt["new_candidate_head"]
        integrated.add(event.task_id)
        pending.discard(event.task_id)
    return False
