"""zf workdir — operator workdir and reader snapshot pool commands."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from zf.core.config.loader import ConfigError, load_config
from zf.runtime.reader_snapshots import ReaderSnapshotPool, open_mailbox_held_roles
from zf.runtime.setup_execution import SetupTrustStore
from zf.runtime.workdirs import WorkdirManager


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("workdir", help="Manage runtime workdirs and snapshots")
    sub = parser.add_subparsers(dest="workdir_cmd")

    repair = sub.add_parser("repair", help="Repair a configured workdir")
    repair.add_argument("instance", help="role instance id, e.g. dev-1")
    repair.set_defaults(func=_run_repair)

    doctor = sub.add_parser("doctor", help="Inspect workdirs and reader snapshot pool health")
    doctor.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    doctor.set_defaults(func=_run_doctor)

    snapshots = sub.add_parser("snapshots", help="List reader commit snapshots and lease status")
    snapshots.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    snapshots.set_defaults(func=_run_snapshots)

    clean = sub.add_parser(
        "clean-snapshots",
        help="Safely reclaim unheld tainted, interrupted preparing, or idle reader snapshots",
    )
    clean.add_argument("--dry-run", action="store_true", help="Report actions without deleting")
    clean.add_argument(
        "--keep-idle",
        action="store_true",
        help="Keep up to --max-retained idle ready snapshots (LRU)",
    )
    clean.add_argument(
        "--max-retained",
        type=int,
        default=None,
        help="Override snapshot_max_retained when --keep-idle is set",
    )
    clean.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    clean.set_defaults(func=_run_clean_snapshots)

    approve = sub.add_parser(
        "approve-setup",
        help="Approve a setup script SHA-256 digest for untrusted/gated worktree preparation",
    )
    approve.add_argument("digest", help="64-character SHA-256 hex digest of setup script")
    approve.add_argument("--note", default="", help="Optional operator note")
    approve.set_defaults(func=_run_approve_setup)

    parser.set_defaults(func=_run)


def _run(args: argparse.Namespace) -> int:
    print(
        "Usage: zf workdir {repair|doctor|snapshots|clean-snapshots|approve-setup} ...",
        file=sys.stderr,
    )
    return 2


def _run_repair(args: argparse.Namespace) -> int:
    try:
        project_root, state_dir, config = _load_runtime()
        actions = WorkdirManager(
            state_dir=state_dir,
            project_root=project_root,
            config=config,
        ).repair(args.instance)
    except (ConfigError, RuntimeError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print("Workdir repair:")
    for action in actions:
        print(f"  - {action}")
    return 0


def _run_doctor(args: argparse.Namespace) -> int:
    try:
        project_root, state_dir, config = _load_runtime()
        issues = WorkdirManager(
            state_dir=state_dir,
            project_root=project_root,
            config=config,
        ).doctor()
    except (ConfigError, RuntimeError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps({"ok": not issues, "issues": issues}, ensure_ascii=False, indent=2))
        return 0 if not issues else 1
    if not issues:
        print("Workdirs healthy.")
        return 0
    print("Workdir issues:")
    for issue in issues:
        print(f"  - {issue}")
    return 1


def _run_snapshots(args: argparse.Namespace) -> int:
    try:
        project_root, state_dir, config = _load_runtime()
        pool = ReaderSnapshotPool(
            state_dir=state_dir,
            project_root=project_root,
            config=config,
        )
        rows = pool.doctor(mailbox_held_roles=open_mailbox_held_roles(state_dir))
    except (ConfigError, RuntimeError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps({"snapshots": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("No reader commit snapshots.")
        return 0
    for row in rows:
        held = f" retention={row['retention_reason']}" if row["retention_reason"] else ""
        print(
            f"- {row['snapshot_id']} commit={row['commit'][:12]} tier={row['tier']} "
            f"status={row['status']} leases={row['active_leases']}{held}"
        )
    return 0


def _run_clean_snapshots(args: argparse.Namespace) -> int:
    try:
        project_root, state_dir, config = _load_runtime()
        pool = ReaderSnapshotPool(
            state_dir=state_dir,
            project_root=project_root,
            config=config,
        )
        results = pool.clean(
            dry_run=bool(args.dry_run),
            include_idle=not bool(args.keep_idle),
            max_retained=args.max_retained,
            mailbox_held_roles=open_mailbox_held_roles(state_dir),
        )
    except (ConfigError, RuntimeError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps({"results": results}, ensure_ascii=False, indent=2))
        return 0
    if not results:
        print("No snapshots eligible for cleanup.")
        return 0
    for row in results:
        extra = f" ({row['reason']})" if row.get("reason") else ""
        print(f"- {row['snapshot_id']}: {row['action']}{extra}")
    return 0


def _run_approve_setup(args: argparse.Namespace) -> int:
    try:
        _project_root, state_dir, _config = _load_runtime()
        entry = SetupTrustStore(state_dir).approve(args.digest, note=args.note)
    except (ConfigError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Approved setup script sha256={entry['digest']}")
    return 0


def _load_runtime():
    project_root = Path.cwd()
    config = load_config(project_root / "zf.yaml")
    raw_state = Path(config.project.state_dir)
    state_dir = raw_state if raw_state.is_absolute() else project_root / raw_state
    return project_root, state_dir, config
