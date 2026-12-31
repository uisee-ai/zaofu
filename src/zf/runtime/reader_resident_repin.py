"""Read an unchanged resident planner checkout under its existing shared fence."""
from dataclasses import asdict
import json
from pathlib import Path
from typing import Any

from zf.core.config.schema import RoleConfig
from zf.core.safety import assert_owned_workdir
from zf.runtime.environment_usage import environment_in_use
from zf.runtime.workflow_operation import reduce_workflow_operations
from zf.runtime.workdirs import WorkdirManager


def _settled_target(runtime: Any, instance: str, context: Any, child_id: str, target: str) -> str:
    events = runtime.event_log.read_all()
    last = next((e for e in reversed(events) if e.type == "fanout.child.dispatched"
                 and e.payload.get("role_instance") == instance), None)
    if last is None or last.origin != "kernel":
        return ""
    sent = last.payload
    if any(not expected or sent.get(key) != expected for key, expected in (
        ("workflow_run_id", context.trace_id), ("stage_id", context.stage_id),
        ("child_id", child_id), ("target_ref", target),
    )):
        return ""
    operations = reduce_workflow_operations(events)
    if any(op.get("role_instance") == instance and op.get("status") in {
        "requested", "reserved", "running", "suspended",
    } for op in operations.values()):
        return ""
    op = operations.get(sent.get("operation_id"), {})
    if (op.get("status") != "settled" or op.get("operation_type") != "fanout_reader_child"
            or op.get("role_instance") != instance or op.get("workflow_run_id") != context.trace_id
            or op.get("parent_stage_id") != context.stage_id
            or op.get("request_hash") != sent.get("request_hash")
            or not sent.get("attempt_id") or op.get("active_attempt_id") != sent["attempt_id"]):
        return ""
    settled = next((e for e in reversed(events) if e.id == op.get("last_event_id")), None)
    if not settled or settled.type != "workflow.operation.settled" or settled.origin != "kernel":
        return ""
    admitted = next((e for e in reversed(events) if e.id == op.get("call_result_admitted_event_id")), None)
    if (not admitted or admitted.origin != "kernel"
            or any(not sent.get(k) or admitted.payload.get(k) != sent[k]
                   for k in ("workflow_run_id", "operation_id", "attempt_id", "request_hash"))):
        return ""
    return str(sent.get("target_commit") or "")


def resident_reader_target(runtime: Any, manager: WorkdirManager, role: RoleConfig,
                           context: Any, child_id: str, target: str) -> str:
    """A busy checkout may be read only when the previous pin still holds."""
    instance = role.instance_id
    try:
        settings = manager.config.runtime.workdirs
        project = manager.config.project
        if (role.lifecycle.mode != "resident" or settings.reader_strategy != "role"
                or settings.reader_checkout_mode != "auto"
                or settings.provision_paths or settings.copy_paths or settings.required_paths
                or settings.frozen_input_dirs or project.setup_script or project.setup_steps):
            return ""
        plan = manager.plan(role)
        if (not plan.enabled or plan.mode != "worktree" or plan.role_kind != "reader"
                or plan.checkout_policy != "reuse_baseline_readonly"):
            return ""
        if (runtime._last_worker_state.get(instance, "idle") not in {"idle", "ready"}
                or runtime._active_provider_turn(instance)
                or runtime._active_fanout_child_for_instance(instance) is not None
                or runtime._active_task_for_instance(instance) is not None):
            return ""
        pinned = _settled_target(runtime, instance, context, child_id, target)
        if not pinned:
            return ""
        path = Path(plan.project_path)
        owner = assert_owned_workdir(path.parent, state_dir=manager.state_dir, workdir_root=manager.root)
        if (owner.instance_id != instance or owner.project_name != project.name
                or Path(owner.project_root).resolve() != manager.project_root.resolve()
                or path.is_symlink() or path.parent.is_symlink()):
            return ""
        live = runtime.transport.lifecycle_snapshot(instance)
        if (live.role_name != instance or live.alive is not True or not live.current_path
                or Path(live.current_path).resolve() != path.resolve()):
            return ""
        with environment_in_use(path):
            meta = json.loads((path.parent / "meta.json").read_text(encoding="utf-8"))
            expected = dict(asdict(plan), branch_or_ref=target, target_ref=target, source_commit=pinned)
            if (meta.get("git_worktree_created") is not True or meta.get("reused_workspace_path")
                    or any(meta.get(k) != v for k, v in expected.items())):
                return ""
            git = manager._git

            def common(root: Path) -> Path:
                value = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
                return Path(value.strip()).resolve()

            if (Path(git(path, "rev-parse", "--show-toplevel").strip()).resolve() != path.resolve()
                    or common(path) != common(manager.project_root)
                    or git(path, "rev-parse", "--abbrev-ref", "HEAD").strip() != "HEAD"
                    or git(path, "rev-parse", "HEAD").strip() != pinned
                    or git(path, "--no-optional-locks", "status", "--porcelain", "--untracked-files=all")
                    or git(manager.project_root, "rev-parse", "--verify",
                           f"{manager._resolve_reader_checkout_ref(target)}^{{commit}}").strip() != pinned):
                return ""
            return pinned
    except Exception:
        # Preserve the existing environment wait when any ownership or Git probe is unavailable.
        return ""
