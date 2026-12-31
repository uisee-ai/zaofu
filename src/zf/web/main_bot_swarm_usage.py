"""Observed board costs and concurrency. An absent provider receipt never implies zero cost."""

from __future__ import annotations

from datetime import datetime
import sqlite3
from typing import Any


def record_usage(ctx: Any, project: str, run: dict) -> None:
    from zf.web.main_bot_compare import _costs

    turns = {p["turn_id"]: p["target"] for p in run["posts"] if p.get("turn_id")}
    for post in run["posts"]:
        for attempt in post.get("attempts", []):
            turns[attempt["turn"]] = attempt.get("member", post["target"])
    try:
        reported = _costs(ctx, project, turns)
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        # Accounting is optional and cannot invalidate a completed delivery.
        reported = {}
    edges = []
    for p in run["posts"]:
        if p["stage"] in ("work", "revise", "integrate") and p.get("window"):
            begin, end = map(datetime.fromisoformat, p["window"])
            if begin < end:
                edges.extend([(begin, 1), (end, -1)])
    overlap = 0.0
    active = peak = 0
    prior = None
    for when, delta in sorted(edges):
        if prior and active > 1:
            overlap += (when - prior).total_seconds()
        prior = when
        active += delta
        peak = max(active, peak)
    ended = max((datetime.fromisoformat(p["window"][1]) for p in run["posts"] if p.get("window")), default=None)
    elapsed = max(0.0, (ended - datetime.fromisoformat(run["created"])).total_seconds()) if ended else None
    run["usage"] = dict(turns=len(turns), elapsed=elapsed, overlap=overlap, peak=peak,
                        billed=len(reported), cost_usd=sum(reported.values()) if reported else None)
