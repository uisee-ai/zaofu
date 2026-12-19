"""Multi-objective Pareto frontier, RHI pairwise feedback, and offline quarantine (AC-07/AC-08/CD-09).

Implements:
1. Gate-Before-Score multi-objective Pareto frontier over
   ``(quality_score ↑, latency_seconds ↓, input_tokens ↓)`` strictly scoped by
   ``(provider, model_family, role, workflow_kind)`` (GEPA + LangChain);
2. Pairwise revision history feedback comparing parent vs candidate across all
   axes (RHI);
3. Bounded quarantine strictly for offline batch RSI evaluations (CD-09) —
   never used for product delivery.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from zf.runtime.rsi_verdict import (
    evaluate_candidate_family,
    evaluate_paired_verdict,
)

PARETO_SCHEMA = "rsi-pareto-frontier.v1"
RHI_FEEDBACK_SCHEMA = "rsi-rhi-feedback.v1"
OFFLINE_QUARANTINE_SCHEMA = "rsi-offline-quarantine.v1"


@dataclass(frozen=True)
class ParetoScope:
    provider: str = "generic"
    model_family: str = "generic"
    role: str = "generic"
    workflow_kind: str = "generic"

    @property
    def key(self) -> str:
        parts = (
            self.provider or "generic",
            self.model_family or "generic",
            self.role or "generic",
            self.workflow_kind or "generic",
        )
        return "::".join(str(p).strip().lower() for p in parts)

    def to_dict(self) -> dict[str, str]:
        return {
            "provider": self.provider,
            "model_family": self.model_family,
            "role": self.role,
            "workflow_kind": self.workflow_kind,
            "scope_key": self.key,
        }


def _dominates(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """Return True if candidate ``a`` Pareto-dominates ``b`` (quality ↑, latency ↓, tokens ↓)."""
    qa, qb = float(a.get("quality_score") or 0.0), float(b.get("quality_score") or 0.0)
    la, lb = float(a.get("latency_seconds") or 0.0), float(b.get("latency_seconds") or 0.0)
    ta, tb = float(a.get("input_tokens") or 0.0), float(b.get("input_tokens") or 0.0)
    no_worse = qa >= qb and la <= lb and ta <= tb
    strictly_better = qa > qb or la < lb or ta < tb
    return no_worse and strictly_better


def _frontier_path(state_dir: Path) -> Path:
    return Path(state_dir) / "evolution" / "rsi" / "pareto_frontier.json"


def load_pareto_store(state_dir: Path) -> dict[str, Any]:
    path = _frontier_path(state_dir)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("scopes"), dict):
                return data
        except Exception:
            pass
    return {
        "schema_version": PARETO_SCHEMA,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "scopes": {},
    }


def _save_pareto_store(state_dir: Path, store: Mapping[str, Any]) -> Path:
    path = _frontier_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return path


def update_pareto_frontier(
    state_dir: Path,
    *,
    scope: ParetoScope,
    record: Mapping[str, Any],
) -> dict[str, Any]:
    """Evaluate Gate-Before-Score and update the scoped Pareto frontier."""
    critical_false_pass = int(record.get("critical_false_pass") or 0)
    gate_passed = bool(record.get("gate_passed", True)) and critical_false_pass == 0
    candidate_id = str(record.get("candidate_id") or "").strip()
    if not candidate_id:
        raise ValueError("Pareto record requires non-empty candidate_id")

    entry = {
        "candidate_id": candidate_id,
        "content_digest": str(record.get("content_digest") or ""),
        "quality_score": round(float(record.get("quality_score") or 0.0), 6),
        "latency_seconds": round(max(0.0, float(record.get("latency_seconds") or 0.0)), 4),
        "input_tokens": int(max(0, int(record.get("input_tokens") or 0))),
        "critical_false_pass": critical_false_pass,
        "gate_passed": gate_passed,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "metadata": dict(record.get("metadata") or {}),
    }

    store = load_pareto_store(state_dir)
    scope_bucket = store["scopes"].setdefault(scope.key, {
        "scope": scope.to_dict(),
        "frontier": [],
        "disqualified": [],
        "dominated": [],
    })

    if not gate_passed:
        scope_bucket["disqualified"] = [
            row for row in scope_bucket["disqualified"]
            if row.get("candidate_id") != candidate_id
        ] + [entry]
        store["updated_at"] = datetime.now(timezone.utc).isoformat()
        path = _save_pareto_store(state_dir, store)
        return {
            "schema_version": PARETO_SCHEMA,
            "scope_key": scope.key,
            "admitted_to_frontier": False,
            "reason": "gate_disqualified_critical_false_pass" if critical_false_pass > 0 else "gate_failed",
            "frontier_size": len(scope_bucket["frontier"]),
            "store_path": str(path),
        }

    existing = [
        row for row in scope_bucket["frontier"]
        if row.get("candidate_id") != candidate_id
    ]
    if any(_dominates(row, entry) for row in existing):
        scope_bucket["dominated"] = [
            row for row in scope_bucket["dominated"]
            if row.get("candidate_id") != candidate_id
        ] + [entry]
        store["updated_at"] = datetime.now(timezone.utc).isoformat()
        path = _save_pareto_store(state_dir, store)
        return {
            "schema_version": PARETO_SCHEMA,
            "scope_key": scope.key,
            "admitted_to_frontier": False,
            "reason": "pareto_dominated",
            "frontier_size": len(existing),
            "store_path": str(path),
        }

    newly_dominated = [row for row in existing if _dominates(entry, row)]
    kept = [row for row in existing if not _dominates(entry, row)] + [entry]
    kept.sort(key=lambda r: (-float(r["quality_score"]), float(r["latency_seconds"]), int(r["input_tokens"])))
    scope_bucket["frontier"] = kept
    if newly_dominated:
        dom_ids = {r["candidate_id"] for r in newly_dominated}
        scope_bucket["dominated"] = [
            row for row in scope_bucket["dominated"]
            if row.get("candidate_id") not in dom_ids
        ] + newly_dominated
    store["updated_at"] = datetime.now(timezone.utc).isoformat()
    path = _save_pareto_store(state_dir, store)
    return {
        "schema_version": PARETO_SCHEMA,
        "scope_key": scope.key,
        "admitted_to_frontier": True,
        "reason": "pareto_non_dominated",
        "evicted_dominated_ids": [r["candidate_id"] for r in newly_dominated],
        "frontier_size": len(kept),
        "frontier": kept,
        "store_path": str(path),
    }


def build_rhi_pairwise_feedback(
    *,
    parent: Mapping[str, Any],
    candidate: Mapping[str, Any],
) -> dict[str, Any]:
    """Generate RHI pairwise revision feedback between parent and candidate."""
    q_delta = round(float(candidate.get("quality_score") or 0.0) - float(parent.get("quality_score") or 0.0), 6)
    l_delta = round(float(candidate.get("latency_seconds") or 0.0) - float(parent.get("latency_seconds") or 0.0), 4)
    t_delta = int(candidate.get("input_tokens") or 0) - int(parent.get("input_tokens") or 0)
    gate_ok = bool(candidate.get("gate_passed", True)) and int(candidate.get("critical_false_pass") or 0) == 0

    improved: list[str] = []
    regressed: list[str] = []
    unchanged: list[str] = []

    if q_delta > 0:
        improved.append("quality_score")
    elif q_delta < 0:
        regressed.append("quality_score")
    else:
        unchanged.append("quality_score")

    if l_delta < 0:
        improved.append("latency_seconds")
    elif l_delta > 0:
        regressed.append("latency_seconds")
    else:
        unchanged.append("latency_seconds")

    if t_delta < 0:
        improved.append("input_tokens")
    elif t_delta > 0:
        regressed.append("input_tokens")
    else:
        unchanged.append("input_tokens")

    if not gate_ok:
        recommendation = "reject_gate_violation_and_preserve_verification_invariants"
    elif q_delta > 0 and not regressed:
        recommendation = "adopt_strict_pareto_improvement"
    elif q_delta > 0:
        recommendation = "keep_quality_gain_and_prune_latency_or_token_overhead"
    elif q_delta == 0 and improved:
        recommendation = "pareto_efficiency_gain_without_quality_loss"
    else:
        recommendation = "revert_regression_and_explore_orthogonal_edit"

    return {
        "schema_version": RHI_FEEDBACK_SCHEMA,
        "parent_id": str(parent.get("candidate_id") or "parent"),
        "candidate_id": str(candidate.get("candidate_id") or "candidate"),
        "gate_passed": gate_ok,
        "deltas": {
            "quality_score": q_delta,
            "latency_seconds": l_delta,
            "input_tokens": t_delta,
        },
        "improved_axes": improved,
        "regressed_axes": regressed,
        "unchanged_axes": unchanged,
        "recommendation": recommendation,
    }


def evaluate_offline_quarantine(
    case_results: Sequence[Mapping[str, Any]],
    *,
    scope: str = "offline_rsi_eval",
    max_quarantine_ratio: float = 0.20,
) -> dict[str, Any]:
    """Bounded quarantine strictly for offline batch RSI evaluations (CD-09).

    Refuses product-delivery scopes so ``partialCandidateAutoShip: forbidden``
    remains inviolate. Only cases with infrastructure ``status == 'unknown'``
    may be quarantined, and exceeding ``max_quarantine_ratio`` fails closed.
    """
    if scope != "offline_rsi_eval":
        raise ValueError("bounded quarantine is permitted only in offline_rsi_eval scope")
    total = len(case_results)
    if total == 0:
        return {
            "schema_version": OFFLINE_QUARANTINE_SCHEMA,
            "valid_batch": False,
            "reason": "empty_eval_batch",
            "passed": 0,
            "failed": 0,
            "quarantined": [],
            "quarantine_ratio": 0.0,
            "effective_pass_rate": 0.0,
        }
    passed = 0
    failed = 0
    quarantined: list[dict[str, Any]] = []
    for row in case_results:
        status = str(row.get("status") or "unknown").strip().lower()
        if status == "passed":
            passed += 1
        elif status == "failed":
            failed += 1
        else:
            quarantined.append({
                "case_id": str(row.get("case_id") or ""),
                "reason": str(row.get("reason") or "infrastructure_unknown"),
                "failure_stage": str(row.get("failure_stage") or "unknown"),
            })
    ratio = round(len(quarantined) / total, 4)
    effective_total = passed + failed
    pass_rate = round(passed / effective_total, 4) if effective_total > 0 else 0.0
    valid = ratio <= max_quarantine_ratio and effective_total > 0
    return {
        "schema_version": OFFLINE_QUARANTINE_SCHEMA,
        "valid_batch": valid,
        "reason": "ok" if valid else "quarantine_budget_exceeded",
        "total_cases": total,
        "passed": passed,
        "failed": failed,
        "quarantined": quarantined,
        "quarantine_ratio": ratio,
        "max_quarantine_ratio": max_quarantine_ratio,
        "effective_pass_rate": pass_rate,
    }


def evaluate_pareto_promotion_verdict(
    state_dir: Path,
    *,
    scope: ParetoScope,
    candidate_id: str,
    baseline_records: Sequence[Mapping[str, Any]],
    candidate_records: Sequence[Mapping[str, Any]],
    target_metric: str = "merge_ready",
    critical_false_pass: int = 0,
    gate_passed: bool = True,
    content_digest: str = "",
    variant_records: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    family_id: str = "",
) -> dict[str, Any]:
    """Combine Gate-Before-Score Pareto admission with Bayesian confidence tiers.

    Prevents single-point ``n=1`` or Winner's-Curse promotions: even if a
    candidate has higher point-estimate quality or lower latency, promotion
    requires a promotable Bayesian tier (``clear_win`` or
    ``cheaper_within_margin`` with sufficient paired tasks).
    """
    verdict = evaluate_paired_verdict(
        baseline_records=baseline_records,
        candidate_records=candidate_records,
        target_metric=target_metric,
    )
    family_summary: dict[str, Any] | None = None
    if variant_records:
        family_summary = evaluate_candidate_family(
            family_id=family_id or candidate_id,
            baseline_records=baseline_records,
            variant_records=variant_records,
            target_metric=target_metric,
        )

    cand_layers = verdict["candidate_layers"]
    valid_cand = [
        r for r in candidate_records
        if not (str(r.get("runtime_error") or "").strip() and int(r.get("input_tokens") or 0) == 0 and int(r.get("output_tokens") or 0) == 0)
    ]
    avg_latency = (
        sum(float(r.get("latency_seconds") or 0.0) for r in valid_cand) / len(valid_cand)
        if valid_cand else 0.0
    )
    avg_tokens = (
        int(sum(int(r.get("input_tokens") or 0) for r in valid_cand) / len(valid_cand))
        if valid_cand else 0
    )
    quality_metric = float(
        cand_layers.get(f"{target_metric}_rate")
        if cand_layers.get(f"{target_metric}_rate") is not None
        else (cand_layers.get("mean_score") or 0.0)
    )
    pareto_outcome = update_pareto_frontier(
        state_dir,
        scope=scope,
        record={
            "candidate_id": candidate_id,
            "content_digest": content_digest,
            "quality_score": quality_metric,
            "latency_seconds": avg_latency,
            "input_tokens": avg_tokens,
            "critical_false_pass": critical_false_pass,
            "gate_passed": gate_passed and bool(verdict["promotable"]),
            "metadata": {
                "verdict_tier": verdict["verdict_tier"],
                "p_candidate_better": verdict["posterior"]["p_candidate_better"],
                "paired_task_count": verdict["paired_task_count"],
            },
        },
    )
    return {
        "schema_version": PARETO_SCHEMA,
        "candidate_id": candidate_id,
        "scope_key": scope.key,
        "gate_passed": gate_passed and critical_false_pass == 0,
        "bayesian_promotable": bool(verdict["promotable"]),
        "promoted": bool(pareto_outcome.get("admitted_to_frontier")) and bool(verdict["promotable"]),
        "verdict": verdict,
        "family": family_summary,
        "pareto": pareto_outcome,
    }


__all__ = [
    "OFFLINE_QUARANTINE_SCHEMA",
    "PARETO_SCHEMA",
    "ParetoScope",
    "RHI_FEEDBACK_SCHEMA",
    "build_rhi_pairwise_feedback",
    "evaluate_offline_quarantine",
    "evaluate_pareto_promotion_verdict",
    "load_pareto_store",
    "update_pareto_frontier",
]
