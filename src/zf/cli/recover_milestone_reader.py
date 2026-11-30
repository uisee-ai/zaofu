"""Preview or request one fresh independent Reader after a milestone execution failure."""

import json
import os
import sys

from zf.core.config.project_context import resolve_project_context
from zf.core.events.factory import event_log_from_project
from zf.core.events.writer import EventWriter
from zf.runtime.product_milestone_retry import request_retry


def register(sub):
    command = sub.add_parser("milestone-reader", help="Repeat a blocked milestone Reader on its original target and evidence")
    command.add_argument("--operation", required=True)
    command.add_argument("--state-dir")
    command.add_argument("--approval-ref", default="")
    command.add_argument("--apply", action="store_true")
    command.set_defaults(func=run)


def run(args):
    from zf.cli.recover import _run_contract_recovery_allowed

    ctx = resolve_project_context(explicit_state_dir=args.state_dir, load_config_with_explicit=True)
    log = event_log_from_project(ctx.state_dir, config=ctx.config)
    try:
        if args.apply:
            if os.environ.get("ZF_ROLE_INSTANCE"):
                raise ValueError("Only an operator can authorize a fresh milestone review")
            if not _run_contract_recovery_allowed(ctx.config, log, ctx.state_dir, ctx.project_root, ctx.config_path, fail_closed=True):
                raise ValueError("Run contract drift blocks recovery")
        result = request_retry(ctx.state_dir, log, EventWriter(log), args.operation, args.approval_ref, apply=args.apply)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ValueError, OSError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        log.close()

