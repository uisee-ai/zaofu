"""Evidence binding for resuming a workflow after a harness repair restart."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
from typing import Any

from zf.core.events.model import ZfEvent
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def pending_validation_diagnosis(item: dict[str, Any]) -> dict[str, Any] | None:
    """Route a retained validation failure to an agent, without retrying it."""
    validation = item.get("validation") or {}
    failed_id = str(validation.get("event_id") or "")
    if (item.get("status") != "needs_review" or validation.get("status") != "failed"
            or not failed_id or item.get("next_allowed_action") != "repair_validation_failed"):
        return None
    continuation = item.get("continuation") or {}
    return {
        "schema_version": "run-manager.pending-action.v1", "action": "diagnose-attention",
        "checkpoint_id": "repair-validation-diagnosis-" + failed_id,
        "safe_resume_action": "diagnose_attention", "fingerprint": "repair-validation:" + failed_id,
        "queue_id": item.get("queue_id"), "candidate_id": item.get("candidate_id"),
        "source_event_ids": [failed_id], "continuation": continuation,
        "source_commit": item.get("source_commit"), "base_commit": item.get("base_commit"),
        "worktree_path": item.get("worktree_path"),
        "repair_contract_digest": item.get("repair_contract_digest"),
        "workflow_run_id": continuation.get("workflow_run_id", ""),
        "task_id": continuation.get("task_id", ""),
        "failure_class": "repair_validation_failed", "owner_route": "run_manager",
        "suggested_route": "run_manager_resident_agent", "action_policy": "needs_diagnosis",
        "intervention_class": "diagnose",
        "expected_downstream_events": ["run.manager.resident.prompted", "run.manager.autoresearch.requested"],
        "expected_output": ["run.manager.agent.recommendation"],
        "reason": "Repair validation failed: " + str(validation.get("reason") or "unknown")
            + "; inspect the frozen candidate and retained validation result before choosing recovery. "
              "Choose a controlled recovery under the existing source-repair authorization. "
              "Revalidation accepts queue_id, previous_validation_event_id and repair_contract_digest; "
              "the kernel reconstructs the frozen plan. Preserve failed evidence and scope gates.",
    }


def post_repair_diagnosis(
    item: dict[str, Any], continuation: dict[str, Any], source_event_ids: list[str],
) -> dict[str, Any]:
    """An agent recommendation is not an executable workflow checkpoint."""
    key = hashlib.sha256("|".join([
        str(item.get("queue_id") or ""), str(item.get("applied_commit") or ""),
        *source_event_ids,
    ]).encode()).hexdigest()[:20]
    return {
        "schema_version": "run-manager.pending-action.v1", "action": "diagnose-attention",
        "checkpoint_id": "post-repair-diagnosis-" + key, "fingerprint": "post-repair:" + key,
        "safe_resume_action": "diagnose_attention",
        "failure_class": "self_repair_post_merge_continuation_missing_checkpoint",
        "owner_route": "run_manager", "suggested_route": "run_manager_recovery",
        "action_policy": "needs_diagnosis", "intervention_class": "diagnose",
        "workflow_run_id": continuation.get("workflow_run_id", ""),
        "run_id": continuation.get("run_id", ""), "task_id": continuation.get("task_id", ""),
        "queue_id": item.get("queue_id"), "candidate_id": item.get("candidate_id"),
        "applied_commit": item.get("applied_commit"), "continuation": continuation,
        "source_event_ids": source_event_ids,
        "summary": "Repair is applied, but the retained continuation has no supported workflow "
                   "checkpoint. Diagnose the original fault against the loaded repair and choose "
                   "a current controlled resume action; do not treat the recommendation ID as a checkpoint.",
        "expected_output": ["run.manager.agent.recommendation"],
        "expected_downstream_events": ["run.manager.resident.prompted", "run.manager.autoresearch.requested"],
    }


def pending_restart_diagnosis(item: dict[str, Any], *, previously_observed: bool = False) -> dict[str, Any] | None:
    """An unobserved apply/restart needs a bounded diagnosis, never blind reapply."""
    progress = next((row for row in reversed(item.get("events") or []) if row.get("event_type") in {
        "run.manager.repair.merge.merging", "run.manager.repair.merge.merged",
    }), None)
    if not progress:
        return None
    try:
        at = datetime.fromisoformat(progress["ts"].replace("Z", "+00:00"))
        if at.tzinfo is None or (datetime.now(timezone.utc) - at).total_seconds() < 120:
            return None
    except (KeyError, ValueError, TypeError):
        return None
    continuation = item.get("continuation") or {}
    return {
        "schema_version": "run-manager.pending-action.v1", "action": "diagnose-attention",
        "checkpoint_id": ("repair-runtime-binding-diagnosis-" if previously_observed else
                          "repair-restart-diagnosis-") + progress["event_id"],
        "safe_resume_action": "diagnose_attention", "fingerprint": str(item.get("fingerprint") or item.get("queue_id")),
        "queue_id": item.get("queue_id"), "source_event_ids": [progress["event_id"]],
        "workflow_run_id": continuation.get("workflow_run_id", ""),
        "failure_class": "repair_runtime_binding_changed" if previously_observed else "repair_restart_outcome_unknown",
        "owner_route": "run_manager",
        "suggested_route": "run_manager_resident_agent", "action_policy": "needs_diagnosis",
        "intervention_class": "diagnose", "expected_downstream_events": ["run.manager.resident.prompted", "run.manager.autoresearch.requested"],
        "expected_output": ["run.manager.agent.recommendation"],
        "reason": ("Repair restart was proven by a bound historical boot; the latest reactor binding differs. "
                   "Reconcile the current deployment and continuation; do not retry the completed restart."
                   if previously_observed else
                   "Repair apply/restart has no matching reactor load receipt after 120s; inspect retained effects and host supervision before choosing recovery."),
    }


def rollback_unstarted_repair(root: Path, receipt: dict[str, Any]) -> dict[str, Any]:
    """Revert only our clean, still-current commit when actuator spawn failed.

    Preserve history and refuse to touch a concurrent edit or commit. This is
    not a rollback after an unknown boot outcome or after workload resumption.
    """
    from zf.runtime.source_repair_apply import _git, _git_text

    applied, base = receipt.get("applied_commit"), receipt.get("base_commit")
    status = _git(root, "status", "--porcelain", "--untracked-files=all")
    if (not applied or not base or str(root.resolve()) != receipt.get("source_root")
            or _git_text(root, "rev-parse", "HEAD") != applied
            or _git_text(root, "rev-parse", "HEAD^") != base
            or not status["ok"] or status["stdout"].strip()):
        return {"status": "blocked", "reason": "rollback_source_changed"}
    outcome = _git(root, "revert", "--no-edit", applied)
    if not outcome["ok"]:
        _git(root, "revert", "--abort")
        return {"status": "failed", "reason": "rollback_revert_failed"}
    if _git_text(root, "rev-parse", "HEAD^{tree}") != _git_text(root, "rev-parse", f"{base}^{{tree}}"):
        return {"status": "failed", "reason": "rollback_tree_mismatch"}
    return {"status": "reverted", "rollback_commit": _git_text(root, "rev-parse", "HEAD"),
            "base_commit": base, "reverted_commit": applied}


def probe_and_rollback_failed_boot(
    root: Path,
    state_dir: Path,
    receipt: dict[str, Any],
    *,
    read_events: Any | None = None,
    writer: Any | None = None,
    boot_timeout_seconds: float = 20.0,
    poll_interval: float = 0.25,
    process: Any | None = None,
) -> dict[str, Any]:
    """Wait for a matching ``loop.started`` boot receipt; auto-revert on failure.

    If the restarted control plane exits before publishing a matching
    ``runtime-load.v1`` receipt or fails to do so within
    ``boot_timeout_seconds``, revert the applied repair commit cleanly via
    ``rollback_unstarted_repair`` and record the rollback event.
    """
    import time
    from zf.core.events.log import EventLog

    deadline = time.monotonic() + max(0.0, float(boot_timeout_seconds))
    failure_reason = "boot_probe_timeout"

    def _load_events() -> list[ZfEvent]:
        if read_events is not None:
            return list(read_events())
        try:
            return EventLog(Path(state_dir) / "events.jsonl").read_all()
        except Exception:
            return []

    while True:
        events = _load_events()
        if repaired_runtime_observed(state_dir, events, receipt):
            reclaim: dict[str, Any] = {}
            wt_raw = str(receipt.get("worktree") or receipt.get("worktree_path") or "").strip()
            if wt_raw:
                try:
                    from zf.runtime.rsi_worktree_lifecycle import reclaim_self_repair_workspace

                    reclaim = reclaim_self_repair_workspace(
                        harness_root=root,
                        worktree=Path(wt_raw),
                        outcome="applied",
                        state_dir=state_dir,
                        branch=str(receipt.get("branch") or ""),
                        repair_ref=str(receipt.get("repair_ref") or ""),
                        base_commit=str(receipt.get("base_commit") or ""),
                        source_commit=str(receipt.get("repair_commit") or ""),
                        target_branch="HEAD",
                        slot_id=str(receipt.get("slot_id") or ""),
                        reason="source_repair_boot_verified",
                    )
                except Exception:
                    reclaim = {}
            return {
                "status": "boot_verified",
                "applied_commit": receipt.get("applied_commit", ""),
                **({"worktree_reclaim": reclaim} if reclaim else {}),
            }
        if process is not None:
            exit_code = process.poll()
            if exit_code is not None:
                failure_reason = f"boot_process_exited:{exit_code}"
                break
        if time.monotonic() >= deadline:
            break
        time.sleep(max(0.01, float(poll_interval)))

    rollback = rollback_unstarted_repair(root, receipt)
    event_type = (
        "run.manager.repair.rollback.completed"
        if rollback.get("status") == "reverted"
        else "run.manager.repair.rollback.blocked"
    )
    if writer is not None:
        try:
            writer.emit(
                event_type,
                actor="run-manager",
                payload={
                    "schema_version": "source-repair.rollback.v1",
                    "reason": failure_reason,
                    "applied_commit": receipt.get("applied_commit", ""),
                    "base_commit": receipt.get("base_commit", ""),
                    "rollback": rollback,
                },
            )
        except Exception:
            pass
    return {
        "status": "rolled_back" if rollback.get("status") == "reverted" else "rollback_failed",
        "reason": failure_reason,
        "rollback": rollback,
    }


def repaired_runtime_observed(
    state_dir: Path | None, events: list[ZfEvent], receipt: dict[str, Any],
) -> bool:
    """Require the latest reactor boot to load this applied source and state.

    A session creation alone is not a running reactor; an older matching boot
    must not hide a later stopped/unknown or mismatched controller.
    """
    if state_dir is None or not all(receipt.get(key) for key in (
        "applied_commit", "source_root", "source_tree_sha256",
    )):
        return False
    lifecycle = next((e for e in reversed(events)
                      if e.type in {"loop.started", "loop.stopped"}), None)
    if lifecycle is None or lifecycle.type != "loop.started" or lifecycle.origin != "kernel":
        return False
    return _boot_matches(state_dir, lifecycle, receipt)


def repair_restart_previously_observed(state_dir: Path | None, events: list[ZfEvent], receipt: dict[str, Any]) -> bool:
    """A historical restart fact is not authorization to resume the current runtime."""
    if state_dir is None or not all(receipt.get(key) for key in (
        "applied_commit", "source_root", "source_tree_sha256",
    )):
        return False
    return any(e.type == "loop.started" and e.origin == "kernel" and _boot_matches(state_dir, e, receipt)
               for e in reversed(events))


def _boot_matches(state_dir: Path, lifecycle: ZfEvent, receipt: dict[str, Any]) -> bool:
    ref = lifecycle.payload.get("runtime_load_ref")
    if not isinstance(ref, dict) or ref.get("kind") != "runtime-load":
        return False
    try:
        hydrated = hydrate_sidecar_ref(state_dir, ref)
        body = hydrated.payload
        return bool(hydrated.ok and isinstance(body, dict)
                    and body.get("schema_version") == "runtime-load.v1"
                    and isinstance(body.get("state_dir"), str)
                    and Path(body["state_dir"]).resolve() == state_dir.resolve()
                    and body.get("source_root") == receipt["source_root"]
                    and body.get("source_revision") == receipt["applied_commit"]
                    and body.get("source_tree_sha256") == receipt["source_tree_sha256"])
    except (OSError, ValueError, TypeError):
        return False
