"""Workflow resume controlled-action handlers."""

from __future__ import annotations

from typing import Any

from zf.core.config.schema import ZfConfig
from zf.core.events import ZfEvent


class WorkflowResumeActionsMixin:
    def _workflow_batch_resume(
        self,
        *,
        requested: ZfEvent,
        action: str,
        requested_action: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        checkpoint_id = str(payload.get("checkpoint_id") or "").strip()
        safe_resume_action = str(payload.get("safe_resume_action") or "").strip()
        if not checkpoint_id:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=None,
                reason="checkpoint_id is required",
                status_code=422,
                status="rejected",
            )
        if not safe_resume_action:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=None,
                reason="safe_resume_action is required",
                status_code=422,
                status="rejected",
            )
        stage_feedback = None
        if "operator_feedback" in payload:
            from zf.runtime.reader_replan_feedback import operator_feedback

            try:
                if (self.actor != "web" or self.surface != "web" or requested.actor != "web"
                        or requested.type != "web.action.requested"
                        or safe_resume_action != "needs_stage_replan"
                        or requested.payload.get("action") != action):
                    raise ValueError("operator feedback requires a Web stage replan request")
                body = requested.payload.get("request")
                if not isinstance(body, dict) or any(body.get(key) != payload.get(key) for key in (
                    "checkpoint_id", "safe_resume_action", "operator_feedback",
                )):
                    raise ValueError("stage feedback does not match the recorded request")
                feedback = operator_feedback(body)
                if feedback:
                    stage_feedback = (requested.id, feedback)
            except ValueError as exc:
                return self._failed(requested=requested, action=action, requested_action=requested_action,
                                    task_id=None, reason=str(exc), status_code=422, status="rejected")
        if safe_resume_action == "trigger_rework" and not bool(
            payload.get("mutating_resume_supported")
        ):
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=None,
                reason="trigger_rework requires explicit mutating_resume_supported",
                status_code=409,
                status="blocked",
            )
        proposal_ref = str(payload.get("recovery_proposal_ref") or "")
        proposal_digest = str(payload.get("recovery_proposal_digest") or "")
        if proposal_ref and proposal_digest:
            from zf.runtime.recovery_delta import (
                RecoveryDeltaError,
                hydrate_recovery_proposal,
                validate_recovery_action,
            )

            try:
                proposal = hydrate_recovery_proposal(
                    self.state_dir,
                    {"ref": proposal_ref, "sha256": proposal_digest},
                )
                validate_recovery_action(
                    proposal,
                    action=safe_resume_action,
                    new_package_digest=str(
                        payload.get("plan_artifact_package_digest") or ""
                    ),
                )
            except RecoveryDeltaError as exc:
                return self._failed(
                    requested=requested,
                    action=action,
                    requested_action=requested_action,
                    task_id=None,
                    reason=str(exc),
                    status_code=409,
                    status="blocked",
                )

        from zf.integrations.controller.execution import check_project
        check_project(self.project_root)
        if "registration_failure_event_id" in payload:
            from zf.runtime.candidate_registration_resume import apply_registration_resume
            return apply_registration_resume(self, requested, action, requested_action, payload)

        from zf.runtime.workflow_resume import apply_workflow_resume

        result = apply_workflow_resume(
            self.state_dir,
            self.config or ZfConfig(),
            event_writer=self.writer,
            project_root=self.project_root,
            checkpoint_id=checkpoint_id,
            override_task_map_ref=str(payload.get("override_task_map_ref") or ""),
            stage_feedback=stage_feedback,
        )
        status = _workflow_resume_status(result)
        ok = status in {"applied", "no_op"}
        event = self.writer.emit(
            "workflow.resume.control_action.result",
            actor=self.actor,
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload={
                "schema_version": "workflow-resume.control-action-result.v1",
                "checkpoint_id": checkpoint_id,
                "safe_resume_action": safe_resume_action,
                "status": status,
                "applied": int(result.get("applied") or 0),
                "rejected": int(result.get("rejected") or 0),
                "no_op_reason": str(result.get("no_op_reason") or ""),
            },
        )
        self._completed(
            requested=requested,
            event=event,
            action=action,
            requested_action=requested_action,
            status=status,
            task_id=None,
            extra={"checkpoint_id": checkpoint_id, "safe_resume_action": safe_resume_action},
        )
        return {
            "ok": ok,
            "status": status,
            "action": action,
            "requested_action": requested_action,
            "event_id": event.id,
            "checkpoint_id": checkpoint_id,
            "safe_resume_action": safe_resume_action,
            "resume_result": result,
            "reason": str(result.get("no_op_reason") or ""),
        }


def _workflow_resume_status(result: dict[str, Any]) -> str:
    if int(result.get("applied") or 0) > 0:
        return "applied"
    if int(result.get("rejected") or 0) > 0:
        return "rejected"
    if str(result.get("no_op_reason") or ""):
        return "no_op"
    batch_results = result.get("batch_results") or []
    results = result.get("results") or []
    for item in [*results, *batch_results]:
        if isinstance(item, dict) and str(item.get("reason") or "").startswith("rejected:"):
            return "rejected"
    return "no_op"


__all__ = ["WorkflowResumeActionsMixin"]
