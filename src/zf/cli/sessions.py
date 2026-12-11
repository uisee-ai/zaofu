"""zf sessions — inspect the unified ZaoFu session catalog across Workflow, Agent, and Terminal."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from zf.core.config.project_context import resolve_project_context
from zf.runtime.session_catalog import build_session_catalog


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "sessions",
        help="Inspect unified ZaoFu sessions across Workflow, ZaoFu Agent, and Web Terminal.",
    )
    sub = parser.add_subparsers(dest="sessions_cmd")

    p_list = sub.add_parser(
        "list",
        help="List all ZaoFu session IDs across Workflow, Kanban Agent, and Web Terminal.",
    )
    p_list.add_argument(
        "--scope",
        choices=["all", "workflow", "agent", "terminal"],
        default="all",
        help="Filter by session entry domain.",
    )
    p_list.add_argument("--task", dest="task_id", default="", help="Filter sessions linked to a Task ID.")
    p_list.add_argument(
        "--active-only",
        action="store_true",
        default=False,
        help="Show only active / taken_over sessions (hide sealed/stopped/retired).",
    )
    p_list.add_argument("--state-dir", default=None, help="Explicit state directory override.")
    p_list.add_argument("--json", dest="as_json", action="store_true", default=False, help="Emit JSON output.")
    p_list.set_defaults(func=run_list)

    parser.set_defaults(func=run_list, scope="all", task_id="", active_only=False, state_dir=None, as_json=False)


def run_list(args: argparse.Namespace) -> int:
    ctx = resolve_project_context(
        explicit_state_dir=getattr(args, "state_dir", None),
        load_config_with_explicit=True,
    )
    catalog = build_session_catalog(
        Path(ctx.state_dir),
        Path(ctx.project_root),
        config=ctx.config,
        scope=str(getattr(args, "scope", "all") or "all"),
        task_id=str(getattr(args, "task_id", "") or "").strip(),
        active_only=bool(getattr(args, "active_only", False)),
    )
    if getattr(args, "as_json", False):
        print(json.dumps(catalog, ensure_ascii=False, indent=2))
        return 0
    sessions = catalog["sessions"]
    counts = catalog["counts"]
    print(
        f"ZaoFu Session Catalog ({len(sessions)} total: "
        f"workflow={counts['workflow']}, agent={counts['agent']}, terminal={counts['terminal']}, "
        f"active={counts['active']}, retired={counts['retired']})"
    )
    if not sessions:
        print("  (no sessions recorded)")
        return 0
    for item in sessions:
        psid = str(item.get("provider_session_id") or "-")
        if len(psid) > 20:
            psid = psid[:18] + ".."
        task_tag = f" task={item['task_id']}" if item.get("task_id") else ""
        link_tag = f" mode={item['link_mode']}" if item.get("link_mode") else ""
        print(
            f"  {item['zf_session_key']:<28} [{item['entry_kind']:<17}] "
            f"{item['status']:<10} {item.get('provider') or '-':<12} sid={psid}{task_tag}{link_tag}"
        )
    return 0
