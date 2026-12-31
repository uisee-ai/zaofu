"""Seal a failed writer's committed continuation without carrying dirty work."""

from __future__ import annotations

from fnmatch import fnmatchcase
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Mapping

from zf.runtime.git_capture import capture_git_state

if TYPE_CHECKING:
    from zf.core.config.schema import RoleConfig
    from zf.core.events import ZfEvent
    from zf.core.task.schema import Task
    from zf.runtime.fanout import FanoutChild, FanoutContext
    from zf.runtime.orchestrator import WorkflowRuntimeCoordinator
    from zf.runtime.workdirs import WorkdirManager, WorkdirPlan


def capture_writer_failure_continuation(
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    workdir = str(payload.get("workdir") or "").strip()
    if not workdir:
        return {}
    git_state = capture_git_state(Path(workdir))
    partial_head = str(git_state.head or "").strip()
    base_commit = str(payload.get("base_commit") or "").strip()
    if not partial_head or partial_head == base_commit:
        return {}
    dirty_files = list(git_state.dirty_files[:100])
    source_branch = str(
        payload.get("source_branch") or git_state.branch or ""
    )
    return {
        "partial_head_commit": partial_head,
        "partial_source_branch": source_branch,
        "partial_worktree_clean": not dirty_files,
        "partial_dirty_files": dirty_files,
        "continuation_commit": partial_head,
        "continuation_ref": source_branch or partial_head,
    }



def _require(condition: Any, reason: str) -> None:
    if not condition:
        raise ValueError(f"writer continuation blocked: {reason}")


def _match(expected: Mapping[str, Any], observed: Mapping[str, Any], *keys: str) -> None:
    for key in keys:
        _require(expected.get(key) and observed.get(key) == expected[key], f"{key} mismatch")


def _git(root: Path, *args: str) -> str:
    from zf.runtime.workflow_git_readiness import git_read

    result = git_read(root, "--no-replace-objects", "-c", "core.fsmonitor=false", *args)
    _require(result.returncode == 0, f"cannot verify git {args[0]}")
    return result.stdout if "-z" in args else result.stdout.strip()


def _verify_checkout(
    root: Path, plan: WorkdirPlan, source_ref: str, base: str, head: str, scope: list[str],
) -> None:
    work = Path(plan.project_path)
    branch = f"refs/heads/{plan.branch_or_ref}"
    _require(plan.enabled and plan.mode == "worktree" and plan.role_kind == "writer"
             and work.is_dir() and (work / ".git").is_file(), "managed writer checkout missing")
    _require(head != base and all(re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", oid)
                                  for oid in (base, head)), "invalid commit")
    _require(_git(root, "rev-parse", "--verify", "--end-of-options", source_ref + "^{commit}") == base,
             "admitted base changed")
    _require(_git(work, "rev-parse", "--path-format=absolute", "--git-common-dir")
             == _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
             and _git(work, "symbolic-ref", "HEAD") == branch and _git(work, "rev-parse", "HEAD") == head
             and _git(root, "rev-parse", "--verify", branch) == head, "writer checkout moved")
    _require(not _git(work, "status", "--porcelain", "-z", "--untracked-files=all", "--ignore-submodules=none"),
             "writer checkout is dirty")
    # Check every parent and every change, including a path later reverted or renamed.
    previous = base
    for row in _git(root, "rev-list", "--parents", "--reverse", "--max-count=65", f"{base}..{head}").splitlines():
        oid, *parents = row.split()
        _require(parents == [previous], "not a bounded linear continuation of base")
        fields = _git(root, "diff-tree", "-r", "--no-commit-id", "--raw", "--no-renames", "-z", oid).split("\0")
        _require(len(fields) > 2 and len(fields) % 2 == 1 and not fields[-1], "empty or invalid change")
        for raw, path in zip(fields[::2], fields[1::2]):
            _require(all(mode in {"000000", "100644", "100755"} for mode in raw[1:].split()[:2]),
                     "non-file change")
            _require(any(fnmatchcase(path, pattern) or path.startswith(pattern.rstrip("/") + "/")
                         for pattern in scope if pattern), "file outside contract scope")
        previous = oid
    _require(previous == head, "unrelated commit")


def _published_writer_completion_event(
    events: list[ZfEvent],
    *,
    task_id: str,
    role_instance: str,
    stage_id: str,
    commit: str,
) -> ZfEvent | None:
    """Return kernel-recorded completed writer event when ``commit`` was also published."""
    if not commit:
        return None
    completed = next(
        (
            e
            for e in reversed(events)
            if _kernel(e, "fanout.child.completed")
            and (e.task_id or e.payload.get("task_id")) == task_id
            and str(e.payload.get("role_instance") or "") == role_instance
            and str(e.payload.get("stage_id") or "") == stage_id
            and str(e.payload.get("source_commit") or "") == commit
        ),
        None,
    )
    if completed is None:
        return None
    published = next(
        (
            e
            for e in reversed(events)
            if _kernel(e, "task.ref.updated")
            and (e.task_id or e.payload.get("task_id")) == task_id
            and str(e.payload.get("source_commit") or "") == commit
        ),
        None,
    )
    return completed if published is not None else None


def _published_rework_continuation(
    runtime: WorkflowRuntimeCoordinator,
    task: Task | None,
    item: dict[str, Any],
    context: FanoutContext,
    role: RoleConfig,
    plan: WorkdirPlan,
    source_ref: str,
    events: list[ZfEvent],
    *,
    completed: ZfEvent,
    actual_head: str,
    expected_base: str,
) -> dict[str, str]:
    """Continue post-verify rework from the writer's verified clean published commit."""
    if task is None or actual_head == expected_base:
        return {}
    if item.get("blocked_by") or item.get("depends_on"):
        return {}
    task_id = item["task_id"]
    completed_index = events.index(completed)
    dispatch = next(
        (
            e
            for e in reversed(events[:completed_index])
            if _kernel(e, "fanout.child.dispatched")
            and (e.task_id or e.payload.get("task_id")) == task_id
            and str(e.payload.get("role_instance") or "") == role.instance_id
            and str(e.payload.get("stage_id") or "") == context.stage_id
        ),
        None,
    )
    if dispatch is None:
        return {}
    d = dispatch.payload if isinstance(dispatch.payload, dict) else {}
    if not d.get("contract_snapshot_digest") or not d.get("base_commit"):
        return {}
    if (
        d.get("base_commit") != expected_base
        or d.get("source_branch") != plan.branch_or_ref
        or d.get("workdir") != plan.project_path
        or (item.get("workflow_run_id") and d.get("workflow_run_id") != item.get("workflow_run_id"))
        or (item.get("task_map_ref") and d.get("task_map_ref") != item.get("task_map_ref"))
    ):
        return {}
    from zf.runtime.task_contract_snapshot import (
        current_task_contract_identity,
        descriptor_from_payload,
        hydrate_task_contract_snapshot,
        snapshot_payload_fields,
    )

    identity = current_task_contract_identity(task, task_map_ref=str(d.get("task_map_ref") or ""))
    if any(str(d.get(k) or "") != v for k, v in identity.items() if k in {
        "task_id", "workflow_run_id", "contract_revision",
        "contract_authority_revision", "task_map_generation",
    }):
        return {}
    try:
        descriptor = descriptor_from_payload(d)
        if descriptor["sha256"] != d["contract_snapshot_digest"]:
            return {}
        snapshot = hydrate_task_contract_snapshot(runtime.state_dir, descriptor, expected=identity)
    except (KeyError, TypeError, ValueError, OSError):
        return {}
    scope = snapshot.get("allowed_paths")
    item_scope = item.get("allowed_paths")
    if (
        not scope
        or scope != task.contract.scope
        or (item_scope and scope != item_scope)
        or snapshot.get("base_commit") != expected_base
    ):
        return {}
    _verify_checkout(runtime.project_root, plan, source_ref, expected_base, actual_head, scope)
    return {
        "base_commit": expected_base,
        "handoff_kind": "published_task_rework_continuation",
        **snapshot_payload_fields(descriptor),
        "continuation_commit": actual_head,
        "continuation_ref": plan.branch_or_ref,
        "continuation_source_event_id": completed.id,
    }


def verified_writer_continuation(
    runtime: WorkflowRuntimeCoordinator, task: Task | None, item: dict[str, Any],
    context: FanoutContext, child: FanoutChild, role: RoleConfig, manager: WorkdirManager,
    source_ref: str,
) -> dict[str, str]:
    """Only reuse the original clean checkout. No restore, merge or acceptance."""
    if (item.get("rework_source") != "integration.failed"
            and item.get("resume_scope") not in {"failed_children_only", "failed_children_and_downstream"}):
        return {}
    events = runtime.event_log.read_all()
    task_id = item["task_id"]
    failed = next((e for e in reversed(events) if e.type == "fanout.child.failed"
                   and (e.task_id or e.payload.get("task_id")) == task_id
                   and (not e.payload.get("role_instance") or e.payload.get("role_instance") == role.instance_id)
                   and (not e.payload.get("stage_id") or e.payload.get("stage_id") == context.stage_id)), None)
    latest_completed = next(
        (
            e
            for e in reversed(events)
            if _kernel(e, "fanout.child.completed")
            and (e.task_id or e.payload.get("task_id")) == task_id
            and str(e.payload.get("role_instance") or "") == role.instance_id
            and str(e.payload.get("stage_id") or "") == context.stage_id
        ),
        None,
    )
    if failed is not None and latest_completed is not None and events.index(latest_completed) > events.index(failed):
        failed = None
    plan = manager.plan(role)
    if not failed or not failed.payload.get("partial_head_commit"):
        # A missing seal must not turn uncommitted or unaccounted progress
        # into a reset, including after the preparation retry cap is reached.
        # However, when independent Verify rejects a writer's cleanly completed
        # and kernel-published commit (`fanout.child.completed` + `task.ref.updated`),
        # preserve that verified in-scope HEAD as an incremental rework continuation
        # instead of resetting the writer back to base and discarding prior work.
        work = Path(plan.project_path)
        if work.exists() and plan.mode == "worktree":
            actual_head = _git(work, "rev-parse", "HEAD")
            expected_base = _git(
                runtime.project_root, "rev-parse", "--verify", "--end-of-options", source_ref + "^{commit}")
            published_completed = _published_writer_completion_event(
                events,
                task_id=task_id,
                role_instance=role.instance_id,
                stage_id=context.stage_id,
                commit=actual_head,
            )
            head_accounted = actual_head == expected_base or published_completed is not None
            _require(not (failed and failed.payload.get("continuation_commit"))
                     and head_accounted
                     and not _git(work, "status", "--porcelain", "-z", "--untracked-files=all"),
                     "checkout changed without a sealed checkpoint")
            if published_completed is not None and not failed:
                return _published_rework_continuation(
                    runtime,
                    task,
                    item,
                    context,
                    role,
                    plan,
                    source_ref,
                    events,
                    completed=published_completed,
                    actual_head=actual_head,
                    expected_base=expected_base,
                )
        return {}
    _require(task is not None, "canonical task missing")
    try:
        return _verify(runtime, task, item, context, child, role, plan, source_ref, events, failed)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        if str(exc).startswith("writer continuation blocked:"):
            raise
        raise ValueError(f"writer continuation blocked: invalid checkpoint ({type(exc).__name__})") from exc


def _kernel(event: ZfEvent | None, kind: str, actor: str = "zf-cli") -> bool:
    return event is not None and event.type == kind and event.origin == "kernel" and event.actor == actor


def _check_action(
    runtime: WorkflowRuntimeCoordinator, events: list[ZfEvent], ready: ZfEvent,
    source: ZfEvent, operation: dict[str, Any],
) -> None:
    from zf.runtime.recovery_authorization import current_run_grant
    from zf.runtime.run_admission import run_dispatch_block_reason
    from zf.runtime.run_continuation import bind_action_dependencies, blocking_decisions_for_action
    from zf.runtime.run_manager import _pending_human_decisions
    from zf.runtime.run_scope import events_for_run

    p = ready.payload
    run = p["workflow_run_id"]
    batch = p.get("source") == "workflow_resume_batch"
    _require(batch or p.get("source") == "run_manager_candidate_rework", "unapproved resume route")
    checkpoint = p.get("resume_checkpoint_ref")
    proof = next((e for e in reversed(events) if e.payload.get("source_event_id") == source.id
                  and e.payload.get("checkpoint_id") == checkpoint
                  and (_kernel(e, "workflow.resume.checkpoint") if batch
                       else _kernel(e, "run.manager.action.applied", "run-manager"))), None)
    _require(checkpoint and proof, "missing kernel resume authorization")
    _match(source.payload, proof.payload, "workflow_run_id", "fanout_id", "task_map_ref")
    if batch:
        _require(proof.payload.get("safe_resume_action") == "repair_failed_children"
                 and proof.payload.get("failed_children") == source.payload["failed_children"],
                 "unapproved batch scope")
    else:
        _require(proof.payload.get("action") == "candidate-rework-apply"
                 and proof.payload.get("status") == "applied", "candidate rework not applied")
    blocker = run_dispatch_block_reason(runtime, run_id=run)
    _require(not blocker and not runtime._dispatch_globally_paused(), blocker or "dispatch paused")
    # This is an already admitted child rework, not a Reader rebuild or a
    # source-repair restart. Recheck the frozen policy without spending either allowance.
    _, error = current_run_grant(runtime.config, events, run)
    _require(not error, error)
    action = "workflow-batch-resume" if batch else "candidate-rework-apply"
    scope = bind_action_dependencies([{"action": action, **operation}], runtime.task_store.list_all())[0]
    pending = _pending_human_decisions(events_for_run(events, run_id=run) or events)
    _require(not blocking_decisions_for_action(pending, scope, events=events), "owner decision pending")


def _check_attempt(
    runtime: WorkflowRuntimeCoordinator, events: list[ZfEvent], by_id: dict[str, ZfEvent],
    d: dict[str, Any], result: ZfEvent, role: RoleConfig,
) -> dict[str, Any]:
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    from zf.runtime.task_attempt_runtime import task_attempt_store
    from zf.runtime.workflow_operation import operation_request_hash, reduce_workflow_operations

    attempt = result.payload.get("attempt_id")
    keys = ("workflow_run_id", "operation_id", "dispatch_id", "lease_id")
    _match(d, result.payload, *keys, "fanout_id", "child_id", "run_id", "stage_id", "source_branch",
           "contract_revision", "task_map_generation")
    current = task_attempt_store(runtime).current_for_task(d["task_id"], dispatch_id=d["dispatch_id"])
    _require(current and attempt and current.get("attempt_id") == attempt
             and current.get("run_id") == d["workflow_run_id"]
             and current.get("role") == role.name and current.get("instance_id") == role.instance_id
             and current.get("status") == "failed" and current.get("terminal_event_id") == result.id,
             "failed attempt not settled or superseded")
    _match(d, current, "operation_id", "dispatch_id", "lease_id")
    _require(d.get("dispatch_id") == d.get("run_id"), "unbound dispatch")
    for kind in ("task.attempt.started", "task.attempt.sent", "task.attempt.failed"):
        event = next((e for e in reversed(events) if _kernel(e, kind, "orchestrator")
                      and e.payload.get("task_id") == d["task_id"]), None)
        _require(event and event.payload.get("attempt_id") == attempt, f"missing or stale {kind}")
        _match(d, event.payload, *keys)
    _require(event.causation_id == result.id, "unbound attempt failure")
    operation = reduce_workflow_operations(events).get(d["operation_id"]) or {}
    terminal = by_id.get(operation.get("last_event_id"))
    _require(operation.get("status") == "failed" and operation.get("operation_type") == "fanout_writer_child"
             and _kernel(terminal, "workflow.operation.failed") and terminal.causation_id == result.id
             and terminal.payload.get("source_attempt_id") == attempt, "writer operation not settled")
    _match(d, terminal.payload, "operation_id", "task_id", "workflow_run_id", "request_hash", "dispatch_id")
    _match(d, operation, "role_instance", "request_hash", "dispatch_id")
    request = hydrate_sidecar_ref(runtime.state_dir, operation["request_ref"]).payload
    _require(request.get("operation_type") == "fanout_writer_child"
             and operation_request_hash(request) == d["request_hash"], "frozen request mismatch")
    _match(d, request, "operation_id", "task_id", "workflow_run_id", "role_instance")
    _match(d, request["request"], "stage_id", "fanout_id", "child_id", "task_map_generation",
           "contract_snapshot_digest")
    return operation


def _verify(
    runtime: WorkflowRuntimeCoordinator, task: Task, item: dict[str, Any], context: FanoutContext,
    child: FanoutChild, role: RoleConfig, plan: WorkdirPlan, source_ref: str,
    events: list[ZfEvent], failed: ZfEvent,
) -> dict[str, str]:
    from zf.runtime.semantic_replan import _semantic_replan_anchor
    from zf.runtime.task_contract_snapshot import (
        current_task_contract_identity, descriptor_from_payload, hydrate_task_contract_snapshot,
        snapshot_payload_fields,
    )

    by_id = {e.id: e for e in events}
    ready = by_id.get(context.trigger_event_id)
    source = by_id.get(item.get("rework_of"))
    f = failed.payload
    task_id = item["task_id"]
    _require(_kernel(ready, "task_map.ready") and _kernel(source, "integration.failed")
             and _kernel(failed, "fanout.child.failed") and ready.causation_id == source.id
             and ready.payload.get("rework_of") == source.id
             and ready.payload.get("rework_source") == source.type
             and ready.payload.get("resume_scope") in {"failed_children_only", "failed_children_and_downstream"}
             and task_id in (ready.payload.get("task_ids") or [])
             and child.child_id in (source.payload.get("failed_children") or []), "unbound rework trigger")
    _match(f, source.payload, "fanout_id", "stage_id", "workflow_run_id", "task_map_ref")
    _match(f, ready.payload, "workflow_run_id", "task_map_ref")
    _match(f, item, "task_id", "workflow_run_id", "task_map_ref")
    _require(f["stage_id"] == context.stage_id and f.get("child_id") == child.child_id
             and f["fanout_id"] != context.fanout_id and f.get("role_instance") == role.instance_id
             and task.contract.owner_role == role.name and task.contract.owner_instance == role.instance_id,
             "writer or stage changed")
    dispatch = next((e for e in reversed(events) if e.type in {
        "fanout.child.dispatched", "fanout.child.completed", "task.ref.updated", "dev.build.done",
    } and (e.task_id or e.payload.get("task_id")) == task_id), None)
    result = by_id.get(failed.causation_id)
    _require(_kernel(dispatch, "fanout.child.dispatched") and result and result.type == "dev.blocked"
             and result.origin == "worker" and result.actor == role.instance_id and result.task_id == task_id
             and events.index(dispatch) < events.index(result) < events.index(failed)
             < events.index(source) < events.index(ready), "stale or unbound failed dispatch")
    d = dispatch.payload
    _match(d, f, "role_instance", "fanout_id", "stage_id", "child_id", "run_id", "task_id", "workflow_run_id",
           "operation_id", "request_hash", "attempt_id", "base_commit", "source_branch", "workdir",
           "task_map_ref", "contract_snapshot_digest", "contract_revision", "contract_authority_revision",
           "task_map_generation")
    operation = _check_attempt(runtime, events, by_id, d, result, role)
    _check_action(runtime, events, ready, source, operation)
    identity = current_task_contract_identity(task, task_map_ref=d["task_map_ref"])
    _match(d, identity, "task_id", "workflow_run_id", "contract_revision", "contract_authority_revision",
           "task_map_generation")
    for payload in (item, ready.payload, source.payload):
        _require(all(not payload.get(k) or str(payload[k]) == v for k, v in identity.items()), "contract changed")
    descriptor = descriptor_from_payload(d)
    _require(descriptor["sha256"] == d["contract_snapshot_digest"], "snapshot digest mismatch")
    snapshot = hydrate_task_contract_snapshot(runtime.state_dir, descriptor, expected=identity)
    scope = snapshot.get("allowed_paths")
    _require(scope and scope == task.contract.scope == item.get("allowed_paths")
             and snapshot.get("base_commit") == d["base_commit"] and not item.get("blocked_by")
             and not item.get("depends_on"), "scope, base or dependencies changed")
    anchor = _semantic_replan_anchor(runtime.state_dir, events, task_id=task_id,
                                     failure_event_ids={failed.id}, project_root=runtime.project_root)
    head = f["partial_head_commit"]
    _require(f.get("partial_worktree_clean") is True and f.get("partial_dirty_files") == []
             and anchor.get("handoff_kind") == "partial_task_continuation"
             and anchor.get("continuation_source_event_id") == failed.id
             and head == anchor.get("continuation_commit") == f.get("continuation_commit")
             == result.payload.get("source_commit")
             and plan.branch_or_ref == f["source_branch"] == f.get("partial_source_branch")
             == f.get("continuation_ref") == anchor.get("continuation_ref")
             and plan.project_path == d["workdir"], "unsealed or dirty partial commit")
    _verify_checkout(runtime.project_root, plan, source_ref, d["base_commit"], head, scope)
    return {"base_commit": d["base_commit"], "handoff_kind": "partial_task_continuation",
            **snapshot_payload_fields(descriptor),
            "continuation_commit": head, "continuation_ref": f["source_branch"],
            "continuation_source_event_id": failed.id}
