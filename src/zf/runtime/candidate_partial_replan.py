"""Trace a scoped correction back to the native freeze it was planned against."""
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from zf.core.events.model import ZfEvent
from zf.runtime.call_result_envelope import canonical_json_sha256
from zf.runtime.candidate_continuation import _json
from zf.runtime.goal_retained_task_settlement import _task_map, _task_rows
from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
from zf.runtime.task_pipeline_contexts import workflow_version
from zf.runtime.task_map_successor import successor_base_errors, task_map_supersedes_task_ids


@dataclass(frozen=True)
class PartialReplan:
    parent: ZfEvent
    history: list[ZfEvent]
    writers: dict[str, dict]
    admission: ZfEvent
    retired: frozenset[str]


def _plan(state: Path, binding: dict) -> tuple[dict, dict]:
    package = hydrate_plan_artifact_package(state, {
        "ref": binding["plan_artifact_package_ref"], "sha256": binding["plan_artifact_package_digest"]})
    if (any(package[k] != binding[k] for k in ("workflow_run_id", "task_map_generation"))
            or sum(p["logical_name"] == "task_map" for p in
                   [*package["produced"], *package["inherited"]]) != 1):
        raise ValueError("partial replan requires an unambiguous Plan package")
    port, body = _task_map(state, package)
    # The human-readable fanout file and the archived port can differ in formatting.
    if (port["ref"], port["sha256"]) != (binding["task_map_ref"], binding["task_map_digest"]):
        admitted = _json(state, {"ref": binding["task_map_ref"], "sha256": binding["task_map_digest"]})
        if canonical_json_sha256(body) != canonical_json_sha256(admitted):
            raise ValueError("partial replan Task Map differs from its admitted content")
    return package, _task_rows(body)


def _same_obligations(state: Path, previous: dict, current: dict, changed: set[str],
                      *, rename: dict[str, str] | None = None) -> bool:
    """A new execution brief can describe the fix. Retained requirements and checks must match."""
    def ports(package):
        return {p["logical_name"]: p for p in [*package["produced"], *package["inherited"]]}

    old, new = ports(previous), ports(current)
    if (not previous.get("run_contract_digest")
            or previous["run_contract_digest"] != current.get("run_contract_digest")
            or not old.get("requirement_spec", {}).get("sha256")
            or old["requirement_spec"]["sha256"] != new.get("requirement_spec", {}).get("sha256")):
        return False
    for name, field in (("acceptance_matrix", "acceptance"), ("test_matrix", "commands")):
        if not old.get(name) or not new.get(name):
            return False
        if old[name]["sha256"] == new[name]["sha256"] and not rename:
            continue
        retained = []
        for index, port in enumerate((old[name], new[name])):
            body = _json(state, port)
            rows = body.get(field)
            if not isinstance(rows, list) or any(not isinstance(r, dict) or not r.get("task_id") for r in rows):
                return False
            if rename:
                # The replacement must keep even its own checks. Only the owner ID moves.
                if index == 0:
                    rows = [dict(r, task_id=rename.get(r["task_id"], r["task_id"])) for r in rows]
            else:
                rows = [r for r in rows if r["task_id"] not in changed]
            retained.append({**body, field: rows})
        if retained[0] != retained[1]:
            return False
    return True


def _direct_replacement(state: Path, old: dict, candidate: dict, admission: ZfEvent,
                        prior_plan: tuple[dict, dict], plan: tuple[dict, dict], retained_id: str) -> bool:
    """Replay one native completed-Task edge after the caller verified its full lineage."""
    from zf.runtime.candidate_retained_tasks import _rebind_dependencies
    from zf.runtime.canonical_gap_rows import canonical_gap_rows, replacement_row
    from zf.runtime.module_gap_replacement import bind_replacement_group

    previous, prior = prior_plan
    current, rows = plan
    replacements = candidate["completed_task_replacements"]
    changed = set(admission.payload["task_ids"])
    # Each removed root stores its whole lineage. Extend precisely the chains
    # whose former leaf was replaced, retaining every other link verbatim.
    inherited = old.get("completed_task_replacements", {})
    removed = set(prior) - set(rows)
    if (len(removed) != 1 or len(changed) != 1 or not isinstance(replacements, dict)
            or not all(isinstance(old.get(k), list) for k in (
                "task_ids", "superseded_task_ids", "task_supersession_event_ids"))):
        return False
    parent, = removed
    child, = changed
    links = replacements.get(parent)
    base = old["candidate_head_commit"]
    if (not isinstance(links, list) or len(links) != 1 or not isinstance(links[0], dict)
            or parent in inherited or parent == retained_id or child in old["task_ids"]
            or links[0].get("edges") != {parent: [child]}
            or links[0].get("generation_event_id") != admission.id
            or links[0].get("package_digest") != candidate["plan_artifact_package_digest"]
            or set(links[0].get("verification_event_ids", {})) != {child}
            or not links[0]["verification_event_ids"][child]
            or set(rows) != (set(prior) - {parent}) | {child}
            or candidate.get("completed_task_ids") != sorted(rows)
            or candidate.get("task_ids") != sorted([*old["task_ids"], child])
            or candidate.get("superseded_task_ids") != sorted([*old["superseded_task_ids"], parent])
            or candidate.get("task_supersession_event_ids") != [*old["task_supersession_event_ids"], admission.id]):
        return False
    expected_links = {parent: links}
    for key, chain in inherited.items():
        if not chain:
            return False
        expected_links[key] = chain + links if parent in chain[-1]["verification_event_ids"] else chain
    if replacements != expected_links:
        return False
    old_port, before = _task_map(state, previous)
    port, after = _task_map(state, current)
    amend = after.get("amend") or {}
    if ((port["ref"], port["sha256"]) != (candidate["task_map_ref"], candidate["task_map_digest"])
            or amend.get("kind") not in {"goal_gap", "module_parity_gap"}
            or amend.get("supersedes_task_map_ref") != old_port["ref"]
            or amend.get("superseded_task_ids") != [parent] or amend.get("gap_task_ids") != [child]
            or any(before.get(k) != after.get(k) for k in ("shared_conventions", "owner_decision_items"))
            or task_map_supersedes_task_ids(rows[child]) != [parent]):
        return False
    copied = canonical_gap_rows(before, [replacement_row(prior[parent], child, base)], target_commit=base)
    expected, = bind_replacement_group(copied, envelope_supersedes=[parent], successor_base_commit=base)
    return (rows[child] == expected
            and all(_rebind_dependencies(prior[k], rows, replacements) == rows[k] for k in prior if k != parent)
            and _same_obligations(state, previous, current, changed, rename={parent: child}))


def frozen_partial_replan(state: Path, events: list[ZfEvent], candidate: dict,
                          retained_id: str) -> PartialReplan | None:
    """Accept one scoped revision or a proved direct replacement of a completed Task."""
    base = candidate.get("candidate_base_commit")
    run = candidate.get("workflow_run_id")
    schema = "candidate-freeze-receipt.v1"
    if (not base or not run or candidate.get("schema_version") != schema
            or candidate.get("candidate_continuation_ref")
            or not candidate.get("plan_artifact_package_ref")):
        return None
    scoped = [e for e in events if e.origin == "kernel" and e.payload.get("workflow_run_id") == run
              and (e.type == "task.pipeline.generation.admitted"
                   or (e.type == "candidate.ready" and e.payload.get("schema_version") == schema
                       and e.payload.get("freeze_receipt_ref")))]
    if len(scoped) < 2:
        return None
    parent, admission = scoped[-2:]
    old, new = parent.payload, admission.payload
    if (parent.type != "candidate.ready" or admission.type != "task.pipeline.generation.admitted"
            or old.get("candidate_head_commit") != base or old.get("status") != "frozen"
            or old.get("candidate_continuation_ref")
            or old.get("generation_id") == new.get("generation_id")
            or old.get("task_map_generation") == new.get("task_map_generation")
            or new.get("dispatch_base_commit") != base
            or any(not new.get(k) or new[k] != candidate.get(k) for k in (
                "generation_id", "task_map_generation", "task_map_ref", "task_map_digest",
                "plan_artifact_package_ref", "plan_artifact_package_digest"))
            or any(old.get(k) != candidate.get(k) for k in ("candidate_branch", "candidate_ref"))):
        return None
    descriptor = old["freeze_receipt_ref"]
    receipt = _json(state, descriptor)
    if (old.get("freeze_receipt_digest") != descriptor.get("sha256")
            or any(receipt.get(k) != old.get(k) or not receipt.get(k) for k in (
                "workflow_run_id", "schema_version", "status", "generation_id",
                "plan_artifact_package_ref", "plan_artifact_package_digest", "task_map_generation",
                "task_map_ref", "task_map_digest", "candidate_head_commit", "completed_task_ids"))
            or any(old.get(k) != v for k, v in receipt.items())):
        return None
    changed = set(new.get("task_ids", []))
    completed = set(old["completed_task_ids"])
    if (not changed or len(changed) != len(new["task_ids"])
            or retained_id not in completed - changed
            or new.get("task_dispatch_base_commits") != dict.fromkeys(changed, base)):
        return None
    package, rows = _plan(state, candidate)
    if (package.get("supersedes_package_ref") != old["plan_artifact_package_ref"]
            or package.get("supersedes_package_digest") != old["plan_artifact_package_digest"]):
        return None
    prior_package, prior = _plan(state, old)
    if (set(prior) != completed or not changed.issubset(rows)
            or any(rows[k].get("base_commit") != base or successor_base_errors(rows[k], task_id=k)
                   for k in changed)):
        return None
    if old.get("completed_task_replacements", {}) != candidate.get("completed_task_replacements", {}):
        if not _direct_replacement(state, old, candidate, admission, (prior_package, prior),
                                   (package, rows), retained_id):
            return None
    elif (set(rows) != completed or not changed < completed
            or any(old.get(k) != candidate.get(k) for k in (
                "completed_task_ids", "task_ids", "superseded_task_ids", "task_supersession_event_ids"))
            or not _same_obligations(state, prior_package, package, changed)
            or any(prior[k] != rows[k] for k in completed - changed)
            or any(task_map_supersedes_task_ids(rows[k]) != task_map_supersedes_task_ids(prior[k])
                   for k in changed)):
        return None
    return PartialReplan(parent, events[:events.index(parent)], {k: rows[k] for k in sorted(changed)},
                         admission, frozenset(completed - set(rows)))


def check_refresh_chain(root: Path, base: str, head: str, patches: list[tuple[dict, list[str]]],
                        snapshot: dict) -> None:
    """Prove each parallel Task patch landed intact, in order, with no additional changes."""
    from subprocess import TimeoutExpired
    from zf.runtime.candidate_gap_replay import require_candidate_probes
    from zf.runtime.workflow_git_readiness import git_read

    require_candidate_probes(snapshot)

    def checked(*args: str) -> str:
        try:
            result = git_read(root, *args)
        except (OSError, TimeoutExpired) as exc:
            raise ValueError("cannot inspect partial replan history") from exc
        if result.returncode:
            raise ValueError("partial replan patch is outside its declared scope or ancestry")
        return result.stdout

    def delta(start: str, end: str) -> str:
        # Compare path, old/new blob and mode, so a parallel cherry-pick can only
        # contribute what the independent Task verifier actually inspected.
        return checked("diff", "--raw", "--no-abbrev", "--no-renames", "-z", start, end, "--")

    tip = base
    for patch, scope in patches:
        source, landed = patch["task_commit"], patch["new_candidate_head"]
        if (not scope or any(not p or p.startswith(":") for p in scope)
                or patch["integration_base_head"] != tip or landed == tip):
            raise ValueError("partial replan integration sequence is incomplete")
        checked("merge-base", "--is-ancestor", base, source)
        checked("merge-base", "--is-ancestor", tip, landed)
        checked("diff", "--quiet", "--no-renames", tip, landed, "--",
                *[":(exclude,glob)" + p for p in scope])
        expected = delta(base, source)
        if not expected or expected != delta(tip, landed):
            raise ValueError("integrated partial replan differs from its verified Task")
        tip = landed
    if not patches or tip != head:
        raise ValueError("partial replan does not account for the frozen target")


def replan_history(state: Path, revision: PartialReplan | None, retained_id: str) -> Iterator[PartialReplan]:
    """Use generation IDs for cycle detection. A task may write again with a new receipt."""
    seen = set()
    seen_admissions = set()
    writers = set()
    newer_history = []
    while revision:
        admission = revision.admission.payload
        version = workflow_version(admission)
        seen.add(version)
        seen_admissions.add(admission["generation_id"])
        # The first freeze can predate partial rework and have no admission
        # inside this walk. Check that boundary before exposing the revision.
        parent = revision.parent.payload
        if workflow_version(parent) in seen or parent["generation_id"] in seen_admissions:
            raise ValueError("partial replan revisits an admitted generation")
        for key in writers.intersection(revision.writers):
            if not any(e.type == "task.done" and e.task_id == key and e.origin == "kernel"
                       and e.payload.get("workflow_run_id") == version[0]
                       and e.payload.get("task_map_generation") == version[1]
                       and e.payload.get("integration_receipt_ref") for e in newer_history):
                raise ValueError("earlier writer lacks its own integration receipt")
        writers.update(revision.writers)
        newer_history = revision.history
        yield revision
        revision = frozen_partial_replan(state, revision.history, revision.parent.payload, retained_id)


def partial_reverification(runtime, rebuilder, events: list[ZfEvent], candidate: dict, commits: dict,
                           task, snapshot: dict, descriptor: dict, receipt: dict, paths: list[str],
                           revision: PartialReplan) -> dict | None:
    """Keep old verification historical and prove every edit up to the new target."""
    from subprocess import TimeoutExpired
    from zf.runtime.candidate_gap_replay import gap_reverification
    from zf.runtime.workflow_git_readiness import git_read

    if any(not p or p.startswith(":") for p in paths):
        return None
    root = Path(rebuilder.project_root)
    steps = []
    replaced = set()
    for hop in replan_history(Path(runtime.state_dir), revision, task.id):
        previous = hop.parent.payload
        if previous.get("task_integration_receipt_refs", []).count(descriptor) != 1:
            return None
        proof = _verified_revision(runtime, rebuilder, events, candidate, commits, snapshot, hop, replaced)
        if not proof:
            return None
        replaced.update(hop.writers)
        replaced.update(hop.retired)
        steps.append(proof)
        events, candidate = hop.history, previous

    base = candidate["candidate_head_commit"]
    try:
        diff = git_read(root, "diff", "--quiet", receipt["new_candidate_head"], base, "--", *paths)
    except (TimeoutExpired, OSError) as exc:
        raise ValueError("cannot inspect retained Task inputs before partial replan") from exc
    if diff.returncode:
        if diff.returncode != 1:
            raise ValueError("cannot compare retained Task inputs before partial replan")
        prior = gap_reverification(runtime, rebuilder, events, candidate, commits, task, snapshot, receipt, paths,
                                   replaced=replaced)
        if not prior:
            return None
        steps[-1]["prior_reverification"] = prior
    # Preserve the immediate parent field and store older revisions in ledger
    # order without recursive JSON nesting or a fixed replay depth.
    if len(steps) > 1:
        steps[0]["prior_reverification"] = steps[1]
    if len(steps) > 2:
        steps[0]["earlier_revisions"] = steps[2:]
    return steps[0]


def _verified_revision(runtime, rebuilder, events: list[ZfEvent], candidate: dict, commits: dict,
                       snapshot: dict, revision: PartialReplan, replaced: set[str]) -> dict | None:
    """Check one generation against only the evidence available at its own freeze."""
    from zf.runtime.candidate_gap_replay import verified_patch

    root = Path(rebuilder.project_root)
    base = revision.parent.payload["candidate_head_commit"]
    target = candidate["candidate_head_commit"]
    proof = {"task_map_generation": candidate["task_map_generation"], "target_commit": target,
             "prior_candidate_event_id": revision.parent.id,
             "prior_target_commit": base, "generation_admitted_event_id": revision.admission.id}
    positions = {e.id: i for i, e in enumerate(events)}
    integrated = []
    for task_id, row in revision.writers.items():
        options = {"historical": True} if task_id in replaced else {}
        result = verified_patch(runtime, rebuilder, events, candidate, commits, row, **options)
        if not result:
            return None
        patch, evidence = result
        for parent in revision.retired:
            link, = candidate["completed_task_replacements"][parent]
            if link["verification_event_ids"].get(task_id) != evidence["verification_event_id"]:
                return None
        refs = [e for e in events if e.type == "integration.queue.integrated" and e.origin == "kernel"
                and e.task_id == task_id and e.payload.get("workflow_run_id") == candidate["workflow_run_id"]
                and e.payload.get("task_map_generation") == candidate["task_map_generation"]
                and e.payload.get("receipt_ref") == evidence["integration_receipt_ref"]]
        if (len(refs) != 1 or not (positions[revision.admission.id] < positions[evidence["verification_event_id"]]
                < positions[refs[0].id] < positions[evidence["completion_event_id"]])):
            return None
        integrated.append((positions[refs[0].id], patch, row["allowed_paths"],
                           {"task_id": task_id, "integration_event_id": refs[0].id, **evidence}))
    integrated.sort(key=lambda record: record[0])
    check_refresh_chain(root, base, target, [(p, scope) for _, p, scope, _ in integrated], snapshot)
    proof["revision_patches"] = [evidence for _, _, _, evidence in integrated]
    return proof
