"""Bounded operator recovery actions.

Agents select the remedy. The kernel checks prerequisites, records the request,
and prevents duplicate transitions. Each action retains its own recovery guard.
"""

from __future__ import annotations

import json

from zf.core.events.model import ZfEvent
from zf.core.events.module_parity import is_module_parity_scan_completed_event

RECOVERY_ACTIONS = (
    "task-requeue",
    "child-rebuild",
    "stage-retrigger",
    "stage-replan-new-generation",
    "fanout-aggregate-rebuild",
    "rescan-grant",
)

_RETRIGGERABLE = frozenset({
    "task_map.ready", "candidate.ready", "lane.stage.completed", "flow.goal.closed",
    "flow.discovery.requested", "flow.discovery.completed", "flow.gap_plan.ready",
})
_UPSTREAM_LINEAGE_REBUILD_REASONS = frozenset({
    "blocking Goal closure has no current Plan Artifact Package",
    "current task-map generation has no pinned goal claim set",
})
_RESCAN_GRANT_COOLDOWN_S = 1800.0


class RecoveryActionsMixin:
    def _recovery_failed(
        self, requested, action, requested_action, reason, status_code=422,
    ) -> dict:
        return self._failed(
            requested=requested,
            action=action,
            requested_action=requested_action,
            task_id=None,
            reason=reason,
            status_code=status_code,
            status="failed",
        )

    def _recovery_ok(
        self, requested, event, action, requested_action, extra,
    ) -> dict:
        self._completed(
            requested=requested,
            event=event,
            action=action,
            requested_action=requested_action,
            status="applied",
            task_id=None,
            extra=extra,
        )
        return {
            "ok": True,
            "status": "applied",
            "action": action,
            "requested_action": requested_action,
            "event_id": event.id,
            **extra,
        }

    def _recovery_fanout_manifest(self, fanout_id: str) -> dict:
        try:
            manifest = json.loads(
                (
                    self.state_dir
                    / "fanouts"
                    / fanout_id
                    / "manifest.json"
                ).read_text(encoding="utf-8")
            )
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return manifest if isinstance(manifest, dict) else {}

    # -- 前置条件所需的账本视图(纯读) --------------------------------

    def _latest_child_state_for_task(self, task_id: str) -> tuple[str, str, str]:
        """返回 (state, child_id, fanout_id)。"""
        state, child, fanout = "none", "", ""
        for event in self.writer.event_log.read_all():
            payload = event.payload if isinstance(event.payload, dict) else {}
            tid = str(payload.get("task_id") or event.task_id or "")
            if tid != task_id:
                continue
            if event.type == "fanout.child.dispatched":
                state, child = "inflight", str(payload.get("child_id") or "")
                fanout = str(payload.get("fanout_id") or "")
            elif event.type == "fanout.child.completed":
                state, child = "completed", str(payload.get("child_id") or "")
                fanout = str(payload.get("fanout_id") or "")
            elif event.type == "fanout.child.failed":
                state, child = "failed", str(payload.get("child_id") or "")
                fanout = str(payload.get("fanout_id") or "")
        return state, child, fanout

    def _task_status(self, task_id: str) -> tuple[str, str]:
        from zf.core.task.store import TaskStore

        task = TaskStore(self.state_dir / "kanban.json").get(task_id)
        if task is None:
            return "", ""
        return str(task.status or ""), str(task.assigned_to or "")

    # -- 动词 ---------------------------------------------------------

    def _task_requeue_action(
        self, *, requested: ZfEvent, action: str, requested_action: str, payload: dict,
    ) -> dict:
        task_id = str(payload.get("task_id") or "").strip()
        if not task_id:
            return self._recovery_failed(
                requested, action, requested_action, "task_id is required",
            )
        status, assignee = self._task_status(task_id)
        if status != "in_progress":
            return self._recovery_failed(
                requested, action, requested_action,
                f"precondition failed: task status is {status!r}, not in_progress",
                409,
            )
        child_state, child_id, _fanout_id = self._latest_child_state_for_task(task_id)
        if child_state == "inflight":
            return self._recovery_failed(
                requested, action, requested_action,
                f"precondition failed: live fanout child {child_id} carries this task",
                409,
            )
        emitted = self.writer.append(ZfEvent(
            type="task.requeued",
            actor=self.actor,
            task_id=task_id,
            payload={
                "task_id": task_id,
                "from_status": status,
                "to_status": "backlog",
                "assignee": assignee,
                "reason": str(payload.get("reason") or "recovery: wip_without_carrier"),
                "recovery_action": action,
            },
            causation_id=requested.id,
        ))
        return self._recovery_ok(requested, emitted, action, requested_action, {
            "task_id": task_id, "child_state": child_state,
        })

    def _child_rebuild_action(
        self, *, requested: ZfEvent, action: str, requested_action: str, payload: dict,
    ) -> dict:
        if any(payload.get(k) for k in ("fanout_id", "fanout_child_id", "target_operation_id")):
            from zf.runtime.reader_rebuild_admission import reader_rebuild_error, reader_rebuild_key
            events = self.writer.event_log.read_all()
            error = reader_rebuild_error(self.state_dir, events, payload,
                                         web_request_id=requested.id if self.actor == "web" else "",
                                         config=self.config if self.actor == "run-manager" else None)
            if error:
                return self._recovery_failed(requested, action, requested_action, error, 409)
            try:
                key = reader_rebuild_key(events, payload)
            except ValueError as exc:
                return self._recovery_failed(requested, action, requested_action, str(exc), 409)
            action_id = f"child-rebuild-{requested.id}"
            emitted = self.writer.append(ZfEvent(
                type="repair.action.requested", actor=self.actor, origin="kernel",
                correlation_id=payload["workflow_run_id"], causation_id=requested.id,
                payload={**{k: payload[k] for k in (
                    "fanout_id", "fanout_child_id", "workflow_run_id",
                    "target_operation_id", "first_wait_event_id", "active_attempt_id", "source_event_id",
                    "reader_method_digest") if k in payload},
                    "action_id": action_id, "kind": "rerun_fanout_child",
                    "recovery_action": action,
                    **({"browser_probe_id": payload["browser_probe_id"]} if payload.get("browser_probe_id") else {}),
                    "idempotency_key": key,
                    **({k: payload[k] for k in ("retry_after_rejection_event_id", "approval_ref")}
                       if payload.get("retry_after_rejection_event_id") else {}),
                    "reason": str(payload.get("reason") or "retry the exact failed Reader")},
            ))
            return self._recovery_ok(requested, emitted, action, requested_action,
                {"fanout_id": payload["fanout_id"], "repair_action_id": action_id})
        task_id = str(payload.get("task_id") or "").strip()
        if not task_id:
            return self._recovery_failed(
                requested, action, requested_action, "task_id is required",
            )
        status, _ = self._task_status(task_id)
        if status in ("done", ""):
            return self._recovery_failed(
                requested, action, requested_action,
                f"precondition failed: task status {status!r}",
                409,
            )
        child_state, child_id, fanout_id = self._latest_child_state_for_task(task_id)
        if child_state == "inflight":
            return self._recovery_failed(
                requested, action, requested_action,
                f"precondition failed: child {child_id} still in flight",
                409,
            )
        if child_state == "none":
            return self._recovery_failed(
                requested, action, requested_action,
                "precondition failed: no prior fanout child to rebuild from",
                409,
            )
        action_id = f"child-rebuild-{requested.id}"
        emitted = self.writer.append(ZfEvent(
            type="repair.action.requested",
            actor=self.actor,
            task_id=task_id,
            payload={
                "action_id": action_id,
                "kind": "rerun_fanout_child",
                "idempotency_key": (
                    f"child-rebuild:{fanout_id}:{child_id}:{requested.id}"
                ),
                "task_id": task_id,
                "fanout_id": fanout_id,
                "fanout_child_id": child_id,
                "reason": str(
                    payload.get("reason")
                    or f"recovery: rebuild carrier for dead child {child_id}"
                ),
                "recovery_action": action,
            },
            causation_id=requested.id,
        ))
        return self._recovery_ok(requested, emitted, action, requested_action, {
            "task_id": task_id,
            "dead_child": child_id,
            "fanout_id": fanout_id,
            "repair_action_id": action_id,
        })

    def _stage_retrigger_action(
        self, *, requested: ZfEvent, action: str, requested_action: str, payload: dict,
    ) -> dict:
        from zf.runtime.reader_replan_feedback import bind_operator_feedback, operator_feedback

        try:
            feedback = operator_feedback(payload)
        except ValueError as exc:
            return self._recovery_failed(requested, action, requested_action, str(exc))
        source_event_id = str(payload.get("source_event_id") or "").strip()
        if not source_event_id:
            return self._recovery_failed(
                requested, action, requested_action, "source_event_id is required",
            )
        events = self.writer.event_log.read_all()
        source = None
        for event in events:
            if event.id == source_event_id:
                source = event
                break
        if source is None:
            return self._recovery_failed(
                requested, action, requested_action,
                f"source event {source_event_id} not found", 404,
            )
        registered_reader_trigger = any(
            stage.topology == "fanout_reader" and stage.trigger == source.type
            for stage in getattr(getattr(self.config, "workflow", None), "stages", [])
        )
        if source.type not in _RETRIGGERABLE and not registered_reader_trigger:
            return self._recovery_failed(
                requested, action, requested_action,
                f"{source.type} is not a retriggerable driving event",
            )
        if payload.get("restore_completed_tasks"):
            from zf.runtime.terminal_completion_restore import execute

            return execute(self, source, payload, requested, requested_action)
        if source.type == "flow.gap_plan.ready":
            if source.origin != "kernel":
                return self._recovery_failed(
                    requested, action, requested_action, "flow gap plan must originate from kernel",
                )
            outcomes = [
                event.type for event in events
                if event.type in {"task_map.amend.failed", "task_map.amended"}
                and event.origin == "kernel"
                and isinstance(event.payload, dict)
                and event.payload.get("source_event_id") == source_event_id
            ]
            if "task_map.amend.failed" not in outcomes or "task_map.amended" in outcomes:
                return self._recovery_failed(
                    requested, action, requested_action,
                    "flow gap plan must have a failed, not already completed, amendment",
                )
        for event in events:
            body = event.payload if isinstance(event.payload, dict) else {}
            if str(body.get("redrive_of") or "") == source_event_id:
                if payload.get("reuse_completed_plan") and body.get("completion_reuse_ref"):
                    if payload.get("dry_run"):
                        break
                    if payload.get("repair_task_refs"):
                        from zf.core.state.locks import locked_path
                        from zf.runtime.plan_completion_reuse import apply

                        try:
                            with locked_path(self.state_dir / "locks" / "plan-output-recovery"):
                                apply(self, source, payload, requested)
                        except (ValueError, OSError) as exc:
                            return self._recovery_failed(requested, action, requested_action, str(exc), 409)
                        return self._recovery_ok(requested, event, action, requested_action, {
                            "retriggered_event_id": event.id, "source_event_id": source.id,
                            "reason": "repaired completed reuse TaskRefs without another trigger"})
                return self._recovery_failed(
                    requested, action, requested_action,
                    f"already retriggered by {event.id}", 409,
                )
        base = dict(source.payload if isinstance(source.payload, dict) else {})
        from zf.runtime.candidate_freeze_recovery_identity import bind_retrigger_snapshot
        from zf.runtime.plan_declared_inputs import supplemental_plan_inputs

        try:
            bind_retrigger_snapshot(events, source, base)
        except ValueError as exc:
            return self._recovery_failed(requested, action, requested_action, str(exc), 409)
        try:
            supplemental = supplemental_plan_inputs(
                self.state_dir, payload, request_id=requested.id)
        except (ValueError, OSError) as exc:
            return self._recovery_failed(requested, action, requested_action, str(exc))
        if payload.get("reuse_completed_plan"):
            from zf.core.state.locks import locked_path
            from zf.runtime.plan_completion_reuse import apply, preview

            try:
                with locked_path(self.state_dir / "locks" / "plan-output-recovery"):
                    if payload.get("dry_run"):
                        return {"ok": True, "action": action, "manifest": preview(self, source)}
                    base = apply(self, source, payload, requested)
            except (ValueError, OSError) as exc:
                return self._recovery_failed(requested, action, requested_action, str(exc), 409)
        elif payload.get("repair_plan_output"):
            from zf.core.state.locks import locked_path
            from zf.runtime.plan_output_recovery import repair_plan_output

            try:
                with locked_path(self.state_dir / "locks" / "plan-output-recovery"):
                    base = repair_plan_output(self, source, payload, requested)
            except (ValueError, OSError) as exc:
                return self._recovery_failed(requested, action, requested_action, str(exc), 409)
        elif payload.get("refresh_plan_bindings"):
            from zf.core.state.locks import locked_path
            from zf.runtime.plan_binding_recovery import refresh_plan_bindings

            try:
                with locked_path(self.state_dir / "locks" / "plan-output-recovery"):
                    base = refresh_plan_bindings(self, source, payload, requested)
            except (ValueError, OSError) as exc:
                return self._recovery_failed(requested, action, requested_action, str(exc), 409)
        elif payload.get("retain_completed_task_ids"):
            return self._recovery_failed(
                requested, action, requested_action, "completion retention requires a Plan output repair")
        if supplemental:
            base['artifact_refs'] = [*base.get('artifact_refs', []), *supplemental]
        base["redrive_of"] = source_event_id
        base["rework_of"] = source_event_id  # 代际:retrigger 不是 replay
        trigger = ZfEvent(
            type=source.type,
            actor=self.actor,
            task_id=source.task_id,
            payload=base,
            causation_id=requested.id,
            correlation_id=source.correlation_id,
        )
        if "operator_feedback" in payload:
            bind_operator_feedback(trigger, feedback, request_id=requested.id)
        from zf.runtime.reader_shadow_recovery import retain_shadow_as_observation

        retain_shadow_as_observation(
            trigger, events, approval_ref=str(payload.get("approval_ref") or ""),
            request_id=requested.id,
        )
        emitted = self.writer.append(trigger)
        return self._recovery_ok(requested, emitted, action, requested_action, {
            "retriggered_event_id": emitted.id,
            "source_event_id": source_event_id,
            "event_type": source.type,
        })

    def _stage_replan_new_generation_action(
        self, *, requested: ZfEvent, action: str, requested_action: str, payload: dict,
    ) -> dict:
        if {"resume_planner_handoff_event_id", "planner_admitted_event_id", "planner_control_sha256", "retry_cancelled_critic_event_id", "retry_critic_handoff_event_id"}.intersection(payload):
            from zf.runtime.critic_handoff_retry import apply_critic_recovery
            return apply_critic_recovery(self, requested, action, requested_action, payload)
        from zf.runtime.candidate_media_review import KEY
        if KEY in payload and (self.actor != 'operator' or not payload.get('repaired_failure_event_id')
                               or payload.get('review_only') or payload.get('orchestrator_decision_event_id')):
            return self._recovery_failed(requested, action, requested_action,
                'Candidate media review requires an owner-controlled Reader repair', 409)
        if payload.get('review_only') is True:
            from zf.runtime.plan_critic_reassessment import apply_reassessment
            return apply_reassessment(self, requested, action, requested_action, payload)
        if payload.get("repaired_failure_event_id"):
            if "input_task_ids" in payload:
                return self._recovery_failed(
                    requested, action, requested_action,
                    "fixed-input repair cannot change input task scope; use an authorized new generation", 409,
                )
            from zf.core.state.locks import locked_path
            from zf.runtime.reader_stage_recovery import repaired_reader_stage_trigger
            with locked_path(self.state_dir / "locks" / "reader-stage-recovery"):
                try:
                    trigger = repaired_reader_stage_trigger(
                        self.state_dir, self.config, self.writer.event_log.read_all(), payload, requested)
                    from zf.runtime.reader_failure_repair import retire_misrouted_readers
                    retire_misrouted_readers(self, self.writer.event_log.read_all(), payload, requested)
                except (ValueError, OSError) as exc:
                    return self._recovery_failed(requested, action, requested_action, str(exc), 409)
                emitted = self.writer.append(trigger)
                return self._recovery_ok(requested, emitted, action, requested_action, {
                    "stage_trigger_event_id": emitted.id,
                    "repaired_failure_event_id": payload["repaired_failure_event_id"],
                })
        escalation_event_id = str(
            payload.get("escalation_event_id") or ""
        ).strip()
        approval_ref = str(payload.get("approval_ref") or "").strip()
        if not escalation_event_id or not approval_ref:
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                "escalation_event_id and approval_ref are required",
            )
        from zf.runtime.reader_replan_feedback import (
            bind_operator_feedback, input_task_ids, operator_feedback,
        )

        try:
            feedback = operator_feedback(payload)
            input_scope = input_task_ids(payload)
        except ValueError as exc:
            return self._recovery_failed(requested, action, requested_action, str(exc))
        events = self.writer.event_log.read_all()
        escalation = next(
            (event for event in events if event.id == escalation_event_id),
            None,
        )
        escalation_payload = (
            escalation.payload
            if escalation is not None and isinstance(escalation.payload, dict)
            else {}
        )
        if escalation is None or escalation.type != "human.escalate":
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                f"human escalation {escalation_event_id!r} was not found",
                404,
            )
        if str(escalation_payload.get("failure_class") or "") != (
            "stage_replan_cap_exhausted"
        ):
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                "escalation is not a stage_replan_cap_exhausted failure",
                409,
            )
        if "start_new_generation" not in {
            str(item) for item in escalation_payload.get("allowed_actions") or []
        }:
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                "escalation does not authorize start_new_generation",
                409,
            )
        source_event_id = str(
            escalation_payload.get("source_event_id")
            or escalation.causation_id
            or ""
        ).strip()
        source = next(
            (event for event in events if event.id == source_event_id),
            None,
        )
        if source is None:
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                f"stage failure {source_event_id!r} was not found",
                404,
            )
        from zf.runtime.run_scope import resolve_run_for_event

        run_id = resolve_run_for_event(events, escalation) or (
            resolve_run_for_event(events, source)
        )
        if not run_id:
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                "stage failure has no canonical workflow Run",
                409,
            )
        from zf.runtime.stage_replan_generation import escalation_generation_id

        generation = escalation_generation_id(run_id, escalation.id)
        existing_trigger = next(
            (
                event for event in events
                if str((event.payload or {}).get("stage_replan_generation") or "")
                == generation
                and event.type not in {
                    "run.goal.updated",
                    "task.status_changed",
                }
            ),
            None,
        )
        if existing_trigger is not None:
            if input_scope != input_task_ids(existing_trigger.payload):
                return self._recovery_failed(
                    requested, action, requested_action,
                    "stage generation already exists with a different input task scope", 409,
                )
            if payload.get("resume_candidate_synth_event_id") != existing_trigger.payload.get("resume_candidate_synth_event_id"):
                return self._recovery_failed(
                    requested, action, requested_action,
                    "stage generation already exists with a different candidate checkpoint", 409,
                )
            if feedback != operator_feedback(existing_trigger.payload):
                return self._recovery_failed(
                    requested, action, requested_action,
                    "stage generation already exists with different operator feedback", 409,
                )
            if payload.get("repair_target") != existing_trigger.payload.get("reader_repair_target"):
                return self._recovery_failed(
                    requested, action, requested_action,
                    "stage generation already exists with a different repair target", 409,
                )
            return self._recovery_ok(
                requested,
                existing_trigger,
                action,
                requested_action,
                {
                    "replayed": True,
                    "run_id": run_id,
                    "stage_replan_generation": generation,
                    "stage_trigger_event_id": existing_trigger.id,
                },
            )
        from zf.runtime.stage_failure_replan import plan_reader_stage_replan

        stage_trigger, note = plan_reader_stage_replan(
            self.config,
            events,
            source,
            state_dir=self.state_dir,
            authorized_generation=generation,
            generation_source_event_id=escalation.id,
            authorization_event_id=requested.id,
            authorization_ref=approval_ref,
        )
        if stage_trigger is None:
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                f"new stage generation rejected: {note}",
                409,
            )
        bind_operator_feedback(stage_trigger, feedback, request_id=requested.id)
        stage_trigger.payload.pop("input_task_ids", None)
        if input_scope:
            stage_trigger.payload["input_task_ids"] = input_scope
        from zf.runtime.reader_shadow_recovery import retain_shadow_as_observation

        retain_shadow_as_observation(
            stage_trigger, events, approval_ref=approval_ref, request_id=requested.id,
        )
        if payload.get("resume_candidate_synth_event_id"):
            from zf.runtime.plan_synth_recovery_refs import resume_failed_critic_candidate

            try:
                synth_id = str(payload["resume_candidate_synth_event_id"])
                stage_trigger.payload["previous_plan_candidate_refs"] = resume_failed_critic_candidate(
                    self.state_dir, events, source, synth_id,
                )
                stage_trigger.payload["resume_candidate_synth_event_id"] = synth_id
            except ValueError as exc:
                return self._recovery_failed(requested, action, requested_action, str(exc), 409)
        if "repair_target" in payload:
            from zf.runtime.reader_repair_target import bind_reader_repair_target

            try:
                bind_reader_repair_target(
                    project_root=self.project_root, state_dir=self.state_dir,
                    trigger=stage_trigger, repair=payload["repair_target"],
                    source_event_id=requested.id,
                )
            except ValueError as exc:
                return self._recovery_failed(
                    requested, action, requested_action, str(exc), 409,
                )
        goal_update = next(
            (
                event for event in events
                if event.type == "run.goal.updated"
                and str((event.payload or {}).get("stage_replan_generation") or "")
                == generation
            ),
            None,
        )
        task_id = str(
            payload.get("task_id")
            or escalation.task_id
            or source.task_id
            or ""
        ).strip()
        if goal_update is None:
            goal_update = self.writer.append(ZfEvent(
                type="run.goal.updated",
                actor=self.actor,
                task_id=task_id or None,
                causation_id=requested.id,
                correlation_id=run_id,
                payload={
                    "schema_version": "run-goal.update.v1",
                    "run_id": run_id,
                    "workflow_run_id": run_id,
                    "status": "active",
                    "reason": "authorized_stage_replan_new_generation",
                    "stage_replan_generation": generation,
                    "stage_replan_generation_source_event_id": escalation.id,
                    "source_failure_event_id": source.id,
                    "approval_ref": approval_ref,
                },
            ))
        from zf.core.task.store import TaskStore
        from zf.runtime.workflow_task_lifecycle import (
            reopen_workflow_managed_task_from_run_recovery,
        )

        reopen_workflow_managed_task_from_run_recovery(
            task_store=TaskStore(self.state_dir / "kanban.json"),
            event_writer=self.writer,
            recovery_event=goal_update,
        )
        emitted = self.writer.append(stage_trigger)
        return self._recovery_ok(requested, emitted, action, requested_action, {
            "replayed": False,
            "run_id": run_id,
            "stage_replan_generation": generation,
            "run_goal_update_event_id": goal_update.id,
            "stage_trigger_event_id": emitted.id,
            "source_failure_event_id": source.id,
            "escalation_event_id": escalation.id,
        })

    def _fanout_aggregate_rebuild_action(
        self, *, requested: ZfEvent, action: str, requested_action: str, payload: dict,
    ) -> dict:
        source_event_id = str(payload.get("source_event_id") or "").strip()
        if not source_event_id:
            return self._recovery_failed(
                requested, action, requested_action, "source_event_id is required",
            )
        events = self.writer.event_log.read_all()
        source = next(
            (event for event in events if event.id == source_event_id),
            None,
        )
        if source is None:
            return self._recovery_failed(
                requested, action, requested_action,
                f"source event {source_event_id} not found", 404,
            )
        invalid_event = None
        schema_failure_event = None
        aggregate_event = source
        if source.type == "goal.closure.identity.invalid":
            invalid_event = source
            invalid_payload = source.payload if isinstance(source.payload, dict) else {}
            aggregate_event_id = str(invalid_payload.get("source_event_id") or "").strip()
            aggregate_event = next((e for e in events if e.id == aggregate_event_id), None)
        elif source.type == "discriminator.failed":
            source_payload = source.payload if isinstance(source.payload, dict) else {}
            blocked_event_type = str(source_payload.get("blocked_event_type") or "").strip()
            blocked_payload = source_payload.get("blocked_event_payload")
            if (
                blocked_event_type == "goal.closure.synthesized"
                and isinstance(blocked_payload, dict)
            ):
                schema_failure_event = source
                aggregate_event = source
        from zf.runtime.fanout_aggregate_recovery import direct_closure_source

        direct = direct_closure_source(events, invalid_event, aggregate_event)
        if (
            aggregate_event is None
            or (
                aggregate_event.type not in {"flow.discovery.completed", "flow.discovery.failed"}
                and not direct
                and not (is_module_parity_scan_completed_event(aggregate_event.type)
                         and aggregate_event.origin == "kernel" and invalid_event is not None
                         and invalid_event.origin == "kernel")
                and schema_failure_event is None
            )
        ):
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                "aggregate rebuild only accepts flow.discovery.completed/failed, "
                "a goal.closure.identity.invalid event for current verification, discovery or module parity, or a discriminator "
                "that blocked goal.closure.synthesized",
                409,
            )
        if schema_failure_event is not None:
            schema_failure_payload = (
                schema_failure_event.payload
                if isinstance(schema_failure_event.payload, dict)
                else {}
            )
            aggregate_payload = (
                schema_failure_payload.get("blocked_event_payload")
                if isinstance(
                    schema_failure_payload.get("blocked_event_payload"),
                    dict,
                )
                else {}
            )
        else:
            aggregate_payload = (
                aggregate_event.payload
                if isinstance(aggregate_event.payload, dict)
                else {}
            )
        fanout_id = str(aggregate_payload.get("fanout_id") or "").strip()
        if not fanout_id:
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                "source aggregate has no fanout_id",
                409,
            )
        manifest = self._recovery_fanout_manifest(fanout_id)
        if not manifest:
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                f"fanout manifest {fanout_id!r} is missing",
                404,
            )
        rebuild_scope = (
            "blocked_success_aggregate"
            if schema_failure_event is not None
            else "source_aggregate"
        )
        if direct:
            rebuild_scope = "verified_flow_closure"
        invalid_payload = (
            invalid_event.payload
            if invalid_event is not None
            and isinstance(invalid_event.payload, dict)
            else {}
        )
        if not direct and str(invalid_payload.get("reason") or "") in _UPSTREAM_LINEAGE_REBUILD_REASONS:
            trigger_payload = (
                manifest.get("trigger_payload")
                if isinstance(manifest.get("trigger_payload"), dict)
                else {}
            )
            upstream_event_id = str(
                trigger_payload.get("source_event_id") or ""
            ).strip()
            upstream_event = next(
                (event for event in events if event.id == upstream_event_id),
                None,
            )
            upstream_payload = (
                upstream_event.payload
                if upstream_event is not None
                and isinstance(upstream_event.payload, dict)
                else {}
            )
            upstream_fanout_id = str(
                upstream_payload.get("fanout_id") or ""
            ).strip()
            upstream_manifest = self._recovery_fanout_manifest(
                upstream_fanout_id
            )
            upstream_aggregate_config = (
                upstream_manifest.get("aggregate_config")
                if isinstance(upstream_manifest.get("aggregate_config"), dict)
                else {}
            )
            if (
                upstream_event is None
                or not upstream_fanout_id
                or not upstream_manifest
                or str(upstream_aggregate_config.get("success_event") or "")
                != upstream_event.type
            ):
                return self._recovery_failed(
                    requested,
                    action,
                    requested_action,
                    "lineage recovery requires a durable upstream reader aggregate",
                    409,
                )
            aggregate_event = upstream_event
            aggregate_payload = upstream_payload
            fanout_id = upstream_fanout_id
            manifest = upstream_manifest
            rebuild_scope = "upstream_lineage_aggregate"
        aggregate_config = (
            manifest.get("aggregate_config")
            if isinstance(manifest.get("aggregate_config"), dict)
            else {}
        )
        expected_success_event = str(
            aggregate_config.get("success_event") or ""
        )
        observed_success_event = (
            str(
                (
                    schema_failure_event.payload
                    if schema_failure_event is not None
                    and isinstance(schema_failure_event.payload, dict)
                    else {}
                ).get("blocked_event_type")
                or ""
            )
            if schema_failure_event is not None
            else aggregate_event.type
        )
        expected_source_event = (
            str(aggregate_config.get("failure_event") or "")
            if aggregate_event.type == "flow.discovery.failed"
            else expected_success_event
        )
        if (aggregate_config or is_module_parity_scan_completed_event(aggregate_event.type)) and (
            expected_source_event != observed_success_event
        ):
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                "source event does not match fanout aggregate success event",
                409,
            )
        try:
            from zf.runtime.fanout_identity import fanout_current_status

            current = fanout_current_status(events, fanout_id)
        except Exception:
            current = None
        if current is not None and not current.current:
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                (
                    f"fanout {fanout_id!r} is stale"
                    + (
                        f": {current.stale_reason}"
                        if current.stale_reason
                        else ""
                    )
                ),
                409,
            )
        children = [
            child
            for child in manifest.get("children", []) or []
            if isinstance(child, dict)
        ]
        if not children or not all(
            str(child.get("status") or "") in {"completed", "failed"}
            for child in children
        ):
            return self._recovery_failed(
                requested,
                action,
                requested_action,
                "fanout children are not terminal",
                409,
            )
        for event in events:
            event_payload = event.payload if isinstance(event.payload, dict) else {}
            if (
                event.type == "fanout.aggregate.rebuild.requested"
                and str(event_payload.get("source_event_id") or "")
                == aggregate_event.id
            ):
                return self._recovery_failed(
                    requested,
                    action,
                    requested_action,
                    f"aggregate already has rebuild request {event.id}",
                    409,
                )
        emitted = self.writer.append(ZfEvent(
            type="fanout.aggregate.rebuild.requested",
            actor=self.actor,
            payload={
                "schema_version": "fanout.aggregate-rebuild.v1",
                "fanout_id": fanout_id,
                "source_event_id": aggregate_event.id,
                "identity_invalid_event_id": (
                    invalid_event.id if invalid_event is not None else ""
                ),
                "schema_failure_event_id": (
                    schema_failure_event.id
                    if schema_failure_event is not None
                    else ""
                ),
                "rebuild_scope": rebuild_scope,
                "expected_success_event": expected_success_event,
                "reason": str(
                    payload.get("reason")
                    or "rebuild aggregate from durable manifest with current reducer"
                ),
            },
            causation_id=requested.id,
            correlation_id=aggregate_event.correlation_id,
        ))
        return self._recovery_ok(requested, emitted, action, requested_action, {
            "fanout_id": fanout_id,
            "source_event_id": aggregate_event.id,
            "rebuild_scope": rebuild_scope,
            "rebuild_request_event_id": emitted.id,
        })

    def _rescan_grant_action(
        self, *, requested: ZfEvent, action: str, requested_action: str, payload: dict,
    ) -> dict:
        exhausted = False
        last_grant = 0.0
        from datetime import datetime

        for event in self.writer.event_log.read_all():
            if event.type == "human.escalate":
                body = event.payload if isinstance(event.payload, dict) else {}
                if "rescan" in str(body.get("reason") or ""):
                    exhausted = True
            elif event.type == "run.goal.rescan.granted":
                try:
                    last_grant = max(
                        last_grant,
                        datetime.fromisoformat(str(event.ts)).timestamp(),
                    )
                except (ValueError, TypeError):
                    pass
        if not exhausted:
            return self._recovery_failed(
                requested, action, requested_action,
                "precondition failed: no rescan-exhausted escalation on record",
                409,
            )
        import time as _time

        if last_grant and _time.time() - last_grant < _RESCAN_GRANT_COOLDOWN_S:
            return self._recovery_failed(
                requested, action, requested_action,
                "precondition failed: last grant within cooldown", 429,
            )
        emitted = self.writer.append(ZfEvent(
            type="run.goal.rescan.granted",
            actor=self.actor,
            payload={
                "reason": str(payload.get("reason") or "recovery: grant one more idle rescan round"),
                "recovery_action": action,
            },
            causation_id=requested.id,
        ))
        return self._recovery_ok(requested, emitted, action, requested_action, {
            "granted_event_id": emitted.id,
        })


__all__ = ["RECOVERY_ACTIONS", "RecoveryActionsMixin"]
