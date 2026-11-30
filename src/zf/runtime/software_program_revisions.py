"""Bounded OA additions to the WRC-owned software program of an approved Run."""

from zf.core.workflow.run_program_schema import RunProgramError, digest
from zf.core.workflow.software_run_program import compile_software_program
from zf.runtime.product_acceptance import product_acceptance_binding_from_package
from zf.runtime.product_milestones import milestones
from zf.runtime.workflow_program_pipeline import plan_generation
from zf.runtime.workflow_program_revisions import (
    _decision,
    active_revision,
    persist_revision,
)


def root_control(program):
    return {
        "ir": program["ir"],
        "revision_mode": (program.get("revision_policy") or {}).get(
            "revision_mode", "frozen"
        ),
        "roles": {},
        "source": program["draft"]["source"],
        "check_versions": {},
    }


def revision_root(runtime, events, source):
    from zf.runtime.software_program_wait import _program

    program = _program(runtime, source, events)
    if not program:
        raise RunProgramError("An active software Run is required for revision")
    control = root_control(program)
    if control["revision_mode"] != "bounded":
        raise RunProgramError("This Run was approved with a frozen program")
    request = {
        "request_id": program["request_id"],
        "revision": program["request_revision"],
        "requirement_spec_digest": program["requirement_digest"],
    }
    return (
        source,
        {"program_control": control},
        {**program, "policy": program["revision_policy"]},
        request,
    )


def approved_milestones(runtime, events, run, contract_digest):
    generation = plan_generation(
        runtime.state_dir, events, run, contract_digest=contract_digest
    )
    if generation is None:
        return {}
    binding = product_acceptance_binding_from_package(
        runtime.state_dir, generation["plan_package_ref"]
    )
    return milestones(binding.get("spec") or {})


def authoring_context(runtime, events, run, contract_digest):
    return {
        "approved_product_milestones": list(
            approved_milestones(runtime, events, run, contract_digest)
        ),
        "revision_method": "Preserve the exact approved plan, prior checks, wait and return. Before the candidate wait "
        "you may add a separately bound check = await run.tool('software.review-milestone', step='unique-id', "
        "inputs=[generation, 'approved milestone ID'], output='generation'). Use the actual generation variable. "
        "The WRC schedules a new independent Reader on that milestone's integrated target. Keep roles empty. "
        "Changes to objectives, interfaces, authority or delivered outputs require the original request owner.",
    }


def admit(runtime, events, source, program, request, parent, feedback, draft):
    run = source.payload["workflow_run_id"]
    contract = source.payload["run_contract_digest"]
    current = active_revision(
        runtime.state_dir, events, run, root_control(program), contract
    )
    if parent != current["ir"]["compiled_sha256"]:
        raise RunProgramError("Program revision parent is stale")
    if (
        not isinstance(draft, dict)
        or set(draft) != {"source", "roles", "impact"}
        or not isinstance(draft["source"], str)
    ):
        raise RunProgramError("Software revision requires source, roles and impact")
    stamp = digest(draft)

    def decide(reason):
        return _decision(runtime, source, request, parent, feedback, reason, stamp)

    if draft["impact"] != "within_contract" or draft["roles"] != {}:
        return decide("Changes to product scope or registered seats require the owner")
    if draft["source"] == current["source"]:
        return {"status": "unchanged", "parent": parent}
    if any(
        e.type
        in {"candidate.ready", "workflow.program.candidate.bound", "run.goal.completed"}
        and e.origin == "kernel"
        and e.payload.get("workflow_run_id") == run
        for e in events
    ):
        return decide(
            "The candidate is already frozen; altering its review requires the owner"
        )
    try:
        ir = compile_software_program(draft["source"], supplemental=True)
    except (ValueError, TypeError) as exc:
        return decide(str(exc))
    before = current["ir"]["instructions"]
    after = ir["instructions"]
    original = {row["step"] for row in before[:-1]}
    extra = [row for row in after[:-1] if row["step"] not in original]
    if [
        row for row in after if row.get("step") in original or row["kind"] == "return"
    ] != before or not extra:
        return decide(
            "Software revisions must add a future independent check and preserve all existing bindings"
        )
    names = approved_milestones(runtime, events, run, contract)
    if any(row["inputs"]["list"][1]["literal"] not in names for row in extra):
        return decide(
            "A supplemental review requires a named milestone in the admitted Plan"
        )
    successor = ir["compiled_sha256"]
    versions = {
        **current["check_versions"],
        **{row["step"]: successor for row in extra},
    }
    child = {**current, "ir": ir, "source": draft["source"], "check_versions": versions}
    inherited = {
        e.id: e.payload["handoff_ref"]["ref"]
        for e in events
        if e.type == "workflow.program.milestones.updated"
        and e.origin == "kernel"
        and e.actor == "wrc"
        and e.payload.get("workflow_run_id") == run
    }
    return persist_revision(
        runtime,
        source,
        contract,
        parent,
        successor,
        feedback,
        stamp,
        child,
        [row["step"] for row in extra],
        inherited,
    )
