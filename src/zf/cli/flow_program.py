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
    from zf.cli.workflow_prepare import run_prepare
    intake = subparsers.add_parser("run-workflow", help="Prepare a workflow proposal for a new objective")
    intake.add_argument("objective")
    intake.add_argument("--state-dir")
    intake.add_argument("--enqueue-only", action="store_true")
    intake.add_argument("--format", choices=["md", "json"], default="md")
    intake.set_defaults(func=run_prepare, kind="workflow", author_program=True, request=None,
                        task=None, backend="", allow_missing_env=False, source_root=None, target_root=None)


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
