"""zf resume — targeted cold-restart recovery by Task or Role instance."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path

from zf.core.config.project_context import resolve_project_context
from zf.runtime.targeted_resume import (
    execute_targeted_resume,
    plan_targeted_resume,
    resume_by_session_id,
)


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "resume",
        help="Targeted restart recovery for a specific Task, Role, or Session ID (auto|native|handoff).",
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--task", dest="task_id", default="", help="Task ID to recover (e.g. T17).")
    target.add_argument("--role", dest="role_instance", default="", help="Role instance ID (e.g. dev-lane-3).")
    target.add_argument(
        "--session",
        dest="session_ref",
        default="",
        help="Unified zf_session_key (wf:..., agent:..., term:...) or provider_session_id.",
    )
    parser.add_argument("--stage", default="", help="Optional Task stage filter (e.g. impl, verify).")
    parser.add_argument("--run", dest="workflow_run_id", default="", help="Optional workflow run ID.")
    parser.add_argument(
        "--mode",
        choices=["auto", "native", "handoff"],
        default="auto",
        help="auto (native if available else handoff), native (fail closed), or handoff (fresh + handoff packet).",
    )
    parser.add_argument(
        "--provider",
        choices=["", "codex", "claude-code"],
        default="",
        help="Optional target provider override (triggers handoff when switching providers).",
    )
    parser.add_argument(
        "--force-takeover",
        action="store_true",
        default=False,
        help="Allow planning/resuming even while a human takeover lease is active.",
    )
    parser.add_argument("--dry-run", action="store_true", default=False, help="Preview recovery plan without mutating state.")
    parser.add_argument("--state-dir", default=None, help="Explicit state directory override.")
    parser.add_argument("--json", dest="as_json", action="store_true", default=False, help="Emit JSON output.")
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    ctx = resolve_project_context(
        explicit_state_dir=getattr(args, "state_dir", None),
        load_config_with_explicit=True,
    )
    session_ref = str(getattr(args, "session_ref", "") or "").strip()
    if session_ref:
        result = resume_by_session_id(
            state_dir=Path(ctx.state_dir),
            project_root=Path(ctx.project_root),
            session_ref=session_ref,
            config=ctx.config,
            mode=str(getattr(args, "mode", "auto") or "auto"),
            provider_override=str(getattr(args, "provider", "") or "").strip(),
            force_takeover=bool(getattr(args, "force_takeover", False)),
            dry_run=bool(getattr(args, "dry_run", False)),
        )
    else:
        kwargs = dict(
            state_dir=Path(ctx.state_dir),
            project_root=Path(ctx.project_root),
            config=ctx.config,
            task_id=str(getattr(args, "task_id", "") or "").strip(),
            stage=str(getattr(args, "stage", "") or "").strip(),
            workflow_run_id=str(getattr(args, "workflow_run_id", "") or "").strip(),
            role_instance=str(getattr(args, "role_instance", "") or "").strip(),
            mode=str(getattr(args, "mode", "auto") or "auto"),
            provider_override=str(getattr(args, "provider", "") or "").strip(),
            force_takeover=bool(getattr(args, "force_takeover", False)),
        )
        result = plan_targeted_resume(**kwargs) if getattr(args, "dry_run", False) else execute_targeted_resume(**kwargs)

    if getattr(args, "as_json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        if not result.get("ok"):
            print(f"Resume blocked: {result.get('error') or 'unknown error'}", file=sys.stderr)
            return 1
        cmd = " ".join(shlex.quote(p) for p in (result.get("resume_argv") or []))
        print(f"target: {result['target_kind']} ({result.get('binding_key') or result.get('role_instance')})")
        print(f"mode: {result['resolved_mode']}" + (f" (fallback: {result['fallback_reason']})" if result.get("fallback_reason") else ""))
        print(f"provider: {result['provider']}  cwd: {result['cwd']}")
        print(f"permission_mode: {result.get('permission_mode')}  flags: {' '.join(result.get('permission_flags') or []) or 'none'}")
        if result.get("handoff_packet_ref"):
            print(f"handoff_packet: {result['handoff_packet_ref']}")
        if cmd:
            print(f"command: {cmd}")
    return 0 if result.get("ok") else 1
