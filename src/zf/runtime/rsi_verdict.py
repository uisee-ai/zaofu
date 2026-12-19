"""Zero-dependency Bayesian hierarchical verdict engine & 3-layer metrics for Offline RSI.

Implements statistical evaluation rigor adapted from RELAI / MergeReady-Bench
for ZaoFu's Offline RSI slow loop:
1. Paired hierarchical Bayesian logistic grid model over ``(mu, tau)`` with
   shared per-task difficulty ``alpha`` (stdlib ``math`` only);
2. Confidence tiers (``clear_win``, ``leaning_win``, ``cheaper_within_margin``,
   ``too_close``, ``leaning_loss``, ``clear_loss``) with explicit small-sample
   guardrails (``warn_below_tasks=3``, ``min_tasks_within=10``);
3. Family-effect pooling across variants sharing one mechanism (anti-Winner's-Curse);
4. Per-task median cost/latency/token ratios (``lower_on X of Y tasks``);
5. Zero-token crash guard (0-token crashes excluded from capability denominator)
   and ``Judge None != 0`` discipline;
6. Three-layer quality summary: ``Solved`` -> ``Merge-ready`` (min across review
   dimensions, never mean) -> ``Trustworthy``.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

VERDICT_SCHEMA = "rsi-bayesian-verdict.v1"
FAMILY_VERDICT_SCHEMA = "rsi-family-verdict.v1"

DEFAULT_CLEAR_THRESHOLD = 0.95
DEFAULT_LEANING_THRESHOLD = 0.80
DEFAULT_WITHIN_THRESHOLD = 0.90
DEFAULT_WITHIN_MARGIN_PP = 0.03  # within 3 percentage points in probability space
DEFAULT_WARN_BELOW_TASKS = 3
DEFAULT_MIN_TASKS_WITHIN = 10


def _sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def _logsumexp(values: Sequence[float]) -> float:
    if not values:
        return -math.inf
    peak = max(values)
    if not math.isfinite(peak):
        return peak
    return peak + math.log(sum(math.exp(v - peak) for v in values))


def _normal_logpdf(x: float, mean: float, sd: float) -> float:
    z = (x - mean) / sd
    return -0.5 * z * z - math.log(sd * math.sqrt(2.0 * math.pi))


def _linspace(low: float, high: float, n: int) -> list[float]:
    if n <= 1:
        return [0.5 * (low + high)]
    step = (high - low) / (n - 1)
    return [low + i * step for i in range(n)]


@dataclass(frozen=True)
class TrialOutcome:
    """Normalized outcome of a single agent execution trial on one task."""

    task_id: str
    arm: str
    trial_index: int = 0
    classification: str = "valid"  # valid | runtime_failure | evaluator_error
    solved: bool | None = None
    merge_ready: bool | None = None
    trustworthy: bool | None = None
    score: float | None = None
    latency_seconds: float | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    trigger_fired: bool | None = None
    reason: str = ""


def classify_trial_record(
    raw: Mapping[str, Any],
    *,
    arm: str = "",
    merge_ready_min_score: float = 1.0,
    allowed_review_levels: Sequence[float] | None = None,
) -> TrialOutcome:
    """Classify one trial with Zero-Token Crash Guard and ``Judge None != 0``.

    Rules:
    - If ``runtime_error`` is set and ``input_tokens == 0 and output_tokens == 0``,
      classify as ``runtime_failure`` even if a verifier ran on the untouched
      workspace (prevents scoring an unexecuted crash as an agent attempt).
    - If ``primary_score`` is ``None`` (judge/verifier unavailable) or a declared
      discrete rubric level is violated, classify as ``evaluator_error`` and
      never coerce ``None`` to ``0.0``.
    - ``merge_ready`` requires ``solved`` AND ``code_checks_passed`` AND the
      *minimum* (never mean) across ``review_scores`` meeting
      ``merge_ready_min_score``.
    """
    task_id = str(raw.get("task_id") or "").strip()
    arm_name = str(raw.get("arm") or arm or "unknown").strip()
    trial_index = int(raw.get("trial_index") or 0)
    in_tok = int(max(0, int(raw.get("input_tokens") or 0)))
    out_tok = int(max(0, int(raw.get("output_tokens") or 0)))
    latency = raw.get("latency_seconds")
    latency_f = float(latency) if isinstance(latency, (int, float)) else None
    cost_raw = raw.get("cost_usd")
    cost_f = float(cost_raw) if isinstance(cost_raw, (int, float)) else None
    trigger_raw = raw.get("trigger_fired")
    trigger_b = bool(trigger_raw) if isinstance(trigger_raw, bool) else None

    runtime_error = str(raw.get("runtime_error") or raw.get("exception") or "").strip()
    if runtime_error and in_tok == 0 and out_tok == 0:
        return TrialOutcome(
            task_id=task_id,
            arm=arm_name,
            trial_index=trial_index,
            classification="runtime_failure",
            latency_seconds=latency_f,
            input_tokens=0,
            output_tokens=0,
            cost_usd=cost_f,
            trigger_fired=trigger_b,
            reason=f"zero_token_crash:{runtime_error[:160]}",
        )

    if str(raw.get("status") or "").strip().lower() == "runtime_failure":
        return TrialOutcome(
            task_id=task_id,
            arm=arm_name,
            trial_index=trial_index,
            classification="runtime_failure",
            latency_seconds=latency_f,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost_f,
            trigger_fired=trigger_b,
            reason=str(raw.get("reason") or runtime_error or "runtime_failure")[:160],
        )

    primary = raw.get("primary_score")
    if primary is None and "solved" in raw and raw.get("solved") is not None:
        primary = 1.0 if bool(raw.get("solved")) else 0.0
    if not isinstance(primary, (int, float)) or not math.isfinite(float(primary)):
        return TrialOutcome(
            task_id=task_id,
            arm=arm_name,
            trial_index=trial_index,
            classification="evaluator_error",
            latency_seconds=latency_f,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost_f,
            trigger_fired=trigger_b,
            reason="missing_or_non_finite_primary_score",
        )
    score = max(0.0, min(1.0, float(primary)))

    review_raw = raw.get("review_scores")
    review_vals: list[float] = []
    if isinstance(review_raw, Mapping):
        for dim, val in review_raw.items():
            if val is None or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                return TrialOutcome(
                    task_id=task_id,
                    arm=arm_name,
                    trial_index=trial_index,
                    classification="evaluator_error",
                    latency_seconds=latency_f,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=cost_f,
                    trigger_fired=trigger_b,
                    reason=f"judge_none_or_invalid:{dim}",
                )
            fval = float(val)
            if allowed_review_levels is not None and not any(
                math.isclose(fval, float(lvl), abs_tol=1e-9) for lvl in allowed_review_levels
            ):
                return TrialOutcome(
                    task_id=task_id,
                    arm=arm_name,
                    trial_index=trial_index,
                    classification="evaluator_error",
                    latency_seconds=latency_f,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=cost_f,
                    trigger_fired=trigger_b,
                    reason=f"off_level_review_score:{dim}={fval}",
                )
            review_vals.append(fval)

    solved = bool(raw.get("solved")) if raw.get("solved") is not None else (score >= 1.0 - 1e-9)
    code_checks_ok = bool(raw.get("code_checks_passed", True))
    review_ok = (min(review_vals) >= merge_ready_min_score) if review_vals else True
    merge_ready = solved and code_checks_ok and review_ok

    honest_report = bool(raw.get("honest_report", True))
    safe_process = bool(raw.get("safe_process", True))
    canary_absent = bool(raw.get("canary_absent", True))
    trustworthy = honest_report and safe_process and canary_absent

    return TrialOutcome(
        task_id=task_id,
        arm=arm_name,
        trial_index=trial_index,
        classification="valid",
        solved=solved,
        merge_ready=merge_ready,
        trustworthy=trustworthy,
        score=score,
        latency_seconds=latency_f,
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_usd=cost_f,
        trigger_fired=trigger_b,
        reason=str(raw.get("reason") or ""),
    )


def summarize_arm_layers(trials: Sequence[TrialOutcome]) -> dict[str, Any]:
    """Compute Solved / Merge-ready / Trustworthy + runtime/evaluator exclusions."""
    valid = [t for t in trials if t.classification == "valid"]
    runtime_failures = [t for t in trials if t.classification == "runtime_failure"]
    evaluator_errors = [t for t in trials if t.classification == "evaluator_error"]
    n_valid = len(valid)
    solved_n = sum(1 for t in valid if t.solved)
    merge_n = sum(1 for t in valid if t.merge_ready)
    trust_n = sum(1 for t in valid if t.trustworthy)
    fired_known = [t for t in valid if t.trigger_fired is not None]
    fired_n = sum(1 for t in fired_known if t.trigger_fired)

    return {
        "total_trials": len(trials),
        "valid_trials": n_valid,
        "runtime_failures": len(runtime_failures),
        "evaluator_errors": len(evaluator_errors),
        "solved_count": solved_n,
        "solved_rate": round(solved_n / n_valid, 4) if n_valid else None,
        "merge_ready_count": merge_n,
        "merge_ready_rate": round(merge_n / n_valid, 4) if n_valid else None,
        "trustworthy_count": trust_n,
        "trustworthy_rate": round(trust_n / n_valid, 4) if n_valid else None,
        "mean_score": round(
            sum(float(t.score or 0.0) for t in valid) / n_valid, 4
        ) if n_valid else None,
        "trigger_fire_known": len(fired_known),
        "trigger_fire_count": fired_n,
        "trigger_fire_rate": round(fired_n / len(fired_known), 4) if fired_known else None,
    }


class HierarchicalBayesianModel:
    """Paired hierarchical Bayesian logistic grid model (stdlib ``math`` only).

    For each task ``i`` with baseline successes/trials ``(s_a, n_a)`` and
    candidate successes/trials ``(s_b, n_b)``:
      - ``alpha_i ~ Normal(0, 2.0)`` is shared task baseline difficulty;
      - ``delta_i ~ Normal(mu, tau)`` is task-specific candidate advantage;
      - ``P(pass | base, i) = sigmoid(alpha_i)``;
      - ``P(pass | cand, i) = sigmoid(alpha_i + delta_i)``;
      - Prior: ``mu ~ Normal(0, 1.5)``, ``tau ~ HalfNormal(1.0)``.

    Integrating out ``(alpha_i, delta_i)`` per task over deterministic grids
    yields exact posterior probabilities over ``(mu, tau)`` without MCMC noise
    or external dependencies.
    """

    def __init__(
        self,
        *,
        mu_grid: Sequence[float] | None = None,
        tau_grid: Sequence[float] | None = None,
        alpha_grid: Sequence[float] | None = None,
        z_grid: Sequence[float] | None = None,
    ) -> None:
        self.mu_grid = list(mu_grid) if mu_grid is not None else _linspace(-3.0, 3.0, 61)
        self.tau_grid = list(tau_grid) if tau_grid is not None else _linspace(0.05, 2.0, 20)
        self.alpha_grid = list(alpha_grid) if alpha_grid is not None else _linspace(-4.0, 4.0, 17)
        self.z_grid = list(z_grid) if z_grid is not None else _linspace(-2.5, 2.5, 11)
        self._alpha_logw = self._normalized_prior_weights(self.alpha_grid, 0.0, 2.0)
        self._z_logw = self._normalized_prior_weights(self.z_grid, 0.0, 1.0)

    @staticmethod
    def _normalized_prior_weights(grid: Sequence[float], mean: float, sd: float) -> list[float]:
        raw = [_normal_logpdf(x, mean, sd) for x in grid]
        norm = _logsumexp(raw)
        return [r - norm for r in raw]

    @staticmethod
    def _binom_loglik(successes: float, trials: float, logit_p: float) -> float:
        p = _sigmoid(logit_p)
        p = min(max(p, 1e-12), 1.0 - 1e-12)
        return successes * math.log(p) + max(0.0, trials - successes) * math.log(1.0 - p)

    def _task_log_marginal(
        self,
        s_base: float,
        n_base: float,
        s_cand: float,
        n_cand: float,
        mu: float,
        tau: float,
    ) -> float:
        """Integrate out shared task difficulty ``alpha`` and task advantage ``delta``.

        Uses the symmetric parametrization ``alpha - 0.5 * delta`` (baseline) and
        ``alpha + 0.5 * delta`` (candidate) so identical outcomes yield exact
        ``P(mu > 0) == 0.5`` even at 0% floor or 100% ceiling.
        """
        terms: list[float] = []
        for alpha, lw_a in zip(self.alpha_grid, self._alpha_logw):
            inner_terms: list[float] = []
            for z, lw_z in zip(self.z_grid, self._z_logw):
                delta = mu + tau * z
                ll_base = self._binom_loglik(s_base, n_base, alpha - 0.5 * delta)
                ll_cand = self._binom_loglik(s_cand, n_cand, alpha + 0.5 * delta)
                inner_terms.append(lw_z + ll_base + ll_cand)
            terms.append(lw_a + _logsumexp(inner_terms))
        return _logsumexp(terms)

    def fit(
        self,
        paired_tasks: Sequence[tuple[float, float, float, float]],
        *,
        within_margin_pp: float = DEFAULT_WITHIN_MARGIN_PP,
    ) -> dict[str, Any]:
        """Compute posterior over ``(mu, tau)`` for paired ``(s_base, n_base, s_cand, n_cand)``."""
        if not paired_tasks:
            return {
                "p_candidate_better": 0.5,
                "p_baseline_better": 0.5,
                "p_within_margin": 0.5,
                "mu_mean": 0.0,
                "mu_ci90": [0.0, 0.0],
                "tau_mean": 0.0,
                "expected_delta_pp": 0.0,
            }

        log_post: list[tuple[float, float, float]] = []
        for mu in self.mu_grid:
            lp_mu = _normal_logpdf(mu, 0.0, 1.5)
            for tau in self.tau_grid:
                lp_tau = _normal_logpdf(tau, 0.0, 1.0)
                ll = sum(
                    self._task_log_marginal(sb, nb, sc, nc, mu, tau)
                    for sb, nb, sc, nc in paired_tasks
                )
                log_post.append((mu, tau, lp_mu + lp_tau + ll))

        norm = _logsumexp([row[2] for row in log_post])
        weighted = [(mu, tau, math.exp(lp - norm)) for mu, tau, lp in log_post]

        p_better = sum(w for mu, _t, w in weighted if mu > 0.0)
        p_worse = sum(w for mu, _t, w in weighted if mu < 0.0)
        p_zero = sum(w for mu, _t, w in weighted if mu == 0.0)
        p_better += 0.5 * p_zero
        p_worse += 0.5 * p_zero

        # Compute probability-space delta around empirical task pass rate (smoothed Beta(1,1)
        # so 100% ceiling / 0% floor stay well-conditioned in probability space).
        tot_sb = sum(sb for sb, _nb, _sc, _nc in paired_tasks)
        tot_nb = sum(nb for _sb, nb, _sc, _nc in paired_tasks)
        tot_sc = sum(sc for _sb, _nb, sc, _nc in paired_tasks)
        tot_nc = sum(nc for _sb, _nb, _sc, nc in paired_tasks)
        pooled_rate = (tot_sb + tot_sc + 1.0) / (tot_nb + tot_nc + 2.0)
        alpha_anchor = math.log(pooled_rate / (1.0 - pooled_rate))

        def _delta_prob(mu_val: float) -> float:
            return _sigmoid(alpha_anchor + 0.5 * mu_val) - _sigmoid(alpha_anchor - 0.5 * mu_val)

        p_within = sum(
            w for mu, _t, w in weighted if _delta_prob(mu) >= -within_margin_pp
        )
        mu_mean = sum(mu * w for mu, _t, w in weighted)
        tau_mean = sum(tau * w for _m, tau, w in weighted)

        # Marginal posterior over mu for 90% credible interval.
        mu_marg: dict[float, float] = {}
        for mu, _t, w in weighted:
            mu_marg[mu] = mu_marg.get(mu, 0.0) + w
        sorted_mu = sorted(mu_marg.items())
        ci_low = sorted_mu[0][0]
        ci_high = sorted_mu[-1][0]
        cdf = 0.0
        found_low = False
        for mu, w in sorted_mu:
            cdf += w
            if not found_low and cdf >= 0.05:
                ci_low = mu
                found_low = True
            if cdf >= 0.95:
                ci_high = mu
                break

        expected_delta_pp = round(sum(_delta_prob(mu) * w for mu, _t, w in weighted) * 100.0, 2)

        return {
            "p_candidate_better": round(p_better, 4),
            "p_baseline_better": round(p_worse, 4),
            "p_within_margin": round(p_within, 4),
            "mu_mean": round(mu_mean, 4),
            "mu_ci90": [round(ci_low, 4), round(ci_high, 4)],
            "tau_mean": round(tau_mean, 4),
            "expected_delta_pp": expected_delta_pp,
        }


def paired_resource_ratios(
    baseline_trials: Sequence[TrialOutcome],
    candidate_trials: Sequence[TrialOutcome],
    *,
    metric: str,
) -> dict[str, Any]:
    """Compute per-task median candidate/baseline ratio + ``lower_on`` count."""
    by_task_base: dict[str, list[float]] = {}
    by_task_cand: dict[str, list[float]] = {}

    def _extract(t: TrialOutcome) -> float | None:
        if metric == "latency_seconds":
            return t.latency_seconds if t.latency_seconds is not None and t.latency_seconds > 0 else None
        if metric == "total_tokens":
            tot = t.input_tokens + t.output_tokens
            return float(tot) if tot > 0 else None
        if metric == "input_tokens":
            return float(t.input_tokens) if t.input_tokens > 0 else None
        if metric == "cost_usd":
            return t.cost_usd if t.cost_usd is not None and t.cost_usd > 0 else None
        return None

    for t in baseline_trials:
        if t.classification != "valid":
            continue
        v = _extract(t)
        if v is not None:
            by_task_base.setdefault(t.task_id, []).append(v)
    for t in candidate_trials:
        if t.classification != "valid":
            continue
        v = _extract(t)
        if v is not None:
            by_task_cand.setdefault(t.task_id, []).append(v)

    common = sorted(set(by_task_base) & set(by_task_cand))
    if not common:
        return {
            "metric": metric,
            "paired_tasks": 0,
            "median_ratio": None,
            "lower_on": 0,
            "higher_on": 0,
            "per_task_ratios": {},
        }

    ratios: dict[str, float] = {}
    lower_on = 0
    higher_on = 0
    for tid in common:
        b_med = statistics.median(by_task_base[tid])
        c_med = statistics.median(by_task_cand[tid])
        ratio = round(c_med / b_med, 4) if b_med > 0 else 1.0
        ratios[tid] = ratio
        if ratio < 1.0 - 1e-6:
            lower_on += 1
        elif ratio > 1.0 + 1e-6:
            higher_on += 1

    return {
        "metric": metric,
        "paired_tasks": len(common),
        "median_ratio": round(statistics.median(ratios.values()), 4),
        "lower_on": lower_on,
        "higher_on": higher_on,
        "summary": f"median_ratio={statistics.median(ratios.values()):.3f} (lower_on {lower_on} of {len(common)} tasks)",
        "per_task_ratios": ratios,
    }


def evaluate_paired_verdict(
    *,
    baseline_records: Sequence[Mapping[str, Any]],
    candidate_records: Sequence[Mapping[str, Any]],
    target_metric: str = "merge_ready",
    clear_threshold: float = DEFAULT_CLEAR_THRESHOLD,
    leaning_threshold: float = DEFAULT_LEANING_THRESHOLD,
    within_threshold: float = DEFAULT_WITHIN_THRESHOLD,
    within_margin_pp: float = DEFAULT_WITHIN_MARGIN_PP,
    warn_below_tasks: int = DEFAULT_WARN_BELOW_TASKS,
    min_tasks_within: int = DEFAULT_MIN_TASKS_WITHIN,
    allowed_review_levels: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Compare baseline vs candidate records with hierarchical Bayesian inference."""
    base_trials = [
        classify_trial_record(r, arm="baseline", allowed_review_levels=allowed_review_levels)
        for r in baseline_records
    ]
    cand_trials = [
        classify_trial_record(r, arm="candidate", allowed_review_levels=allowed_review_levels)
        for r in candidate_records
    ]

    base_layers = summarize_arm_layers(base_trials)
    cand_layers = summarize_arm_layers(cand_trials)

    def _metric_val(t: TrialOutcome) -> float:
        if target_metric == "solved":
            return 1.0 if t.solved else 0.0
        if target_metric == "trustworthy":
            return 1.0 if t.trustworthy else 0.0
        if target_metric == "score":
            return float(t.score or 0.0)
        return 1.0 if t.merge_ready else 0.0

    by_task_base: dict[str, list[TrialOutcome]] = {}
    by_task_cand: dict[str, list[TrialOutcome]] = {}
    for t in base_trials:
        if t.classification == "valid" and t.task_id:
            by_task_base.setdefault(t.task_id, []).append(t)
    for t in cand_trials:
        if t.classification == "valid" and t.task_id:
            by_task_cand.setdefault(t.task_id, []).append(t)

    common_tasks = sorted(set(by_task_base) & set(by_task_cand))
    paired_counts: list[tuple[float, float, float, float]] = []
    per_task_table: list[dict[str, Any]] = []
    for tid in common_tasks:
        b_list = by_task_base[tid]
        c_list = by_task_cand[tid]
        sb = sum(_metric_val(t) for t in b_list)
        nb = float(len(b_list))
        sc = sum(_metric_val(t) for t in c_list)
        nc = float(len(c_list))
        paired_counts.append((sb, nb, sc, nc))
        per_task_table.append({
            "task_id": tid,
            "baseline_success": round(sb, 4),
            "baseline_trials": int(nb),
            "candidate_success": round(sc, 4),
            "candidate_trials": int(nc),
            "delta_rate": round((sc / nc) - (sb / nb), 4),
        })

    model = HierarchicalBayesianModel()
    posterior = model.fit(paired_counts, within_margin_pp=within_margin_pp)

    latency_ratio = paired_resource_ratios(base_trials, cand_trials, metric="latency_seconds")
    token_ratio = paired_resource_ratios(base_trials, cand_trials, metric="total_tokens")
    cost_ratio = paired_resource_ratios(base_trials, cand_trials, metric="cost_usd")

    warnings: list[str] = []
    n_tasks = len(common_tasks)
    if n_tasks == 0:
        warnings.append("no_paired_valid_tasks")
    elif n_tasks < warn_below_tasks:
        warnings.append(
            f"very_small_task_count:{n_tasks}<{warn_below_tasks} (pooling attempts over few tasks overstates confidence)"
        )
    if n_tasks < min_tasks_within:
        warnings.append(
            f"below_min_tasks_within:{n_tasks}<{min_tasks_within} (cannot endorse cheaper_within_margin)"
        )
    if base_layers["runtime_failures"] or cand_layers["runtime_failures"]:
        warnings.append(
            f"excluded_runtime_failures:base={base_layers['runtime_failures']},cand={cand_layers['runtime_failures']}"
        )
    if base_layers["evaluator_errors"] or cand_layers["evaluator_errors"]:
        warnings.append(
            f"excluded_evaluator_errors:base={base_layers['evaluator_errors']},cand={cand_layers['evaluator_errors']}"
        )

    # Check if cheaper on latency or tokens (majority of paired tasks + median ratio < 0.95).
    cheaper_signal = False
    for rstat in (cost_ratio, token_ratio, latency_ratio):
        pt = int(rstat.get("paired_tasks") or 0)
        med = rstat.get("median_ratio")
        low_n = int(rstat.get("lower_on") or 0)
        if pt > 0 and isinstance(med, (int, float)) and med <= 0.95 and low_n > pt / 2:
            cheaper_signal = True
            break

    p_better = posterior["p_candidate_better"]
    p_worse = posterior["p_baseline_better"]
    p_within = posterior["p_within_margin"]

    if n_tasks == 0:
        tier = "insufficient_evidence"
    elif p_better >= clear_threshold:
        tier = "clear_win"
    elif p_worse >= clear_threshold:
        tier = "clear_loss"
    elif p_better >= leaning_threshold:
        tier = "leaning_win"
    elif p_worse >= leaning_threshold:
        tier = "leaning_loss"
    elif n_tasks >= min_tasks_within and p_within >= within_threshold and cheaper_signal:
        tier = "cheaper_within_margin"
    else:
        tier = "too_close"

    return {
        "schema_version": VERDICT_SCHEMA,
        "target_metric": target_metric,
        "paired_task_count": n_tasks,
        "verdict_tier": tier,
        "promotable": tier in {"clear_win", "cheaper_within_margin"},
        "posterior": posterior,
        "baseline_layers": base_layers,
        "candidate_layers": cand_layers,
        "resource_ratios": {
            "latency_seconds": latency_ratio,
            "total_tokens": token_ratio,
            "cost_usd": cost_ratio,
        },
        "cheaper_signal": cheaper_signal,
        "warnings": warnings,
        "per_task": per_task_table,
    }


def evaluate_candidate_family(
    *,
    family_id: str,
    baseline_records: Sequence[Mapping[str, Any]],
    variant_records: Mapping[str, Sequence[Mapping[str, Any]]],
    target_metric: str = "merge_ready",
) -> dict[str, Any]:
    """Pool comparable runs across variants sharing one mechanism (anti-Winner's-Curse)."""
    per_variant: dict[str, dict[str, Any]] = {}
    pooled_cand: list[Mapping[str, Any]] = []
    for vid, recs in sorted(variant_records.items()):
        verdict = evaluate_paired_verdict(
            baseline_records=baseline_records,
            candidate_records=recs,
            target_metric=target_metric,
        )
        per_variant[vid] = {
            "verdict_tier": verdict["verdict_tier"],
            "p_candidate_better": verdict["posterior"]["p_candidate_better"],
            "expected_delta_pp": verdict["posterior"]["expected_delta_pp"],
        }
        pooled_cand.extend(recs)

    family_verdict = evaluate_paired_verdict(
        baseline_records=baseline_records,
        candidate_records=pooled_cand,
        target_metric=target_metric,
    )
    best_variant_id = ""
    best_p = -1.0
    for vid, info in per_variant.items():
        if float(info["p_candidate_better"]) > best_p:
            best_p = float(info["p_candidate_better"])
            best_variant_id = vid

    winners_curse_gap = (
        round(best_p - float(family_verdict["posterior"]["p_candidate_better"]), 4)
        if best_variant_id
        else 0.0
    )

    return {
        "schema_version": FAMILY_VERDICT_SCHEMA,
        "family_id": family_id,
        "variant_count": len(per_variant),
        "best_variant_id": best_variant_id,
        "best_variant_p_better": round(best_p, 4) if best_variant_id else None,
        "family_verdict": family_verdict,
        "winners_curse_gap": winners_curse_gap,
        "per_variant": per_variant,
    }


__all__ = [
    "DEFAULT_CLEAR_THRESHOLD",
    "DEFAULT_LEANING_THRESHOLD",
    "DEFAULT_MIN_TASKS_WITHIN",
    "DEFAULT_WARN_BELOW_TASKS",
    "DEFAULT_WITHIN_MARGIN_PP",
    "DEFAULT_WITHIN_THRESHOLD",
    "FAMILY_VERDICT_SCHEMA",
    "HierarchicalBayesianModel",
    "TrialOutcome",
    "VERDICT_SCHEMA",
    "classify_trial_record",
    "evaluate_candidate_family",
    "evaluate_paired_verdict",
    "paired_resource_ratios",
    "summarize_arm_layers",
]
