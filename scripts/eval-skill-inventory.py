#!/usr/bin/env python3
"""NVIDIA/SkillEvaluator-inspired Tier 1/2/3 evaluator for ZaoFu skills."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
import tempfile

import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from zf.core.config.loader import load_config  # noqa: E402
from zf.core.skills.materialize import materialize_role_skills  # noqa: E402
from zf.core.skills.provenance import read_skill_metadata  # noqa: E402


TOKEN_RE = re.compile(r"[a-z0-9]{3,}")


def _catalog_dirs() -> dict[str, Path]:
    out: dict[str, Path] = {}
    for folder in ("skills", "yoke"):
        base = ROOT / folder
        if not base.is_dir():
            continue
        for md in sorted(base.glob("*/SKILL.md")):
            out[md.parent.name] = md.parent
    return out


def _tokens(text: str) -> set[str]:
    stop = {"the", "and", "for", "with", "that", "this", "from", "into", "when", "use", "only", "not", "must"}
    return {t for t in TOKEN_RE.findall(text.lower()) if t not in stop}


def tier1_hygiene(catalog: dict[str, Path], *, max_lines: int = 150) -> dict:
    issues: list[dict] = []
    oversized: list[dict] = []
    all_names = set(catalog)
    for name, directory in sorted(catalog.items()):
        md = directory / "SKILL.md"
        text = md.read_text(encoding="utf-8")
        lines = len(text.splitlines())
        meta = read_skill_metadata(md, expected_name=name)
        if meta.warnings:
            issues.append({"skill": name, "warnings": list(meta.warnings)})
        dangling = [dep for dep in meta.dependencies if dep not in all_names]
        if dangling:
            issues.append({"skill": name, "dangling_dependencies": dangling})
        if lines > max_lines:
            oversized.append({"skill": name, "lines": lines, "bytes": len(text.encode("utf-8"))})
    return {
        "total_skills": len(catalog),
        "hygiene_issues": issues,
        "oversized_count": len(oversized),
        "oversized": sorted(oversized, key=lambda r: -r["lines"]),
    }


def tier2_overlap(catalog: dict[str, Path], *, threshold: float = 0.35) -> list[dict]:
    token_sets: dict[str, set[str]] = {}
    for name, directory in sorted(catalog.items()):
        md = directory / "SKILL.md"
        meta = read_skill_metadata(md, expected_name=name)
        token_sets[name] = _tokens(meta.description + " " + " ".join(meta.tags))
    pairs: list[dict] = []
    names = sorted(token_sets)
    for idx, left in enumerate(names):
        a = token_sets[left]
        if not a:
            continue
        for right in names[idx + 1 :]:
            b = token_sets[right]
            if not b:
                continue
            jaccard = len(a & b) / len(a | b)
            if jaccard >= threshold:
                pairs.append({"left": left, "right": right, "jaccard": round(jaccard, 3)})
    return sorted(pairs, key=lambda r: -r["jaccard"])


def tier3_workflow_footprint(config_path: Path) -> dict:
    cfg = load_config(config_path)
    distinct: set[str] = set()
    distinct_required: set[str] = set()
    total_slots = 0
    total_required_bytes = 0
    total_ondemand_bytes = 0
    roles_summary: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="zf-skill-eval-") as tmp:
        state_dir = Path(tmp) / "state"
        state_dir.mkdir(parents=True)
        for role in cfg.roles:
            pack = materialize_role_skills(config=cfg, project_root=ROOT, state_dir=state_dir, role=role)
            req_bytes = 0
            opt_bytes = 0
            req_names: list[str] = []
            opt_names: list[str] = []
            for entry in pack.skills:
                distinct.add(entry.name)
                md = Path(entry.source) if entry.source else None
                size = md.stat().st_size if md and md.is_file() else 0
                if entry.auto_inject:
                    distinct_required.add(entry.name)
                    req_names.append(entry.name)
                    req_bytes += size
                else:
                    opt_names.append(entry.name)
                    opt_bytes += size
            total_slots += len(pack.skills)
            total_required_bytes += req_bytes
            total_ondemand_bytes += opt_bytes
            roles_summary.append({
                "role": role.instance_id,
                "total": len(pack.skills),
                "required": len(req_names),
                "required_bytes": req_bytes,
                "ondemand_bytes": opt_bytes,
            })
    return {
        "config": str(config_path.relative_to(ROOT)),
        "roles": len(cfg.roles),
        "distinct_skills": len(distinct),
        "distinct_required": len(distinct_required),
        "total_role_skill_slots": total_slots,
        "total_required_bytes": total_required_bytes,
        "total_ondemand_bytes": total_ondemand_bytes,
        "roles_summary": roles_summary,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="zf-prd-v5.yaml", help="Controller config relative to repo root.")
    parser.add_argument("--max-lines", type=int, default=150)
    parser.add_argument("--overlap-threshold", type=float, default=0.35)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    catalog = _catalog_dirs()
    report = {
        "tier1_hygiene": tier1_hygiene(catalog, max_lines=args.max_lines),
        "tier2_overlap": tier2_overlap(catalog, threshold=args.overlap_threshold),
        "tier3_footprint": tier3_workflow_footprint(ROOT / args.config),
    }
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        t1 = report["tier1_hygiene"]
        t3 = report["tier3_footprint"]
        print(f"[Tier 1] total_skills={t1['total_skills']} issues={len(t1['hygiene_issues'])} oversized(>{args.max_lines}L)={t1['oversized_count']}")
        for row in t1["oversized"]:
            print(f"  oversized: {row['skill']} ({row['lines']}L, {row['bytes']}B)")
        print(f"[Tier 2] semantic overlap pairs (>={args.overlap_threshold}): {len(report['tier2_overlap'])}")
        for row in report["tier2_overlap"][:10]:
            print(f"  overlap {row['jaccard']:.3f}: {row['left']} <-> {row['right']}")
        print(
            f"[Tier 3] {t3['config']}: roles={t3['roles']} distinct={t3['distinct_skills']} "
            f"required={t3['distinct_required']} slots={t3['total_role_skill_slots']} "
            f"req_bytes={t3['total_required_bytes']} ondemand_bytes={t3['total_ondemand_bytes']}"
        )
    return 1 if report["tier1_hygiene"]["hygiene_issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
