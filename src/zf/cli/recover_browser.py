"""Preview or authorize a scoped recovery for an existing supervised incident."""
import json
import os
import sys

from zf.core.config.project_context import resolve_project_context
from zf.core.events.factory import event_log_from_project
from zf.core.events.writer import EventWriter
from zf.runtime.browser_recovery_approval import authorize
from zf.runtime.control_actions import ControlledActionService


def register(subparsers):
    parser = subparsers.add_parser("browser", help="Preview or pin isolated Agent Browser retries for a supervised incident")
    parser.add_argument("--escalation", required=True)
    parser.add_argument("--command-id", required=True)
    parser.add_argument("--approve", action="store_true", help="Read the current decision token from standard input")
    parser.add_argument("--preview-digest", default="")
    parser.set_defaults(func=run)


def run(args):
    try:
        if os.environ.get("ZF_ROLE_INSTANCE") or os.environ.get("ZF_RESULT_SUBMIT_TOKEN_FILE"):
            raise ValueError("operator context required")
        if args.approve and not args.preview_digest:
            raise ValueError("review the current preview and supply --preview-digest")
        ctx = resolve_project_context()
        service = ControlledActionService(ctx.state_dir,
            EventWriter(event_log_from_project(ctx.state_dir, config=ctx.config)),
            config=ctx.config, project_root=ctx.project_root, actor="operator:cli", surface="cli")
        result = authorize(service, escalation_id=args.escalation, command_id=args.command_id,
                           preview_digest=args.preview_digest if args.approve else "",
                           token=sys.stdin.readline(1024).strip() if args.approve else "")
    except (ValueError, KeyError, TypeError, OSError) as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}))
        return 1
    print(json.dumps(result, indent=2))
    return 0
