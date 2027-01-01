"""Prove a local merge interrupted between ref update and receipt, without shipping again."""

from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from pathlib import Path

from zf.core.config.project_context import ProjectContext
from zf.core.events import EventWriter, ZfEvent
from zf.runtime.delivery_phase import APPROVAL_FIELDS, pending_checks
from zf.runtime.git_capture import git_env
from zf.runtime.ship_worktree import _run_git


def _require(valid: object) -> None:
    if not valid:
        raise ValueError("delivery_reconciliation_unproven")


def _git(root: Path, *args: str) -> str:
    result = _run_git(root, "--no-replace-objects", *args)
    _require(result.returncode == 0)
    return result.stdout.strip()


def _original(events: list[ZfEvent], blocked: ZfEvent) -> tuple[ZfEvent, ZfEvent, ZfEvent | None]:
    p = blocked.payload
    _require(blocked.origin == "kernel" and blocked.type == "run.delivery.blocked"
             and p.get("effect_state") == "unknown" and not p.get("ship_event_id"))
    requests = [e for e in events if e.type == "run.delivery.requested" and e.origin == "kernel"
                and e.payload.get("claim_id") == p.get("claim_id")]
    _require(len(requests) == 1)
    request = requests[0]
    body = request.payload
    _require(request.id == blocked.causation_id and body.get("claim_event_id") == request.causation_id
             and body.get("delivery_approval_event_id") and not pending_checks(body)
             and all(body.get(k) and body[k] == p.get(k)
                     for k in (*APPROVAL_FIELDS, "delivery_operation_id", "delivery_approval_event_id")))
    later = events[events.index(request) + 1:]
    outcomes = [e.id for e in later if e.origin == "kernel" and e.type.startswith("run.delivery.")
                and e.payload.get("claim_id") == body["claim_id"]]
    _require(outcomes == [blocked.id])
    related = [e for e in later if e.causation_id == request.id and e.type in
               {"ship.started", "ship.completed", "ship.blocked", "ship.failed", "ship.conflict"}]
    _require([e.type for e in related] in (["ship.started"], ["ship.started", "ship.completed"])
             and all(e.origin == "kernel" and e.correlation_id == body["run_id"] for e in related)
             and later.index(related[0]) < later.index(blocked))
    start = related[0]
    s = start.payload
    _require(s.get("target_branch") == body["branch"] and s.get("target_ref") == body["candidate_ref"]
             and s.get("source_commit") == s.get("expected_source_commit") == body["target_commit"]
             and s.get("pdd_id") == (body.get("pdd_id") or body.get("feature_id") or body.get("goal_id"))
             and s.get("original_head") and not s.get("require_exact_head")
             and not s.get("final_command_required") and not s.get("isolated_landing"))
    return request, start, related[1] if len(related) > 1 else None


def _gate(ctx: ProjectContext, events: list[ZfEvent], request: ZfEvent, blocked: ZfEvent) -> None:
    """Recompute admission while excluding only this unknown outcome and the pending request."""
    from zf.runtime.run_contract import load_run_contract
    from zf.runtime.run_manager import run_goal_completion_gate_event

    contract = load_run_contract(ctx.state_dir) or {}
    protocols = contract.get("protocols") or {}
    goal = protocols.get("goal_closure") or {}
    claim = next((e for e in events if e.id == request.causation_id and e.origin == "kernel"
                  and e.type == "run.goal.completion.claimed"), None)
    _require(claim and goal.get("delivery_approval") == "before_delivery"
             and goal.get("delivery_policy") == "ship_candidate")
    outcome = run_goal_completion_gate_event(
        [e for e in events if e.id != blocked.id], claim=claim, redrive_request_id=request.id,
        required_operation_ids=(protocols.get("workflow_operation") or {}).get("required_operation_ids") or [],
        run_contract=contract, state_dir=ctx.state_dir, delivery_policy=goal["delivery_policy"])
    _require(outcome and outcome.type == "run.delivery.requested"
             and all(outcome.payload.get(k) == request.payload.get(k)
                     for k in (*APPROVAL_FIELDS, "delivery_operation_id", "delivery_approval_event_id",
                               "candidate_event_id", "verification_event_id", "run_contract_digest")))


def _proof(ctx: ProjectContext, start: ZfEvent, receipt: ZfEvent | None, blocked_id: str) -> dict:
    cfg, root = ctx.config.runtime.git, ctx.project_root
    s = start.payload
    branch, source = s["target_branch"], s["target_ref"]
    original, target = s["original_head"], s["source_commit"]
    _require(cfg.ship_target_branch == branch and not cfg.ship_final_command.strip()
             and not cfg.landing_use_isolated_worktree and cfg.ship_candidate_strategy == "merge"
             and source.startswith(cfg.candidate_branch_prefix + "/") and s.get("pdd_id"))
    tag = f"pdd/{s['pdd_id']}-final"
    for ref in ("refs/heads/" + branch, "refs/heads/" + source, "refs/tags/" + tag):
        _git(root, "check-ref-format", ref)
    _require(_git(root, "symbolic-ref", "HEAD") == "refs/heads/" + branch
             and not _git(root, "--no-optional-locks", "status", "--porcelain", "-uno")
             and _git(root, "rev-parse", "--verify", "refs/heads/" + source) == target)
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply", "rebase-merge"):
        _require(not (root / _git(root, "rev-parse", "--git-path", marker)).exists())
    merged, parent, candidate, tree = _git(root, "show", "-s", "--format=%H %P %T", "HEAD").split()
    _require((parent, candidate) == (original, target) and original != target
             and _git(root, "rev-parse", target + "^{tree}") == tree)
    _git(root, "merge-base", "--is-ancestor", original, target)
    tagged = _git(root, "tag", "--list", tag)
    if tagged:
        _require(_git(root, "rev-parse", "--verify", "refs/tags/" + tag) == merged)
    if receipt:
        p = receipt.payload
        _require(tagged and p.get("final_commit") == merged and p.get("final_tag") == tag
                 and all(p.get(k) == v for k, v in s.items())
                 and (p.get("reconciliation") or {}).get("delivery_event_id") == blocked_id)
    return dict(original_head=original, delivered_commit=merged, final_tag=tag, tag_exists=bool(tagged),
                branch=branch, target_commit=target, delivery_event_id=blocked_id)


def preview(ctx: ProjectContext, scoped: list[ZfEvent], blocked: ZfEvent) -> dict:
    request, start, receipt = _original(scoped, blocked)
    return {**_proof(ctx, start, receipt, blocked.id), "action": "reconcile_delivery",
            "reason": "confirm_existing_merge", "owner": "human",
            "delivery_operation_id": request.payload["delivery_operation_id"]}


def reconcile(ctx: ProjectContext, writer: EventWriter, view: dict,
              body: dict, evidence: str) -> dict:
    """Called under goal-completion and main locks. Do not check out, merge or move a branch."""
    offset = writer.event_log.current_offset()
    events = writer.event_log.read_all()
    blocked = next((e for e in events if e.id == view["delivery_event_id"]), None)
    _require(blocked and body.get("acknowledged") is True and all(body.get(k) == view[k] for k in (
        "delivery_event_id", "delivery_operation_id", "original_head", "delivered_commit", "branch", "final_tag")))
    request, start, receipt = _original(events, blocked)
    _gate(ctx, events, request, blocked)
    proof = _proof(ctx, start, receipt, blocked.id)
    _require(all(view[k] == v for k, v in proof.items()))
    head = proof["delivered_commit"]
    source = start.payload["target_ref"]
    tag_action = "verify" if proof["tag_exists"] else "create"
    commands = (f"verify refs/heads/{proof['branch']} {head}\n"
                f"verify refs/heads/{source} {proof['target_commit']}\n"
                f"{tag_action} refs/tags/{proof['final_tag']} {head}\n")
    result = subprocess.run(["git", "update-ref", "--no-deref", "--stdin"], cwd=ctx.project_root,
                            input=commands, capture_output=True, text=True, env=git_env(), check=False)
    _require(result.returncode == 0)
    audit = dict(delivery_event_id=blocked.id, start_event_id=start.id, evidence=evidence, actor="web")
    if not receipt:
        receipt = writer.append(ZfEvent(type="ship.completed", origin="kernel", actor="zf-cli",
            causation_id=request.id, correlation_id=request.correlation_id, payload={
                **start.payload, "final_commit": head, "final_tag": proof["final_tag"],
                "completed_at": datetime.now(timezone.utc).isoformat(), "reconciliation": audit}),
            expected_offset=offset)
        # The append and settlement are separate durable boundaries. Another
        # writer may have invalidated the gate between them.
        offset = writer.event_log.current_offset()
        current = writer.event_log.read_all()
        _original(current, blocked)
        _gate(ctx, current, request, blocked)
        _proof(ctx, start, receipt, blocked.id)
    settled = writer.append(ZfEvent(type="run.delivery.settled", origin="kernel", actor="web",
        causation_id=request.id, correlation_id=request.correlation_id, payload={
            **request.payload, "ship_event_id": receipt.id, "ship_event_type": receipt.type,
            "ship_result": receipt.payload, "effect_state": "confirmed", "reconciliation": audit,
            "reason": "owner confirmed the verified existing merge"}), expected_offset=offset)
    return {"status": "reconciled", "delivery_event_id": settled.id}
