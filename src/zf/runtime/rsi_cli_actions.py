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
from zf.runtime.rsi_novelty_filter import check_candidate_novelty
from zf.runtime.rsi_pareto import (
    ParetoScope,
    build_rhi_pairwise_feedback,
    load_pareto_store,
    update_pareto_frontier,
)
from zf.runtime.rsi_regularizer import (
    audit_candidate_overfitting,
    integrate_candidate_proposals,
)
from zf.runtime.rsi_trace_archive import index_run_traces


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
        help="Run pre-trial ShinkaEvolve novelty check + RRSI overfitting Critic & Pruner",
    )
    audit.add_argument("--base-file", required=True)
    audit.add_argument("--candidate-file", required=True)
    audit.add_argument("--prior-file", action="append", default=[])
    audit.add_argument("--epoch", type=int, default=1)
    audit.add_argument("--max-epochs", type=int, default=5)
    audit.add_argument("--max-similarity", type=float, default=0.96)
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
    _emit_json({
        "admitted_for_trial": admitted,
        "novelty": novelty,
        "regularization": regularization,
    })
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


__all__ = ["register_rsi_commands"]
