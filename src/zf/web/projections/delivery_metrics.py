"""Anti-vanity delivery metrics projection (Design 219 §5.4 & Phase 4).

Computes trustworthy delivery economics from canonical EventLog + TaskStore:
- Isolates ``background_spend_usd`` (scorer / benchmark / self-improvement)
  from business delivery spend so unit cost is never distorted.
- Includes sunk cost of abandoned PRs (closed unmerged or inactive > N days)
  in ``cost_per_merged_pr_usd``.
- Tracks ``human_takeover`` count/rate, ``human_touchpoints`` average,
  ``revert_rate``, and DORA 3-stage landing cycle medians.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

from zf.core.events import EventLog

_BACKGROUND_TAGS = frozenset({"scorer", "benchmark", "self_improve", "autoresearch_eval", "background"})


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _is_background_event(ev_dict: dict[str, Any]) -> bool:
    payload = ev_dict.get("payload") if isinstance(ev_dict.get("payload"), dict) else {}
    category = str(payload.get("spend_category") or payload.get("cost_bucket") or "").strip().lower()
    if category in _BACKGROUND_TAGS:
        return True
    role = str(payload.get("role") or ev_dict.get("actor") or "").strip().lower()
    return any(tag in role for tag in ("scorer", "benchmark", "self-improve", "self_improve"))


def compute_delivery_metrics(
    state_dir: Path,
    *,
    config: Any | None = None,
    abandoned_pr_inactivity_days: int = 7,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute Design 219 anti-vanity metrics from canonical ``events.jsonl``."""
    if config is not None:
        git_cfg = getattr(getattr(config, "runtime", None), "git", None)
        if git_cfg is not None:
            abandoned_pr_inactivity_days = int(
                getattr(git_cfg, "abandoned_pr_inactivity_days", abandoned_pr_inactivity_days)
            )
    clock = now or datetime.now(timezone.utc)
    events = [asdict(ev) for ev in EventLog(Path(state_dir) / "events.jsonl").read_all()]

    delivery_spend = 0.0
    background_spend = 0.0
    task_spend: dict[str, float] = {}
    pr_state: dict[str, dict[str, Any]] = {}
    merged_prs: list[dict[str, Any]] = []
    shipped_deliveries: list[dict[str, Any]] = []
    reverts: list[str] = []
    takeover_tasks: set[str] = set()
    touchpoints_by_task: dict[str, int] = {}

    kickoff_ts: dict[str, datetime] = {}
    pr_open_ts: dict[str, datetime] = {}
    first_human_review_ts: dict[str, datetime] = {}
    merge_ts: dict[str, datetime] = {}

    for ev in events:
        etype = str(ev.get("type") or "")
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        tid = str(payload.get("task_id") or ev.get("task_id") or "").strip()
        ts = _parse_iso(str(ev.get("ts") or ""))

        usd = float(payload.get("cost_usd") or payload.get("usd") or 0.0)
        if usd > 0:
            if _is_background_event(ev):
                background_spend += usd
            else:
                delivery_spend += usd
                if tid:
                    task_spend[tid] = task_spend.get(tid, 0.0) + usd

        if etype in {"task.created", "task.started"} and tid and ts and tid not in kickoff_ts:
            kickoff_ts[tid] = ts
        elif etype == "task.takeover.acquired" and tid:
            takeover_tasks.add(tid)
            touchpoints_by_task[tid] = touchpoints_by_task.get(tid, 0) + 1
        elif etype in {"review.notes.dispatched", "human.note", "human.answered"} and tid:
            touchpoints_by_task[tid] = touchpoints_by_task.get(tid, 0) + 1
            if ts and tid not in first_human_review_ts and not str(ev.get("actor") or "").endswith("bot"):
                first_human_review_ts[tid] = ts
        elif etype == "ship.pr.synced":
            key = str(payload.get("operation_key") or payload.get("pr_url") or tid)
            if key:
                entry = pr_state.setdefault(
                    key,
                    {
                        "key": key,
                        "task_id": tid,
                        "pr_url": str(payload.get("pr_url") or ""),
                        "state": "open",
                        "last_activity": ts,
                    },
                )
                entry["state"] = str(payload.get("pr_state") or "open").lower()
                if ts:
                    entry["last_activity"] = ts
                    if tid and tid not in pr_open_ts:
                        pr_open_ts[tid] = ts
        elif etype == "ship.pr.merged":
            key = str(payload.get("operation_key") or payload.get("pr_url") or tid)
            if key in pr_state:
                pr_state[key]["state"] = "merged"
            merged_prs.append({"key": key, "task_id": tid, "payload": payload})
            shipped_deliveries.append({"task_id": tid, "payload": payload})
            if payload.get("human_takeover") and tid:
                takeover_tasks.add(tid)
            if payload.get("human_touchpoints") and tid:
                touchpoints_by_task[tid] = max(
                    touchpoints_by_task.get(tid, 0),
                    int(payload["human_touchpoints"]),
                )
            if payload.get("revert_of"):
                reverts.append(str(payload["revert_of"]))
            if tid and ts:
                merge_ts[tid] = ts
        elif etype == "ship.completed":
            shipped_deliveries.append({"task_id": tid, "payload": payload})
            if payload.get("revert_of"):
                reverts.append(str(payload["revert_of"]))
            if tid and ts:
                merge_ts[tid] = ts

    abandoned_prs: list[dict[str, Any]] = []
    abandoned_sunk_usd = 0.0
    for entry in pr_state.values():
        st = entry["state"]
        if st == "merged":
            continue
        is_closed_unmerged = st in {"closed", "abandoned", "rejected"}
        last_act = entry.get("last_activity")
        inactive_days = (clock - last_act).total_seconds() / 86400.0 if last_act else 0.0
        if is_closed_unmerged or (st == "open" and inactive_days >= abandoned_pr_inactivity_days):
            tid = entry["task_id"]
            sunk = task_spend.get(tid, 0.0)
            abandoned_sunk_usd += sunk
            abandoned_prs.append({
                "key": entry["key"],
                "task_id": tid,
                "pr_url": entry["pr_url"],
                "state": st,
                "inactive_days": round(inactive_days, 2),
                "sunk_usd": round(sunk, 4),
            })

    total_merged = len(merged_prs)
    total_shipped = len(shipped_deliveries)
    effective_merged_denom = total_merged or total_shipped
    cost_per_merged = (
        round(delivery_spend / effective_merged_denom, 4)
        if effective_merged_denom > 0
        else 0.0
    )

    # DORA 3-stage medians (seconds)
    kickoff_to_pr = [
        (pr_open_ts[tid] - kickoff_ts[tid]).total_seconds()
        for tid in pr_open_ts
        if tid in kickoff_ts and pr_open_ts[tid] >= kickoff_ts[tid]
    ]
    pr_to_review = [
        (first_human_review_ts[tid] - pr_open_ts[tid]).total_seconds()
        for tid in first_human_review_ts
        if tid in pr_open_ts and first_human_review_ts[tid] >= pr_open_ts[tid]
    ]
    review_to_merge = [
        (merge_ts[tid] - first_human_review_ts[tid]).total_seconds()
        for tid in merge_ts
        if tid in first_human_review_ts and merge_ts[tid] >= first_human_review_ts[tid]
    ]

    touchpoint_values = list(touchpoints_by_task.values())
    return {
        "schema_version": "delivery-metrics.v1",
        "delivery_spend_usd": round(delivery_spend, 4),
        "background_spend_usd": round(background_spend, 4),
        "abandoned_pr_count": len(abandoned_prs),
        "abandoned_pr_sunk_usd": round(abandoned_sunk_usd, 4),
        "abandoned_prs": abandoned_prs,
        "merged_pr_count": total_merged,
        "shipped_delivery_count": total_shipped,
        "cost_per_merged_pr_usd": cost_per_merged,
        "human_takeover_count": len(takeover_tasks),
        "human_takeover_rate": round(len(takeover_tasks) / total_shipped, 4) if total_shipped else 0.0,
        "avg_human_touchpoints": round(sum(touchpoint_values) / len(touchpoint_values), 2) if touchpoint_values else 0.0,
        "revert_count": len(reverts),
        "revert_rate": round(len(reverts) / total_shipped, 4) if total_shipped else 0.0,
        "dora_medians_seconds": {
            "kickoff_to_pr_open": round(median(kickoff_to_pr), 2) if kickoff_to_pr else None,
            "pr_open_to_first_human_review": round(median(pr_to_review), 2) if pr_to_review else None,
            "first_human_review_to_merge": round(median(review_to_merge), 2) if review_to_merge else None,
        },
    }


__all__ = ["compute_delivery_metrics"]
