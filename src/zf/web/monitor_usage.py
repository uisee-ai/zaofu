"""Usage and heartbeat observations from the monitor's existing event window."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from zf.core.cost.tracker import CostTracker, _entry_datetime
from zf.core.events.model import ZfEvent
from zf.runtime.execution_usage_facts import group_execution_usage


def project_monitor_usage(state_dir: Path, events: list[ZfEvent], now: datetime) -> dict:
    """Never turn an absence of telemetry into zero usage or confirmed uptime."""
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=6)
    receipts = CostTracker(state_dir / "cost.jsonl").usage_records(last_days=7)
    window = (row for row in receipts if (stamp := _entry_datetime(row)) and start <= stamp <= now)
    index = {event.id: event for event in events}
    facts = group_execution_usage(index, window)
    rows = []
    for record in facts["groups"]:
        ids = record.pop("source_event_ids")
        record["latest"] = max((index[i].ts for i in ids if i in index), default="")
        rows.append(record)
    rows.sort(key=lambda row: row["latest"], reverse=True)

    # Count distinct workers seen in each UTC minute. A gap is not evidence of inactivity.
    end = now.replace(second=0, microsecond=0)
    first = end - timedelta(minutes=59)
    buckets: list[set[str]] = [set() for _ in range(60)]
    for event in events:
        if event.type != "worker.heartbeat":
            continue
        name = event.payload.get("instance_id") or event.payload.get("role_instance") or event.actor
        if not name:
            continue
        try:
            ts = datetime.fromisoformat(str(event.ts).replace("Z", "+00:00"))
        except ValueError:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if first <= ts <= now:
            buckets[int((ts - first).total_seconds() // 60)].add(str(name))
    return {
        "since": start.isoformat(), "heartbeat_start": first.isoformat(),
        "heartbeat_counts": [len(bucket) or None for bucket in buckets],
        "groups": rows, "unattributed_samples": facts["unattributed_project_samples"],
    }
