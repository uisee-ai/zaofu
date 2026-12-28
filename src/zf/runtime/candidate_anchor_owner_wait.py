"""Recognize a frozen Candidate anchor waiting on its admitted diagnosis owner."""

from collections import defaultdict
from functools import cached_property

from zf.core.events import ZfEvent
from zf.runtime.candidate_infrastructure_recovery import pending_candidate_infrastructure_diagnoses
from zf.runtime.candidate_plan_recovery import candidate_recovery_superseded
from zf.runtime.candidate_verification_authority import frozen_candidate_for_payload
from zf.runtime.run_continuation import human_decisions_block_action


class CandidateAnchorWaits:
    """Share the ledger indexes and pending recovery projection within one orphan sweep."""

    def __init__(self, events: list[ZfEvent]):
        self.events = events

    @cached_property
    def _kernel_events(self):
        by_run = defaultdict(list)
        for event in self.events:
            if event.origin == "kernel":
                run = event.payload.get("workflow_run_id") or event.payload.get("run_id") or event.correlation_id
                if run:
                    by_run[run].append(event)
        return by_run

    @cached_property
    def _gates(self):
        from zf.runtime.run_manager import _pending_human_decisions

        return _pending_human_decisions(self.events)

    @cached_property
    def _diagnoses(self):
        return pending_candidate_infrastructure_diagnoses(self.events)

    def _owner_gates(self, run_id: str, task_id: str = "") -> list[ZfEvent]:
        eligible = [e for e in self._kernel_events.get(run_id, [])
                    if e.type == "human.escalate" and e.actor == "run-manager"
                    and e.payload.get("checkpoint_id") and e.payload.get("decision_token")
                    and (e.payload.get("blocking_scope") == "run" or
                         (task_id and e.payload.get("blocking_scope") == "task"
                          and e.payload.get("task_id") == task_id))]
        if not eligible:
            return []
        pending = {gate["event_id"] for gate in self._gates}
        return [e for e in eligible if e.id in pending]

    def run_waiting(self, run_id: str) -> bool:
        return bool(self._owner_gates(run_id))

    @cached_property
    def _positions(self):
        return {event.id: i for i, event in enumerate(self.events)}

    def _mixed_plan_wait(self, scoped: list[ZfEvent], failure: ZfEvent, frozen: ZfEvent,
                         gates: list[ZfEvent]) -> bool:
        """A decision must own the current mixed failure or its exact failed replan."""
        task = frozen.payload["pdd_id"]
        generation = frozen.payload["task_map_generation"]
        current = [e for e in scoped[scoped.index(failure) + 1:]
                   if e.payload.get("pdd_id") == task and e.payload.get("task_map_generation") == generation]
        # A rejected publication has no trigger and cannot replace the prior Plan.
        rejected = {e.causation_id for e in scoped if e.type == "candidate.recovery.rejected"
                    and e.actor == "run-manager" and e.causation_id}
        marker = next((e for e in reversed(current) if e.type == "orchestrator.replan_requested"
                       and not (e.actor == "run-manager" and e.causation_id in rejected)), None)
        gate_ids = {e.id for e in gates if e.payload.get("pdd_id") == task}
        if not marker:
            return any(e.id in gate_ids and e.payload.get("failure_class") != "orphaned_task"
                       and failure.id in (e.payload.get("source_event_ids") or [])
                       and e.payload.get("candidate_event_id") == frozen.id for e in current)
        if (marker.payload.get("classification") != "oa_semantic_return_to_plan"
                or marker.payload.get("candidate_failure_id") != failure.id
                or marker.payload.get("candidate_event_id") != frozen.id):
            return False
        plan = next((e for e in reversed(current[current.index(marker) + 1:])
                     if e.type in {"prd.plan.failed", "prd.plan.passed"}), None)
        if not plan or plan.type != "prd.plan.failed":
            return False

        return bool(self.plan_owner(scoped, plan, task, generation, gate_ids))

    def plan_owner(self, scoped, plan, task, generation, gate_ids) -> ZfEvent | None:
        """Return the precise escalation linked to the failed planning attempt."""
        # The recommendation belongs to the worker. Only a kernel plan and
        # a subsequent kernel gate can bind its request to the failed Plan.
        requests = {}
        for event in scoped[scoped.index(plan) + 1:]:
            p = event.payload
            if event.actor != "run-manager" or p.get("failure_class") != "prd_plan_failed":
                continue
            if (event.type == "run.manager.action.planned" and plan.id in (p.get("source_event_ids") or [])
                    and p.get("request_id") and p.get("recovery_case_id")):
                requests[(p["request_id"], p["recovery_case_id"])] = self._positions[event.id]
            if event.id not in gate_ids:
                continue
            recommendation = str(p["checkpoint_id"]).removeprefix("recommendation:")
            index = self._positions.get(recommendation)
            if (index is None or index >= self._positions[event.id]
                    or p["checkpoint_id"] != "recommendation:" + recommendation
                    or recommendation not in (p.get("source_event_ids") or [])):
                continue
            source = self.events[index]
            body = source.payload
            request = requests.get((body.get("request_id"), body.get("recovery_case_id")))
            if (request is not None and request < index
                    and source.type == "run.manager.agent.recommendation" and source.actor == "run-manager"
                    and body.get("workflow_run_id") == plan.payload.get("workflow_run_id")
                    and body.get("pdd_id") == task and body.get("task_map_generation") == generation
                    and body.get("failure_class") == "prd_plan_failed"):
                return event
        return None

    @cached_property
    def _discovery_gates(self) -> set[str]:
        from zf.runtime.workflow_owner_wait import owner_waits

        return {g["event_id"] for g in owner_waits(self.events) if g["scope"] == "run"}

    def discovery_holds(self, run_id: str, task_id: str) -> bool:
        from zf.runtime.workflow_owner_wait import discovery_wait

        if not run_id or not task_id or not any(e.type == "flow.discovery.failed"
                                               for e in self._kernel_events.get(run_id, [])):
            return False
        return discovery_wait(self.events, run_id, task_id, self._discovery_gates)

    def holds(self, run_id: str, task_id: str) -> bool:
        if not run_id or not task_id:
            return False
        scoped = self._kernel_events.get(run_id, [])
        if any(e.type in {"run.goal.completed", "run.goal.failed", "run.aborted", "run.cancelled",
                          "run.failed", "run.completed"} for e in scoped):
            return False
        failure = next((e for e in reversed(scoped) if e.payload.get("pdd_id") == task_id and
                        e.type in {"test.failed", "verify.failed", "test.passed", "verify.passed"}), None)
        if (not failure or failure.type not in {"test.failed", "verify.failed"}
                or failure.payload.get("failure_kind") not in {"infra", "mixed"}):
            return False
        fanout = failure.payload.get("fanout_id")
        start = next((e for e in reversed(scoped) if e.type == "fanout.started"
                      and e.payload.get("pdd_id") == task_id
                      and e.payload.get("stage_id") == failure.payload.get("stage_id")), None)
        aggregate = next((e for e in scoped if e.id == failure.causation_id), None)
        candidate = next((e for e in reversed(scoped) if e.type == "candidate.ready"), None)
        if (not fanout or not failure.payload.get("stage_id")
                or not start or start.payload.get("fanout_id") != fanout
                or not aggregate or aggregate.type != "fanout.aggregate.completed"
                or aggregate.payload.get("fanout_id") != fanout or aggregate.payload.get("status") != "failed"
                or aggregate.payload.get("stage_id") != failure.payload["stage_id"]
                or aggregate.payload.get("pdd_id") != task_id or not candidate
                or candidate.payload.get("pdd_id") != task_id or start.payload.get("trigger_event_id") != candidate.id
                or not scoped.index(candidate) < scoped.index(start) < scoped.index(aggregate) < scoped.index(failure)
                or candidate_recovery_superseded(scoped, candidate, run_id)):
            return False
        try:
            frozen = frozen_candidate_for_payload(self.events, run_id, payload={"candidate_event_id": candidate.id})
        except (ValueError, KeyError):
            return False
        if (not frozen or frozen.origin != "kernel" or frozen.payload.get("status") != "frozen"
                or frozen.payload.get("pdd_id") != task_id or not frozen.payload.get("candidate_head_commit")
                or not frozen.payload.get("candidate_ref")
                or failure.payload.get("target_ref") != frozen.payload["candidate_ref"]
                or start.payload.get("target_ref") != frozen.payload["candidate_ref"]
                or any(not frozen.payload.get(key) or not all(e.payload.get(key) == frozen.payload[key]
                       for e in (failure, aggregate)) for key in ("task_map_generation", "plan_artifact_package_digest"))):
            return False

        # A bare orphan notice cannot perpetuate its own waiting condition.
        owners = self._owner_gates(run_id, task_id)
        if failure.payload.get("failure_kind") == "mixed":
            return bool(owners) and self._mixed_plan_wait(scoped, failure, frozen, owners)
        gate_ids = {e.id for e in owners}
        if not gate_ids:
            return False
        gates = [gate for gate in self._gates if gate["event_id"] in gate_ids]
        if not gates:
            return False
        return any(action.get("source_event_id") == failure.id and action.get("workflow_run_id") == run_id
                   and action.get("owner_route") == "run_manager" and action.get("action") == "diagnose-attention"
                   and human_decisions_block_action(gates, action, events=self.events)
                   for action in self._diagnoses)
