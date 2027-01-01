"""Operator checkpoints for a held Judge, candidate approval and delivery sign-off."""

from __future__ import annotations

from zf.core.config.project_context import ProjectContext
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.state.locks import locked_path
from zf.runtime.delivery_phase import APPROVAL_FIELDS, pending_checks, receipt_issue
from zf.runtime.goal_evidence_recovery import GoalEvidenceRecovery
from zf.runtime.run_admission import fold_terminal_run_scope
from zf.runtime.run_contract import evaluate_run_contract_resume_policy
from zf.runtime.ship_worktree import exact_delivery_current

DELIVERY_CHECKPOINTS = {
    "goal.closure.blocked", "goal.closure.rejected", "flow.goal.closed",
    "run.goal.completion.claimed", "run.goal.completion.rejected",
    "run.goal.completion.blocked", "run.delivery.failed", "run.delivery.blocked",
    "run.delivery.requested", "run.delivery.settled", "run.delivery.reviewed", "run.delivery.approved",
}


def delivery_checkpoint(scoped: list[ZfEvent], hold: ZfEvent) -> tuple[dict, dict]:
    """Validate the event chain without authorizing a delivery or reading Git."""
    p = hold.payload
    claim = next((e for e in reversed(scoped) if e.type == "run.goal.completion.claimed"), None)
    settled = next((e for e in reversed(scoped) if e.type == "run.delivery.settled"), None)
    closure = next((e for e in reversed(scoped) if e.type == "flow.goal.closed"), None)
    if (not claim or not settled or not closure or not p.get("claim_id")
            or not p.get("task_map_generation") or hold.causation_id != claim.id
            or settled.id != p.get("delivery_event_id") or receipt_issue(settled, claim.payload)
            or closure.payload.get("closure_fact_digest") != claim.payload.get("closure_fact_digest")
            or any(claim.payload.get(k) != p.get(k) for k in ("claim_id", "target_commit", "task_map_generation"))):
        return {"reason": "stale_delivery"}, {}
    checks = closure.payload.get("post_delivery_claims") or {}
    pending = pending_checks(claim.payload)
    if (not pending or not isinstance(checks, dict) or sorted(checks) != pending
            or any(not isinstance(check, dict) or check.get("owner") != "human" for check in checks.values())):
        return {"reason": "delivery_phase_mismatch"}, {}
    ship = settled.payload["ship_result"]
    return dict(branch=ship["target_branch"], delivered_commit=ship["final_commit"],
                  delivery_event_id=settled.id, delivery_operation_id=settled.payload["delivery_operation_id"],
                  task_map_generation=p["task_map_generation"], claim_id=p["claim_id"],
                  checks=checks, owner="human"), ship


class DeliveryReview:
    def __init__(self, context: ProjectContext, log: EventLog):
        self.context = context
        self.log = log

    def snapshot(self, run: str) -> dict:
        events = self.log.read_all_readonly()
        scoped = [e for e in events if e.origin == "kernel"
                  and (e.payload.get("workflow_run_id") or e.payload.get("run_id") or e.correlation_id) == run]
        current = next((e for e in reversed(scoped) if e.type in DELIVERY_CHECKPOINTS), None)
        if not current:
            return {}
        aliases, terminal = fold_terminal_run_scope(events)
        if aliases.get(run, run) in terminal:
            return {}
        p = current.payload
        result = {"run_id": run, "event_id": current.id, "phase": current.type,
                  "target_commit": p.get("target_commit") or p.get("candidate_head_commit"),
                  "reason": p.get("summary") or p.get("reason"), "owner": "operator"}
        if current.type == "flow.goal.closed":
            return {**result, "owner": "judge"} if p.get("review_supplement") else {}
        if current.type in {"run.delivery.reviewed", "run.delivery.approved", "run.goal.completion.claimed", "run.delivery.requested"}:
            return {}
        if current.type == "run.goal.completion.blocked":
            if p.get("blockers") == ["pre_delivery_human_approval"]:
                return self._candidate(scoped, current, result)
            if p.get("blockers") == ["post_delivery_human_review"]:
                return self._delivery(scoped, current, result)
            if "delivery_failed" not in (p.get("blockers") or []):
                return {**result, "reason": ", ".join(p.get("blockers") or [])}
        if current.type in {"run.goal.completion.blocked", "run.delivery.failed", "run.delivery.blocked"}:
            failed = next((e for e in reversed(scoped) if e.type in {"run.delivery.failed", "run.delivery.blocked"}
                           and e.payload.get("claim_id") == p.get("claim_id")), current)
            if failed.payload.get("effect_state") == "unknown":
                from zf.runtime.delivery_reconciliation import preview
                try:
                    return {**result, "phase": failed.type, **preview(self.context, scoped, failed)}
                except (ValueError, KeyError, OSError):
                    return {**result, "phase": failed.type, "reason": "delivery_reconciliation_unproven"}
            ship = failed.payload.get("ship_result") or {}
            reason = (ship.get("blockers") or ship.get("reason") or failed.payload.get("error")
                      or failed.payload.get("reason"))
            return {**result, "phase": failed.type, "reason": ", ".join(map(str, reason)) if isinstance(reason, list)
                    else str(reason or "")}
        if current.type == "run.delivery.settled":
            return {}
        if current.type == "goal.closure.blocked":
            try:
                preview = GoalEvidenceRecovery(self.context, self.log, None).review(
                    current.id, apply=False, operator_evidence="preview")
            except (ValueError, KeyError, OSError) as exc:
                return {**result, "unavailable": str(exc)}
            return {**result, "action": "request_review", "new_inputs": preview.get("new_inputs", {})}
        return result

    def _candidate(self, scoped: list[ZfEvent], hold: ZfEvent, result: dict) -> dict:
        from zf.runtime.ship_worktree import _run_git

        claim = next((e for e in reversed(scoped) if e.type == "run.goal.completion.claimed"), None)
        p = hold.payload
        if (not claim or hold.causation_id != claim.id or p.get("claim_event_id") != claim.id
                or not all(p.get(k) for k in APPROVAL_FIELDS)
                or p["branch"] != self.context.config.runtime.git.ship_target_branch):
            return {**result, "reason": "stale_delivery"}
        candidate = _run_git(self.context.project_root, "rev-parse", "--verify", "--end-of-options",
                             p["candidate_ref"] + "^{commit}")
        if candidate.returncode or candidate.stdout.strip() != p["target_commit"]:
            return {**result, "reason": "candidate_commit_mismatch"}
        return {**result, **{k: p[k] for k in APPROVAL_FIELDS}, "action": "approve_delivery",
                "reason": "pre_delivery_human_approval", "owner": "human"}

    def _delivery(self, scoped: list[ZfEvent], hold: ZfEvent, result: dict) -> dict:
        receipt, ship = delivery_checkpoint(scoped, hold)
        if not ship:
            return {**result, **receipt}
        result.update(receipt)
        if not exact_delivery_current(self.context.project_root, ship, hold.payload["target_commit"],
                                      self.context.config.runtime.git.ship_target_branch):
            return {**result, "reason": "delivery_commit_mismatch"}
        return {**result, "action": "confirm_delivery"}

    def apply(self, body: dict) -> dict:
        note = body.get("evidence")
        if not isinstance(note, str) or not 1 <= len(note.strip()) <= 2000:
            raise ValueError("evidence_required")
        ctx = self.context
        with locked_path(ctx.state_dir / "locks" / "goal-completion.lock"):
            view = self.snapshot(str(body.get("run_id") or ""))
            if not view.get("action") or any(not body.get(k) or view.get(k) != body[k]
                                              for k in ("run_id", "event_id", "target_commit", "action")):
                raise ValueError("stale_review")
            policy = evaluate_run_contract_resume_policy(ctx.config, config_path=ctx.config_path,
                                                         project_root=ctx.project_root, state_dir=ctx.state_dir)
            if policy["status"] == "STOP":
                raise ValueError("run_contract_changed")
            writer = EventWriter(self.log, default_origin="kernel")
            if view["action"] == "request_review":
                return GoalEvidenceRecovery(ctx, self.log, writer).review(
                    view["event_id"], apply=True, operator_evidence=note.strip())
            if view["action"] == "reconcile_delivery":
                from zf.runtime.delivery_reconciliation import reconcile
                from zf.runtime.ship import MainLock, MainLockBusy
                try:
                    with MainLock(ctx.state_dir / "locks" / "main.lock"):
                        return reconcile(ctx, writer, view, body, note.strip())
                except MainLockBusy as exc:
                    raise ValueError("delivery_busy") from exc
            if view["action"] == "approve_delivery":
                if body.get("acknowledged") is not True or body.get("branch") != view["branch"]:
                    raise ValueError("explicit_delivery_approval_required")
                self._verify_gate(view)
                event = writer.append(ZfEvent(
                    type="run.delivery.approved", actor="web", correlation_id=view["run_id"],
                    causation_id=view["event_id"], payload={**{k: view[k] for k in APPROVAL_FIELDS},
                                                            "workflow_run_id": view["run_id"], "evidence": note.strip()}))
                return {"status": "approved", "approval_event_id": event.id}
            if (body.get("acknowledged") is not True or body.get("delivery_event_id") != view["delivery_event_id"]
                    or body.get("reviewed_claim_ids") != sorted(view["checks"])):
                raise ValueError("explicit_delivery_confirmation_required")
            self._verify_gate(view)
            event = ZfEvent(type="run.delivery.reviewed", actor="web", correlation_id=view["run_id"],
                            causation_id=view["delivery_event_id"], payload={
                                **{k: view[k] for k in ("run_id", "claim_id", "delivery_operation_id",
                                                       "delivery_event_id", "target_commit", "task_map_generation")},
                                "workflow_run_id": view["run_id"], "reviewed_claim_ids": sorted(view["checks"]),
                                "evidence": note.strip(),
                            })
            writer.append(event)
            return {"status": "reviewed", "review_event_id": event.id}

    def _verify_gate(self, view: dict) -> None:
        """Recompute blockers under the completion lock, excluding only duplicate waiting notices."""
        from zf.runtime.run_contract import load_run_contract
        from zf.runtime.run_manager import run_goal_completion_gate_event

        before = view["action"] == "approve_delivery"
        blocker = "pre_delivery_human_approval" if before else "post_delivery_human_review"
        events = [e for e in self.log.read_all() if not (
            e.type == "run.goal.completion.blocked" and e.payload.get("claim_id") == view["claim_id"]
            and e.payload.get("blockers") == [blocker])]
        claim = next(e for e in reversed(events) if e.type == "run.goal.completion.claimed"
                     and e.payload.get("claim_id") == view["claim_id"])
        contract = load_run_contract(self.context.state_dir) or {}
        protocols = contract.get("protocols") or {}
        outcome = run_goal_completion_gate_event(
            events, claim=claim, delivery_policy=(protocols.get("goal_closure") or {}).get("delivery_policy") or "ship_candidate",
            required_operation_ids=(protocols.get("workflow_operation") or {}).get("required_operation_ids") or [],
            run_contract=contract, state_dir=self.context.state_dir)
        if (not outcome or outcome.type != "run.goal.completion.blocked"
                or outcome.payload.get("blockers") != [blocker]
                or (before and any(outcome.payload.get(k) != view[k] for k in APPROVAL_FIELDS))
                or (not before and outcome.payload.get("delivery_event_id") != view["delivery_event_id"])):
            raise ValueError("stale_review")
