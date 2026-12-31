"""Read-only completion evidence matching; never a product admission gate."""
from pathlib import Path

from zf.core.events import ZfEvent
from zf.runtime.run_scope import event_run_id
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def completion_scope(event: ZfEvent, aliases: dict[str, str]) -> tuple[str, str]:
    explicit = str(event.payload.get("workflow_run_id") or "")
    run_id = (aliases.get(explicit, explicit) if explicit else
              event_run_id(event, aliases=aliases) or event.correlation_id
              or str(event.payload.get("run_id") or ""))
    return str(event.task_id or event.payload.get("task_id") or ""), run_id


def gate_matches_completion(gate: ZfEvent, done: ZfEvent, *, aliases: dict[str, str],
                            state_dir: Path) -> bool:
    scope = completion_scope(done, aliases)
    task_id = scope[0]
    if not task_id or completion_scope(gate, aliases) != scope:
        return False
    for key in ("task_map_generation", "contract_revision", "dispatch_id", "attempt_id",
                "candidate_generation", "target_commit"):
        if done.payload.get(key) and gate.payload.get(key) != done.payload[key]:
            return False
    if gate.type != "integration.queue.integrated":
        return True
    # Typed Task Pipeline completion cites the exact admitted integration
    # receipt. A global Verify pass or merely having a JSON file is insufficient.
    descriptor = done.payload.get("integration_receipt_ref")
    digest = done.payload.get("integration_receipt_digest")
    if (done.origin != "kernel" or gate.origin != "kernel"
            or done.payload.get("authority") != "task_integration_receipt"
            or done.payload.get("integration_event_id") != gate.id
            or done.causation_id != gate.id or not isinstance(descriptor, dict)
            or not digest or descriptor.get("sha256") != digest
            or gate.payload.get("receipt_ref") != descriptor
            or gate.payload.get("receipt_digest") != digest):
        return False
    try:
        body = hydrate_sidecar_ref(state_dir, descriptor).payload
    except (OSError, ValueError):
        return False
    return isinstance(body, dict) and body.get("task_id") == task_id and all(
        done.payload.get(k) and body.get(k) == done.payload[k]
        for k in ("workflow_run_id", "task_map_generation")
    )


class ParentSettlement:
    """Track the kernel's run-level proof for one admitted workflow container."""

    def __init__(self, accepted: ZfEvent):
        self.parent = accepted.task_id
        self.run_id = accepted.payload.get("workflow_run_id") or accepted.payload.get("run_id")
        self.goal_id = accepted.payload.get("goal_id")
        self.light_contract = (accepted.payload.get("run_contract_digest")
                               if accepted.payload.get("topology") == "light" else None)
        self.fanout_contract = (accepted.payload.get("run_contract_digest")
                                if accepted.payload.get("topology") == "fanout_reader" else None)
        self.closure: ZfEvent | None = None
        self.claim: ZfEvent | None = None
        self.pending: ZfEvent | None = None
        self.verify: ZfEvent | None = None
        self.judge: ZfEvent | None = None
        self.goal: ZfEvent | None = None
        self.doc: ZfEvent | None = None

    def _light_goal(self, event: ZfEvent) -> bool:
        """Light accepts the verified report without a separate product verdict."""
        data = event.payload
        if not self.verify or not self.light_contract:
            return False
        verified = self.verify.payload
        return bool(
            data.get("verification_batch_event_id") == self.verify.id
            and verified.get("candidate_head_commit", data["target_commit"]) == data["target_commit"]
            and self.light_contract == verified.get("run_contract_digest") == data.get("run_contract_digest")
            and data.get("task_map_generation")
            and data["task_map_generation"] == verified.get("task_map_generation")
            and data.get("source_event_id")
            and data.get("product_acceptance_required") is False
            and data.get("product_acceptance_verdict") == ""
        )

    def _fanout_goal(self, event: ZfEvent) -> bool:
        """Bind Goal admission to the current candidate, closure, and kernel claim."""
        if not self.fanout_contract or not self.verify or not self.closure or not self.claim:
            return False
        data, verified = event.payload, self.verify.payload
        closure, claim = self.closure.payload, self.claim.payload
        target, generation = data.get("target_commit"), data.get("task_map_generation")
        return bool(
            generation and all(row.get("task_map_generation") == generation for row in (verified, closure, claim))
            and all(row.get("candidate_head_commit") == target for row in (verified, closure, data))
            and all(row.get("goal_id") == self.goal_id for row in (closure, claim))
            # Frozen candidate receipts can omit the original invocation contract.
            and all(not row.get("run_contract_digest") or row["run_contract_digest"] == self.fanout_contract
                    for row in (verified, closure, claim, data))
            and closure.get("status") == "completed" and claim.get("target_commit") == target
            and self.claim.causation_id == claim.get("source_event_id") == self.closure.id
            and data.get("source_event_id") == self.closure.id
            and event.causation_id == data.get("claim_event_id") == self.claim.id
            and data.get("claim_id") and data["claim_id"] == claim.get("claim_id")
            and data.get("verification_batch_event_id") == self.verify.id
            and data.get("product_acceptance_required") is claim.get("product_acceptance_required") is True
            and data.get("product_acceptance_verdict") == claim.get("product_acceptance_verdict") == "passed"
            and data.get("product_acceptance_report_digest")
            and data["product_acceptance_report_digest"] == claim.get("product_acceptance_report_digest")
        )

    def _compat_judge(self, event: ZfEvent, terminal: ZfEvent) -> bool:
        data, goal = event.payload, terminal.payload
        if not self._light_goal(terminal) and not (
            self._fanout_goal(terminal)
            and data.get("candidate_head_commit") == goal["candidate_head_commit"]
            and data.get("product_acceptance_report_digest") == goal["product_acceptance_report_digest"]
        ):
            return False
        return (
            data.get("authority") == "compat_projection"
            and data.get("candidate_head_commit", goal["target_commit"]) == goal["target_commit"]
            and (not data.get("run_contract_digest")
                 or data["run_contract_digest"] == (self.light_contract or self.fanout_contract))
            and event.causation_id == data.get("source_event_id") == goal["source_event_id"]
            and data.get("task_map_generation") == goal["task_map_generation"]
            and data.get("product_acceptance_required") is goal["product_acceptance_required"]
            and data.get("product_acceptance_verdict") == goal["product_acceptance_verdict"]
            and data.get("goal_id") == self.goal_id
            and data.get("target_commit") == goal["target_commit"]
            and data.get("verdict") == "passed" and data.get("status") == "completed"
        )

    def _ordered_goal(self, event: ZfEvent) -> bool:
        # The kernel may admit Goal before publishing its compatibility Judge.
        # Neither order authorizes the task move until both records match.
        if not self.judge:
            return self._light_goal(event) or self._fanout_goal(event)
        if (self.fanout_contract and self.closure) or (
            (self.fanout_contract or self.light_contract) and self.judge.payload.get("authority") == "compat_projection"
        ):
            return self._compat_judge(self.judge, event)
        return event.payload.get("product_acceptance_verdict") == "passed"

    def _terminal_link(self, event: ZfEvent) -> bool:
        data = event.payload
        return bool(
            self.goal and event.task_id == self.parent and event.origin == "kernel"
            and data.get("task_id", self.parent) == self.parent
            and data.get("run_id", self.run_id) == self.run_id
            and data.get("source") == "workflow_run_terminal"
            and data.get("workflow_run_id") == self.run_id
            and data.get("trigger_event") == self.goal.type
            and data.get("trigger_event_id") == self.goal.id
            and all(data[k] == self.goal.payload.get(k) for k in (
                "goal_id", "target_commit", "task_map_generation", "candidate_generation"
            ) if k in data)
        )

    def confirmed_move(self, receipt: ZfEvent) -> str | None:
        """The kernel writes this task-specific receipt after the status change."""
        refs = receipt.payload.get("evidence_refs")
        if (self.pending and self.goal and self._terminal_link(receipt)
                and receipt.causation_id == self.pending.id
                and isinstance(refs, list) and self.goal.id in refs):
            move_id = self.pending.id
            self.pending = self.goal = self.judge = self.verify = self.closure = self.claim = self.doc = None
            return move_id
        return None

    def observe(self, event: ZfEvent, task_id: str) -> bool:
        """Defer workflow terminal moves until their task-specific receipt arrives."""
        if event.origin != "kernel":
            return False
        payload = event.payload
        if not self.run_id or any(
            payload.get(k) and payload[k] != self.run_id for k in ("workflow_run_id", "run_id")
        ):
            return False
        if not task_id:
            if event.type in {"test.passed", "judge.passed", "run.goal.completed"}:
                self.pending = None
            if event.type in {"candidate.ready", "test.failed", "verify.failed", "judge.failed",
                              "run.goal.failed", "run.goal.blocked"}:
                self.pending = self.verify = self.closure = self.claim = self.judge = self.goal = self.doc = None
                return False
            target = payload.get("target_commit")
            if event.type == "test.passed":
                self.verify = event if target and payload.get("status") == "completed" else None
                self.closure = self.claim = self.judge = self.goal = self.doc = None
            elif self.fanout_contract and event.type in {
                "goal.closure.synthesized", "goal.closure.superseded", "goal.closure.rejected", "goal.closure.blocked",
            }:
                self.pending = None
                self.closure = event if self.verify and event.type == "goal.closure.synthesized" else None
                self.claim = self.judge = self.goal = self.doc = None
            elif event.type == "run.goal.completion.claimed" and self.closure:
                self.claim = event
                self.judge = self.goal = self.doc = None
            elif event.type == "judge.passed":
                if self.goal and self._compat_judge(event, self.goal):
                    self.judge = event
                    return False
                self.goal = self.doc = None
                self.judge = event if (
                    self.verify and target == self.verify.payload.get("target_commit")
                    and payload.get("goal_id") == self.goal_id
                    and payload.get("verdict") == "passed"
                    and payload.get("status", "completed") == "completed"
                    and (
                        payload.get("product_acceptance_verdict", "passed") == "passed"
                        or (self.light_contract and payload.get("authority") == "compat_projection"
                            and payload.get("product_acceptance_required") is False
                            and payload.get("product_acceptance_verdict") == "")
                    )
                ) else None
            elif event.type == "run.goal.completed":
                self.doc = None
                self.goal = event if (
                    self.verify and target == self.verify.payload.get("target_commit")
                    and target == payload.get("verified_target_commit") == payload.get("candidate_head_commit", target)
                    and payload.get("verification_batch_event_id", self.verify.id) == self.verify.id
                    and payload.get("goal_id") == self.goal_id
                    and self._ordered_goal(event)
                ) else None
            return False

        if not self.goal or not self.judge or task_id != self.parent or payload.get("task_id", task_id) != task_id:
            return False
        if event.type == "task.doc.updated":
            self.doc = event if payload.get("source_event") == self.goal.type else None
        if event.type != "task.status_changed" or payload.get("to") != "done":
            return False
        if any(payload.get(k) and payload[k] != self.goal.payload.get(k)
               for k in ("goal_id", "target_commit", "task_map_generation", "candidate_generation")):
            self.pending = self.goal = self.doc = None
            return False
        if self._light_goal(self.goal) or (
            payload.get("source") == "workflow_run_terminal" and self._fanout_goal(self.goal)
        ):
            if self._terminal_link(event) and event.causation_id == self.goal.id:
                self.pending = event
            return False
        # EventWriter links the move to the preceding task-local projection,
        # not to the run-scoped terminal, which has no task ID.
        valid = (
            payload.get("source") == "reactor_move" and payload.get("trigger_event") == self.goal.type
            and (event.causation_id == self.goal.id or (self.doc is not None and event.causation_id == self.doc.id))
        )
        self.goal = self.doc = None
        if self.closure:
            self.closure = self.claim = self.judge = None
        return valid
