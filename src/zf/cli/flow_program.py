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
