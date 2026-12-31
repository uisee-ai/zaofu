"""Admit only a proved direct gap patch for fresh, exact-target Candidate verification."""

from __future__ import annotations

from pathlib import Path
from subprocess import TimeoutExpired
from typing import Any

from zf.runtime.gap_plan_baseline import require_unchanged_gap_inputs
from zf.runtime.goal_retained_task_settlement import _task_map, _task_rows
from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
from zf.runtime.task_map_successor import task_map_successor_base_commit, task_map_supersedes_task_ids
from zf.runtime.workflow_git_readiness import git_read


def replayed_successor(state: Path, events: list, candidate: dict, task: Any) -> dict | None:
    """Restrict replay to a direct one-to-one replacement of an unfinished predecessor."""
    prior = task.contract.evidence_contract.get("source_refs", {})
    if (candidate.get("schema_version") != "candidate-freeze-receipt.v1"
            or candidate.get("candidate_continuation_ref") or candidate.get("completed_task_replacements")
            or not candidate.get("plan_artifact_package_ref") or not prior.get("plan_artifact_package_ref")
            or len(candidate.get("superseded_task_ids", [])) != 1):
        return None
    run = candidate["workflow_run_id"]

    def package(binding):
        body = hydrate_plan_artifact_package(state, {"ref": binding["plan_artifact_package_ref"],
                                                     "sha256": binding["plan_artifact_package_digest"]})
        if (body["workflow_run_id"] != run or body["task_map_generation"] != binding["task_map_generation"]
                or sum(p.get("logical_name") == "task_map" for p in
                       [*body["produced"], *body["inherited"]]) != 1):
            raise ValueError("retained Task gap package is ambiguous")
        return body

    old, new = package(prior), package(candidate)
    old_port, before = _task_map(state, old)
    port, after = _task_map(state, new)
    amend = after.get("amend") or {}
    removed, = candidate["superseded_task_ids"]
    successors = amend.get("gap_task_ids")
    if (new.get("supersedes_package_ref") != prior["plan_artifact_package_ref"]
            or new.get("supersedes_package_digest") != prior["plan_artifact_package_digest"]
            or (port["ref"], port["sha256"]) != (candidate["task_map_ref"], candidate["task_map_digest"])
            or amend.get("kind") not in {"goal_gap", "module_parity_gap"}
            or amend.get("supersedes_task_map_ref") != old_port["ref"]
            or amend.get("superseded_task_ids") != [removed]
            or not isinstance(successors, list) or len(successors) != 1):
        return None
    successor, = successors
    original, rows = _task_rows(before), _task_rows(after)
    if (successor not in candidate["completed_task_ids"] or successor in original or removed not in original
            or set(rows) != (set(original) - {removed}) | {successor}
            or task_map_supersedes_task_ids(rows[successor]) != [removed]):
        return None
    if not any(e.type == "task.superseded" and e.origin == "kernel" and e.task_id == removed
               and e.id in candidate.get("task_supersession_event_ids", [])
               and e.payload.get("workflow_run_id") == run and e.payload.get("status") == "cancelled"
               and e.payload.get("source") == "writer_task_map_adoption"
               and e.payload.get("superseded_by_task_map_ref") == port["ref"]
               and e.payload.get("superseded_task_ids") == [removed] for e in events):
        return None
    require_unchanged_gap_inputs(state, old, [new], {task.id})
    previous, current = original[task.id], rows[task.id]
    if previous.get("blocked_by") != current.get("blocked_by"):
        # Old tasks can legitimately predate an automatically raised wave. A changed
        # dependency, however, must have been adopted before the task's own Verify.
        cutoff = next((i for i, e in enumerate(events) if e.type == "task.pipeline.verify.completed"
                       and e.origin == "kernel" and e.task_id == task.id
                       and e.payload.get("workflow_run_id") == run), len(events))
        if (task.blocked_by != current.get("blocked_by") or not any(
                e.type == "task.updated" and e.origin == "kernel" and e.task_id == task.id
                and e.correlation_id == run and e.payload.get("source") == "gap_task_map_dependency_adoption"
                and e.payload.get("task_map_ref") == port["ref"]
                and e.payload.get("superseded_task_ids") == [removed]
                and e.payload.get("previous_blocked_by") == previous.get("blocked_by")
                and e.payload.get("updates") == {"blocked_by": task.blocked_by} for e in events[:cutoff])):
            return None
    return rows[successor]


def require_candidate_probes(snapshot: dict) -> None:
    from zf.runtime.candidate_verification_authority import _candidate_snapshot_commands

    criteria = snapshot.get("acceptance_criteria") or []
    commands = {c["command_id"] for c in _candidate_snapshot_commands(snapshot)}
    if not criteria or not commands or any(
            not a.get("mandatory", True) or a.get("frozen_candidate_only")
            or a.get("verification_owner") == "human" or not a.get("verification_command_ids")
            or not set(a["verification_command_ids"]) <= commands for a in criteria):
        raise ValueError("changed retained Task needs mandatory Candidate verification commands")


def check_reverification(root: Path, original: str, head: str, paths: list[str], patch: dict,
                         scope: list[str], snapshot: dict) -> None:
    """Prove every overlapping change is inside one verified patch, with no intervening edits."""
    require_candidate_probes(snapshot)
    base, integrated = patch["integration_base_head"], patch["new_candidate_head"]
    if not scope or any(not p or p.startswith(":") for p in [*scope, *paths]):
        raise ValueError("ambiguous retained Task gap scope")
    try:
        # The successor was verified on this exact tree. Check the entire patch, including
        # both sides of renames, against the pinned write scope using Git's path semantics.
        outside = git_read(root, "diff", "--quiet", "--no-renames", base, integrated, "--",
                           *[":(exclude,glob)" + p for p in scope])
        if (outside.returncode or git_read(root, "merge-base", "--is-ancestor", original, base).returncode
                or git_read(root, "diff", "--quiet", patch["task_commit"], integrated).returncode
                or git_read(root, "diff", "--quiet", original, base, "--", *paths).returncode
                or git_read(root, "diff", "--quiet", integrated, head, "--", *paths).returncode):
            raise ValueError("retained Task changes are not confined to the verified gap patch")
    except (OSError, TimeoutExpired) as exc:
        raise ValueError("cannot prove retained Task gap patch") from exc


def gap_reverification(runtime: Any, rebuilder: Any, events: list, candidate: dict, commits: dict,
                       task: Any, snapshot: dict, receipt: dict, paths: list[str], *,
                       replaced: set[str] | None = None) -> dict | None:
    """Bind historical completion and the later writer to a mandatory fresh Reader target."""
    row = replayed_successor(Path(runtime.state_dir), events, candidate, task)
    if not row:
        return None
    options = {"historical": True} if replaced and row["task_id"] in replaced else {}
    verified = verified_patch(runtime, rebuilder, events, candidate, commits, row, **options)
    if not verified:
        return None
    patch, evidence = verified
    if patch.get("integration_base_head") != task_map_successor_base_commit(row):
        return None
    head = candidate["candidate_head_commit"]
    check_reverification(Path(rebuilder.project_root), receipt["new_candidate_head"], head, paths, patch,
                         row["allowed_paths"], snapshot)
    return {"target_commit": head, "successor_task_id": row["task_id"], **evidence}


def verified_patch(runtime: Any, rebuilder: Any, events: list, candidate: dict,
                   commits: dict, row: dict, *, historical: bool = False) -> tuple[dict, dict] | None:
    """Bind a Plan row to its own completed Task, native Verify and frozen integration."""
    from zf.runtime.candidate_incremental import (
        CandidateIncrementalError, _frozen_integration_receipt, _resolve_commit, hydrate_task_integration_receipt,
    )
    from zf.runtime.candidate_retained_tasks import _verify_snapshots
    from zf.runtime.candidate_verification_authority import _latest_task_verification
    from zf.runtime.plan_completion_reuse import _native_proof
    from zf.runtime.task_contract_snapshot import current_task_contract_identity

    state = Path(runtime.state_dir)
    successor = row["task_id"]
    run, generation = candidate["workflow_run_id"], candidate["task_map_generation"]
    # A later validated revision may have moved or retired this TaskRef. Pin its
    # original tip from the ledger prefix ending at this particular freeze.
    ref = None
    if historical:
        ref = next((e for e in reversed(events) if e.type == "task.ref.updated" and e.origin == "kernel"
                    and (e.task_id or e.payload.get("task_id")) == successor
                    and (e.payload.get("workflow_run_id") or e.correlation_id) == run), None)
        if not ref or not ref.payload.get("source_commit") or not ref.payload.get("task_ref"):
            return None
        target = ref.payload["source_commit"]
    else:
        writer = runtime.task_store.get(successor)
        if not writer or writer.status != "done" or writer.active_dispatch_id:
            return None
        target = commits.get(successor, "")
    verified = _latest_task_verification(events, workflow_run_id=run, task_id=successor,
                                         task_map_generation=generation, target_commit=target)
    done = next((e for e in reversed(events) if e.type == "task.done" and e.origin == "kernel"
                 and e.task_id == successor and e.payload.get("workflow_run_id") == run
                 and e.payload.get("task_map_generation") == generation), None)
    if not verified or not done or not target or verified.origin != "kernel":
        return None
    descriptor = done.payload.get("integration_receipt_ref")
    if (not descriptor or candidate["task_integration_receipt_refs"].count(descriptor) != 1
            or not any(e.type == "integration.queue.integrated" and e.origin == "kernel"
                       and e.task_id == successor and e.payload.get("receipt_ref") == descriptor
                       and e.payload.get("workflow_run_id") == run
                       and e.payload.get("task_map_generation") == generation for e in events)):
        return None
    _native_proof(state, events, done, verified)
    identity = ({"task_id": successor, "task_map_generation": generation,
                 "contract_revision": verified.payload.get("contract_revision")}
                if historical else current_task_contract_identity(writer))
    contract = _verify_snapshots(state, verified, identity, run)
    root = Path(rebuilder.project_root)
    try:
        hydrate = _frozen_integration_receipt if historical else hydrate_task_integration_receipt
        patch = hydrate(rebuilder, descriptor, task_id=successor,
            workflow_run_id=run, task_map_generation=generation)
        if ref and (ref.payload["task_ref"] != patch["task_ref"] or contract.get("task_ref") != patch["task_ref"]):
            return None
        tip = _resolve_commit(root, target if historical else patch["task_ref"])
    except (CandidateIncrementalError, OSError) as exc:
        raise ValueError(str(exc)) from exc
    if (patch.get("status") != "integrated" or patch["task_commit"] != tip or tip != target
            or patch["candidate_branch"] != candidate["candidate_branch"]
            or patch["contract_revision"] != contract["contract_revision"]
            or patch.get("contract_authority_revision", "") != contract.get("contract_authority_revision", "")
            or task_map_successor_base_commit(row) != contract["base_commit"]
            or contract["allowed_paths"] != row.get("allowed_paths")
            or any(contract.get(k) != candidate[k] for k in ("plan_artifact_package_ref",
                                                             "plan_artifact_package_digest"))):
        return None
    return patch, {"verification_event_id": verified.id, "completion_event_id": done.id,
                   "integration_receipt_ref": descriptor}
