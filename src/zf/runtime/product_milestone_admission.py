"""Join a signed software program's stage obligations to the native formal Plan ports."""

from collections.abc import Mapping
from itertools import combinations

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.runtime.artifact_context_events import artifact_context_events
from zf.runtime.candidate_reader_assignments import configured_candidate_reader_seats
from zf.runtime.product_milestones import milestones
from zf.runtime.product_milestone_assertions import journey_evidence_errors
from zf.runtime.task_map_evidence import dependency_closure
from zf.runtime.verification_commands import acceptance_required_for_stage, task_map_verification_commands
from zf.runtime.workflow_program_run_binding import admitted_program_sources


def approved_policy(state, run, *, events=None):
    """Only an admitted invocation may supply owner policy or active program steps."""
    if not run:
        return {}
    if events is None:
        events = artifact_context_events(EventLog(state / "events.jsonl"))
    records = [ZfEvent.from_dict(e) if isinstance(e, Mapping) else e for e in events]
    root = admitted_program_sources(records).get(run)
    if not root or not root.payload.get("software_program_ref"):
        return {}
    from zf.runtime.software_program_wait import approved_software_program
    from zf.runtime.software_program_revisions import root_control
    from zf.runtime.workflow_program_revisions import active_revision

    program = approved_software_program(state, root)
    policy = dict(program.get("product_milestone_policy") or {})
    control = active_revision(state, records, run, root_control(program), root.payload["run_contract_digest"])
    names = list(policy.get("required_milestones", []))
    for step in control["ir"]["instructions"]:
        if step.get("capability") == "software.review-milestone":
            name = step["inputs"]["list"][1]["literal"]
            if name not in names:
                names.append(name)
    if names or policy:
        return {**policy, "required_milestones": names,
                "independent_milestones": list(policy.get("required_milestones", [])) if policy.get("independent") else [],
                "program_ref": root.payload["software_program_ref"], "run_contract_digest": root.payload["run_contract_digest"]}
    return {}


def requires_milestones(policy):
    return bool(policy.get("required_milestones") or policy.get("minimum_milestones"))


def validate_milestone_plan(policy, spec, task_map, metadata):
    if not requires_milestones(policy):
        return
    required = policy.get("required_milestones") or []
    if not spec:
        raise ValueError(f"plan_ports.product_acceptance_spec is required by the approved milestone policy {required}")
    rows = milestones(spec)
    minimum = policy.get("minimum_milestones", 0)
    if len(rows) < minimum:
        raise ValueError(f"product_acceptance_spec.product_milestones requires at least {minimum}, found {len(rows)}")
    if minimum:
        required = sorted(set(required) | rows.keys())
    missing = sorted(set(required) - rows.keys())
    if missing:
        raise ValueError(f"product_acceptance_spec.product_milestones missing approved IDs: {missing}")
    tasks = {t.get("task_id") or t.get("id"): t for t in task_map.get("tasks", []) if isinstance(t, Mapping)}
    dependencies = {name: set(t.get("blocked_by") or []) for name, t in tasks.items()}
    seats = set(configured_candidate_reader_seats(metadata))
    assigned = spec.get("candidate_reader_assignments", [])
    issues = journey_evidence_errors(spec, required, rows, tasks, seats)
    for name in required:
        row = rows[name]
        readers = [r for r in assigned if set(r.get("journey_ids", [])) & set(row["journey_ids"])]
        for journey in row["journey_ids"]:
            if not any(journey in r["journey_ids"] and r["role_instance"] in seats for r in readers):
                issues.append(f"{name}.journey_ids[{journey}] needs a registered independent Reader")
        for task_id in row["task_ids"]:
            task = tasks.get(task_id)
            if task is None:
                issues.append(f"{name}.task_ids[{task_id}] is absent from the formal task_map")
                continue
            commands = {c["id"]: set(c["acceptance_ids"]) for c in task_map_verification_commands(task)
                        if c.get("rolling_smoke") is True and c["deterministic"] and c["reusable"]
                        and c["tier"] in {"static", "runtime"} and c.get("producer_task_id", task_id) == task_id}
            owners = {a["acceptance_id"] for r in readers for a in r["acceptance"] if a["task_id"] == task_id}
            criteria = task.get("acceptance_criteria") or task.get("acceptance") or []
            if not criteria:
                issues.append(f"{name}.{task_id}.acceptance_criteria requires structured stage criteria")
            for ac in criteria:
                if not isinstance(ac, Mapping):
                    issues.append(f"{name}.{task_id}.acceptance_criteria requires structured IDs")
                    continue
                if not ac.get("mandatory", True) or not acceptance_required_for_stage(ac, verification_owner="task_verify"):
                    continue
                ac_id = ac.get("id") or ac.get("acceptance_id")
                refs = ac.get("verification_command_ids") or []
                if ac_id not in owners:
                    issues.append(f"{name}.{task_id}.{ac_id} needs a Reader assigned to this journey")
                if not any(ac_id in commands.get(ref, ()) for ref in refs):
                    issues.append(f"{name}.{task_id}.{ac_id} lacks a task-local rolling_smoke command "
                                  f"with reciprocal acceptance_ids (declared={refs}, rolling={sorted(commands)})")
    for left, right in combinations(policy.get("independent_milestones", []), 2):
        a, b = set(rows[left]["task_ids"]), set(rows[right]["task_ids"])
        if (a & b or any(dependency_closure(t, dependencies) & b for t in a)
                or any(dependency_closure(t, dependencies) & a for t in b)):
            issues.append(f"product_milestones[{left},{right}] require distinct tasks without cross-slice dependencies")
    if issues:
        raise ValueError(" | ".join(issues))
