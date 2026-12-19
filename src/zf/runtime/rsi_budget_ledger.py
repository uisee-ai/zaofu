"""Hierarchical non-USD budget ledger for long-horizon Runs and RSI loops.

Subscription-backed CLI providers (for example Codex or Claude Code under
OAuth plans) often report ``cost_usd == 0.0`` and ``unpriced_entries > 0``.
Relying solely on USD therefore leaves long-horizon runs and derived
Autoresearch/Evolution child loops effectively unguarded. This ledger
aggregates provider turns, total tokens, wall-clock seconds, USD cost,
unpriced records, and diagnostic child runs across:

1. Parent workflow Run
2. Orchestrator / Run Manager control-plane turns
3. Derived Autoresearch / Evolution child state directories
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from zf.core.cost.tracker import CostTracker
from zf.core.events.model import ZfEvent
from zf.runtime.run_scope import event_run_id, run_aliases

BUDGET_LEDGER_SCHEMA = "rsi-hierarchical-budget.v1"

_PROVIDER_TURN_EVENTS = frozenset({
    "orchestrator.round.complete",
    "run.manager.agent.observation",
    "run.manager.agent.recommendation",
    "workflow.operation.completed",
    "workflow.operation.failed",
    "provider.turn.closed",
    "autoresearch.loop.completed",
    "evolution.trial.execution.completed",
    "evolution.trial.execution.failed",
})

_DIAGNOSTIC_RUN_EVENTS = frozenset({
    "run.manager.autoresearch.requested",
    "autoresearch.loop.started",
    "autoresearch.loop.completed",
    "evolution.trial.requested",
})


@dataclass(frozen=True)
class HierarchicalBudgetTotals:
    provider_turns: int = 0
    total_tokens: int = 0
    wall_clock_seconds: float = 0.0
    cost_usd: float = 0.0
    unpriced_records: int = 0
    diagnostic_runs: int = 0
    meter_available: bool = True
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": BUDGET_LEDGER_SCHEMA,
            "provider_turns": self.provider_turns,
            "total_tokens": self.total_tokens,
            "wall_clock_seconds": round(self.wall_clock_seconds, 3),
            "cost_usd": round(self.cost_usd, 6),
            "unpriced_records": self.unpriced_records,
            "diagnostic_runs": self.diagnostic_runs,
            "meter_available": self.meter_available,
            "sources": dict(self.sources),
        }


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


def _read_cost_totals(state_dir: Path) -> tuple[bool, dict[str, Any]]:
    cost_path = Path(state_dir) / "cost.jsonl"
    try:
        totals = CostTracker(cost_path).usage_totals()
        return True, totals
    except Exception:
        return False, {
            "entries": 0,
            "total_tokens": 0,
            "total_usd": 0.0,
            "unpriced_entries": 0,
        }


def _discover_child_state_dirs(
    state_dir: Path,
    events: Iterable[ZfEvent],
    *,
    extra_state_dirs: Iterable[Path] | None = None,
) -> list[Path]:
    root_resolved = Path(state_dir).resolve(strict=False)
    discovered: list[Path] = []
    seen: set[Path] = {root_resolved}

    def _add(raw: object) -> None:
        if not raw:
            return
        candidate = Path(str(raw)).expanduser()
        if not candidate.is_absolute():
            candidate = (root_resolved / candidate)
        resolved = candidate.resolve(strict=False)
        if resolved in seen:
            return
        if (resolved / "cost.jsonl").is_file() or (resolved / "events.jsonl").is_file():
            seen.add(resolved)
            discovered.append(resolved)

    for extra in extra_state_dirs or ():
        _add(extra)

    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        for key in ("child_state_dir", "worktree_state_dir", "trial_state_dir"):
            _add(payload.get(key))
        child_dir = payload.get("output_dir")
        if child_dir:
            _add(Path(str(child_dir)) / ".zf")
    return discovered


def _aggregate_agent_usage_events(
    events: list[ZfEvent],
    *,
    workflow_run_id: str,
    aliases: Mapping[str, str],
) -> tuple[int, int]:
    """Fallback token metering from ``agent.usage`` receipts (subscription providers).

    Codex / Claude Code OAuth runs often omit ``cost.jsonl`` and stream
    cumulative ``provider-usage-receipt.v1`` samples in ``agent.usage``.
    Taking the maximum per ``usage_series_id`` avoids double-counting polls.
    """
    cumulative_by_series: dict[str, int] = {}
    incremental_tokens = 0
    unpriced_series: set[str] = set()
    for event in events:
        if event.type != "agent.usage":
            continue
        if workflow_run_id:
            ev_run = event_run_id(event, aliases=aliases)
            if ev_run and ev_run != workflow_run_id:
                continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else payload
        inp = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        out = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        tot = int(usage.get("total_tokens") or (inp + out) or 0)
        if tot <= 0:
            continue
        series_id = str(
            payload.get("usage_series_id")
            or payload.get("provider_session_id")
            or event.actor
            or "default"
        )
        semantics = str(payload.get("usage_semantics") or "").strip().lower()
        if semantics == "cumulative" or "usage_series_id" in payload:
            cumulative_by_series[series_id] = max(cumulative_by_series.get(series_id, 0), tot)
        else:
            incremental_tokens += tot
        if str(payload.get("accounting_mode") or "").strip().lower() == "subscription":
            unpriced_series.add(series_id)
    return sum(cumulative_by_series.values()) + incremental_tokens, len(unpriced_series)


def _count_run_events(
    events: list[ZfEvent],
    *,
    workflow_run_id: str,
    aliases: Mapping[str, str],
) -> tuple[int, int, float]:
    turns = 0
    diag_keys: set[str] = set()
    start_epoch = 0.0
    for event in events:
        if workflow_run_id:
            ev_run = event_run_id(event, aliases=aliases)
            if ev_run and ev_run != workflow_run_id:
                continue
        ts_epoch = _parse_epoch(str(event.ts or ""))
        if event.type == "run.admission.admitted" and ts_epoch > 0:
            if not workflow_run_id or str((event.payload or {}).get("workflow_run_id") or "") == workflow_run_id:
                start_epoch = ts_epoch if start_epoch == 0.0 else min(start_epoch, ts_epoch)
        elif ts_epoch > 0 and start_epoch == 0.0:
            start_epoch = ts_epoch
        if event.type in _PROVIDER_TURN_EVENTS:
            turns += 1
        if event.type in _DIAGNOSTIC_RUN_EVENTS:
            payload = event.payload if isinstance(event.payload, dict) else {}
            key = str(
                payload.get("loop_request_id")
                or payload.get("trial_id")
                or payload.get("request_id")
                or event.causation_id
                or event.id
            ).strip()
            if key:
                diag_keys.add(key)
    return turns, len(diag_keys), start_epoch


def collect_hierarchical_budget(
    state_dir: Path,
    *,
    events: Iterable[ZfEvent] = (),
    workflow_run_id: str = "",
    now_epoch: float | None = None,
    extra_state_dirs: Iterable[Path] | None = None,
) -> HierarchicalBudgetTotals:
    """Aggregate parent Run, control-plane, and derived child usage."""
    event_list = list(events)
    aliases = run_aliases(event_list) if event_list else {}
    now = float(
        now_epoch if now_epoch is not None else datetime.now(timezone.utc).timestamp()
    )
    parent_ok, parent_cost = _read_cost_totals(state_dir)
    event_turns, diagnostic_runs, start_epoch = _count_run_events(
        event_list,
        workflow_run_id=workflow_run_id,
        aliases=aliases,
    )
    parent_turns = max(int(parent_cost.get("entries") or 0), event_turns)
    usage_tokens, usage_unpriced = _aggregate_agent_usage_events(
        event_list,
        workflow_run_id=workflow_run_id,
        aliases=aliases,
    )
    total_tokens = int(parent_cost.get("total_tokens") or 0)
    if total_tokens == 0 and usage_tokens > 0:
        total_tokens = usage_tokens
    cost_usd = float(parent_cost.get("total_usd") or 0.0)
    unpriced_records = max(int(parent_cost.get("unpriced_entries") or 0), usage_unpriced)
    sources: dict[str, dict[str, Any]] = {
        "parent_run": {
            "state_dir": str(Path(state_dir).resolve(strict=False)),
            "provider_turns": parent_turns,
            "event_turns": event_turns,
            "cost_entries": int(parent_cost.get("entries") or 0),
            "total_tokens": total_tokens,
            "cost_usd": round(cost_usd, 6),
            "unpriced_records": unpriced_records,
        },
        "derived_children": {
            "count": 0,
            "provider_turns": 0,
            "total_tokens": 0,
            "cost_usd": 0.0,
            "unpriced_records": 0,
            "state_dirs": [],
        },
    }
    child_dirs = _discover_child_state_dirs(
        state_dir,
        event_list,
        extra_state_dirs=extra_state_dirs,
    )
    meter_available = parent_ok
    child_turns = 0
    for child_dir in child_dirs:
        ok, child_cost = _read_cost_totals(child_dir)
        meter_available = meter_available and ok
        entries = int(child_cost.get("entries") or 0)
        tokens = int(child_cost.get("total_tokens") or 0)
        usd = float(child_cost.get("total_usd") or 0.0)
        unpriced = int(child_cost.get("unpriced_entries") or 0)
        child_turns += entries
        total_tokens += tokens
        cost_usd += usd
        unpriced_records += unpriced
        sources["derived_children"]["count"] += 1
        sources["derived_children"]["provider_turns"] += entries
        sources["derived_children"]["total_tokens"] += tokens
        sources["derived_children"]["cost_usd"] = round(
            sources["derived_children"]["cost_usd"] + usd, 6
        )
        sources["derived_children"]["unpriced_records"] += unpriced
        sources["derived_children"]["state_dirs"].append(str(child_dir))

    elapsed = max(0.0, now - start_epoch) if start_epoch > 0 else 0.0
    return HierarchicalBudgetTotals(
        provider_turns=parent_turns + child_turns,
        total_tokens=total_tokens,
        wall_clock_seconds=elapsed,
        cost_usd=round(cost_usd, 6),
        unpriced_records=unpriced_records,
        diagnostic_runs=diagnostic_runs,
        meter_available=meter_available,
        sources=sources,
    )


def evaluate_hierarchical_budget(
    totals: HierarchicalBudgetTotals,
    limits: Mapping[str, Any],
    *,
    cost_fail_closed: bool = False,
) -> dict[str, Any]:
    """Evaluate hard limits deterministically even when provider USD is zero."""
    exceeded: list[str] = []
    checks = (
        ("provider_turns", "max_provider_turns", totals.provider_turns),
        ("tokens", "token_budget", totals.total_tokens),
        ("tokens", "max_tokens", totals.total_tokens),
        ("wall_clock", "timeout_seconds", totals.wall_clock_seconds),
        ("wall_clock", "max_wall_clock_seconds", totals.wall_clock_seconds),
        ("diagnostic_runs", "max_diagnostic_runs", totals.diagnostic_runs),
        ("usd", "cost_budget_usd", totals.cost_usd),
        ("usd", "max_cost_usd", totals.cost_usd),
    )
    if (
        cost_fail_closed
        and (
            float(limits.get("cost_budget_usd") or 0) > 0
            or float(limits.get("max_cost_usd") or 0) > 0
        )
        and totals.unpriced_records > 0
    ):
        exceeded.append("pricing_unavailable")

    for dimension, key, observed in checks:
        limit = float(limits.get(key) or 0)
        if limit > 0 and float(observed) >= limit and dimension not in exceeded:
            exceeded.append(dimension)

    return {
        "schema_version": BUDGET_LEDGER_SCHEMA,
        "within_budget": not exceeded,
        "exceeded_dimensions": exceeded,
        "totals": totals.to_dict(),
        "limits": {k: v for k, v in limits.items() if float(v or 0) > 0},
    }


__all__ = [
    "BUDGET_LEDGER_SCHEMA",
    "HierarchicalBudgetTotals",
    "collect_hierarchical_budget",
    "evaluate_hierarchical_budget",
]
