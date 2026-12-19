"""CLI subcommand handlers for the generic Offline RSI slow loop (AC-07/AC-08).

Registered under ``zf evolution`` so operators and offline RSI pipelines can
run trace indexing, novelty/RRSI auditing, ELITE candidate integration,
multi-objective Pareto tracking, and live preflight checks uniformly across
any workflow type (``prd``, ``prd-light``, ``issue``, ``refactor``, ``research``).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from zf.core.config.project_context import resolve_project_context
from zf.runtime.live_preflight import run_live_preflight
from zf.runtime.rsi_eval_controls import (
    EvalLeakageError,
    assert_no_grader_verdicts,
    assert_no_leak_paths,
    run_task_controls,
)
from zf.runtime.rsi_novelty_filter import check_candidate_novelty
from zf.runtime.rsi_pareto import (
    ParetoScope,
    build_rhi_pairwise_feedback,
    load_pareto_store,
    update_pareto_frontier,
)
from zf.runtime.rsi_proposals import (
    DomainHarnessLibrary,
    reflect_trial_attribution,
    validate_candidate_plan,
    validate_orthogonal_dimension,
)
from zf.runtime.rsi_regularizer import (
    audit_candidate_overfitting,
    audit_harness_surface,
    integrate_candidate_proposals,
)
from zf.runtime.rsi_surface import get_surface, read_surface_tree
from zf.runtime.rsi_trace_archive import index_run_traces
from zf.runtime.rsi_verdict import (
    evaluate_candidate_family,
    evaluate_paired_verdict,
)


def register_rsi_commands(commands: argparse._SubParsersAction) -> None:
    idx = commands.add_parser(
        "rsi-index",
        help="Build a cross-run raw trace index for offline RSI (any workflow kind)",
    )
    idx.add_argument("--state-dir", default="", help="Primary state_dir")
    idx.add_argument(
        "--extra-state-dir",
        action="append",
        default=[],
        help="Additional state_dir(s) to aggregate across runs/workflows",
    )
    idx.add_argument("--workflow-kind", default="", help="Optional workflow kind label override")
    idx.add_argument("--output", default="", help="Optional output JSON path")
    idx.set_defaults(func=_cmd_rsi_index)

    audit = commands.add_parser(
        "rsi-audit",
        help="Run pre-trial ShinkaEvolve novelty check + RRSI Critic/Pruner + optional SurfaceSpec & Plan gate",
    )
    audit.add_argument("--base-file", required=True)
    audit.add_argument("--candidate-file", required=True)
    audit.add_argument("--prior-file", action="append", default=[])
    audit.add_argument("--epoch", type=int, default=1)
    audit.add_argument("--max-epochs", type=int, default=5)
    audit.add_argument("--max-similarity", type=float, default=0.96)
    audit.add_argument("--harness-dir", default="", help="Optional multi-component harness dir for SurfaceSpec validation")
    audit.add_argument("--surface", default="codex", choices=["codex", "claude"])
    audit.add_argument("--plan-file", default="", help="Optional candidate plan markdown checked for Plan/Challenge/Fires/Detectable")
    audit.add_argument("--dimension", default="", choices=["", "INV", "DOM", "COMPOSE"])
    audit.set_defaults(func=_cmd_rsi_audit)

    integrate = commands.add_parser(
        "rsi-integrate",
        help="ELITE Explore-then-Integrate merge of complementary RSI proposals",
    )
    integrate.add_argument("--base-file", required=True)
    integrate.add_argument("--candidate-file", action="append", required=True)
    integrate.add_argument("--output", default="")
    integrate.set_defaults(func=_cmd_rsi_integrate)

    pareto = commands.add_parser(
        "rsi-pareto",
        help="Inspect or update the model-family & workflow-kind scoped Pareto frontier",
    )
    pareto.add_argument("--state-dir", default="")
    pareto.add_argument("--record-file", default="", help="JSON file describing candidate evaluation record")
    pareto.add_argument("--parent-file", default="", help="Optional JSON parent evaluation for RHI feedback")
    pareto.add_argument("--provider", default="generic")
    pareto.add_argument("--model-family", default="generic")
    pareto.add_argument("--role", default="generic")
    pareto.add_argument("--workflow-kind", default="generic")
    pareto.set_defaults(func=_cmd_rsi_pareto)

    preflight = commands.add_parser(
        "rsi-preflight",
        help="Run live minimal-program preflight probes (Python, git, pytest, optional container browser)",
    )
    preflight.add_argument("--project-root", default=".")
    preflight.add_argument("--check-browser", action="store_true")
    preflight.set_defaults(func=_cmd_rsi_preflight)

    verdict = commands.add_parser(
        "rsi-verdict",
        help="Run hierarchical Bayesian paired verdict and 3-layer metrics on baseline vs candidate records",
    )
    verdict.add_argument("--baseline-file", required=True)
    verdict.add_argument("--candidate-file", required=True)
    verdict.add_argument("--target-metric", default="merge_ready", choices=["solved", "merge_ready", "trustworthy", "score"])
    verdict.add_argument("--family-file", default="", help="Optional JSON mapping variant_id -> trial records")
    verdict.add_argument("--family-id", default="")
    verdict.set_defaults(func=_cmd_rsi_verdict)

    controls = commands.add_parser(
        "rsi-controls",
        help="Run Layer-0 pre-freeze controls (start/nop, reference/oracle, shadow-imports, hide red-team) & leak check",
    )
    controls.add_argument("--task-dir", action="append", required=True)
    controls.add_argument("--check-context-dir", default="", help="Optional proposer context dir to scan for leakage")
    controls.add_argument("--leak-glob", action="append", default=[])
    controls.add_argument("--jobs", type=int, default=4)
    controls.set_defaults(func=_cmd_rsi_controls)

    reflect = commands.add_parser(
        "rsi-reflect",
        help="Run conservative attribution reflection (confounded default / NO_ENTRY) and optional domain library update",
    )
    reflect.add_argument("--base-dir", required=True)
    reflect.add_argument("--candidate-dir", required=True)
    reflect.add_argument("--verdict-file", required=True)
    reflect.add_argument("--surface", default="codex", choices=["codex", "claude"])
    reflect.add_argument("--cue", default="")
    reflect.add_argument("--lesson", default="")
    reflect.add_argument("--library-root", default="")
    reflect.add_argument("--domain", default="generic")
    reflect.add_argument("--entry-id", default="")
    reflect.add_argument(
        "--ablation-isolated",
        action="store_true",
        help="Treat a controlled single-lever ablation (1 non-always-on component + trigger file) as isolated",
    )
    reflect.set_defaults(func=_cmd_rsi_reflect)


def _resolve_state_dir(raw: str) -> Path:
    if raw:
        return Path(raw).expanduser().resolve(strict=False)
    ctx = resolve_project_context(Path.cwd())
    return Path(ctx.state_dir).resolve(strict=False)


def _emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def _cmd_rsi_index(args: argparse.Namespace) -> int:
    primary = _resolve_state_dir(args.state_dir)
    dirs = [primary] + [Path(p).expanduser().resolve(strict=False) for p in (args.extra_state_dir or [])]
    output = Path(args.output).expanduser().resolve(strict=False) if args.output else None
    result = index_run_traces(dirs, output_path=output, workflow_kind=str(args.workflow_kind or ""))
    _emit_json(result)
    return 0


def _cmd_rsi_audit(args: argparse.Namespace) -> int:
    base_text = Path(args.base_file).read_text(encoding="utf-8")
    cand_text = Path(args.candidate_file).read_text(encoding="utf-8")
    priors = [Path(p).read_text(encoding="utf-8") for p in (args.prior_file or []) if Path(p).is_file()]
    novelty = check_candidate_novelty(
        base_content=base_text,
        candidate_content=cand_text,
        prior_contents=priors,
        max_rejected_similarity=float(args.max_similarity),
    )
    regularization = audit_candidate_overfitting(
        base_content=base_text,
        candidate_content=cand_text,
        epoch=int(args.epoch),
        max_epochs=int(args.max_epochs),
    )
    admitted = bool(novelty["novel"] and regularization["passed"])
    payload: dict[str, Any] = {
        "admitted_for_trial": admitted,
        "novelty": novelty,
        "regularization": regularization,
    }
    if getattr(args, "harness_dir", ""):
        surf_report = audit_harness_surface(Path(args.harness_dir), surface_name=str(args.surface or "codex"))
        payload["surface_validation"] = surf_report
        admitted = admitted and bool(surf_report["passed"])
        if getattr(args, "dimension", ""):
            surface = get_surface(str(args.surface or "codex"))
            tree = read_surface_tree(surface, Path(args.harness_dir))
            dim_report = validate_orthogonal_dimension(
                dimension=str(args.dimension),
                changed_paths=sorted(tree.keys()),
                surface=surface,
            )
            payload["orthogonal_dimension"] = dim_report
            admitted = admitted and bool(dim_report["passed"])
    if getattr(args, "plan_file", ""):
        plan_report = validate_candidate_plan(Path(args.plan_file).read_text(encoding="utf-8"))
        payload["plan_gate"] = plan_report
        admitted = admitted and bool(plan_report["passed"])
    payload["admitted_for_trial"] = admitted
    _emit_json(payload)
    return 0 if admitted else 2


def _cmd_rsi_integrate(args: argparse.Namespace) -> int:
    base_text = Path(args.base_file).read_text(encoding="utf-8")
    candidates: list[dict[str, Any]] = []
    for raw_path in args.candidate_file:
        path = Path(raw_path)
        candidates.append({
            "candidate_id": path.stem,
            "content": path.read_text(encoding="utf-8"),
            "score": 1.0,
        })
    result = integrate_candidate_proposals(base_content=base_text, candidates=candidates)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(result["integrated_content"], encoding="utf-8")
        result["output_path"] = str(out_path)
    _emit_json(result)
    return 0


def _cmd_rsi_pareto(args: argparse.Namespace) -> int:
    state_dir = _resolve_state_dir(args.state_dir)
    if not args.record_file:
        _emit_json(load_pareto_store(state_dir))
        return 0
    record = json.loads(Path(args.record_file).read_text(encoding="utf-8"))
    scope = ParetoScope(
        provider=str(args.provider or "generic"),
        model_family=str(args.model_family or "generic"),
        role=str(args.role or "generic"),
        workflow_kind=str(args.workflow_kind or "generic"),
    )
    outcome = update_pareto_frontier(state_dir, scope=scope, record=record)
    if args.parent_file:
        parent = json.loads(Path(args.parent_file).read_text(encoding="utf-8"))
        outcome["rhi_feedback"] = build_rhi_pairwise_feedback(parent=parent, candidate=record)
    _emit_json(outcome)
    return 0


def _cmd_rsi_preflight(args: argparse.Namespace) -> int:
    report = run_live_preflight(
        project_root=Path(args.project_root),
        check_browser=bool(args.check_browser),
    )
    _emit_json(report)
    return 0 if report["ok"] else 1


def _cmd_rsi_verdict(args: argparse.Namespace) -> int:
    base_data = json.loads(Path(args.baseline_file).read_text(encoding="utf-8"))
    cand_data = json.loads(Path(args.candidate_file).read_text(encoding="utf-8"))
    base_records = base_data if isinstance(base_data, list) else list(base_data.get("trials") or [])
    cand_records = cand_data if isinstance(cand_data, list) else list(cand_data.get("trials") or [])
    result = evaluate_paired_verdict(
        baseline_records=base_records,
        candidate_records=cand_records,
        target_metric=str(args.target_metric or "merge_ready"),
    )
    if args.family_file:
        fam_raw = json.loads(Path(args.family_file).read_text(encoding="utf-8"))
        if isinstance(fam_raw, dict):
            result["family"] = evaluate_candidate_family(
                family_id=str(args.family_id or Path(args.family_file).stem),
                baseline_records=base_records,
                variant_records=fam_raw,
                target_metric=str(args.target_metric or "merge_ready"),
            )
    _emit_json(result)
    return 0


def _cmd_rsi_controls(args: argparse.Namespace) -> int:
    if args.check_context_dir:
        try:
            assert_no_leak_paths(Path(args.check_context_dir), args.leak_glob or ())
            assert_no_grader_verdicts(Path(args.check_context_dir))
        except EvalLeakageError as exc:
            _emit_json({"ok": False, "leak_error": str(exc)})
            return 2

    reports = [
        run_task_controls(Path(td), max_workers=max(1, int(args.jobs)))
        for td in (args.task_dir or [])
    ]
    all_ok = all(r["freezable"] for r in reports)
    _emit_json({
        "ok": all_ok,
        "task_count": len(reports),
        "freezable_count": sum(1 for r in reports if r["freezable"]),
        "tasks": reports,
    })
    return 0 if all_ok else 1


def _cmd_rsi_reflect(args: argparse.Namespace) -> int:
    surface = get_surface(str(args.surface or "codex"))
    base_tree = read_surface_tree(surface, Path(args.base_dir))
    cand_tree = read_surface_tree(surface, Path(args.candidate_dir))
    verdict = json.loads(Path(args.verdict_file).read_text(encoding="utf-8"))
    report = reflect_trial_attribution(
        base_tree=base_tree,
        candidate_tree=cand_tree,
        verdict=verdict,
        cue=str(args.cue or ""),
        lesson=str(args.lesson or ""),
        ablation_isolated=bool(getattr(args, "ablation_isolated", False)),
        always_on_paths=surface.always_on,
    )
    if args.library_root and args.entry_id:
        lib = DomainHarnessLibrary(Path(args.library_root), str(args.domain or "generic"), surface)
        stored = lib.add(args.entry_id, cand_tree, experience=report["experience"])
        report["library_entry_path"] = str(stored) if stored else None
    _emit_json(report)
    return 0


__all__ = ["register_rsi_commands"]
