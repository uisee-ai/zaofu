"""zf self-repair — run authorized harness self-repair (dispatch consumer).

backlog 0820 block B last mile. Reads autoresearch.repair.dispatch_requested
events from a run's state dir (emitted only when ZF_AUTORESEARCH_AUTO_REPAIR=
authorized + under cap), prepares an isolated ZAOFU worktree + a zf-self-repair
briefing for each, emits autoresearch.repair.dispatched, and with --spawn
launches a headless agent to run the tracked playbook. The repair targets the
harness's own code (src/zf), so it runs in the zaofu repo — not the project the
orchestrator is driving.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.core.events.log import EventLog
from zf.runtime.rsi_worktree_gc import gc_rsi_workspaces
from zf.runtime.self_repair_runner import dispatch_pending_self_repairs, harness_root


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "self-repair",
        help="Run authorized harness self-repair (dispatch_requested consumer)",
    )
    parser.set_defaults(func=lambda a: (parser.print_help() or 0))
    sub = parser.add_subparsers(dest="self_repair_command")

    run = sub.add_parser("run", help="Prepare/dispatch pending self-repair requests")
    run.add_argument("--state-dir", required=True, help="Run state dir with the dispatch_requested events")
    run.add_argument("--harness-root", default=None, help="ZaoFu repo root (default: detected from zf package)")
    run.add_argument("--spawn", action="store_true", help="Spawn a headless agent to run the playbook")
    run.add_argument("--accepted-only", action="store_true", help="Consume only Run Manager accepted repair requests")
    run.add_argument(
        "--backend",
        default="",
        help="Headless backend id for --spawn (codex, claude-code, or antigravity)",
    )
    run.set_defaults(func=run_cmd)

    gc = sub.add_parser(
        "gc",
        help="Audit or safely prune RSI (self-repair/autoresearch) worktrees and refs",
    )
    gc.add_argument("--harness-root", default=None, help="ZaoFu repo root (default: detected from zf package)")
    gc.add_argument("--target-branch", default="HEAD", help="Branch/commit used for merge proof (default: HEAD)")
    gc.add_argument("--apply", action="store_true", help="Remove safe_to_prune worktrees and proven refs (default: dry-run)")
    gc.add_argument(
        "--archive-unmerged",
        action="store_true",
        help="Archive unmerged/dirty RSI worktrees to reports/worktree-archives/ before pruning (requires --apply)",
    )
    gc.add_argument("--format", choices=("text", "json"), default="text")
    gc.set_defaults(func=gc_cmd)


def gc_cmd(args: argparse.Namespace) -> int:
    hroot = harness_root(getattr(args, "harness_root", None))
    report = gc_rsi_workspaces(
        hroot,
        target_branch=str(getattr(args, "target_branch", "HEAD") or "HEAD"),
        apply=bool(getattr(args, "apply", False)),
        archive_unmerged=bool(getattr(args, "archive_unmerged", False)),
    )
    if getattr(args, "format", "text") == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    summary = report["summary"]
    mb = round(summary["reclaimable_bytes"] / (1024 * 1024), 1)
    print(
        f"RSI GC ({report['mode']}) root={report['harness_root']} target={report['target_branch']}\n"
        f"  worktrees: total={summary['worktrees_total']} "
        f"safe_to_prune={summary['worktrees_safe_to_prune']} "
        f"archive_then_prune={summary['worktrees_archive_then_prune']} "
        f"active_protected={summary['worktrees_active_protected']} "
        f"(reclaimable={mb} MiB)\n"
        f"  refs: total={summary['refs_total']} "
        f"safe_to_prune={summary['refs_safe_to_prune']} "
        f"archive_then_prune={summary['refs_archive_then_prune']}"
    )
    if report["mode"] == "apply":
        reclaimed_mb = round(report.get("reclaimed_bytes", 0) / (1024 * 1024), 1)
        print(f"  applied actions={len(report.get('actions', []))} reclaimed={reclaimed_mb} MiB")
    return 0


def run_cmd(args: argparse.Namespace) -> int:
    state_dir = Path(args.state_dir)
    events_path = state_dir / "events.jsonl"
    if not events_path.exists():
        print(f"no events at {events_path}", file=sys.stderr)
        return 1
    log = EventLog(events_path)
    events = log.read_all()
    log.close()
    writer = EventWriter(event_log_from_project(state_dir))
    n = dispatch_pending_self_repairs(
        events,
        writer,
        root=getattr(args, "harness_root", None),
        spawn=getattr(args, "spawn", False),
        backend=getattr(args, "backend", ""),
        request_types=("run.manager.repair.accepted",) if getattr(args, "accepted_only", False)
            else ("autoresearch.repair.dispatch_requested",),
    )
    if n == 0:
        print("no pending self-repair dispatches")
    else:
        suffix = " + spawned" if getattr(args, "spawn", False) else ""
        print(f"{n} self-repair dispatch(es) prepared{suffix}")
    return 0
