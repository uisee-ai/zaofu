"""Timing and validation for project-level scheduled requests."""

from __future__ import annotations

from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from zf.runtime.automation_projection import AUTOMATIONS
from zf.runtime.workflow_calendar import WorkflowCalendar
from zf.runtime.workflow_schedule import instant


def future(job: dict, now: datetime, count: int = 3) -> list[datetime]:
    if job["mode"] == "manual":
        return []
    anchor = instant(job["effective_at"]) if job.get("effective_at") else now
    if job["mode"] == "interval":
        step = timedelta(minutes=job["interval"])
        first = max(1, (now - anchor) // step + 1)
        return [anchor + step * (first + i) for i in range(count)]
    return WorkflowCalendar(job["cron"], job["timezone"]).upcoming(max(anchor, now), limit=count)


def window(job: dict, after: datetime, now: datetime, limit: int) -> list[datetime]:
    if job["mode"] == "manual" or now <= after:
        return []
    if job["mode"] == "interval":
        step = timedelta(minutes=job["interval"])
        anchor = instant(job["effective_at"])
        end = (now - anchor) // step
        start = max(1, (after - anchor) // step + 1, end - limit + 1)
        return [anchor + i * step for i in range(start, end + 1)]
    return WorkflowCalendar(job["cron"], job["timezone"]).due(after, now, limit=limit)


def scheduled(job, last, now):
    """Return oldest authorized occurrence, and the window coalesced before it."""
    start = instant(job["effective_at"])
    after = max(start, instant(last["scheduled_at"])) if last else start
    if last and job["overlap"] == "skip" and last.get("finished_at"):
        after = max(after, instant(last["finished_at"]))
    limit = job["catchup"]
    slots = window(job, after, now, limit + 1)
    if not slots:
        return None
    # Never enumerate an unbounded backlog. Report the exact window and a lower bound.
    cutoff = slots[-limit - 1] if len(slots) > limit else None
    return {
        "scheduled_at": slots[-limit].isoformat() if cutoff else slots[0].isoformat(),
        "skipped": int(cutoff is not None),
        "skipped_window": [after.isoformat(), cutoff.isoformat()] if cutoff else [],
    }


def bounded(data, key, default, low, high):
    v = data.get(key, default)
    if type(v) is not int or not low <= v <= high:
        raise ValueError(f"{key} must be {low}..{high}")
    return v


def text(data, key, default="", limit=128):
    v = data.get(key, default)
    if not isinstance(v, str) or len(v) > limit or "\x00" in v:
        raise ValueError(f"invalid {key}")
    return v.strip()


def choice(data, key, allowed, default):
    val = text(data, key, default)
    if val not in allowed:
        raise ValueError(f"invalid {key}")
    return val


def validate(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("expected a schedule definition")
    if type(data.get("enabled", False)) is not bool or type(data.get("preferred", True)) is not bool:
        raise ValueError("expected boolean enabled and preferred")
    job = {
        "name": text(data, "name", limit=80),
        "kind": choice(data, "kind", ("report", "prompt", "workflow"), "report"),
        "mode": choice(data, "mode", ("interval", "cron", "manual"), "manual"),
        "timezone": text(data, "timezone", "UTC", 80),
        "enabled": data.get("enabled", False),
        "interval": bounded(data, "interval", 60, 1, 525600),
        "cron": text(data, "cron", "0 9 * * 1-5", 128),
        "catchup": bounded(data, "catchup", 1, 1, 50),
        "overlap": choice(data, "overlap", ("latest", "skip"), "latest"),
        "retries": bounded(data, "retries", 0, 0, 5),
        "notify": choice(data, "notify", ("none", "inbox", "feishu"), "none"),
        "notify_on": choice(
            data,
            "notify_on",
            ("always", "attention", "success", "failed", "waiting", "needs_owner"),
            "attention",
        ),
        "format": choice(data, "format", ("summary", "compact"), "summary"),
        "template": text(data, "template"),
        "version": text(data, "version"),
    }
    if not job["name"]:
        raise ValueError("name is required")
    try:
        ZoneInfo(job["timezone"])
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("invalid timezone") from None
    if job["mode"] == "manual":
        job["enabled"] = False
    if job["kind"] == "report":
        job["report"] = choice(data, "report", AUTOMATIONS, "daily-brief")
    elif job["kind"] == "prompt":
        job.update(
            prompt=text(data, "prompt", limit=6000),
            profile=text(data, "profile"),
            session=choice(data, "session", ("fresh", "fixed", "checkpoint"), "fresh"),
            timeout=bounded(data, "timeout", 300, 1, 14400),
            max_tokens=bounded(data, "max_tokens", 4096, 1, 131072),
            permission=choice(data, "permission", ("read", "propose"), "read"),
        )
        if not job["prompt"] or not job["profile"]:
            raise ValueError("prompt and profile required")
        assets = data.get("assets", [])
        if (
            not isinstance(assets, list)
            or len(assets) > 12
            or any(not isinstance(v, str) or not re.fullmatch(r"[\w.-]{1,100}", v) for v in assets)
        ):
            raise ValueError("invalid project asset selection")
        job["assets"] = list(dict.fromkeys(assets))
    else:
        job.update(
            strategy=choice(data, "strategy", ("scan", "direct"), "scan"),
            target=text(data, "target"),
            route=text(data, "route"),
            source=text(data, "source"),
            preferred=data.get("preferred", True),
            limit=bounded(data, "limit", 1, 1, 10),
            statuses=data.get("statuses", ["backlog", "ready", "todo"]),
            permission=choice(data, "permission", ("propose", "approved"), "propose"),
        )
        if not job["route"] or (job["strategy"] == "direct" and not job["target"]):
            raise ValueError("route and direct target required")
        if (
            not isinstance(job["statuses"], list)
            or not job["statuses"]
            or any(
                s not in ("backlog", "todo", "ready", "new", "blocked", "pending", "assigned")
                for s in job["statuses"]
            )
        ):
            raise ValueError("invalid status filter")
    return job
