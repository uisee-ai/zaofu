"""zf state — deterministic runtime-state maintenance commands."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from zf.core.config.loader import ConfigError
from zf.core.config.project_context import resolve_project_context
from zf.core.safety import PathGuard, PathGuardError


_TRUTH_FILES = (
    "events.jsonl",
    "kanban.json",
    "feature_list.json",
    "session.yaml",
    "role_sessions.yaml",
)
_REBUILDABLE_DIRS = (
    "briefings",
    "diagnostics",
    "instructions",
    "logs",
    "skills",
    "workdirs",
)
_REBUILDABLE_FILES = (
    "cost.jsonl",
    "progress.md",
    "skills.lock.json",
)


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("state", help="Inspect or clean runtime state")
    sub = parser.add_subparsers(dest="state_cmd")

    clean = sub.add_parser("clean", help="Clean rebuildable runtime projections")
    clean.add_argument("--dry-run", action="store_true", help="Only print actions")
    clean.add_argument("--confirm", action="store_true", help="Apply safe cleanup")
    clean.add_argument("--archive", action="store_true", help="Assert archive intent")
    clean.add_argument(
        "--preserve-config",
        action="store_true",
        help="Kept for command compatibility; zf.yaml is always preserved",
    )
    clean.set_defaults(func=_run_clean)

    reconcile = sub.add_parser(
        "reconcile",
        help="Detect Kanban and tmux pane desync (in_progress without a live worker)",
    )
    reconcile.add_argument(
        "--reset", action="store_true",
        help="Reset orphaned in_progress tasks back to `ready`. "
             "Without this flag, only reports.",
    )
    reconcile.add_argument(
        "--dry-run", action="store_true",
        help="Print intended resets without applying. Implies report mode.",
    )
    reconcile.add_argument(
        "--state-dir", default=None,
        help="Override project state_dir (default: from zf.yaml).",
    )
    reconcile.set_defaults(func=_run_reconcile)

    retention = sub.add_parser(
        "retention-plan",
        help="Inventory retention classes and safe reclaim candidates (read-only)",
    )
    retention.add_argument(
        "--state-dir",
        default=None,
        help="Override project state_dir (default: from zf.yaml).",
    )
    retention.add_argument(
        "--workdirs-root",
        default=None,
        help="Override effective workdirs root (default: runtime.workdirs.root from zf.yaml or <state_dir>/workdirs).",
    )
    retention.add_argument(
        "--json",
        action="store_true",
        help="Print the stable machine-readable inventory.",
    )
    retention.set_defaults(func=_run_retention_plan)

    prune = sub.add_parser(
        "prune",
        help="Safely prune eligible rebuildable projections, rotate oversized logs, or clean stale project Codex rollouts",
    )
    prune.add_argument("--state-dir", default=None, help="Override project state_dir.")
    prune.add_argument("--workdirs-root", default=None, help="Override effective workdirs root.")
    prune.add_argument("--apply", action="store_true", help="Apply deletions/rotations (default: dry-run).")
    prune.add_argument("--rotate-logs", action="store_true", help="Rotate oversized runtime logs.")
    prune.add_argument("--log-max-bytes", type=int, default=10 * 1024 * 1024, help="Log rotation threshold in bytes.")
    prune.add_argument(
        "--prune-user-shared-codex-days",
        type=float,
        default=None,
        help="Remove inactive project-scoped user_shared Codex rollouts older than N days.",
    )
    prune.add_argument("--json", action="store_true", help="Print machine-readable prune summary.")
    prune.set_defaults(func=_run_prune)

    parser.set_defaults(func=_run_help)


def _run_help(args: argparse.Namespace) -> int:
    print("Usage: zf state <clean|reconcile|retention-plan|prune>", file=sys.stderr)
    return 2


def _resolve_effective_workdirs_root(
    context: Any,
    *,
    explicit_state_dir: str | Path | None = None,
    explicit_workdirs_root: str | Path | None = None,
) -> Path | None:
    if explicit_workdirs_root:
        candidate = Path(explicit_workdirs_root).expanduser()
        if not candidate.is_absolute():
            candidate = context.project_root / candidate
        return candidate.resolve()
    config = context.config
    project_root = context.project_root
    if config is None and explicit_state_dir is not None:
        sibling_cfg = context.state_dir.parent / "zf.yaml"
        if sibling_cfg.exists():
            try:
                from zf.core.config.loader import load_config

                loaded = load_config(sibling_cfg)
                configured_state = Path(loaded.project.state_dir)
                if not configured_state.is_absolute():
                    configured_state = sibling_cfg.parent / configured_state
                if configured_state.resolve() == context.state_dir.resolve():
                    config = loaded
                    project_root = sibling_cfg.parent.resolve()
            except ConfigError:
                config = None
    if config is None:
        return None
    raw_root = Path(config.runtime.workdirs.root)
    if raw_root.is_absolute():
        return raw_root.resolve()
    if raw_root.parts and raw_root.parts[0] == ".zf":
        return context.state_dir.joinpath(*raw_root.parts[1:]).resolve()
    return (project_root / raw_root).resolve()


def _run_retention_plan(args: argparse.Namespace) -> int:
    explicit_state_dir = getattr(args, "state_dir", None)
    try:
        context = resolve_project_context(
            explicit_state_dir=explicit_state_dir,
        )
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    from zf.runtime.retention_inventory import build_retention_inventory

    workdirs_root = _resolve_effective_workdirs_root(
        context,
        explicit_state_dir=explicit_state_dir,
        explicit_workdirs_root=getattr(args, "workdirs_root", None),
    )
    report = build_retention_inventory(context.state_dir, workdirs_root=workdirs_root)
    if bool(getattr(args, "json", False)):
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        _print_retention_plan(report)
    return 1 if report["status"] == "missing" else 0


def _run_prune(args: argparse.Namespace) -> int:
    explicit_state_dir = getattr(args, "state_dir", None)
    try:
        context = resolve_project_context(explicit_state_dir=explicit_state_dir)
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    from zf.runtime.retention_prune import execute_retention_prune

    workdirs_root = _resolve_effective_workdirs_root(
        context,
        explicit_state_dir=explicit_state_dir,
        explicit_workdirs_root=getattr(args, "workdirs_root", None),
    )
    result = execute_retention_prune(
        context.state_dir,
        project_root=context.project_root,
        workdirs_root=workdirs_root,
        apply=bool(getattr(args, "apply", False)),
        rotate_logs=bool(getattr(args, "rotate_logs", False)),
        log_max_bytes=int(getattr(args, "log_max_bytes", 10 * 1024 * 1024)),
        prune_user_shared_codex_days=getattr(args, "prune_user_shared_codex_days", None),
    )
    if bool(getattr(args, "json", False)):
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    else:
        print(
            f"[{result['mode']}] candidates={len(result['pruned_candidates'])} "
            f"rotated_logs={len(result['rotated_logs'])} "
            f"codex_rollouts={len(result['pruned_codex_rollouts'])} "
            f"reclaimed_bytes={result['reclaimed_bytes']}"
        )
    return 0


def _print_retention_plan(report: dict[str, Any]) -> None:
    totals = report.get("totals") if isinstance(report.get("totals"), dict) else {}
    print("State retention plan (read-only dry-run)")
    print(f"State: {report.get('state_dir', '')}")
    print(f"Status: {report.get('status', 'unknown')}")
    print(f"Files: {int(totals.get('file_count') or 0)}")
    print(f"Bytes: {int(totals.get('bytes') or 0)}")
    print(
        "Estimated reclaim bytes: "
        f"{int(totals.get('estimated_reclaim_bytes') or 0)}"
    )
    candidates = report.get("candidates")
    candidates = candidates if isinstance(candidates, list) else []
    if candidates:
        print("Eligible candidates:")
        for item in candidates:
            print(
                f"  - {item.get('path', '')}: {int(item.get('bytes') or 0)} bytes "
                f"({item.get('reason', '')})"
            )
    else:
        print("No proven reclaim candidates.")
    blocked = report.get("blocked")
    blocked = blocked if isinstance(blocked, list) else []
    if blocked:
        print(f"Blocked/unknown groups: {len(blocked)}")


def _run_clean(args: argparse.Namespace) -> int:
    try:
        report = _build_clean_report(archive_requested=bool(args.archive))
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    dry_run = bool(args.dry_run) or not bool(args.confirm)
    _print_clean_report(report, dry_run=dry_run)
    if dry_run:
        return 0 if not report["hard_blockers"] else 1

    if report["hard_blockers"] or report["archive_blockers"]:
        print("Refusing to clean until blockers are resolved.", file=sys.stderr)
        return 1

    removed: list[str] = []
    try:
        for path_text in report["delete_candidates"]:
            path = Path(path_text)
            PathGuard.assert_under(path, Path(report["state_dir"]))
            PathGuard.assert_safe_to_delete(path)
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
            removed.append(path_text)
    except (OSError, PathGuardError) as exc:
        print(f"Error: unsafe cleanup path: {exc}", file=sys.stderr)
        return 1

    print("Clean completed:")
    for item in removed:
        print(f"  - removed {item}")
    if not removed:
        print("  - nothing to remove")
    return 0


def _build_clean_report(*, archive_requested: bool) -> dict[str, Any]:
    context = resolve_project_context(require_config=True)
    state_dir = context.state_dir
    report: dict[str, Any] = {
        "project_root": str(context.project_root),
        "state_dir": str(state_dir),
        "archive_requested": archive_requested,
        "truth_files": [],
        "delete_candidates": [],
        "hard_blockers": [],
        "archive_blockers": [],
    }

    if not state_dir.exists():
        report["hard_blockers"].append(f"state_dir missing: {state_dir}")
        return report

    lock_path = state_dir / "loop.lock"
    if lock_path.exists():
        report["hard_blockers"].append(f"harness appears running: {lock_path}")

    for name in _TRUTH_FILES:
        path = state_dir / name
        if path.exists():
            report["truth_files"].append(str(path))
            if _has_content(path) and not archive_requested:
                report["archive_blockers"].append(
                    f"{name} has content; use --archive after archiving evidence"
                )

    for name in _REBUILDABLE_DIRS:
        path = state_dir / name
        if path.exists():
            report["delete_candidates"].append(str(path))
    for name in _REBUILDABLE_FILES:
        path = state_dir / name
        if path.exists():
            report["delete_candidates"].append(str(path))
    return report


def _has_content(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        return bool(path.read_text(encoding="utf-8").strip())
    except OSError:
        return True


def _print_clean_report(report: dict[str, Any], *, dry_run: bool) -> None:
    mode = "dry-run" if dry_run else "confirm"
    print(f"State clean ({mode})")
    print(f"Project: {report['project_root']}")
    print(f"State: {report['state_dir']}")
    if report["truth_files"]:
        print("Truth files preserved:")
        for item in report["truth_files"]:
            print(f"  - {item}")
    if report["delete_candidates"]:
        print("Rebuildable delete candidates:")
        for item in report["delete_candidates"]:
            print(f"  - {item}")
    else:
        print("No rebuildable delete candidates.")
    if report["hard_blockers"]:
        print("Hard blockers:")
        for item in report["hard_blockers"]:
            print(f"  - {item}")
    if report["archive_blockers"]:
        print("Archive blockers:")
        for item in report["archive_blockers"]:
            print(f"  - {item}")


# ---------------------------------------------------------------------------
# zf state reconcile — detect kanban ⇄ tmux pane desync
# (backlog P2 #10, 2026-05-14)
#
# Scenario: an orchestrator crash / tmux kill / OS reboot can leave
# kanban tasks marked `in_progress` (assigned_to=<role>) while the
# corresponding tmux pane is gone. Without intervention, the orchestrator
# never finds anyone to "rework" the task (the pane is dead), and WIP=1
# slots silently leak. `reconcile` surfaces these.
# ---------------------------------------------------------------------------

_INFLIGHT_STATUSES = {"in_progress", "dispatched", "ready"}


def _run_reconcile(args: argparse.Namespace) -> int:
    import json
    from zf.core.task.store import TaskStore
    from zf.core.events import event_log_from_project
    from zf.core.events.writer import EventWriter
    from zf.core.events.factory import EventSigningConfigError

    try:
        ctx = resolve_project_context(
            explicit_state_dir=getattr(args, "state_dir", None),
        )
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    state_dir = ctx.state_dir
    if not state_dir.exists():
        print(f"Error: state dir does not exist: {state_dir}", file=sys.stderr)
        return 1

    task_store = TaskStore(state_dir / "kanban.json")
    inflight = [t for t in task_store.list_all() if t.status in _INFLIGHT_STATUSES]
    if not inflight:
        print("OK: no in-flight tasks; nothing to reconcile.")
        return 0

    live_panes = _live_tmux_panes(ctx.config)

    orphans: list[tuple[str, str, str, str]] = []  # (task_id, status, assignee, reason)
    healthy = 0
    for task in inflight:
        assignee = (task.assigned_to or "").strip()
        if not assignee:
            if task.status == "in_progress":
                orphans.append((task.id, task.status, "<none>",
                                "in_progress but no assignee"))
            else:
                healthy += 1
            continue
        if assignee in live_panes:
            healthy += 1
        else:
            orphans.append((
                task.id, task.status, assignee,
                f"assignee {assignee!r} has no live tmux pane",
            ))

    print(f"reconcile: {len(inflight)} in-flight task(s)")
    print(f"  healthy:  {healthy}")
    print(f"  orphaned: {len(orphans)}")
    print(f"  live panes: {sorted(live_panes) if live_panes else '(no tmux session)'}")
    if not orphans:
        return 0

    print()
    print("Orphaned tasks:")
    for tid, status, assignee, reason in orphans:
        print(f"  - {tid:14s}  status={status:12s}  assignee={assignee:12s}  {reason}")

    if not getattr(args, "reset", False) or getattr(args, "dry_run", False):
        print()
        print("Run `zf state reconcile --reset` to push these tasks back to `ready`")
        print("(removes assignee and clears dispatched_at; events are append-only).")
        return 0 if not orphans else 2  # 2 = state inconsistent, no action taken

    # Reset: status → ready, assignee → None, dispatched_at → None
    try:
        event_log = event_log_from_project(state_dir, config=ctx.config)
    except EventSigningConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    writer = EventWriter(event_log)

    reset_count = 0
    for tid, _status, assignee, reason in orphans:
        task_store.update(
            tid, status="ready", assigned_to=None, dispatched_at=None,
            active_dispatch_id="",
        )
        writer.emit(
            "task.status_changed",
            actor="zf-cli",
            task_id=tid,
            payload={
                "from_status": _status,
                "to_status": "ready",
                "from_assignee": assignee,
                "to_assignee": None,
                "source": "state_reconcile",
                "reason": reason,
            },
        )
        reset_count += 1

    print(f"\nreset {reset_count} task(s) back to `ready`.")
    return 0


def _live_tmux_panes(config) -> set[str]:
    """Return the set of role instance_ids currently visible as tmux panes.

    Matches the 3-signal logic in
    ``src/zf/runtime/tmux_layout.py:_find_pane_by_instance``:
      1. ``@zf_instance_id`` user option set on the pane
      2. ``pane_title`` equals the instance_id (rarely survives — claude/
         codex overwrite the title with their activity)
      3. ``pane_current_path`` contains ``/.zf/workdirs/<instance_id>/``

    Returns empty set if tmux is not running OR the session does not
    exist (the reconcile path treats that as "no live workers", i.e.
    every in-flight task is potentially orphaned — operator decides).
    """
    import subprocess

    session_name = getattr(config.session, "tmux_session", "") if config else ""
    if not session_name:
        return set()
    try:
        result = subprocess.run(
            ["tmux", "list-panes", "-t", session_name, "-a",
             "-F", "#{@zf_instance_id}\t#{pane_title}\t#{pane_current_path}"],
            capture_output=True, text=True, check=False, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    if result.returncode != 0:
        return set()

    known: set[str] = set()
    if config is not None and getattr(config, "roles", None):
        # The loader already expands replicas into per-instance RoleConfig
        # entries with distinct ``instance_id`` (e.g. dev-1..dev-4),
        # so we read that field directly instead of guessing replica suffixes.
        for role in config.roles:
            inst = getattr(role, "instance_id", "") or role.name
            known.add(inst)

    found: set[str] = set()
    for line in (result.stdout or "").splitlines():
        parts = line.split("\t", 2)
        while len(parts) < 3:
            parts.append("")
        opt_instance, title, path = (p.strip() for p in parts)
        if opt_instance and opt_instance in known:
            found.add(opt_instance)
            continue
        if title and title in known:
            found.add(title)
            continue
        for inst in known:
            if f"/.zf/workdirs/{inst}/" in path:
                found.add(inst)
                break
    return found
