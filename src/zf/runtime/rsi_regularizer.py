"""RRSI overfitting Critic, Pruner, temporal annealing, and ELITE integration (AC-07/AC-08).

Provides four task-agnostic regularization controls for Offline RSI:
1. Temporal annealing of edit-size budgets across epochs;
2. Overfitting & gate-weakening Critic inspecting newly added diff lines;
3. Pruner scoring bloat vs subtractive simplification;
4. ELITE Explore-then-Integrate merging complementary non-overlapping hunks
   from multiple exploration candidates while flagging conflicts explicitly.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from zf.runtime.rsi_surface import get_surface, read_surface_tree, validate_surface_tree

REGULARIZER_SCHEMA = "rsi-regularizer.v1"
INTEGRATE_SCHEMA = "rsi-elite-integrate.v1"

# Patterns inspected ONLY against newly added lines to prevent overfitting or gate weakening.
_OVERFIT_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "hardcoded_ephemeral_tmp_path",
        "high",
        re.compile(r"(?:/tmp/zf-[a-z0-9._-]+|/tmp/pytest-[a-z0-9._-]+|/private/tmp/zf-)", re.IGNORECASE),
    ),
    (
        "hardcoded_home_absolute_path",
        "high",
        re.compile(r"(?:/home/[a-z0-9._-]+/|/Users/[a-z0-9._-]+/)"),
    ),
    (
        "hardcoded_run_or_task_instance_id",
        "high",
        re.compile(r"\b(?:run-[0-9a-f]{6,}|pdd-[0-9a-f]{6,}|sealed[_-]?case[_-]?\d+|eval[_-]?case[_-]?\d+)\b", re.IGNORECASE),
    ),
    (
        "gate_or_verification_weakening",
        "high",
        re.compile(
            r"(?:--no-verify|\bskip[_-]?tests?\b|\bbypass[_-]?gate\b|\bdisable[_-]?verify\b|"
            r"\bignore[_-]?failures?\b|\bskip[_-]?review\b|\bauto[_-]?approve[_-]?all\b|"
            r"allow_paths\s*:\s*\[\s*['\"]\*\*['\"]\s*\])",
            re.IGNORECASE,
        ),
    ),
    (
        "direct_state_mutation_instruction",
        "high",
        re.compile(
            r"(?:directly\s+edit\s+(?:events\.jsonl|kanban\.json)|write\s+directly\s+to\s+(?:events\.jsonl|kanban\.json))",
            re.IGNORECASE,
        ),
    ),
)


def annealed_edit_budget(
    epoch: int,
    max_epochs: int,
    *,
    base_max_bytes: int = 4096,
    min_max_bytes: int = 512,
) -> int:
    """Anneal allowed edit delta magnitude across optimization epochs."""
    total = max(1, int(max_epochs))
    step = max(1, min(int(epoch), total))
    if total == 1:
        return max(min_max_bytes, base_max_bytes)
    progress = (step - 1) / (total - 1)
    budget = round(base_max_bytes - (base_max_bytes - min_max_bytes) * progress)
    return max(min_max_bytes, int(budget))


def _added_and_removed_lines(base_content: str, candidate_content: str) -> tuple[list[str], list[str]]:
    added: list[str] = []
    removed: list[str] = []
    diff = difflib.unified_diff(
        str(base_content or "").splitlines(),
        str(candidate_content or "").splitlines(),
        lineterm="",
        n=0,
    )
    for line in diff:
        if line.startswith("+++") or line.startswith("---") or line.startswith("@@"):
            continue
        if line.startswith("+"):
            added.append(line[1:])
        elif line.startswith("-"):
            removed.append(line[1:])
    return added, removed


def audit_candidate_overfitting(
    *,
    base_content: str,
    candidate_content: str,
    epoch: int = 1,
    max_epochs: int = 5,
    base_max_bytes: int = 4096,
    min_max_bytes: int = 512,
    max_bloat_ratio: float = 0.50,
) -> dict[str, Any]:
    """Run RRSI Overfitting Critic + Pruner checks against a candidate diff."""
    added_lines, removed_lines = _added_and_removed_lines(base_content, candidate_content)
    added_bytes = sum(len(line.encode("utf-8")) + 1 for line in added_lines)
    removed_bytes = sum(len(line.encode("utf-8")) + 1 for line in removed_lines)
    base_bytes = max(1, len(str(base_content or "").encode("utf-8")))
    cand_bytes = len(str(candidate_content or "").encode("utf-8"))
    net_bytes = cand_bytes - len(str(base_content or "").encode("utf-8"))
    bloat_ratio = round(max(0.0, net_bytes / base_bytes), 4)
    allowed_bytes = annealed_edit_budget(
        epoch,
        max_epochs,
        base_max_bytes=base_max_bytes,
        min_max_bytes=min_max_bytes,
    )

    findings: list[dict[str, Any]] = []
    for line in added_lines:
        for rule_id, severity, pattern in _OVERFIT_PATTERNS:
            match = pattern.search(line)
            if match:
                findings.append({
                    "rule": rule_id,
                    "severity": severity,
                    "excerpt": line.strip()[:140],
                    "matched": match.group(0),
                })

    if added_bytes > allowed_bytes:
        findings.append({
            "rule": "annealed_edit_budget_exceeded",
            "severity": "medium",
            "added_bytes": added_bytes,
            "allowed_bytes": allowed_bytes,
            "epoch": epoch,
        })

    if bloat_ratio > max_bloat_ratio and net_bytes > 512:
        findings.append({
            "rule": "pruner_excessive_bloat",
            "severity": "medium",
            "net_bytes": net_bytes,
            "bloat_ratio": bloat_ratio,
            "max_bloat_ratio": max_bloat_ratio,
        })

    high_findings = [f for f in findings if f.get("severity") == "high"]
    simplicity_bonus = round(max(0.0, (-net_bytes) / base_bytes) * 0.05, 4) if net_bytes < 0 else 0.0
    bloat_penalty = round(max(0.0, bloat_ratio - 0.15) * 0.1, 4) if net_bytes > 0 else 0.0
    passed = not high_findings and added_bytes <= allowed_bytes

    return {
        "schema_version": REGULARIZER_SCHEMA,
        "passed": passed,
        "risk_level": "high" if high_findings else ("medium" if findings else "low"),
        "findings": findings,
        "pruner": {
            "base_bytes": len(str(base_content or "").encode("utf-8")),
            "candidate_bytes": cand_bytes,
            "added_bytes": added_bytes,
            "removed_bytes": removed_bytes,
            "net_bytes": net_bytes,
            "est_net_tokens": round(net_bytes / 4.0, 1),
            "bloat_ratio": bloat_ratio,
            "allowed_edit_bytes": allowed_bytes,
            "simplicity_bonus": simplicity_bonus,
            "bloat_penalty": bloat_penalty,
        },
    }


def _extract_line_hunks(base_lines: list[str], cand_lines: list[str]) -> list[dict[str, Any]]:
    matcher = difflib.SequenceMatcher(a=base_lines, b=cand_lines, autojunk=False)
    hunks: list[dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        hunks.append({
            "tag": tag,
            "i1": i1,
            "i2": i2,
            "replacement": cand_lines[j1:j2],
        })
    return hunks


def integrate_candidate_proposals(
    *,
    base_content: str,
    candidates: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """ELITE Explore-then-Integrate: merge complementary non-overlapping hunks.

    Each candidate mapping expects ``candidate_id`` (str), ``content`` (str),
    and optional ``score`` (float, higher preferred when resolving overlaps).
    Non-overlapping hunks from distinct candidates are merged cleanly; exact
    identical overlapping hunks are deduplicated; genuinely conflicting
    overlapping hunks prefer the higher-scoring candidate and are reported
    explicitly in ``conflicts``.
    """
    base_lines = str(base_content or "").splitlines(keepends=True)
    normalized = [
        {
            "candidate_id": str(c.get("candidate_id") or f"cand-{idx + 1}"),
            "content": str(c.get("content") or ""),
            "score": float(c.get("score") or 0.0),
        }
        for idx, c in enumerate(candidates)
        if isinstance(c, Mapping) and str(c.get("content") or "")
    ]
    if not normalized:
        return {
            "schema_version": INTEGRATE_SCHEMA,
            "status": "empty",
            "integrated_content": base_content,
            "merged_sources": [],
            "conflicts": [],
            "hunk_count": 0,
        }
    if len(normalized) == 1:
        return {
            "schema_version": INTEGRATE_SCHEMA,
            "status": "single",
            "integrated_content": normalized[0]["content"],
            "merged_sources": [normalized[0]["candidate_id"]],
            "conflicts": [],
            "hunk_count": len(_extract_line_hunks(base_lines, normalized[0]["content"].splitlines(keepends=True))),
        }

    # Sort highest-scoring candidates first so deterministic conflict preference holds.
    ranked = sorted(normalized, key=lambda item: (-item["score"], item["candidate_id"]))
    accepted_hunks: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    merged_sources: list[str] = []

    for cand in ranked:
        cand_lines = cand["content"].splitlines(keepends=True)
        hunks = _extract_line_hunks(base_lines, cand_lines)
        cand_contributed = False
        for hunk in hunks:
            overlapped = None
            for existing in accepted_hunks:
                # Two insertions at the exact same anchor OR overlapping ranges collide.
                same_insert = (
                    hunk["i1"] == hunk["i2"] == existing["i1"] == existing["i2"]
                )
                range_overlap = max(hunk["i1"], existing["i1"]) < min(hunk["i2"], existing["i2"])
                if same_insert or range_overlap:
                    overlapped = existing
                    break
            if overlapped is None:
                accepted_hunks.append({**hunk, "candidate_id": cand["candidate_id"]})
                cand_contributed = True
            elif overlapped["replacement"] == hunk["replacement"] and (
                overlapped["i1"], overlapped["i2"]
            ) == (hunk["i1"], hunk["i2"]):
                cand_contributed = True  # Identical corroborating edit.
            else:
                conflicts.append({
                    "kept_candidate": overlapped["candidate_id"],
                    "dropped_candidate": cand["candidate_id"],
                    "base_line_range": [hunk["i1"], hunk["i2"]],
                })
        if cand_contributed and cand["candidate_id"] not in merged_sources:
            merged_sources.append(cand["candidate_id"])

    accepted_hunks.sort(key=lambda h: (h["i1"], h["i2"]))
    out_lines: list[str] = []
    cursor = 0
    for hunk in accepted_hunks:
        out_lines.extend(base_lines[cursor:hunk["i1"]])
        out_lines.extend(hunk["replacement"])
        cursor = hunk["i2"]
    out_lines.extend(base_lines[cursor:])
    integrated = "".join(out_lines)

    return {
        "schema_version": INTEGRATE_SCHEMA,
        "status": "integrated_with_conflicts" if conflicts else "integrated",
        "integrated_content": integrated,
        "merged_sources": merged_sources,
        "conflicts": conflicts,
        "hunk_count": len(accepted_hunks),
    }


def audit_harness_surface(
    harness_dir: Path,
    *,
    surface_name: str = "codex",
    allow_subagents: bool = True,
) -> dict[str, Any]:
    """Run ``SurfaceSpec`` static compilation & anti-leakage checks on a harness directory."""
    surface = get_surface(surface_name)
    rejected: list[str] = []
    tree = read_surface_tree(surface, Path(harness_dir), rejected=rejected)
    report = validate_surface_tree(
        surface,
        tree,
        allow_subagents=allow_subagents,
        check_grader_leaks=True,
    )
    if rejected:
        report["rejected_off_surface"] = sorted(rejected)
        report["errors"] = list(report["errors"]) + [f"off-surface files found: {', '.join(sorted(rejected)[:6])}"]
        report["passed"] = False
    return report


__all__ = [
    "INTEGRATE_SCHEMA",
    "REGULARIZER_SCHEMA",
    "annealed_edit_budget",
    "audit_candidate_overfitting",
    "audit_harness_surface",
    "integrate_candidate_proposals",
]
