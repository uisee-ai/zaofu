"""OpsActionsMixin — controlled-action handlers (moved verbatim from control_actions.py)."""
from __future__ import annotations

from datetime import datetime
from datetime import timezone
from typing import Any
from zf.core.events import ZfEvent
from zf.core.security.redaction import redact_obj
from zf.runtime.automation_projection import AUTOMATIONS
from zf.runtime.automation_projection import project_automations
from zf.runtime.control_actions_helpers import _approval_ref
from zf.runtime.control_actions_helpers import _automation_output_summary
from zf.runtime.control_actions_helpers import _compact_automation_outputs
from zf.runtime.control_actions_helpers import _dedupe_ids
from zf.runtime.control_actions_helpers import _proposal_id
from zf.runtime.control_actions_helpers import _required_text
from zf.runtime.control_actions_helpers import _runtime_impact_summary
from zf.runtime.control_actions_helpers import _string_list
from zf.runtime.control_actions_helpers import _task_id_from_payload
import hashlib
from pathlib import Path


class OpsActionsMixin:
    def _inbox_read(
        self,
        *,
        requested: ZfEvent,
        action: str,
        requested_action: str,
        payload: dict,
    ) -> dict:
        if action == "inbox-mark-resolved":
            from zf.runtime.control_actions_workbench import execute_action as execute_workbench_action
            return execute_workbench_action(self, requested=requested, action=action, requested_action=requested_action, payload=payload)
        item_id = _required_text(payload, "item_id")
        if action == "inbox-item-read" and not item_id:
            return self._failed(
                requested=requested, action=action, requested_action=requested_action,
                task_id=None, reason="item_id is required", status_code=422,
                status="invalid_payload",
            )
        event_type = "inbox.item.read" if action == "inbox-item-read" else "inbox.all.read"
        read_fields: dict[str, Any] = {}
        if action == "inbox-item-read" and payload.get("read_version"):
            read_fields["read_version"] = str(payload["read_version"])
        if action == "inbox-all-read" and isinstance(payload.get("items"), list):
            read_fields["items"] = [
                {"item_id": str(item.get("item_id") or ""),
                 "read_version": str(item.get("read_version") or "")}
                for item in payload["items"] if isinstance(item, dict)
            ]
        event = self.writer.emit(
            event_type,
            actor=self.actor,
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload=redact_obj({
                "schema_version": event_type + ".v0",
                "item_id": item_id,
                **read_fields,
                "source": self.source,
                "surface": self.surface,
            }),
        )
        self._completed(
            requested=requested,
            event=event,
            action=action,
            requested_action=requested_action,
            status="recorded",
            task_id=None,
            extra={"item_id": item_id, "inbox_event_id": event.id},
        )
        return {
            "_status_code": 202,
            "ok": True,
            "status": "recorded",
            "action": action,
            "requested_action": requested_action,
            "event_type": event_type,
            "event_id": event.id,
            "item_id": item_id,
        }
    def _automation_run(
        self,
        *,
        requested: ZfEvent,
        action: str,
        requested_action: str,
        payload: dict,
    ) -> dict:
        automation_id = (
            _required_text(payload, "automation_id")
            or _required_text(payload, "id")
        )
        if automation_id not in AUTOMATIONS:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=None,
                reason="automation_id must be one of " + ", ".join(AUTOMATIONS),
                status_code=422,
                status="invalid_payload",
            )
        trigger = _required_text(payload, "trigger") or "manual"
        allowed_triggers = {"manual", "schedule", "event-window", "webhook"}
        if trigger not in allowed_triggers:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=None,
                reason="trigger must be one of " + ", ".join(sorted(allowed_triggers)),
                status_code=422,
                status="invalid_payload",
            )

        project_name = str(getattr(getattr(self.config, "project", None), "name", "") or "")
        project_id = _required_text(payload, "project_id") or project_name or "default"
        source = _required_text(payload, "source") or self.source or self.surface
        window = {
            "daily-brief": "1d",
            "weekly-review": "7d",
            "project-monitor": "14d",
        }[automation_id]
        started_at = datetime.now(timezone.utc)
        run_id = _required_text(payload, "run_id")
        if not run_id:
            stamp = started_at.strftime("%Y%m%dT%H%M%SZ")
            digest = hashlib.sha1(
                f"{requested.id}:{automation_id}:{project_id}".encode("utf-8"),
            ).hexdigest()[:8]
            run_id = f"{automation_id}-{stamp}-{digest}"

        base_payload = {
            "automation_id": automation_id,
            "project_id": project_id,
            "source": source,
            "run_id": run_id,
            "trigger": trigger,
            "window": window,
        }
        started = self.writer.emit(
            "automation.run.started",
            actor=self.actor,
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload={
                **base_payload,
                "requested_action": requested_action,
            },
        )
        try:
            projection = project_automations(
                self.state_dir,
                project_id=project_id,
                project_name=project_name or project_id,
            )
            selected = next(
                item for item in projection.get("items", [])
                if item.get("automation_id") == automation_id
            )
            outputs = selected.get("outputs") if isinstance(selected, dict) else []
            outputs_list = outputs if isinstance(outputs, list) else []
            compact_outputs = _compact_automation_outputs(outputs_list)
            if (
                requested.type == "schedule.execution.started"
                and requested.origin == "kernel"
            ):
                from zf.runtime.schedule_ledger import write_body

                base_payload["report_ref"] = write_body(
                    self.state_dir,
                    {
                        "outputs": outputs_list,
                        "proposals": selected.get("proposals", []),
                        "sources": selected.get("source_events", []),
                        "generated_at": projection["generated_at"],
                    },
                    "schedule_report",
                )
            proposals = selected.get("proposals") if isinstance(selected, dict) else []
            proposals_list = proposals if isinstance(proposals, list) else []
            source_events = [
                str(ref.get("event_id") or "")
                for ref in (selected.get("source_events") or [])
                if isinstance(ref, dict) and str(ref.get("event_id") or "")
            ]
        except Exception as exc:
            failed = self.writer.emit(
                "automation.run.failed",
                actor=self.actor,
                causation_id=started.id,
                correlation_id=started.correlation_id or requested.correlation_id,
                payload={
                    **base_payload,
                    "reason": str(exc),
                    "source_events": [started.id],
                },
            )
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=None,
                reason=str(exc),
                status_code=500,
                status="failed",
            ) | {"automation_event_id": failed.id, "run_id": run_id}

        duration_seconds = round((datetime.now(timezone.utc) - started_at).total_seconds(), 6)
        completed = self.writer.emit(
            "automation.run.completed",
            actor=self.actor,
            causation_id=started.id,
            correlation_id=started.correlation_id or requested.correlation_id,
            payload={
                **base_payload,
                "status": "completed",
                "outputs": compact_outputs,
                "source_events": _dedupe_ids([started.id, *source_events]),
                "duration_seconds": duration_seconds,
                "summary": _automation_output_summary(outputs_list),
                "proposal_count": len(proposals_list),
            },
        )
        self._completed(
            requested=requested,
            event=completed,
            action=action,
            requested_action=requested_action,
            status="completed",
            task_id=None,
            extra={
                "automation_id": automation_id,
                "project_id": project_id,
                "run_id": run_id,
                "automation_event_id": completed.id,
            },
        )
        return {
            "_status_code": 202,
            "ok": True,
            "status": "completed",
            "action": action,
            "requested_action": requested_action,
            "automation_id": automation_id,
            "project_id": project_id,
            "run_id": run_id,
            "event_id": completed.id,
            "started_event_id": started.id,
            "outputs": compact_outputs,
            "proposal_count": len(proposals_list),
        }
    def _maintenance_prepare(
        self,
        *,
        requested: ZfEvent,
        action: str,
        requested_action: str,
        payload: dict,
    ) -> dict:
        from zf.runtime.maintenance import create_checkpoint, enter_maintenance

        trigger_id = (
            _required_text(payload, "trigger_id")
            or _required_text(payload, "trigger")
            or _required_text(payload, "proposal_id")
        )
        if not trigger_id:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=_task_id_from_payload(payload),
                reason="trigger_id is required",
                status_code=422,
                status="invalid_payload",
            )
        task_id = _task_id_from_payload(payload)
        wants_checkpoint = bool(
            payload.get("checkpoint")
            or payload.get("create_checkpoint")
            or payload.get("checkpoint_required")
        )
        if wants_checkpoint and not task_id:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=None,
                reason="task_id is required when checkpoint is requested",
                status_code=422,
                status="invalid_payload",
            )

        reason = (
            _required_text(payload, "reason")
            or "supervisor requested maintenance preparation"
        )
        try:
            current_path = enter_maintenance(
                self.state_dir,
                trigger_id=trigger_id,
                reason=reason,
            )
            checkpoint_payload: dict[str, Any] = {}
            if task_id and (
                wants_checkpoint
                or payload.get("assigned_worker")
                or payload.get("worker")
                or payload.get("instance_id")
            ):
                from zf.runtime.maintenance_worktree import checkpoint_root

                worker = (
                    _required_text(payload, "assigned_worker")
                    or _required_text(payload, "worker")
                    or _required_text(payload, "instance_id")
                )
                root = checkpoint_root(
                    self.state_dir, self.project_root or self.state_dir.parent,
                    self.config, task_id, worker,
                )
                checkpoint = create_checkpoint(
                    self.state_dir,
                    project_root=root,
                    task_id=task_id,
                    role=_required_text(payload, "role"),
                    assigned_worker=worker,
                    session_id=_required_text(payload, "session_id"),
                    tmux_session=_required_text(payload, "tmux_session"),
                    pane_id=_required_text(payload, "pane_id"),
                    last_progress=_required_text(payload, "last_progress"),
                    current_stage=_required_text(payload, "current_stage"),
                    transcript_path=_required_text(payload, "transcript_path"),
                )
                checkpoint_payload = {
                    "checkpoint_id": checkpoint.checkpoint_id,
                    "checkpoint_path": checkpoint.resume_packet_path,
                }
        except Exception as exc:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=task_id,
                reason=str(exc),
                status_code=500,
                status="failed",
            )

        extra = {
            "trigger_id": trigger_id,
            "maintenance_current": str(current_path),
            "dispatch_paused": True,
            **checkpoint_payload,
        }
        self._completed(
            requested=requested,
            event=requested,
            action=action,
            requested_action=requested_action,
            status="prepared",
            task_id=task_id,
            extra=extra,
        )
        return {
            "_status_code": 202,
            "ok": True,
            "status": "prepared",
            "action": action,
            "requested_action": requested_action,
            "trigger_id": trigger_id,
            "task_id": task_id,
            "maintenance_current": str(current_path),
            **checkpoint_payload,
        }
    def _attention_lifecycle(
        self,
        *,
        requested: ZfEvent,
        action: str,
        requested_action: str,
        payload: dict,
    ) -> dict:
        attention_id = _required_text(payload, "attention_id")
        fingerprint = _required_text(payload, "fingerprint")
        if not attention_id and not fingerprint:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=_task_id_from_payload(payload),
                reason="attention_id or fingerprint is required",
                status_code=422,
                status="invalid_payload",
            )
        event_type = {
            "attention-ack": "runtime.attention.acknowledged",
            "attention-snooze": "runtime.attention.snoozed",
            "attention-resolve": "runtime.attention.resolved",
            "attention-feedback": "runtime.attention.feedback.recorded",
            "attention-escalate": "runtime.attention.escalated",
        }[action]
        task_id = _task_id_from_payload(payload)
        reason = _required_text(payload, "reason")
        event_payload = {
            "schema_version": event_type + ".v0",
            "attention_id": attention_id,
            "fingerprint": fingerprint,
            "reason": reason,
            "source": _required_text(payload, "source") or self.source,
            "surface": self.surface,
            "source_event_id": _required_text(payload, "source_event_id"),
            "projection_ref": payload.get("projection_ref")
            if isinstance(payload.get("projection_ref"), dict) else {},
        }
        if action == "attention-snooze":
            event_payload["snooze_until"] = _required_text(payload, "snooze_until")
        if action == "attention-feedback":
            event_payload["feedback"] = (
                payload.get("feedback")
                if isinstance(payload.get("feedback"), dict) else {
                    "useful": bool(payload.get("useful")),
                    "false_positive": bool(payload.get("false_positive")),
                    "category": _required_text(payload, "category"),
                }
            )
        event = self.writer.emit(
            event_type,
            actor=self.actor,
            task_id=task_id,
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload=redact_obj(event_payload),
        )
        self._completed(
            requested=requested,
            event=event,
            action=action,
            requested_action=requested_action,
            status="recorded",
            task_id=task_id,
            extra={
                "attention_id": attention_id,
                "fingerprint": fingerprint,
                "attention_event_type": event_type,
                "attention_event_id": event.id,
            },
        )
        return {
            "_status_code": 202,
            "ok": True,
            "status": "recorded",
            "action": action,
            "requested_action": requested_action,
            "event_type": event_type,
            "event_id": event.id,
            "attention_id": attention_id,
            "fingerprint": fingerprint,
        }
    def _runtime_lifecycle_action(
        self,
        *,
        requested: ZfEvent,
        action: str,
        requested_action: str,
        payload: dict,
    ) -> dict:
        proposal_only = bool(payload.get("proposal_only") or payload.get("dry_run"))
        if not proposal_only and action in {"runtime-resume", "runtime-restart"}:
            from zf.integrations.controller.execution import check_project
            check_project(self.project_root)
        requires_approval = action in {"runtime-stop", "runtime-restart"}
        approval_ref = _approval_ref(payload)
        if requires_approval and not proposal_only and not approval_ref:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=_task_id_from_payload(payload),
                reason="owner approval is required before runtime stop/restart",
                status_code=403,
                status="approval_required",
            )
        base = action.replace("runtime-", "runtime.")
        event_type = f"{base}.proposed" if proposal_only else f"{base}.requested"
        proposal_id = _proposal_id(action, payload, requested.id)
        event = self.writer.emit(
            event_type,
            actor=self.actor,
            task_id=_task_id_from_payload(payload),
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload=redact_obj({
                "schema_version": "runtime.lifecycle.request.v0",
                "proposal_id": proposal_id,
                "reason": _required_text(payload, "reason"),
                "scope": _required_text(payload, "scope") or "project",
                "target": _required_text(payload, "target"),
                "impact_summary": _runtime_impact_summary(self.state_dir),
                "approval_ref": approval_ref,
                "proposal_only": proposal_only,
                "source": self.source,
                "surface": self.surface,
                "request": payload,
            }),
        )
        status = "proposed" if proposal_only else "requested"
        self._completed(
            requested=requested,
            event=event,
            action=action,
            requested_action=requested_action,
            status=status,
            task_id=_task_id_from_payload(payload),
            extra={"proposal_id": proposal_id, "event_type": event_type, "event_id": event.id},
        )
        return {
            "_status_code": 202,
            "ok": True,
            "status": status,
            "action": action,
            "requested_action": requested_action,
            "reason": "runtime lifecycle request recorded; kernel/supervisor owns actual execution",
            "proposal_id": proposal_id,
            "event_type": event_type,
            "event_id": event.id,
        }

    def _failure_closeout_action(
        self,
        *,
        requested: ZfEvent,
        action: str,
        requested_action: str,
        payload: dict,
    ) -> dict:
        from zf.runtime.failure_to_eval import materialize_failure_closeout

        raw_kinds = payload.get("kinds") or payload.get("kind") or "backlog,eval,skill"
        if isinstance(raw_kinds, str):
            kinds = [item.strip() for item in raw_kinds.split(",")]
        elif isinstance(raw_kinds, list | tuple | set):
            kinds = [str(item).strip() for item in raw_kinds]
        else:
            kinds = ["backlog", "eval", "skill"]
        output_root_raw = str(payload.get("output_root") or payload.get("output_dir") or "").strip()
        output_root = Path(output_root_raw).expanduser() if output_root_raw else None
        if output_root is not None and not output_root.is_absolute() and self.project_root is not None:
            output_root = self.project_root / output_root
        try:
            result = materialize_failure_closeout(
                self.state_dir,
                output_root=output_root,
                kinds=kinds,
                limit=int(payload["limit"]) if str(payload.get("limit") or "").strip() else None,
            )
        except (OSError, ValueError) as exc:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=_task_id_from_payload(payload),
                reason=f"failure closeout failed: {exc}",
                status_code=422,
                status="closeout_failed",
            )
        event = self.writer.emit(
            "failure.closeout.materialized",
            actor=self.actor,
            task_id=_task_id_from_payload(payload),
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload=redact_obj({
                "schema_version": "failure-closeout.event.v1",
                "manifest_ref": result.get("manifest_ref"),
                "materialized_count": result.get("materialized_count", 0),
                "candidate_count": result.get("candidate_count", 0),
                "requested_kinds": result.get("requested_kinds", []),
                "source": self.source,
                "surface": self.surface,
            }),
        )
        self._completed(
            requested=requested,
            event=event,
            action=action,
            requested_action=requested_action,
            status="materialized",
            task_id=_task_id_from_payload(payload),
            extra={
                "manifest_ref": result.get("manifest_ref"),
                "materialized_count": result.get("materialized_count", 0),
                "candidate_count": result.get("candidate_count", 0),
            },
        )
        return {
            "_status_code": 202,
            "ok": True,
            "status": "materialized",
            "action": action,
            "requested_action": requested_action,
            "event_id": event.id,
            "manifest_ref": result.get("manifest_ref"),
            "materialized_count": result.get("materialized_count", 0),
            "candidate_count": result.get("candidate_count", 0),
        }

    def _auto_acknowledge_owner_approval(
        self,
        *,
        requested,
        action: str,
        approval_ref: str,
    ) -> None:
        """FIX-4(bizsim r4 F3):直调 OWNER_APPROVAL_ACTIONS 干成活后自动
        补发决议回执,消灭「活干了 lease 不放」的账实分叉。

        r4 实锚:operator 两次直调 failure-closeout-activate 均 activated,
        但决议消费器只认 human.escalation.acknowledged,checkpoint lease 持续
        阻塞派发。回执失败不影响主动作(补救层不放大故障);approve 路径
        重执行由动作自身幂等兜底(已 promote 的条目计入 skipped)。
        """
        try:
            from zf.runtime.run_manager import (
                _human_escalations_by_token,
                _seen_human_decisions,
            )

            events = self.writer.event_log.read_all()
            escalations = _human_escalations_by_token(events)
            resolved = _seen_human_decisions(events)
            for token, package in escalations.items():
                if token in resolved:
                    continue
                pkg_action = str(
                    package.get("recent_action") or package.get("action") or ""
                )
                if pkg_action != action:
                    continue
                self.writer.emit(
                    "human.escalation.acknowledged",
                    actor=self.actor,
                    causation_id=requested.id,
                    correlation_id=requested.correlation_id,
                    payload={
                        "schema_version": "human-escalation-acknowledged.v1",
                        "decision_token": token,
                        "decision": "approve_controlled_action",
                        "source": "auto-ack:direct-owner-action",
                        "surface": self.surface,
                        "approval_ref": approval_ref,
                        "checkpoint_id": str(package.get("checkpoint_id") or ""),
                        "fingerprint": str(package.get("fingerprint") or ""),
                    },
                )
        except Exception:
            pass

    def _failure_closeout_activate_action(
        self,
        *,
        requested: ZfEvent,
        action: str,
        requested_action: str,
        payload: dict,
    ) -> dict:
        from zf.runtime.failure_to_eval import promote_failure_closeout_backlogs

        approval_ref = _approval_ref(payload)
        if not approval_ref:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=_task_id_from_payload(payload),
                reason="approval_ref is required before failure closeout activation",
                status_code=403,
                status="approval_required",
            )
        manifest_ref = _required_text(payload, "manifest_ref") or _required_text(payload, "manifest")
        if not manifest_ref:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=_task_id_from_payload(payload),
                reason="manifest_ref is required",
                status_code=422,
                status="invalid_payload",
            )
        project_root = self.project_root or self.state_dir.parent
        output_dir_raw = str(payload.get("output_dir") or "tasks/active").strip()
        try:
            result = promote_failure_closeout_backlogs(
                Path(manifest_ref),
                project_root=project_root,
                approval_ref=approval_ref,
                output_dir=Path(output_dir_raw),
                limit=int(payload["limit"]) if str(payload.get("limit") or "").strip() else None,
            )
        except (OSError, ValueError) as exc:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=_task_id_from_payload(payload),
                reason=f"failure closeout activation failed: {exc}",
                status_code=422,
                status="activation_failed",
            )
        event = self.writer.emit(
            "failure.closeout.activated",
            actor=self.actor,
            task_id=_task_id_from_payload(payload),
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload=redact_obj({
                "schema_version": "failure-closeout-activation.event.v1",
                "approval_ref": approval_ref,
                "manifest_ref": result.get("manifest_ref"),
                "report_ref": result.get("report_ref"),
                "promoted_count": result.get("promoted_count", 0),
                "skipped_count": result.get("skipped_count", 0),
                "source": self.source,
                "surface": self.surface,
            }),
        )
        self._completed(
            requested=requested,
            event=event,
            action=action,
            requested_action=requested_action,
            status="activated",
            task_id=_task_id_from_payload(payload),
            extra={
                "manifest_ref": result.get("manifest_ref"),
                "report_ref": result.get("report_ref"),
                "promoted_count": result.get("promoted_count", 0),
                "skipped_count": result.get("skipped_count", 0),
            },
        )
        self._auto_acknowledge_owner_approval(
            requested=requested,
            action=action,
            approval_ref=approval_ref,
        )
        return {
            "_status_code": 202,
            "ok": True,
            "status": "activated",
            "action": action,
            "requested_action": requested_action,
            "event_id": event.id,
            "manifest_ref": result.get("manifest_ref"),
            "report_ref": result.get("report_ref"),
            "promoted_count": result.get("promoted_count", 0),
            "skipped_count": result.get("skipped_count", 0),
        }

    def _real_e2e_run_action(
        self,
        *,
        requested: ZfEvent,
        action: str,
        requested_action: str,
        payload: dict,
    ) -> dict:
        from zf.runtime.real_e2e_runner import run_real_e2e_matrix
        from zf.runtime.run_contract import load_run_contract

        project_root = self.project_root or self.state_dir.parent
        refs = (
            _string_list(payload.get("real_e2e_matrix_paths"))
            + _string_list(payload.get("real_e2e_matrix_refs"))
            + _string_list(payload.get("matrix_refs"))
        )
        contract = load_run_contract(self.state_dir)
        if not refs and isinstance(contract, dict):
            contract_refs = contract.get("refs") if isinstance(contract.get("refs"), dict) else {}
            refs = _string_list(contract_refs.get("real_e2e_matrix"))
        refs = list(dict.fromkeys(refs))
        if not refs:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=_task_id_from_payload(payload),
                reason="no real_e2e_matrix refs declared in payload or run contract",
                status_code=422,
                status="missing_matrix_refs",
            )
        config = {
            "real_e2e_matrix_paths": refs,
            "evidence_dir": str(payload.get("evidence_dir") or "artifacts/real-e2e"),
            "timeout_seconds": int(payload["timeout_seconds"]) if str(payload.get("timeout_seconds") or "").strip() else 120,
        }
        try:
            result = run_real_e2e_matrix(project_root, config)
        except (OSError, ValueError) as exc:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=_task_id_from_payload(payload),
                reason=f"real E2E run failed: {exc}",
                status_code=422,
                status="run_failed",
            )
        event = self.writer.emit(
            "real_e2e.run.completed",
            actor=self.actor,
            task_id=_task_id_from_payload(payload),
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload=redact_obj({
                "schema_version": "real-e2e-run.event.v1",
                "passed": result.passed,
                "result_matrix_ref": result.result_matrix_ref,
                "evidence_refs": result.evidence_refs,
                "row_count": len(result.rows),
                "matrix_refs": refs,
                "source": self.source,
                "surface": self.surface,
            }),
        )
        status = "passed" if result.passed else "failed"
        self._completed(
            requested=requested,
            event=event,
            action=action,
            requested_action=requested_action,
            status=status,
            task_id=_task_id_from_payload(payload),
            extra={
                "passed": result.passed,
                "result_matrix_ref": result.result_matrix_ref,
                "evidence_refs": result.evidence_refs,
                "row_count": len(result.rows),
            },
        )
        return {
            "_status_code": 202,
            "ok": True,
            "status": status,
            "action": action,
            "requested_action": requested_action,
            "event_id": event.id,
            **result.to_dict(),
        }

    def _run_contract_review_action(
        self,
        *,
        requested: ZfEvent,
        action: str,
        requested_action: str,
        payload: dict,
    ) -> dict:
        from zf.runtime.run_contract import load_run_contract

        contract = load_run_contract(self.state_dir)
        if not isinstance(contract, dict):
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=_task_id_from_payload(payload),
                reason="run contract is missing",
                status_code=404,
                status="missing_run_contract",
            )
        decision = str(payload.get("decision") or "reviewed").strip().lower()
        allowed = {"reviewed", "ack", "hold", "approve_resume"}
        if decision not in allowed:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=_task_id_from_payload(payload),
                reason="decision must be one of " + ", ".join(sorted(allowed)),
                status_code=422,
                status="invalid_payload",
            )
        approval_ref = _approval_ref(payload)
        if decision == "approve_resume" and not approval_ref:
            return self._failed(
                requested=requested,
                action=action,
                requested_action=requested_action,
                task_id=_task_id_from_payload(payload),
                reason="approval_ref is required for approve_resume",
                status_code=403,
                status="approval_required",
            )
        event = self.writer.emit(
            "run_contract.review.recorded",
            actor=self.actor,
            task_id=_task_id_from_payload(payload),
            causation_id=requested.id,
            correlation_id=requested.correlation_id,
            payload=redact_obj({
                "schema_version": "run-contract-review.event.v1",
                "decision": decision,
                "approval_ref": approval_ref,
                "contract_digest": str(contract.get("contract_digest") or ""),
                "run_tag": str(contract.get("run_tag") or ""),
                "reason": _required_text(payload, "reason"),
                "source": self.source,
                "surface": self.surface,
            }),
        )
        self._completed(
            requested=requested,
            event=event,
            action=action,
            requested_action=requested_action,
            status=decision,
            task_id=_task_id_from_payload(payload),
            extra={
                "decision": decision,
                "contract_digest": str(contract.get("contract_digest") or ""),
            },
        )
        return {
            "_status_code": 202,
            "ok": True,
            "status": decision,
            "action": action,
            "requested_action": requested_action,
            "event_id": event.id,
            "contract_digest": str(contract.get("contract_digest") or ""),
        }
