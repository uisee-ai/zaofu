"""Pin a Reader target, preserving resource waits across controller restarts."""
from zf.core.config.schema import RoleConfig
from zf.core.events import ZfEvent
from zf.runtime.task_contract_snapshot import TaskContractSnapshotError
from zf.runtime.environment_usage import EnvironmentInUse


def pin_reader_target_or_defer(
    self,
    *,
    role: RoleConfig,
    target_ref: str,
    context,
    child,
    run_id: str,
    causation_id: str,
) -> bool:
    """FIX-9/15①(bizsim r4 F9):reader child 派发前锁定审计对象。

    stage 声明了 target_ref 但渲染为空 → 拒派发(r4 judge 五审即
    审基线树);checkout/HEAD 校验失败 → 拒派发。锁定成功把
    target_commit 写进 child payload 供 briefing/证据绑定消费。
    """
    config = getattr(self, "config", None)
    workflow = getattr(config, "workflow", None)
    stages = getattr(workflow, "stages", []) or []
    stage = next(
        (
            s for s in stages
            if getattr(s, "id", "") == context.stage_id
        ),
        None,
    )
    declared = str(getattr(stage, "target_ref", "") or "").strip() if stage else ""
    cleaned = str(target_ref or "").strip()
    reason = ""
    pinned = ""
    from zf.runtime.reader_target_binding import reader_checkout_ref

    try:
        cleaned = reader_checkout_ref(self.state_dir, child.payload or {}, cleaned)
    except TaskContractSnapshotError as exc:
        reason = f"target_binding_invalid: {exc}"
    unrendered = "${" in cleaned or "{{" in cleaned
    if not reason and declared and (not cleaned or unrendered):
        reason = "target_ref_unresolved"
        cleaned = "" if unrendered else cleaned
    elif not reason and cleaned and not self._fanout_target_ref_is_project_path(cleaned):
        from zf.runtime.reader_snapshot_runtime import (
            ensure_reader_transport_cwd,
            make_setup_progress_sink,
            release_reader_snapshot_leases,
            track_active_setup,
        )
        from zf.runtime.reader_snapshots import SetupApprovalRequiredError
        from zf.runtime.workdirs import WorkdirManager

        manager = None
        snapshot_lease = None
        use_snapshots = (
            getattr(getattr(getattr(self.config, "runtime", None), "workdirs", None), "reader_strategy", "role")
            == "commit_snapshot"
        )
        untrusted_source = bool((child.payload or {}).get("untrusted_source", False))
        operation_id = str((child.payload or {}).get("operation_id") or run_id or "")
        progress_sink = make_setup_progress_sink(
            self.state_dir,
            entry_key=f"{context.trace_id}:{role.instance_id}:{cleaned[:16]}",
            role_instance=role.instance_id,
            run_id=str(context.trace_id or ""),
        )
        try:
            manager = WorkdirManager(state_dir=self.state_dir,
                                     project_root=self.project_root, config=self.config)
            if use_snapshots:
                with track_active_setup(
                    key=f"reader:{context.trace_id}:{role.instance_id}:{operation_id}",
                    run_id=str(context.trace_id or ""),
                    role_instance=role.instance_id,
                ) as cancel_event:
                    snapshot_lease = manager.pin_reader_snapshot(
                        role,
                        cleaned,
                        operation_id=operation_id,
                        run_id=str(context.trace_id or ""),
                        fanout_id=str(context.fanout_id or ""),
                        untrusted_source=untrusted_source,
                        cancel_event=cancel_event,
                        on_progress=progress_sink,
                    )
                pinned = snapshot_lease.commit
            else:
                pinned = manager.pin_reader_target(
                    role,
                    cleaned,
                    operation_id=operation_id,
                    untrusted_source=untrusted_source,
                )
        except SetupApprovalRequiredError as exc:
            progress_sink({"stage": "approval_required", "detail": str(exc)})
            self._emit_fanout_dispatch_deferred_once(
                fanout_id=context.fanout_id, trace_id=context.trace_id,
                stage_id=context.stage_id, child_id=child.child_id, run_id=run_id,
                role_instance=role.instance_id, prompt_kind="reader",
                reason="setup_script_approval_required", state="waiting_setup_approval",
                alive=None, dispatchable=False, causation_id=causation_id,
            )
            if isinstance(child.payload, dict):
                child.payload["pending_setup_digest"] = exc.digest
            return False
        except (EnvironmentInUse, TimeoutError) as exc:
            if (isinstance(exc, EnvironmentInUse) and manager is not None
                    and not use_snapshots and not untrusted_source and role.lifecycle.mode == "resident"):
                from zf.runtime.reader_resident_repin import resident_reader_target

                pinned = resident_reader_target(self, manager, role, context, child.child_id, cleaned)
            released = not pinned and _release_idle_owner(
                self, role, pending_run_id=run_id, workflow_run_id=context.trace_id, stage_id=context.stage_id,
            )
            if released:
                # The controlled action is synchronous. Re-probe the actual
                # resource once after confirmed release; never waive its lock.
                try:
                    if use_snapshots:
                        with track_active_setup(
                            key=f"reader:{context.trace_id}:{role.instance_id}:{operation_id}:retry",
                            run_id=str(context.trace_id or ""),
                            role_instance=role.instance_id,
                        ) as retry_cancel:
                            snapshot_lease = manager.pin_reader_snapshot(
                                role,
                                cleaned,
                                operation_id=operation_id,
                                run_id=str(context.trace_id or ""),
                                fanout_id=str(context.fanout_id or ""),
                                untrusted_source=untrusted_source,
                                cancel_event=retry_cancel,
                                on_progress=progress_sink,
                            )
                        pinned = snapshot_lease.commit
                    else:
                        pinned = manager.pin_reader_target(
                            role,
                            cleaned,
                            operation_id=operation_id,
                            untrusted_source=untrusted_source,
                        )
                except (EnvironmentInUse, TimeoutError):
                    pass
                except Exception as exc:
                    reason = f"pin_failed: {exc}"
            if not pinned and not reason:
                from zf.runtime.reader_wait_recovery import exhaust_reader_wait
                if not released and exhaust_reader_wait(
                    self, role=role, context=context, child=child, run_id=run_id,
                    target_ref=cleaned, causation_id=causation_id,
                ):
                    return False
                try:
                    alive = self.transport.is_alive(role.instance_id)
                except Exception:
                    alive = None  # Unknown transport state is not evidence of death.
                self._emit_fanout_dispatch_deferred_once(
                    fanout_id=context.fanout_id, trace_id=context.trace_id,
                    stage_id=context.stage_id, child_id=child.child_id, run_id=run_id,
                    role_instance=role.instance_id, prompt_kind="reader",
                    reason="reader_environment_busy", state="waiting_environment",
                    alive=alive, dispatchable=False, causation_id=causation_id,
                )
                return False
        except Exception as exc:
            reason = f"pin_failed: {exc}"
        if snapshot_lease is not None and isinstance(child.payload, dict):
            child.payload.update({
                "workdir": snapshot_lease.project_path,
                "snapshot_id": snapshot_lease.snapshot_id,
                "snapshot_tier": snapshot_lease.tier,
                "reader_scratch_dir": snapshot_lease.scratch_dir,
                "reader_env_overrides": dict(snapshot_lease.env_overrides),
                "snapshot_lease_path": snapshot_lease.lease_path,
            })
            cwd_ready, respawned = ensure_reader_transport_cwd(self, role, snapshot_lease)
            child.payload["transport_cwd_rebind_required"] = not cwd_ready
            child.payload["transport_cwd_respawned"] = respawned
            if not cwd_ready:
                release_reader_snapshot_leases(
                    state_dir=self.state_dir,
                    project_root=self.project_root,
                    config=self.config,
                    role_instance=role.instance_id,
                    lease_path=snapshot_lease.lease_path,
                )
                reason = "reader_cwd_rebind_failed"
    if reason:
        failure_payload = {
            "fanout_id": context.fanout_id,
            "trace_id": context.trace_id,
            "stage_id": context.stage_id,
            "child_id": child.child_id,
            "run_id": run_id,
            "role_instance": role.instance_id,
            "target_ref": cleaned,
            "reason": reason,
        }
        self.event_writer.append(ZfEvent(
            type="fanout.child.workdir_mismatch",
            actor="zf-cli",
            payload=failure_payload,
            causation_id=causation_id,
            correlation_id=context.trace_id,
        ))
        self.event_writer.append(ZfEvent(
            type="fanout.child.failed",
            actor="zf-cli",
            payload={
                **failure_payload,
                "failure_class": "reader_workdir_mismatch",
                "failure_kind": "infra",
            },
            causation_id=causation_id,
            correlation_id=context.trace_id,
        ))
        return False
    if pinned and isinstance(child.payload, dict):
        child.payload["target_commit"] = pinned
    return True


def _release_idle_owner(runtime, role: RoleConfig, *, pending_run_id: str = "",
                        workflow_run_id: str = "", stage_id: str = "") -> bool:
    """Release only the managed idle reader; unknown/active holders keep waiting."""
    from zf.runtime.workflow_operation import reduce_workflow_operations
    if not runtime._role_is_on_demand(role):
        return False
    try:
        events = runtime.event_log.read_all()
        operations = reduce_workflow_operations(events)
        for op in operations.values():
            if op.get('role_instance') != role.instance_id or op.get('status') not in {
                'requested', 'reserved', 'running', 'suspended',
            }:
                continue
            # Preparing a request before provider delivery does not make an idle
            # provider its consumer. Keep any previously delivered call fenced.
            never_delivered = (
                bool(pending_run_id and workflow_run_id and stage_id)
                and op.get('status') in {'requested', 'suspended'}
                and op.get('operation_type') == 'fanout_reader_child'
                and op.get('active_attempt_id') == pending_run_id
                and op.get('workflow_run_id') == workflow_run_id
                and op.get('parent_stage_id') == stage_id
                and not any(
                    event.type in {'workflow.operation.started', 'workflow.operation.retry_started',
                                   'fanout.child.dispatched'}
                    and (event.payload.get('operation_id') == op.get('operation_id')
                         or (event.payload.get('role_instance') == role.instance_id
                             and event.payload.get('run_id') == pending_run_id))
                    for event in events
                )
            )
            if not never_delivered:
                return False
        if (runtime._active_provider_turn(role.instance_id)
                or runtime._active_fanout_child_for_instance(role.instance_id) is not None
                or runtime._active_task_for_instance(role.instance_id) is not None):
            return False
        if (runtime.transport.is_alive(role.instance_id)
                or _idle_managed_shell(runtime, role)):
            runtime._suspend_role(role, now=runtime._now())
            return runtime.transport.is_alive(role.instance_id) is False
    except Exception:
        # Lifecycle already records failure; the actual holder check on the
        # next tick remains authoritative and cannot be waived here.
        return False
    return False


def _idle_managed_shell(runtime, role: RoleConfig) -> bool:
    """An exited provider can leave its own empty pane holding the workspace."""
    from pathlib import Path
    from zf.runtime.workdirs import WorkdirManager

    snapshot = runtime.transport.lifecycle_snapshot(role.instance_id)
    probe = snapshot.process_probe
    if (snapshot.role_name != role.instance_id or snapshot.alive
            or not snapshot.pane_pid.isdigit()
            or snapshot.current_command not in {'bash', 'sh', 'zsh', 'fish', 'dash'}
            or probe.get('available') is not True
            or str(probe.get('pane_pid')) != snapshot.pane_pid
            or probe.get('processes') != [] or not snapshot.current_path):
        return False
    plan = WorkdirManager(state_dir=runtime.state_dir, project_root=runtime.project_root,
                          config=runtime.config).plan(role)
    return (plan.enabled and plan.mode == 'worktree' and plan.role_kind == 'reader'
            and Path(snapshot.current_path).resolve() == Path(plan.project_path).resolve())
