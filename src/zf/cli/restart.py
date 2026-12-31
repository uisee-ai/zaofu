"""zf restart — restart the harness or a single role."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from zf.core.config.loader import ConfigError
from zf.core.config.project_context import resolve_project_context
from zf.core.events import EventLog, ZfEvent
from zf.runtime.cli_command import set_default_zf_cli_cmd
from zf.runtime.transport import make_transport
from zf.runtime.workflow_runtime import WorkflowRuntimeCoordinator


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("restart", help="Restart the harness or a single role")
    parser.add_argument("role", nargs="?", default=None, help="Role to restart (omit for full restart)")
    parser.add_argument("--resume-failed-synth", default="", metavar="EVENT_ID",
                        help="Resume this exact kernel synth transport failure with its original inputs")
    parser.add_argument("--resume-failed-reader", default="", metavar="EVENT_ID",
                        help="Resume this exact reader transport checkpoint and its required reads")
    parser.add_argument("--recovery-approval-ref", default="", metavar="PATH",
                        help="Project-local approval artifact bound to a reader or synth timeout checkpoint")
    parser.add_argument("--dry-run", action="store_true", help="Record commands without executing tmux")
    parser.add_argument(
        "--state-dir",
        default=None,
        help="Runtime state dir (default: project.state_dir from zf.yaml)",
    )
    parser.add_argument(
        "--preserve-run-manager",
        action="store_true",
        help="Preserve a dedicated resident Run Manager tmux session during full restart",
    )
    parser.add_argument(
        "--include-run-manager",
        action="store_true",
        help="Also restart the dedicated resident Run Manager session",
    )
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    dry_run = getattr(args, "dry_run", False)
    resume_failure = str(getattr(args, "resume_failed_synth", "") or "")
    reader_failure = str(getattr(args, "resume_failed_reader", "") or "")
    approval_ref = str(getattr(args, "recovery_approval_ref", "") or "")
    if reader_failure and (not args.role or not approval_ref or resume_failure):
        print("Error: --resume-failed-reader requires a role and --recovery-approval-ref, without --resume-failed-synth", file=sys.stderr)
        return 1
    if resume_failure and not args.role:
        print("Error: --resume-failed-synth requires a role", file=sys.stderr)
        return 1
    set_default_zf_cli_cmd()

    try:
        context = resolve_project_context(
            explicit_state_dir=getattr(args, "state_dir", None),
            require_config=True,
            load_config_with_explicit=True,
        )
    except ConfigError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    config = context.config
    state_dir = context.state_dir
    if config is None:
        print("Error: zf.yaml not found. To fix: run 'zf init'", file=sys.stderr)
        return 1

    transport = make_transport(config, dry_run=dry_run)
    event_log = EventLog(state_dir / "events.jsonl") if state_dir.exists() else None

    if args.role:
        if not _run_contract_restart_allowed(
            config,
            None if dry_run else event_log,
            state_dir,
            context.project_root,
            context.config_path,
        ):
            print("Error: run contract drift detected; restart blocked for strict run.", file=sys.stderr)
            return 1
        return _restart_role(
            args.role,
            config,
            transport,
            event_log,
            state_dir,
            context.project_root,
            dry_run,
            **({"resume_failed_synth": resume_failure, "recovery_approval_ref": approval_ref}
               if resume_failure else {}),
            **({"resume_failed_reader": reader_failure, "recovery_approval_ref": approval_ref}
               if reader_failure else {}),
        )
    else:
        if not _run_contract_restart_allowed(
            config,
            None if dry_run else event_log,
            state_dir,
            context.project_root,
            context.config_path,
        ):
            print("Error: run contract drift detected; full restart blocked for strict run.", file=sys.stderr)
            return 1
        return _restart_full(
            config,
            transport,
            event_log,
            state_dir,
            dry_run,
            preserve_run_manager=getattr(args, "preserve_run_manager", False),
            include_run_manager=getattr(args, "include_run_manager", False),
        )


def _run_contract_restart_allowed(
    config,
    event_log,
    state_dir: Path,
    project_root: Path,
    config_path: Path,
) -> bool:
    try:
        from zf.runtime.run_contract import evaluate_run_contract_resume_policy

        policy = evaluate_run_contract_resume_policy(
            config,
            config_path=config_path,
            project_root=project_root,
            state_dir=state_dir,
        )
    except Exception:
        return True
    if policy.get("status") in {"STOP", "WARN"} and event_log is not None:
        event_log.append(ZfEvent(
            type="config.run_contract.resume_checked",
            actor="zf-cli",
            payload=policy,
        ))
    return policy.get("status") != "STOP"


def _restart_role(
    role_name: str,
    config,
    transport,
    event_log,
    state_dir: Path,
    project_root: Path,
    dry_run: bool,
    *,
    resume_failed_synth: str = "",
    resume_failed_reader: str = "",
    recovery_approval_ref: str = "",
) -> int:
    """Restart a single role's pane."""
    role = next((r for r in config.roles if r.name == role_name), None)
    if role is None:
        print(f"Error: Role '{role_name}' not found. Available: {[r.name for r in config.roles]}", file=sys.stderr)
        return 1

    if dry_run:
        print(f"Dry run: would restart role: {role_name}")
        return 0

    orchestrator = WorkflowRuntimeCoordinator(
        state_dir,
        config,
        transport,
        project_root=project_root,
    )
    restart_options = {"resume_failed_synth": resume_failed_synth} if resume_failed_synth else {}
    if resume_failed_synth and recovery_approval_ref:
        restart_options["recovery_approval_ref"] = recovery_approval_ref
    if resume_failed_reader:
        restart_options.update(resume_failed_reader=resume_failed_reader,
                               recovery_approval_ref=recovery_approval_ref)
    decision = orchestrator.restart_role_instance(role, **restart_options)
    if decision.action == "respawn_in_progress":
        print(f"Restart already in progress for role: {role_name}")
        return 0
    if decision.action != "respawn":
        print(f"Error: failed to restart role '{role_name}': {decision.reason}", file=sys.stderr)
        return 1

    if event_log:
        from zf.runtime.artifact_read_capability import _credential_metadata

        generation = _credential_metadata(state_dir, role.instance_id).get("generation")
        event_log.append(ZfEvent(
            type="worker.restarted", actor="zf-cli", origin="kernel",
            task_id=decision.task_id or None,
            payload={
                "role": role_name,
                "role_instance": role.instance_id,
                "artifact_read_generation": generation,
                "recovery_action": decision.action,
                "recovery_reason": decision.reason,
                "resume_failed_synth": resume_failed_synth,
                "resume_failed_reader": resume_failed_reader,
                "recovery_approval_ref": recovery_approval_ref,
            },
        ))

    print(f"Restarted role: {role_name}")
    return 0


def _restart_full(
    config,
    transport,
    event_log,
    state_dir,
    dry_run: bool,
    *,
    preserve_run_manager: bool = False,
    include_run_manager: bool = False,
) -> int:
    """Full restart: stop + start sequence."""
    if dry_run:
        print("Dry run: would stop and restart the harness session.")
        return 0

    from zf.cli.stop import run as stop_run
    from zf.cli.start import run as start_run

    # Stop
    stop_args = argparse.Namespace(
        force=False,
        fast=False,
        preserve_run_manager=preserve_run_manager,
        include_run_manager=include_run_manager,
    )
    stop_run(stop_args)

    # Start
    start_args = argparse.Namespace(dry_run=dry_run)
    result = start_run(start_args)

    if result == 0:
        print("Full restart completed.")
    return result
