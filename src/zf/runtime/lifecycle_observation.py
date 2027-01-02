"""Lifecycle observational emitters & liveness evidence — K1 切片 2。

verbatim 迁出(同切片 1 模式):drift/refresh/usage 观测事件发射簇 +
worker 活性证据簇(0325 watchdog 语义所在)。方法体一字未改;
self._* 缓存(去重/冷却/熔断登记)仍由宿主 __init__ 持有,mixin
继承下访问路径不变。
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from zf.core.events.model import ZfEvent
from zf.core.task.schema import Task
from zf.runtime.owner_channel_liveness import (
    CHANNEL_DEAD,
    CHANNEL_UNKNOWN,
    channel_liveness,
)
from zf.runtime.remediation_cascade import SAFE_HALTED_EVENT
from zf.runtime.provider_usage_reconciliation import build_disk_usage_event
from zf.runtime.orchestrator_agent_role import is_configured_orchestrator_role

if TYPE_CHECKING:
    from zf.core.config.schema import RoleConfig
    from zf.runtime.backend_session_reader import UsageReport


# B-COST-02: consecutive disk-read misses before a claude-code worker's
# usage-capture failure is signalled. Several windows so a transient
# (file mid-write / brief race) or the early-boot observe→cache window
# doesn't false-alarm.
_USAGE_CAPTURE_MISS_THRESHOLD = 3


class LifecycleObservationMixin:
    def _check_refresh_triggers(self) -> None:
        """Compose the 5 refresh trigger types into worker.refresh.triggered
        events. Observation only — actual refresh actions are owned by
        Sprint A's stuck path and Sprint E's recycle path.

        Per-instance dedup via _refresh_already_emitted: each
        (instance_id, reason) only fires once until the orchestrator
        restarts or the underlying counter resets."""
        drift_roles, global_drift = self._recent_drift_refresh_scope()
        for role in self.config.roles:
            if is_configured_orchestrator_role(self.config, role):
                continue
            instance_id = role.instance_id
            drift_present = (
                global_drift
                or role.name in drift_roles
                or instance_id in drift_roles
            )
            trigger = self._refresh_policy.evaluate(
                turn_count=self._turn_counter.get(instance_id, 0),
                consecutive_failures=self._failure_counter.get(instance_id, 0),
                task_just_completed=False,
                drift_detected=drift_present,
                context_pressure=0.0,  # context recycle owns this signal
            )
            if trigger is None:
                continue
            key = (instance_id, trigger.reason)
            if key in self._refresh_already_emitted:
                continue
            self._refresh_already_emitted.add(key)
            try:
                self.event_writer.append(ZfEvent(
                    type="worker.refresh.triggered",
                    actor=instance_id,
                    payload={
                        "role": role.name,
                        "reason": trigger.reason,
                        "detail": trigger.detail,
                    },
                ))
            except Exception:
                continue

    def _recent_drift_refresh_scope(self) -> tuple[set[str], bool]:
        """Return actionable role-scoped drift refresh targets.

        Refresh is fail-closed to an explicit role or ``scope=global``.
        Low-confidence and legacy unscoped observations must not become
        broadcast refresh actions merely because they appear in the ledger.
        """
        roles: set[str] = set()
        global_drift = False
        try:
            events = self.event_log.read_days(1, limit=50)
        except Exception:
            return roles, False
        for event in events:
            if event.type != "worker.drift.detected":
                continue
            payload = event.payload if isinstance(event.payload, dict) else {}
            severity = str(payload.get("severity") or "").strip().lower()
            recommended_action = str(
                payload.get("recommended_action") or ""
            ).strip().lower()
            if severity not in {"medium", "high"}:
                continue
            if recommended_action != "refresh":
                continue
            affected_role = str(payload.get("affected_role") or "").strip()
            if affected_role:
                roles.add(affected_role)
            elif str(payload.get("scope") or "").strip().lower() == "global":
                global_drift = True
        return roles, global_drift

    # -- G-WIRE-2: drift detection observation layer --


    def _check_drift(self) -> None:
        """Run DriftDetector against the recent event tail and emit a
        worker.drift.detected event for each signal, deduped per
        (signal, role, dispatch) via _drift_cooldown_seconds.

        Observation only — does not auto-recycle/respawn. Layer 2 (and
        humans via Feishu) decide what to do with the signal."""
        import time as _time
        try:
            recent = self.event_log.read_days(1, limit=50)
        except Exception:
            return
        # Take the last 50 events to keep the detector cheap. The detector
        # itself separates decision-shaped events from telemetry; keeping
        # agent.usage here lets node-skip see that an active role is alive.
        events_as_dicts = [
            {
                "type": e.type,
                "task_id": e.task_id or "",
                "actor": e.actor or "",
                **({"origin": e.origin} if e.origin else {}),
            }
            for e in recent
        ]
        expected_roles = self._active_drift_expected_roles()
        try:
            signals = self._drift_detector.check(
                events_as_dicts, expected_roles=expected_roles,
            )
        except Exception:
            return
        now = _time.time()
        for s in signals:
            affected_role = str(getattr(s, "affected_role", "") or "")
            if s.signal == "node_skip" and self._drift_role_is_live(
                affected_role
            ):
                continue
            dispatch_id = self._drift_dispatch_identity(affected_role)
            dedup_key = (s.signal, affected_role, dispatch_id)
            last = self._drift_last_emit.get(dedup_key, 0.0)
            if now - last < self._drift_cooldown_seconds:
                continue
            self._drift_last_emit[dedup_key] = now
            try:
                self.event_writer.append(ZfEvent(
                    type="worker.drift.detected",
                    actor="zf-cli",
                    payload={
                        "signal": s.signal,
                        "severity": s.severity,
                        "detail": s.detail,
                        "recommended_action": s.recommended_action,
                        "affected_role": affected_role,
                        "dispatch_id": dispatch_id,
                    },
                ))
            except Exception:
                continue

    def _drift_role_is_live(self, affected_role: str) -> bool:
        """Use worker-originated liveness before trusting actor-window drift."""
        if not affected_role:
            return False
        matching_roles = [
            role
            for role in self.config.roles
            if role.name == affected_role or role.instance_id == affected_role
        ]
        for role in matching_roles:
            active_turn = self._active_provider_turn(role.instance_id)
            if active_turn is not None:
                age_s = active_turn.get("age_s")
                grace_s = self._provider_turn_stuck_grace_seconds(
                    role.instance_id
                )
                if age_s is None or float(age_s) < grace_s:
                    return True
            try:
                stale, _basis = self._worker_liveness_stale(role)
            except Exception:
                continue
            if not stale:
                return True
        return False

    def _drift_dispatch_identity(self, affected_role: str) -> str:
        """Bind observational drift cooldown to the current dispatch."""
        if not affected_role:
            return ""
        role_names = {
            role.name
            for role in self.config.roles
            if role.name == affected_role or role.instance_id == affected_role
        }
        role_instances = {
            role.instance_id
            for role in self.config.roles
            if role.name == affected_role or role.instance_id == affected_role
        }
        try:
            tasks = self.task_store.list_all()
        except Exception:
            return ""
        for task in tasks:
            assignee = str(task.assigned_to or "")
            if assignee not in role_names and assignee not in role_instances:
                continue
            dispatch_id = str(task.active_dispatch_id or "").strip()
            if dispatch_id:
                return dispatch_id
        return ""

    def _active_drift_expected_roles(self) -> list[str]:
        """Return role names that currently own active work.

        Node-skip drift is meaningful when a role has a live assignment and
        stops appearing in control events. Requiring every configured role to
        appear in every event tail creates false positives in staged pipelines
        where arch/dev/test/judge are intentionally idle during review.
        """
        active_statuses = {"in_progress", "review", "testing", "judge"}
        role_by_instance = {r.instance_id: r for r in self.config.roles}
        role_by_name: dict[str, object] = {}
        for role in self.config.roles:
            role_by_name.setdefault(role.name, role)
        try:
            all_events = self.event_log.read_all()
        except Exception:
            all_events = []
        if all_events:
            from zf.runtime.delivery_phase import has_pending_pre_delivery_approval

            if has_pending_pre_delivery_approval(all_events):
                return []
        try:
            tasks = self.task_store.list_all()
        except Exception:
            return []
        try:
            terminal_assignments = self._terminal_task_pipeline_assignments()
        except Exception:
            # Missing evidence must not hide a genuinely inactive worker.
            terminal_assignments = {}
        expected: list[str] = []
        seen: set[str] = set()
        for task in tasks:
            if (
                task.status not in active_statuses
                and not getattr(task, "active_dispatch_id", None)
            ):
                continue
            assignee = task.assigned_to or ""
            if not assignee:
                continue
            terminal_dispatch = terminal_assignments.get((task.id, assignee))
            if terminal_dispatch and task.active_dispatch_id in {"", terminal_dispatch}:
                # The provider operation has ended; the task may remain open
                # for handoff/review without requiring an active worker turn.
                continue
            try:
                fanout_state = self._fanout_task_state_for_instance(assignee, task.id)
            except Exception:
                fanout_state = ""
            if fanout_state == "terminal":
                # Completed fanout child (e.g. Light PRD dev-lane-0 awaiting
                # verify/judge) is legitimately idle in downstream stages.
                continue
            try:
                worker_finished = self._heartbeat_worker_finished_current_dispatch(assignee)
            except Exception:
                worker_finished = False
            if worker_finished:
                # The writer already emitted a result (dev.build.done) for this
                # task and is awaiting review/integration — legitimately idle in
                # later stages, not "expected active". Without this, node-skip
                # drift fires perpetually for completed writers (R18: 144× "Role
                # dev-lane-X not active"). Same exemption as the stuck fix.
                continue
            role = role_by_instance.get(assignee) or role_by_name.get(assignee)
            if role is None:
                continue
            name = str(getattr(role, "name", ""))
            if (
                name
                and not is_configured_orchestrator_role(self.config, role)
                and name not in seen
            ):
                seen.add(name)
                expected.append(name)
        return expected

    # -- G-RECYCLE-4/5/6/8: context recycle state machine --

    def _clear_recycled_context_cap(self, event: ZfEvent) -> None:
        """A CLI realignment identifies its lane in the payload, not in the actor."""
        if event.origin not in {"", "kernel"}:
            return
        instance = str(event.actor or "")
        if instance == "zf-cli":
            instance = str(event.payload.get("instance_id") or "")
        since = self._hard_cap_exceeded.get(instance)
        if since is None:
            return
        previous = str(event.payload.get("old_session") or "")
        owner = self._hard_cap_sessions.get(instance)
        if owner and previous and owner != previous:
            return
        if datetime.fromisoformat(event.ts.replace("Z", "+00:00")).timestamp() < since:
            return
        self._hard_cap_exceeded.pop(instance, None)
        self._hard_cap_sessions.pop(instance, None)

    def _synthesize_agent_usage(
        self,
        role: "RoleConfig",
        usage: "UsageReport",
    ) -> bool:
        """Emit an agent.usage event from a disk-read UsageReport so the
        cost tracker gets data for backends that don't go through the
        stream-json SDK path. Dedup via (instance_id, timestamp).

        Returns True only when this usage sample is new enough to drive
        recycle decisions. Reusing a stale session sample after an inline
        recycle can otherwise immediately put the fresh worker back into
        pending_recycle before it has produced a new turn.
        """
        event = build_disk_usage_event(role=role, usage=usage, config=getattr(self, "config", None))
        series = event.payload.get("usage_series_id") or getattr(usage, "provider_session_id", "")
        key = (role.instance_id, str(series or ""), str(usage.timestamp))
        if key in self._synth_usage_seen:
            return False
        if is_configured_orchestrator_role(getattr(self, "config", None), role):
            attempt_identity, attempt_lookup_complete = {}, True
        else:
            attempt_identity, attempt_lookup_complete = (
                self._active_task_attempt_identity_for_usage_role(role, usage)
            )
        operation_identity: dict[str, str] = {}
        operation_lookup_complete = True
        if not attempt_identity and attempt_lookup_complete:
            operation_identity, operation_lookup_complete = (
                self._active_workflow_operation_identity_for_usage_role(role, usage)
            )
        usage_identity = attempt_identity or operation_identity
        task_id = str(usage_identity.get("task_id") or "")
        if (
            not task_id
            and not operation_identity
            and attempt_lookup_complete
            and operation_lookup_complete
        ):
            task_id = self._active_task_id_for_usage_role(role)
        if not attempt_lookup_complete or not operation_lookup_complete:
            usage_identity = {"usage_binding_status": "unattributed"}
        if attempt_identity.get("identity_version") == "operation-v2" and getattr(usage, "native_turn_sample", None):
            event.payload["native_turn_sample"] = usage.native_turn_sample
        event.task_id = task_id or None
        event.payload.update(usage_identity, task_id=task_id)
        event.correlation_id = usage_identity.get("workflow_run_id") or None
        self._synth_usage_seen.add(key)
        try:
            self.event_writer.append(event)
        except Exception:
            return True
        try:
            self._apply_housekeeping(event)
            # E1 fix: prevent double-count when _react_to_events later
            # reads the same event from offset. _apply_housekeeping is
            # idempotent-by-id via this set; the synth + loop double-path
            # otherwise inflates cost.jsonl by 2× (observed in Run 15).
            self._processed_event_ids.add(event.id)
        except Exception:
            pass
        return True

    def _active_task_attempt_identity_for_usage_role(
        self, role: "RoleConfig", usage: "UsageReport | None" = None,
    ) -> tuple[dict[str, str], bool]:
        from yaml import YAMLError

        from zf.core.state.task_attempts import TaskAttemptStoreError
        from zf.runtime.disk_usage_attempt_binding import disk_usage_attempt_binding

        if not getattr(self, "state_dir", None):
            return {}, True
        try:
            return disk_usage_attempt_binding(self, role, usage)
        except (OSError, ValueError, TaskAttemptStoreError, YAMLError):
            return {}, False

    def _active_workflow_operation_identity_for_usage_role(
        self,
        role: "RoleConfig", usage: "UsageReport | None" = None,
    ) -> tuple[dict[str, str], bool]:
        """Resolve one running durable operation for resident usage attribution."""

        try:
            from zf.runtime.workflow_operation import reduce_workflow_operations

            facts = self.event_log.read_all()
            session = str(getattr(usage, "provider_session_id", "") or "")
            operations = reduce_workflow_operations([e for e in facts if e.origin == "kernel"] if session else facts)
        except Exception:
            return {}, False
        instance_id = str(getattr(role, "instance_id", "") or "")
        role_name = str(getattr(role, "name", "") or "")
        active = [
            operation
            for operation in operations.values()
            if str(operation.get("status") or "") == "running"
            and str(operation.get("role_instance") or "")
            in {instance_id, role_name}
        ]
        if session:
            from zf.runtime.codex_usage_delivery import matches_resident_delivery
            from zf.runtime.task_attempt_liveness import iso_epoch

            if getattr(usage, "registered_input_unverified", False):
                return {}, False
            sample = iso_epoch(str(usage.timestamp))
            active = [op for op in active if 0 < iso_epoch(op.get("started_at", "")) <= sample]
            registered = (len(active) == 1 and getattr(usage, "registered_prompt", None)
                          and not any(op.get("status") == "running" and op.get("provider_session_id") == session
                                      for op in operations.values()))
            active = [
                op for op in active if op.get("provider_session_id") == session
                or (registered and matches_resident_delivery(self.state_dir, facts, usage, instance_id, op))
            ]
        if len(active) != 1:
            return {}, not active and not session
        operation = active[0]
        return ({
            "workflow_run_id": str(operation.get("workflow_run_id") or ""),
            "operation_id": str(operation.get("operation_id") or ""),
            "attempt_id": str(operation.get("active_attempt_id") or ""),
            "lease_id": str(operation.get("lease_id") or ""),
            "dispatch_id": str(operation.get("dispatch_id") or ""),
            "task_id": str(operation.get("task_id") or ""),
        }, True)

    def _note_usage_capture_miss(
        self, role: "RoleConfig", usage_cwd: str, session_id: str
    ) -> None:
        """B-COST-02: signal a claude-code usage-capture miss.

        Called when ``session_path`` returns None for a worker whose uuid is
        already known (``session_id`` non-empty). Codex is date-bucketed and
        cwd-independent so it isn't path-sensitive; an empty ``session_id`` is
        the legitimate early-boot window (observe hasn't cached the uuid yet).
        Debounced: emits ``cost.usage.capture_miss`` once after
        ``_USAGE_CAPTURE_MISS_THRESHOLD`` consecutive windows so a stuck
        instance leaves a signal in events.jsonl instead of a silent 0 usage.
        Reset on the next successful capture by the caller.
        """
        if role.backend != "claude-code" or not session_id:
            return
        misses = self._usage_capture_misses
        n = misses.get(role.instance_id, 0) + 1
        misses[role.instance_id] = n
        if n != _USAGE_CAPTURE_MISS_THRESHOLD:
            return  # below threshold, or already emitted on the crossing tick
        escaped = "-" + usage_cwd.lstrip("/").replace("/", "-").replace(".", "-")
        event = ZfEvent(
            type="cost.usage.capture_miss",
            actor=role.instance_id,
            payload={
                "backend": role.backend,
                "workdir": usage_cwd,
                "escaped_project_dir": escaped,
                "session_id": session_id,
                "consecutive_misses": n,
                "reason": (
                    "claude session file not found by derived path nor uuid glob"
                ),
            },
        )
        try:
            self.event_writer.append(event)
        except Exception:
            pass

    def _usage_capture_expected(self, role: "RoleConfig") -> bool:
        """Return whether a missing transcript can currently hide usage.

        Session rotation reserves a fresh UUID before the next provider
        operation starts.  An idle/on-demand role therefore has no transcript
        by design; only an active TaskAttempt, workflow operation, or legacy
        task makes a missing file an observable cost-capture failure.
        """
        for resolver_name in (
            "_active_task_attempt_identity_for_usage_role",
            "_active_workflow_operation_identity_for_usage_role",
        ):
            resolver = getattr(self, resolver_name, None)
            if not callable(resolver):
                continue
            try:
                identity, lookup_complete = resolver(role)
            except Exception:
                return True
            if identity or not lookup_complete:
                return True
        task_resolver = getattr(self, "_active_task_id_for_usage_role", None)
        if not callable(task_resolver):
            return False
        try:
            return bool(task_resolver(role))
        except Exception:
            return True

    def _active_task_id_for_usage_role(self, role: "RoleConfig") -> str:
        """Best-effort attribution for disk-reader usage samples."""
        try:
            tasks = self.task_store.list_all()
        except Exception:
            return ""
        instance_id = str(getattr(role, "instance_id", "") or "")
        role_name = str(getattr(role, "name", "") or "")
        if instance_id:
            try:
                active_task = self._active_task_for_instance(instance_id)
            except Exception:
                active_task = None
            if active_task is not None:
                return str(getattr(active_task, "id", "") or "")
        fanout_events = None
        for task in tasks:
            if str(getattr(task, "status", "") or "") not in {
                "in_progress",
                "review",
                "testing",
            }:
                continue
            assignee = str(getattr(task, "assigned_to", "") or "")
            if not assignee or assignee not in {instance_id, role_name}:
                continue
            if fanout_events is None:
                try:
                    fanout_events = self.event_log.read_days(1)
                except Exception:
                    fanout_events = []
            task_id = str(getattr(task, "id", "") or "")
            try:
                if (
                    instance_id
                    and self._fanout_task_state_for_instance(
                        instance_id,
                        task_id,
                        events=fanout_events,
                    )
                    == "terminal"
                ):
                    continue
            except Exception:
                pass
            return task_id
        return ""

    def _context_threshold_payload(
        self,
        role: "RoleConfig",
        usage: "UsageReport",
        *,
        session_id: str,
        cached_path: Path | None,
        idle: bool,
        reason: str,
    ) -> tuple[dict, Task | None]:
        active_task = self._active_task_for_instance(role.instance_id)
        dispatch_id = ""
        if active_task is not None:
            dispatch_id = getattr(active_task, "active_dispatch_id", "") or ""
            if not dispatch_id:
                try:
                    dispatch = self._latest_dispatch_event_for_task(active_task.id)
                    payload = dispatch.payload if dispatch is not None else {}
                    if isinstance(payload, dict):
                        dispatch_id = str(payload.get("dispatch_id") or "")
                except Exception:
                    dispatch_id = ""
        snapshot_ref = ""
        if active_task is not None:
            snapshot_ref = self._latest_runtime_snapshot_ref(
                task_id=active_task.id,
                dispatch_id=dispatch_id,
                source="dispatch",
            )
        ratio = round(float(usage.ratio), 4)
        payload = {
            "task_id": active_task.id if active_task is not None else "",
            "dispatch_id": dispatch_id,
            "snapshot_ref": snapshot_ref,
            "role": role.name,
            "instance_id": role.instance_id,
            "backend": role.backend,
            "context_usage_ratio": ratio,
            # Backward-compatible alias for older Web/tests/projections.
            "ratio": ratio,
            "session_ref": session_id or (str(cached_path) if cached_path else ""),
            "source": "session_reader",
            "reason": reason,
            "context_warning_threshold": role.context_warning_threshold,
            "context_compact_threshold": role.context_compact_threshold,
            "context_hard_cap": role.context_hard_cap,
            "effective_tokens": usage.effective_input_tokens,
            "window": usage.model_context_window,
            "model_context_window": usage.model_context_window,
            "idle": idle,
        }
        return payload, active_task

    def _latest_runtime_snapshot_ref(
        self,
        *,
        task_id: str = "",
        dispatch_id: str = "",
        source: str = "",
    ) -> str:
        try:
            events = self.event_log.read_all()
        except Exception:
            events = []
        try:
            from zf.runtime.runtime_snapshot import (
                latest_snapshot_ref_for_dispatch,
            )

            ref = latest_snapshot_ref_for_dispatch(
                events,
                task_id=task_id,
                dispatch_id=dispatch_id,
                source=source,
            )
            if ref:
                return ref
        except Exception:
            pass
        for event in reversed(events):
            if task_id and event.task_id != task_id:
                continue
            payload = event.payload if isinstance(event.payload, dict) else {}
            if dispatch_id and str(payload.get("dispatch_id") or "") != dispatch_id:
                continue
            ref = str(payload.get("snapshot_ref") or "")
            if ref:
                return ref
        return ""

    def _context_compact_attempts(self) -> set[str]:
        attempts = getattr(self, "_context_compact_attempted", None)
        if attempts is None:
            attempts = set()
            self._context_compact_attempted = attempts
        return attempts

    def _compact_denial_reason(self, role: "RoleConfig") -> str:
        try:
            output = self.transport.capture_log(role.instance_id, lines=80)
        except Exception:
            return ""
        lower = output.lower()
        if "compact" not in lower:
            return ""
        denial_markers = (
            "disabled while a task is in progress",
            "cannot compact while",
            "compact is disabled",
            "compaction is disabled",
        )
        for marker in denial_markers:
            if marker in lower:
                return marker
        return ""

    def _event_age_seconds(self, ts: str | None) -> float | None:
        if not ts:
            return None
        try:
            parsed = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        parsed = parsed.astimezone(timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - parsed).total_seconds())
