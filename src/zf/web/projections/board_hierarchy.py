"""Deterministic delivery hierarchy, work-type, and parent rollup projections.

Implements Design 219 §4.3: computes parent progress rings, rolled-up board
columns, checkpoint notes, batch review-note counts, Delivery Receipt stale
status, takeover lease state, and landing summaries strictly from canonical
TaskStore + EventLog facts (never guessed in the frontend).
"""

from __future__ import annotations

from typing import Any

from zf.core.task.schema import Task

_VERIFY_PHASES = frozenset({
    "build_done",
    "static_gate_passed",
    "review_requested",
    "review_approved",
    "test_running",
    "test_passed",
    "judge_running",
    "judge_passed",
    "verify",
    "review",
})
_VERIFY_ROLES = frozenset({"review", "test", "verify", "verifier", "judge", "qa"})
_HIDDEN_DEFAULT_STATUSES = frozenset({"cancelled", "superseded", "archived"})


def task_column_id(task: Task) -> str:
    """Map a Task to one of the 5 canonical BoardWorkbench columns."""
    status = str(task.status or "").strip().lower()
    if status in {"backlog", "ready", "todo", "planned", "pending"}:
        return "ready"
    if status in {"review", "testing", "verify", "verifying", "judge"}:
        return "testing"
    if status in {"done", "verified", "cancelled", "superseded", "archived"}:
        return "done"
    if status == "blocked":
        return "blocked"
    if status == "in_progress":
        role = (str(task.assigned_to or "").split("-")[0].split("_")[0]).lower()
        phase = str(task.contract.phase or "").strip().lower()
        if role in _VERIFY_ROLES or phase in _VERIFY_PHASES:
            return "testing"
        return "in_progress"
    return "ready"


def infer_work_type(task: Task, *, is_parent: bool = False) -> str:
    """Classify an L3 delivery task into triage | prd | feat | bugfix | refactor.

    L1 Direct Solve threads stay in Agent Threads (webchat_thread) and never
    receive a ``direct`` L3 work_type here.
    """
    contract = task.contract
    binding = task.execution_binding
    wf = str(getattr(binding, "owner", "") or "").strip().lower()
    src_mode = str(contract.source_mode or "").strip().lower()
    tid = str(task.id or "").strip().upper()
    title = str(task.title or "").strip().lower()

    if wf in {"triage", "code-audit", "security-check", "audit"} or src_mode in {
        "triage",
        "audit",
        "readonly",
    } or tid.startswith(("TRIAGE-", "AUDIT-")):
        return "triage"
    if contract.fix_of or wf in {"fix-bug", "bugfix"} or src_mode in {"bug", "bugfix"} or tid.startswith(("BUG-", "FIX-")) or title.startswith(("fix:", "fix(", "bug:", "hotfix:")):
        return "bugfix"
    if "refactor" in wf or src_mode == "refactor" or tid.startswith("REFACTOR-") or title.startswith("refactor"):
        return "refactor"
    if is_parent or wf == "prdflow" or tid.startswith(("PRD-", "TASK-PRD-")) or str(contract.source_ref or "").startswith("prd:"):
        return "prd"
    return "feat"


def is_hidden_by_default(task: Task) -> bool:
    """Return True for cancelled/superseded/archived statuses hidden on active views."""
    return str(task.status or "").strip().lower() in _HIDDEN_DEFAULT_STATUSES


def extract_task_runtime_signals(
    task_id: str,
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Fold incremental Design 219 events for a single task into read summaries."""
    checkpoint_note = ""
    checkpoint_phase = ""
    checkpoint_hash = ""
    review_open = 0
    review_resolved = 0
    receipt: dict[str, Any] = {
        "tested_sha": "",
        "current_head": "",
        "is_stale": False,
        "criteria": {"passed": 0, "failed": 0, "unverified": 0},
        "merge_risk_assessed": False,
    }
    takeover: dict[str, Any] = {
        "active": False,
        "holder": "",
        "mode": "",
        "lease_id": "",
        "expires_at": "",
    }
    landing: dict[str, Any] = {
        "mode": "local_trunk",
        "status": "pending",
        "base_branch": "",
        "behind_count": 0,
        "conflict_files": [],
        "candidate_ref": "",
        "pr_url": "",
        "final_commit": "",
        "final_tag": "",
        "targets": [],
    }
    related_run_ids: list[str] = []
    seen_runs: set[str] = set()
    human_takeover = False
    human_touchpoints = 0
    revert_of = ""

    for ev in events:
        etype = str(ev.get("type") or "")
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        run_id = str(payload.get("workflow_run_id") or "")
        if run_id and run_id not in seen_runs:
            seen_runs.add(run_id)
            related_run_ids.append(run_id)

        if etype == "task.checkpoint.updated":
            checkpoint_note = str(payload.get("checkpoint_note") or "")
            checkpoint_phase = str(payload.get("phase") or "")
            checkpoint_hash = str(payload.get("note_hash") or "")
        elif etype == "review.notes.dispatched":
            review_open = int(payload.get("notes_count") or 0)
            human_touchpoints += 1
        elif etype in {"review.approved", "verify.passed", "test.passed", "judge.passed"}:
            if review_open > 0:
                review_resolved += review_open
                review_open = 0
            tested_sha = str(payload.get("tested_sha") or payload.get("head_commit") or "")
            if tested_sha:
                receipt["tested_sha"] = tested_sha
                receipt["current_head"] = tested_sha
                receipt["is_stale"] = False
            if isinstance(payload.get("criteria"), dict):
                receipt["criteria"] = {
                    "passed": int(payload["criteria"].get("passed", 0)),
                    "failed": int(payload["criteria"].get("failed", 0)),
                    "unverified": int(payload["criteria"].get("unverified", 0)),
                }
            if payload.get("merge_risk") or payload.get("merge_risk_assessed"):
                receipt["merge_risk_assessed"] = True
        elif etype == "receipt.stale_marked":
            receipt["tested_sha"] = str(payload.get("tested_sha") or receipt["tested_sha"])
            receipt["current_head"] = str(payload.get("current_head") or "")
            receipt["is_stale"] = True
        elif etype == "task.takeover.acquired":
            takeover = {
                "active": True,
                "holder": str(payload.get("holder") or ""),
                "mode": str(payload.get("mode") or "local"),
                "lease_id": str(payload.get("lease_id") or ""),
                "expires_at": str(payload.get("expires_at") or ""),
            }
            human_takeover = True
            human_touchpoints += 1
        elif etype == "task.takeover.handed_back":
            takeover = {
                "active": False,
                "holder": "",
                "mode": "",
                "lease_id": "",
                "expires_at": "",
            }
            head = str(payload.get("head_commit") or "")
            if head and receipt["tested_sha"] and head != receipt["tested_sha"]:
                receipt["current_head"] = head
                receipt["is_stale"] = True
            if payload.get("pr_url"):
                landing["pr_url"] = str(payload["pr_url"])
        elif etype == "ship.preflight.conflict_detected":
            landing["status"] = "behind_conflict"
            landing["base_branch"] = str(payload.get("target_branch") or landing["base_branch"])
            landing["behind_count"] = int(payload.get("behind_count") or 0)
            landing["conflict_files"] = list(payload.get("conflict_files") or [])
        elif etype == "ship.conflict.classified":
            risk = str(payload.get("risk_level") or "high")
            landing["status"] = f"conflict_{risk}"
            landing["base_branch"] = str(payload.get("target_branch") or landing["base_branch"])
            landing["conflict_files"] = list(payload.get("conflict_files") or [])
        elif etype == "ship.pr.synced":
            landing["mode"] = "remote_pr"
            landing["status"] = str(payload.get("pr_state") or "pr_open")
            landing["pr_url"] = str(payload.get("pr_url") or landing["pr_url"])
            landing["candidate_ref"] = str(payload.get("branch") or landing["candidate_ref"])
            if isinstance(payload.get("targets"), list):
                landing["targets"] = list(payload["targets"])
        elif etype == "ship.pr.merged":
            landing["mode"] = "remote_pr"
            landing["status"] = "merged"
            landing["pr_url"] = str(payload.get("pr_url") or landing["pr_url"])
            landing["final_commit"] = str(payload.get("merge_commit") or "")
            landing["base_branch"] = str(payload.get("target_branch") or landing["base_branch"])
            if payload.get("human_takeover"):
                human_takeover = True
            if payload.get("human_touchpoints"):
                human_touchpoints = max(human_touchpoints, int(payload["human_touchpoints"]))
            if payload.get("revert_of"):
                revert_of = str(payload["revert_of"])
        elif etype == "ship.completed":
            landing["status"] = "shipped"
            landing["base_branch"] = str(payload.get("target_branch") or landing["base_branch"])
            landing["candidate_ref"] = str(payload.get("target_ref") or landing["candidate_ref"])
            landing["final_commit"] = str(payload.get("final_commit") or payload.get("merge_commit") or "")
            landing["final_tag"] = str(payload.get("final_tag") or "")
            if payload.get("revert_of"):
                revert_of = str(payload["revert_of"])

    return {
        "task_id": task_id,
        "checkpoint_note": checkpoint_note,
        "checkpoint_phase": checkpoint_phase,
        "checkpoint_hash": checkpoint_hash,
        "review_notes": {"open": review_open, "resolved": review_resolved},
        "related_run_ids": related_run_ids,
        "receipt": receipt,
        "takeover": takeover,
        "landing": landing,
        "human_takeover": human_takeover,
        "human_touchpoints": human_touchpoints,
        "revert_of": revert_of,
    }


def compute_parent_rollup(
    parent: Task,
    children: list[Task],
    *,
    signals_by_task: dict[str, dict[str, Any]],
    attention_by_task: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Compute Design 219 §4.3 deterministic parent-card rollup projection."""
    counts = {
        "total": len(children),
        "done": 0,
        "in_progress": 0,
        "testing": 0,
        "blocked": 0,
        "ready": 0,
    }
    blocked_children: list[Task] = []
    for child in children:
        col = task_column_id(child)
        counts[col] = counts.get(col, 0) + 1
        if col == "blocked":
            blocked_children.append(child)

    percent = int(round((counts["done"] / counts["total"]) * 100)) if counts["total"] else (
        100 if task_column_id(parent) == "done" else 0
    )
    child_progress = {**counts, "percent": percent}

    parent_signals = signals_by_task.get(parent.id) or extract_task_runtime_signals(parent.id, [])
    parent_attention = attention_by_task.get(parent.id)
    child_attention = next(
        (attention_by_task[c.id] for c in children if c.id in attention_by_task),
        None,
    )
    effective_attention = parent_attention or child_attention

    # Deterministic 5-tier column rollup priority (§4.3)
    if effective_attention is not None or counts["blocked"] > 0 or task_column_id(parent) == "blocked":
        rolled_up_column = "blocked"
    elif counts["in_progress"] > 0:
        rolled_up_column = "in_progress"
    elif counts["total"] > 0 and counts["testing"] > 0 and counts["ready"] == 0 and counts["in_progress"] == 0:
        rolled_up_column = "testing"
    elif counts["total"] > 0 and counts["done"] == counts["total"] and (
        task_column_id(parent) == "done"
        or parent_signals["landing"]["status"] in {"shipped", "merged"}
    ):
        rolled_up_column = "done"
    elif counts["total"] > 0 and counts["done"] == counts["total"]:
        rolled_up_column = "testing"
    elif counts["total"] == 0:
        rolled_up_column = task_column_id(parent)
    else:
        rolled_up_column = "ready"

    rolled_up_attention = ""
    attention_type = ""
    if parent_attention is not None:
        attention_type = str(parent_attention.get("attention_type") or "")
        rolled_up_attention = str(parent_attention.get("summary") or parent_attention.get("title") or "")
    elif child_attention is not None:
        attention_type = str(child_attention.get("attention_type") or "")
        child_tid = str(child_attention.get("task_id") or "")
        summary = str(child_attention.get("summary") or child_attention.get("title") or "attention")
        count_blocked = len(blocked_children) or 1
        rolled_up_attention = (
            f"{count_blocked} subtask blocked: {child_tid} ({summary})"
            if child_tid
            else summary
        )
    elif blocked_children:
        first_blocked = blocked_children[0]
        reason = first_blocked.blocked_reason or "blocked"
        attention_type = "blocked"
        rolled_up_attention = f"{len(blocked_children)} subtask blocked: {first_blocked.id} ({reason})"

    run_ids = list(parent_signals["related_run_ids"])
    if parent.execution_binding.workflow_run_id and parent.execution_binding.workflow_run_id not in run_ids:
        run_ids.insert(0, parent.execution_binding.workflow_run_id)
    for child in children:
        cid_run = child.execution_binding.workflow_run_id
        if cid_run and cid_run not in run_ids:
            run_ids.append(cid_run)

    return {
        "task_id": parent.id,
        "work_type": infer_work_type(parent, is_parent=bool(children)),
        "is_parent": bool(children),
        "child_progress": child_progress,
        "rolled_up_column": rolled_up_column,
        "attention_type": attention_type,
        "rolled_up_attention": rolled_up_attention,
        "checkpoint_note": parent_signals["checkpoint_note"],
        "review_notes": parent_signals["review_notes"],
        "related_run_ids": run_ids,
        "receipt": parent_signals["receipt"],
        "takeover": parent_signals["takeover"],
        "landing": parent_signals["landing"],
    }


__all__ = [
    "compute_parent_rollup",
    "extract_task_runtime_signals",
    "infer_work_type",
    "is_hidden_by_default",
    "task_column_id",
]
