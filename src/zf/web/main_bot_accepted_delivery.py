"""Project only an explicitly accepted result into a same-chat follow-up."""

from __future__ import annotations

from typing import Any

from zf.core.security.redaction import redact_text


def accepted_delivery(ctx: Any, project: str, parent: str, subject: str, feed: dict, requested: str) -> dict | None:
    """The normal feed carries metadata only. Resolve and recheck the quote on send."""
    from zf.web.main_bot_swarm_board import _check_trees, _version, boards
    from zf.web.main_bot_team import walkthrough

    choices = []
    for link in feed["swarms"]:
        if not link.get("archived") and link.get("phase") == "accepted" and link.get("receipt"):
            choices.append(dict(link["receipt"], source=link["id"], label=link["label"]))
    # Legacy single-agent receipts have no Gateway subject. Never infer one.
    if subject == str(ctx.state_dir):
        for member in feed["members"]:
            history = member["turns"]
            turn = history[-1]
            if (not turn.get("acceptance") or not turn["answer"] or turn["state"] != "completed"
                    or any(t["action"] not in ("dispatch", "revise") or t.get("purpose") for t in history)
                    or history[0]["area"]):
                continue
            choices.append(dict(at=turn["acceptance"]["at"], source=turn["turn_id"], label=member["name"],
                                version=turn["acceptance"]["version"], head=turn["head"],
                                checkout_id=member["checkout_id"]))
    candidate = max(choices, key=lambda c: c["at"], default=None)
    if not requested:
        return candidate
    if not candidate or candidate["version"] != requested:
        raise ValueError("The accepted delivery changed. Refresh before quoting it.")
    source = candidate["source"]
    if source.startswith("swarm-"):
        latest = boards(ctx.state_dir, source)
        if (not latest or latest[0].get("acceptance", {}).get("version") != requested
                or _version(latest[0]) != requested):
            raise ValueError("Review the current board delivery first.")
        run = latest[0]
        _check_trees(ctx, run, set())
        summary = run["summary"]
    else:
        view = walkthrough(ctx, project, parent, source, subject=subject)
        if not view["latest"] or view["version"] != requested or view["stale"]:
            raise ValueError("Review the latest worktree first.")
        summary = next(m["turns"][-1]["answer"] for m in feed["members"]
                       if m["turns"][-1]["turn_id"] == source)
    return dict(candidate, summary=redact_text(summary)[:1600])
