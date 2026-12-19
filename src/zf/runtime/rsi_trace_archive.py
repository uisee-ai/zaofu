"""Generic cross-run raw trace archive indexer for Offline RSI (AC-07, Meta-Harness).

Works uniformly across all ZaoFu workflow kinds (``prd``, ``prd-light``,
``issue``, ``refactor``, ``research``, or custom workflows) without hardcoding
PRD-specific artifacts. Retains immutable file pointers and raw event IDs so
offline RSI proposers can inspect original traces on demand rather than relying
on lossy summaries.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from zf.core.cost.tracker import CostTracker
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.runtime.rsi_budget_ledger import collect_hierarchical_budget
from zf.runtime.run_admission import build_run_admission_projection

TRACE_INDEX_SCHEMA = "rsi-trace-index.v1"

_FAILURE_EVENT_TYPES = frozenset({
    "rework.triage",
    "dev.failed",
    "dev.blocked",
    "verify.failed",
    "verify.child.failed",
    "judge.failed",
    "integration.failed",
    "static_gate.failed",
    "workflow.budget.exceeded",
    "run.stalled",
    "run.goal.blocked",
    "worker.loop.repeated_tool",
    "worker.loop.readonly_streak",
    "worker.scope_write.rejected",
    "recovery.signal.recorded",
    "run.manager.action.no_progress_break",
    "run.manager.unhealthy",
})


def _parse_epoch(ts: str) -> float:
    if not ts:
        return 0.0
    try:
        parsed = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError):
        return 0.0


def _infer_workflow_kind(events: list[ZfEvent], explicit_kind: str = "") -> str:
    if explicit_kind.strip():
        return explicit_kind.strip().lower()
    for event in events:
        if event.type in {"run.admission.admitted", "workflow.invoke.requested", "session.started"}:
            payload = event.payload if isinstance(event.payload, dict) else {}
            for key in ("workflow_kind", "kind", "pattern_id", "workflow_type"):
                val = str(payload.get(key) or "").strip().lower()
                if val:
                    return val
    return "generic"


def _load_hook_loop_projection(state_dir: Path) -> dict[str, Any]:
    path = Path(state_dir) / "projections" / "hook_loops.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _index_single_state_dir(
    state_dir: Path,
    *,
    workflow_kind: str = "",
) -> dict[str, Any]:
    resolved = Path(state_dir).resolve(strict=False)
    events_path = resolved / "events.jsonl"
    cost_path = resolved / "cost.jsonl"
    events: list[ZfEvent] = []
    if events_path.is_file():
        try:
            events = EventLog(events_path).read_all()
        except Exception:
            events = []

    inferred_kind = _infer_workflow_kind(events, explicit_kind=workflow_kind)
    run_proj = build_run_admission_projection(events)
    budget = collect_hierarchical_budget(resolved, events=events)

    event_counts: Counter[str] = Counter()
    actor_counts: Counter[str] = Counter()
    failure_clusters: dict[str, dict[str, Any]] = {}
    hook_loop_events: list[dict[str, Any]] = []
    stage_timings: dict[str, list[float]] = defaultdict(list)

    first_ts = 0.0
    last_ts = 0.0
    last_stage_epoch: dict[str, float] = {}

    for event in events:
        event_counts[event.type] += 1
        if event.actor:
            actor_counts[event.actor] += 1
        ep = _parse_epoch(str(event.ts or ""))
        if ep > 0:
            first_ts = ep if first_ts == 0.0 else min(first_ts, ep)
            last_ts = max(last_ts, ep)

        payload = event.payload if isinstance(event.payload, dict) else {}
        if event.type in {"worker.loop.repeated_tool", "worker.loop.readonly_streak"}:
            hook_loop_events.append({
                "event_id": event.id,
                "type": event.type,
                "actor": event.actor,
                "tool_name": str(payload.get("tool_name") or ""),
                "count": int(
                    payload.get("consecutive_count")
                    or payload.get("readonly_streak")
                    or 0
                ),
            })

        if event.type in _FAILURE_EVENT_TYPES:
            fclass = str(
                payload.get("classification")
                or payload.get("failure_class")
                or payload.get("reason")
                or event.type
            ).strip()[:120]
            cluster_key = f"{event.type}:{fclass}"
            cluster = failure_clusters.setdefault(cluster_key, {
                "cluster_key": cluster_key,
                "event_type": event.type,
                "classification": fclass,
                "count": 0,
                "sample_event_ids": [],
                "actors": [],
                "source_events_file": str(events_path),
            })
            cluster["count"] += 1
            if event.id and len(cluster["sample_event_ids"]) < 10:
                cluster["sample_event_ids"].append(event.id)
            if event.actor and event.actor not in cluster["actors"]:
                cluster["actors"].append(event.actor)

        stage_key = str(payload.get("stage") or event.type.split(".")[0] or "runtime")
        if ep > 0:
            prev = last_stage_epoch.get(stage_key)
            if prev is not None and ep >= prev:
                stage_timings[stage_key].append(round(ep - prev, 3))
            last_stage_epoch[stage_key] = ep

    outcomes: list[dict[str, Any]] = []
    for entry in sorted(run_proj.runs.values(), key=lambda r: r.run_id):
        outcomes.append({
            "run_id": entry.run_id,
            "task_id": entry.task_id,
            "status": entry.status,
            "terminal": entry.terminal,
            "terminal_event_type": str(
                getattr(entry, "terminal_event_type", "")
                or getattr(entry, "terminal_event_id", "")
                or ""
            ),
        })
    if not outcomes:
        terminal_type = next(
            (e.type for e in reversed(events) if e.type in {
                "run.goal.completed", "run.goal.blocked", "run.completed", "task.done",
            }),
            "",
        )
        inferred_status = (
            "completed" if terminal_type in {"run.goal.completed", "run.completed", "task.done"}
            else "blocked" if terminal_type == "run.goal.blocked"
            else "unknown"
        )
        outcomes.append({
            "run_id": resolved.name,
            "task_id": "",
            "status": inferred_status,
            "terminal": bool(terminal_type),
            "terminal_event_type": terminal_type,
        })

    archive_dirs = sorted(
        str(p)
        for p in ((resolved / "archive" / "runs").iterdir() if (resolved / "archive" / "runs").is_dir() else ())
        if p.is_dir()
    )
    hook_proj = _load_hook_loop_projection(resolved)
    cost_totals = {}
    if cost_path.is_file():
        try:
            cost_totals = CostTracker(cost_path).usage_totals()
        except Exception:
            cost_totals = {}

    return {
        "state_dir": str(resolved),
        "workflow_kind": inferred_kind,
        "event_count": len(events),
        "duration_seconds": round(max(0.0, last_ts - first_ts), 3) if first_ts > 0 else 0.0,
        "outcomes": outcomes,
        "budget": budget.to_dict(),
        "cost_totals": cost_totals,
        "top_event_types": dict(event_counts.most_common(15)),
        "top_actors": dict(actor_counts.most_common(15)),
        "failure_clusters": sorted(
            failure_clusters.values(),
            key=lambda row: (-int(row["count"]), row["cluster_key"]),
        ),
        "hook_loop_signals": hook_loop_events,
        "hook_loop_projection": hook_proj.get("actors", {}),
        "stage_hotspots": {
            stage: {
                "transitions": len(gaps),
                "total_gap_seconds": round(sum(gaps), 3),
                "max_gap_seconds": round(max(gaps), 3) if gaps else 0.0,
            }
            for stage, gaps in sorted(stage_timings.items())
        },
        "raw_trace_refs": {
            "events_jsonl": str(events_path) if events_path.is_file() else "",
            "cost_jsonl": str(cost_path) if cost_path.is_file() else "",
            "archive_run_dirs": archive_dirs,
        },
    }


def index_run_traces(
    state_dirs: Iterable[Path],
    *,
    output_path: Path | None = None,
    workflow_kind: str = "",
) -> dict[str, Any]:
    """Index raw traces across one or more ZaoFu runs of any workflow kind."""
    dirs = [Path(d).resolve(strict=False) for d in state_dirs]
    runs = [_index_single_state_dir(d, workflow_kind=workflow_kind) for d in dirs]

    agg_clusters: dict[str, dict[str, Any]] = {}
    workflow_kinds: Counter[str] = Counter()
    total_events = 0
    total_tokens = 0
    total_turns = 0
    total_usd = 0.0
    total_unpriced = 0
    total_loop_signals = 0

    for row in runs:
        workflow_kinds[row["workflow_kind"]] += 1
        total_events += int(row["event_count"])
        b = row["budget"]
        total_tokens += int(b.get("total_tokens") or 0)
        total_turns += int(b.get("provider_turns") or 0)
        total_usd += float(b.get("cost_usd") or 0.0)
        total_unpriced += int(b.get("unpriced_records") or 0)
        total_loop_signals += len(row["hook_loop_signals"])
        for cluster in row["failure_clusters"]:
            key = cluster["cluster_key"]
            agg = agg_clusters.setdefault(key, {
                "cluster_key": key,
                "event_type": cluster["event_type"],
                "classification": cluster["classification"],
                "count": 0,
                "runs_affected": 0,
                "sample_refs": [],
            })
            agg["count"] += int(cluster["count"])
            agg["runs_affected"] += 1
            if len(agg["sample_refs"]) < 10:
                agg["sample_refs"].append({
                    "state_dir": row["state_dir"],
                    "workflow_kind": row["workflow_kind"],
                    "event_ids": cluster["sample_event_ids"][:3],
                })

    index = {
        "schema_version": TRACE_INDEX_SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run_count": len(runs),
        "workflow_kinds": dict(sorted(workflow_kinds.items())),
        "aggregate": {
            "total_events": total_events,
            "total_provider_turns": total_turns,
            "total_tokens": total_tokens,
            "total_cost_usd": round(total_usd, 6),
            "total_unpriced_records": total_unpriced,
            "total_hook_loop_signals": total_loop_signals,
        },
        "failure_clusters": sorted(
            agg_clusters.values(),
            key=lambda item: (-int(item["count"]), item["cluster_key"]),
        ),
        "runs": runs,
    }

    target = output_path
    if target is None and dirs:
        target = dirs[0] / "evolution" / "rsi" / "trace_index.json"
    if target is not None:
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(target)
        index["index_path"] = str(target)
    return index


__all__ = [
    "TRACE_INDEX_SCHEMA",
    "index_run_traces",
]
