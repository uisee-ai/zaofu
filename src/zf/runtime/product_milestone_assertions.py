"""Resolve signed product-journey assertions against Task Map acceptance and Reader ownership."""

from collections.abc import Mapping

from zf.runtime.verification_commands import acceptance_required_for_stage


def assertion_bindings(assertion, eligible_tasks, criteria):
    """An identical assertion ID resolves implicitly only within one eligible task."""
    if "acceptance_refs" not in assertion:
        matches = {key for key in criteria if key[0] in eligible_tasks and key[1] == assertion["assertion_id"]}
        if len(matches) == 1:
            return matches
        raise ValueError("use a unique Task Map acceptance ID as assertion_id or supply "
                         "acceptance_refs as [{task_id, acceptance_id}]")
    refs = assertion["acceptance_refs"]
    if not isinstance(refs, list) or not refs:
        raise ValueError("acceptance_refs must be a nonempty list of {task_id, acceptance_id}")
    bindings = set()
    for ref in refs:
        if (not isinstance(ref, Mapping) or set(ref) != {"task_id", "acceptance_id"}
                or not all(isinstance(value, str) and value.strip() for value in ref.values())):
            raise ValueError("each acceptance_refs entry requires task_id and acceptance_id")
        key = (ref["task_id"], ref["acceptance_id"])
        if key not in criteria or key in bindings:
            raise ValueError(f"unknown or duplicate Task Map acceptance reference {key}")
        bindings.add(key)
    return bindings


def journey_evidence_errors(spec, required, rows, tasks, seats):
    criteria = {(task_id, ac.get("id") or ac.get("acceptance_id")): ac for task_id, task in tasks.items()
                for ac in task.get("acceptance_criteria") or task.get("acceptance") or [] if isinstance(ac, Mapping)}
    milestone_tasks = {journey: set(rows[name]["task_ids"]) for name in required for journey in rows[name]["journey_ids"]}
    covered = set()
    stage_journeys = set()
    errors = []
    for journey in spec["user_journeys"]:
        journey_id = journey["journey_id"]
        final_only = journey.get("verification_owner") == "candidate_verify"
        if journey_id not in milestone_tasks and not final_only:
            continue
        eligible = set(tasks) if final_only else milestone_tasks[journey_id]
        reader_acceptance = [
            {(ref["task_id"], ref["acceptance_id"]) for ref in row["acceptance"]}
            for row in spec.get("candidate_reader_assignments", [])
            if row["role_instance"] in seats and journey_id in row["journey_ids"]
        ]
        for assertion in journey["assertions"]:
            if not isinstance(assertion, Mapping):
                raise ValueError(f"user_journeys[{journey_id}] requires structured assertions")
            if not assertion.get("mandatory", True):
                continue
            field = f"user_journeys[{journey_id}].assertions[{assertion['assertion_id']}]"
            try:
                bindings = assertion_bindings(assertion, eligible, criteria)
            except ValueError as exc:
                errors.append(f"{field}: {exc}")
                continue
            for key in sorted(bindings):
                ac = criteria[key]
                if (not final_only and (key[0] not in eligible or not ac.get("mandatory", True)
                        or not acceptance_required_for_stage(ac, verification_owner="task_verify"))):
                    errors.append(f"{field}: {key} is outside the milestone's mandatory stage evidence. "
                                  "Keep assembled checks as a mandatory journey with verification_owner=candidate_verify "
                                  "outside product_milestones and assigned to a final Candidate Reader.")
                    continue
                if final_only and (not ac.get("mandatory", True) or ac.get("verification_owner") == "human"):
                    errors.append(f"{field}: final Candidate assertions require mandatory, agent-verifiable acceptance {key}")
                    continue
                if not reader_acceptance or any(key not in owned for owned in reader_acceptance):
                    errors.append(f"{field}: assign Task Map acceptance {key} to each Reader of this journey")
                    continue
                if not final_only:
                    covered.add(key)
                    stage_journeys.add(journey_id)
    for name in required:
        if not stage_journeys.intersection(rows[name]["journey_ids"]):
            errors.append(f"product_milestones[{name}] needs at least one mandatory, stage-owned observable assertion")
    required_tasks = set().union(*milestone_tasks.values())
    for key, ac in criteria.items():
        if (key[0] in required_tasks and ac.get("mandatory", True)
                and acceptance_required_for_stage(ac, verification_owner="task_verify") and key not in covered):
            errors.append(f"{key[0]}.{key[1]} needs a mandatory stage assertion referencing this Task Map acceptance")
    return errors
