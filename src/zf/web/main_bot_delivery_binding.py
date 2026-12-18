"""Check a conversation delivery against its admitted version before assigning follow-up work."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from zf.core.events.factory import event_log_from_project
from zf.web.main_bot_checkpoint_git import git_output, preview_workspace_tree
from zf.web.main_bot_deliveries import delivery_feed


def verified_delivery(ctx: Any, project: str, parent: str, binding: object, cwd: Path,
                      *, snapshot: dict | None = None) -> dict[str, str]:
    if not isinstance(binding, dict) or set(binding) != {"id", "run_id", "commit"} or not all(
        isinstance(v, str) and 0 < len(v) <= 256 for v in binding.values()
    ):
        raise ValueError("Invalid delivery selection.")
    log = event_log_from_project(ctx.state_dir, config=ctx.config)
    feed, _ = delivery_feed(ctx, log, project, thread=parent, selected_run=binding["run_id"])
    rows = feed["items"]
    if len(rows) != 1 or not parent or rows[0]["thread_id"] != parent:
        raise ValueError("Delivery does not belong to this conversation.")
    row = rows[0]
    if (not row["verified"] or row["status"] != "completed"
            or any(row[k] != value for k, value in binding.items())):
        raise ValueError("Review the current verified version before continuing.")
    head = git_output(cwd, "rev-parse", "HEAD")
    if head != row["commit"] or (snapshot and snapshot["head"] != head):
        raise ValueError("Select the verified checkout first.")
    target = git_output(cwd, "rev-parse", "HEAD^{tree}")
    if snapshot is None:
        with preview_workspace_tree(ctx.state_dir, cwd) as (tree, _):
            observed = tree
    else:
        observed = snapshot["tree"]
    if target != observed:
        raise ValueError("Checkout differs from the verified tree. Review the changes first.")
    return {k: row[k] for k in ("id", "run_id", "commit")}
