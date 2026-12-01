"""Local, effect-free preview of an authored Run program."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from zf.core.workflow.run_program import compile_run_program


def register_preview(subparsers: argparse._SubParsersAction) -> None:
    command = subparsers.add_parser("program-preview", help="Check authored source and print its frozen instructions")
    command.add_argument("--source", required=True, type=Path)
    command.add_argument("--contract", required=True, type=Path, help="JSON request/result schemas and bounds")
    command.set_defaults(func=run_preview)
    revision = subparsers.add_parser("program-revise",help="Ask the configured OA to revise an approved active program")
    revision.add_argument("--run",required=True)
    revision.add_argument("--parent",required=True,help="Current compiled program SHA-256")
    revision.add_argument("--feedback",required=True)
    revision.add_argument("--state-dir")
    revision.set_defaults(func=run_revision)
    from zf.cli.workflow_prepare import run_prepare
    intake = subparsers.add_parser("run-workflow", help="Prepare a workflow proposal for a new objective")
    intake.add_argument("objective")
    intake.add_argument("--kind", choices=("workflow", "prd"), default="workflow")
    intake.add_argument("--source-ref", help="Bind a project-local requirement document to the proposal")
    intake.add_argument("--target-root", help="Registered project delivery root")
    intake.add_argument("--state-dir")
    intake.add_argument("--enqueue-only", action="store_true")
    intake.add_argument("--allow-revision", action="store_true", help="Request bounded OA revisions for this Run")
    intake.add_argument("--format", choices=["md", "json"], default="md")
    intake.set_defaults(func=run_prepare, kind="workflow", author_program=True, request=None,
                        task=None, backend="", allow_missing_env=False, source_root=None, target_root=None)


def run_revision(args: argparse.Namespace) -> int:
    from types import SimpleNamespace
    from zf.core.config.project_context import resolve_project_context
    from zf.core.events.factory import event_log_from_project
    from zf.core.events.writer import EventWriter
    from zf.runtime.workflow_program_revision_request import revise

    context = resolve_project_context(explicit_state_dir=args.state_dir,load_config_with_explicit=True)
    log = event_log_from_project(context.state_dir,config=context.config)
    try:
        runtime = SimpleNamespace(state_dir=context.state_dir,project_root=context.project_root,config=context.config,
                                  event_writer=EventWriter(log),event_log=log)
        result = revise(runtime,run_id=args.run,parent=args.parent,feedback=args.feedback)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0
    except (ValueError,OSError) as exc:
        print(str(exc),file=sys.stderr)
        return 2
    finally:
        log.close()


def run_preview(args: argparse.Namespace) -> int:
    try:
        if args.source.stat().st_size > 65_536 or args.contract.stat().st_size > 262_144:
            raise ValueError("source or contract exceeds its size limit")
        result = compile_run_program(args.source.read_text(encoding="utf-8"),
                                     json.loads(args.contract.read_text(encoding="utf-8")))
    except (OSError, ValueError, RecursionError) as exc:
        print(f"Invalid workflow program: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    return 0
