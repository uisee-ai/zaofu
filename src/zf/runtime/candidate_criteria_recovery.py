"""Recover lost plan statements for fresh candidate verification only."""

from pathlib import Path
from typing import Any, Mapping

from zf.runtime.candidate_reader_assignments import validate_plan_assignment_coverage
from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
from zf.runtime.plan_output_lineage import package_task_map
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_contract_snapshot import criterion_text, normalize_acceptance_criteria


def _has_generated_exit_check(snapshot: dict) -> bool:
    rows = snapshot.get("acceptance_criteria") or []
    if len(rows) != 1 or criterion_text(rows[0]) != "exit_code=0":
        return False
    fallback, = normalize_acceptance_criteria(
        ["exit_code=0"], task_id=snapshot["task_id"], contract_revision=snapshot["contract_revision"],
    )
    return rows[0]["acceptance_id"] == fallback["acceptance_id"]


def _frozen_map(state: Path, freeze: Mapping[str, Any]) -> dict:
    package = hydrate_plan_artifact_package(state, {
        "ref": freeze["plan_artifact_package_ref"], "sha256": freeze["plan_artifact_package_digest"],
    }, validate_ports=False)
    if any(package.get(k) != freeze.get(k) for k in ("workflow_run_id", "task_map_generation")):
        raise ValueError("Candidate recovery cannot mix plan generations")
    frozen_map = hydrate_sidecar_ref(state, {
        "ref": freeze["task_map_ref"], "sha256": freeze["task_map_digest"],
    }).payload
    # The original writer map and the approved JSON port can differ in encoding.
    if frozen_map != package_task_map(state, package):
        raise ValueError("Candidate recovery needs the exact Task Map from the frozen package")
    return frozen_map


def _dropped_plan_statement(row: dict) -> bool:
    """Only recover the single statement aliases omitted by historical writers."""
    aliases = {"criteria", "summary"}.intersection(row)
    if len(aliases) != 1 or not criterion_text(row):
        return False
    return not criterion_text({k: v for k, v in row.items() if k not in aliases})


def _anchor_inputs(freeze, tasks):
    """Keep a read-only anchor's own checks without granting it completion credit."""
    from zf.runtime.verification_commands import task_map_verification_commands

    links = freeze.get("completed_task_replacements") or {}
    result = []
    for key in sorted(links.keys() & tasks.keys()):
        row = tasks[key]
        child = row.get("blocked_by") or []
        if (len(links[key]) != 1 or row.get("write_free") is not True or row.get("allowed_paths") != []
                or len(child) != 1 or links[key][0]["edges"].get(key) != child
                or not links[key][0]["verification_event_ids"].get(child[0])
                or child[0] not in freeze["completed_task_ids"] or key not in freeze["superseded_task_ids"]):
            raise ValueError("Candidate dependency anchor lacks a verified successor: " + key)
        criteria = normalize_acceptance_criteria(
            row.get("acceptance_criteria") or [], task_id=key, contract_revision=freeze["task_map_digest"],
        )
        commands = [{**item, "command_id": item["id"]} for item in task_map_verification_commands(row)]
        bindings = {item["command_id"]: item["acceptance_ids"] for item in commands if item["owner"] != "human"}
        if not criteria or any(not ac["verification_command_ids"] or any(
                ac["acceptance_id"] not in bindings.get(ref, []) for ref in ac["verification_command_ids"]
        ) for ac in criteria):
            raise ValueError("Candidate dependency anchor requires bound verification commands: " + key)
        result.append({"task_id": key, "acceptance_criteria": criteria, "verification_commands": commands})
    return result


def recover_candidate_criteria(
    state: Path, freeze: Mapping[str, Any], spec: dict, snapshots: list[dict],
    *, retained_plans: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[dict]:
    """Derive new AC obligations without changing task receipts or inheriting verdicts."""
    replacements = freeze.get("completed_task_replacements")
    if (not spec and not replacements) or not freeze.get("task_map_ref") or not freeze.get("task_map_digest"):
        return snapshots
    assigned = {
        (ac["task_id"], ac["acceptance_id"])
        for reader in spec.get("candidate_reader_assignments", []) for ac in reader["acceptance"]
    }
    affected = {
        s["task_id"] for s in snapshots if spec and _has_generated_exit_check(s)
        and (s["task_id"], s["acceptance_criteria"][0]["acceptance_id"]) not in assigned
    }
    if not affected and not replacements:
        return snapshots

    task_map = _frozen_map(state, freeze)
    rows = task_map.get("tasks") or []
    tasks = {t.get("task_id") or t.get("id"): t for t in rows}
    if len(tasks) != len(rows) or not affected.issubset(tasks):
        raise ValueError("Ambiguous Task Map identity during candidate recovery")
    anchors = _anchor_inputs(freeze, tasks)
    if not affected and not anchors:
        return snapshots
    if spec:
        validate_plan_assignment_coverage(spec, task_map)
    result = []
    for snapshot in snapshots:
        task_id = snapshot["task_id"]
        if task_id not in affected:
            result.append(snapshot)
            continue
        binding = freeze
        if snapshot.get("task_map_generation") != freeze.get("task_map_generation"):
            binding = (retained_plans or {}).get(task_id, {})
        identity = ("task_map_generation", "plan_artifact_package_ref", "plan_artifact_package_digest")
        if (snapshot.get("workflow_run_id") != freeze.get("workflow_run_id")
                or any(not binding.get(k) or snapshot.get(k) != binding[k] for k in identity)):
            raise ValueError("Candidate recovery cannot mix task and plan identities")
        raw = tasks[task_id].get("acceptance_criteria")
        if not raw or not all(_dropped_plan_statement(row) for row in raw):
            raise ValueError("Candidate recovery requires a single original criteria or bound summary field")
        restored = normalize_acceptance_criteria(
            raw, task_id=task_id, contract_revision=snapshot["contract_revision"],
        )
        commands = {c["command_id"]: c["acceptance_ids"] for c in snapshot["verification_commands"]}
        for ac in restored:
            refs = ac["verification_command_ids"]
            if not refs or any(ac["acceptance_id"] not in commands.get(key, []) for key in refs):
                raise ValueError("Candidate recovery requires matching frozen command bindings")
        result.append({**snapshot, "acceptance_criteria": restored})
    return result + anchors
