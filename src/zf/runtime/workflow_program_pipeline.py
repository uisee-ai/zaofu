"""Resolve an authored wait against the native Plan and WRC candidate of the same Run."""

from pathlib import Path

from zf.runtime.completed_task_replacements import admitted_map_matches, validate_completed_task_replacements
from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_pipeline_contexts import (
    CANDIDATE_FREEZE_RECEIPT_SCHEMA,
    TASK_PIPELINE_GENERATION_SCHEMA,
)


class PipelineBindingError(ValueError):
    """A supplied receipt cannot advance the approved software workflow."""


def _matches(payload, expected):
    return all(value and payload.get(key) == value for key, value in expected.items())


def plan_generation(
    state_dir: Path, events: list, run_id: str, *, contract_digest: str
) -> dict | None:
    generations = [
        e
        for e in events
        if e.type == "task.pipeline.generation.admitted"
        and e.origin == "kernel"
        and e.actor == "zf-cli"
        and e.payload.get("workflow_run_id") == run_id
    ]
    if not generations:
        return None
    current = generations[-1]
    p = current.payload
    if not _matches(
        p,
        {
            "frontier_owner": "wrc",
            "flow_kind": "prd",
            "schema_version": TASK_PIPELINE_GENERATION_SCHEMA,
        },
    ):
        raise PipelineBindingError(
            "A software program requires a WRC-owned, formally admitted PRD generation"
        )
    prior = events[: events.index(current)]
    admitted = next(
        (
            e
            for e in prior
            if e.id == p["task_map_admitted_event_id"]
            and e.type == "task_map.admitted"
            and e.actor == "zf-cli"
            and e.origin == "kernel"
        ),
        None,
    )
    if (
        not admitted
        or current.causation_id != admitted.id
        or not _matches(
            admitted.payload,
            {
                k: p.get(k)
                for k in ("task_map_digest", "task_map_ref", "trigger_event_id")
            },
        )
        or set(admitted.payload.get("task_ids", [])) != set(p.get("task_ids", []))
        or not p.get("task_ids")
    ):
        raise PipelineBindingError(
            "Task generation does not resolve to its admitted Task Map"
        )
    package = next(
        (
            e
            for e in reversed(prior)
            if e.type == "plan.artifact_package.admitted"
            and e.origin == "kernel"
            and e.payload.get("workflow_run_id") == run_id
        ),
        None,
    )
    if not package or not _matches(
        package.payload,
        {
            "package_ref": p.get("plan_artifact_package_ref"),
            "package_digest": p.get("plan_artifact_package_digest"),
            "task_map_generation": p.get("task_map_generation"),
        },
    ):
        raise PipelineBindingError(
            "Task Map and admitted Plan package do not share their generation"
        )
    descriptor = {
        "ref": p["plan_artifact_package_ref"],
        "sha256": p["plan_artifact_package_digest"],
    }
    plan = hydrate_plan_artifact_package(state_dir, descriptor)
    if p.get("plan_artifact_package_id") != "planpkg-" + descriptor[
        "sha256"
    ] or not _matches(
        plan,
        {
            "workflow_run_id": run_id,
            "task_map_generation": p["task_map_generation"],
            "run_contract_digest": contract_digest,
        },
    ):
        raise PipelineBindingError(
            "Plan package is bound to a different contract, task generation or Run"
        )
    ports = [
        port
        for port in [*plan["produced"], *plan["inherited"]]
        if port["logical_name"] == "task_map"
    ]
    if len(ports) != 1:
        raise PipelineBindingError("Plan package requires a unique Task Map")
    try:
        body = hydrate_sidecar_ref(state_dir, ports[0]).payload
        matches = isinstance(body, dict) and admitted_map_matches(state_dir, p, ports[0], body)
    except (OSError, ValueError) as exc:
        raise PipelineBindingError("Invalid admitted Task Map evidence") from exc
    if not matches:
        raise PipelineBindingError("Admitted Task Map differs from the formal Plan package")
    return {
        "workflow_run_id": run_id,
        "run_contract_digest": contract_digest,
        "generation_event_id": current.id,
        "generation_id": p["generation_id"],
        "task_map_generation": p["task_map_generation"],
        "task_map_digest": p["task_map_digest"],
        "plan_package_ref": descriptor,
        "frontier_owner": "wrc",
    }


def await_task_pipeline(
    state_dir: Path, events: list, *, run_id: str, generation_ref: dict
) -> dict:
    current = plan_generation(
        state_dir,
        events,
        run_id,
        contract_digest=generation_ref.get("run_contract_digest", ""),
    )
    if current is None or current != generation_ref:
        raise PipelineBindingError(
            "Supplied generation is stale or belongs to another Run"
        )
    generation_index = next(
        i for i, e in enumerate(events) if e.id == current["generation_event_id"]
    )
    candidates = [
        e
        for e in events[generation_index + 1 :]
        if e.type == "candidate.ready"
        and e.origin == "kernel"
        and e.actor == "zf-cli"
        and e.payload.get("workflow_run_id") == run_id
        and e.payload.get("generation_id") == current["generation_id"]
    ]
    if not candidates:
        return {
            "status": "waiting",
            "next_owner": "wrc",
            "reason": "candidate_pending",
            "generation_ref": current,
        }
    event = candidates[-1]
    body = event.payload
    descriptor = body.get("freeze_receipt_ref") or {}
    if (
        descriptor.get("kind") != "candidate_freeze_receipt"
        or not descriptor.get("sha256")
        or descriptor["sha256"] != body.get("freeze_receipt_digest")
    ):
        raise PipelineBindingError("Candidate is missing its original freeze receipt")
    frozen = hydrate_sidecar_ref(state_dir, descriptor).payload
    expected = {
        "workflow_run_id": run_id,
        "generation_id": current["generation_id"],
        "task_map_generation": current["task_map_generation"],
        "task_map_digest": current["task_map_digest"],
        "plan_artifact_package_digest": current["plan_package_ref"]["sha256"],
        "plan_artifact_package_ref": current["plan_package_ref"]["ref"],
        "schema_version": CANDIDATE_FREEZE_RECEIPT_SCHEMA,
        "status": "frozen",
    }
    if (
        not isinstance(frozen, dict)
        or not _matches(frozen, expected)
        or not all(body.get(k) == v for k, v in frozen.items())
        or not frozen.get("candidate_head_commit")
        or body.get("target_commit") != frozen["candidate_head_commit"]
    ):
        raise PipelineBindingError(
            "Candidate receipt, event, approved target or Plan generation disagree"
        )
    required = {
        task
        for e in events[: generation_index + 1]
        if e.type == "task.pipeline.generation.admitted"
        and e.origin == "kernel"
        and e.actor == "zf-cli"
        and e.payload.get("workflow_run_id") == run_id
        for task in e.payload.get("task_ids", [])
    }
    completed = set(frozen.get("completed_task_ids", []))
    superseded = set(frozen.get("superseded_task_ids", []))
    if (
        not completed
        or completed & superseded
        or required != completed | superseded
        or set(frozen.get("task_ids", [])) != required
    ):
        raise PipelineBindingError(
            "Candidate omits or adds work in the admitted Run roster"
        )
    prior = events[: events.index(event)]
    validate_completed_task_replacements(state_dir, prior, frozen)
    integrations = {}
    for desc in frozen.get("task_integration_receipt_refs", []):
        receipt = hydrate_sidecar_ref(state_dir, desc).payload
        task = receipt.get("task_id")
        if (
            not task
            or task in integrations
            or receipt.get("workflow_run_id") != run_id
            or not any(
                e.type == "integration.queue.integrated"
                and e.origin == "kernel"
                and e.task_id == task
                and e.payload.get("receipt_ref") == desc
                for e in prior
            )
        ):
            raise PipelineBindingError(
                "Frozen integration does not match its Run, Task or original admission"
            )
        integrations[task] = desc
    if not completed <= integrations.keys():
        raise PipelineBindingError(
            "Frozen candidate lacks integration evidence for a completed Task"
        )
    return {
        "status": "ready",
        "next_owner": "candidate_verify",
        "generation_ref": current,
        "candidate_event_id": event.id,
        "candidate_head": frozen["candidate_head_commit"],
        "freeze_receipt_ref": descriptor,
    }
