#!/usr/bin/env python3
"""NVIDIA/SkillEvaluator-inspired Tier 1/2/3/4 evaluator for ZaoFu skills."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from zf.core.config.loader import load_config  # noqa: E402
from zf.core.skills.materialize import materialize_role_skills  # noqa: E402
from zf.core.skills.provenance import read_skill_metadata  # noqa: E402


TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
SKILL_MD_PATH_RE = re.compile(
    r"(?:^|[\s'\"(=/:])(?:\.?agents/skills|\.claude/skills|\.codex/skills|codex-home/skills|runtime-skills|skills|yoke)/([a-z0-9][a-z0-9_-]*)/SKILL\.md\b"
)
SKILL_REF_PATH_RE = re.compile(
    r"(?:^|[\s'\"(=/:])(?:\.?agents/skills|\.claude/skills|\.codex/skills|codex-home/skills|runtime-skills|skills|yoke)/([a-z0-9][a-z0-9_-]*)/references/([A-Za-z0-9._-]+)"
)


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


# Local and cross-package resources in prose, code spans or Markdown links.
RESOURCE = re.compile(
    r"(?<![\w.-])(?:(?P<owner>[a-z0-9][a-z0-9_-]*)/)?(?P<path>(?:references|assets|scripts)/"
    r"[\w./-]+\.(?:md|json|yaml|yml|py|sh|txt|js))\b"
)
RETIRED = re.compile(r"(?<![\w-])(?:grill|verify-review|zf-plan-task-map-contract|zf-project-adapter-matrix-enrichment)(?![\w-])")
INTERNAL = {"zaofu-bug-fix-cycle", "zf-self-repair", "zf-harness-design-impl-game-review"}


def resource_issues(name: str, packages: dict[str, Path]) -> list[dict]:
    """Use installed package roots when checking delivery, never a checkout fallback."""
    folder = packages[name]
    problems = []
    for page in sorted(folder.rglob("*.md")):
        body = page.read_text(encoding="utf-8")
        missing = set()
        for match in RESOURCE.finditer(body):
            owner, path = match.groups()
            if path.startswith("scripts/") and not owner and (ROOT / path).is_file():
                # Repository commands are not bundled resources.
                continue
            target = packages.get(owner or name)
            if not target or not (target / path).resolve().is_relative_to(target.resolve()) or not (target / path).is_file():
                missing.add(match[0])
        retired = sorted(set(RETIRED.findall(body)) - packages.keys())
        if missing or retired:
            problems.append(dict(skill=name, page=str(page.relative_to(folder)),
                                 missing_resources=sorted(missing), retired_names=retired))
    return problems


def delivery_scope(footprint: dict, catalog: dict[str, Path]) -> dict:
    """Audit stock configurations and templates. Never filter user-defined runtime roles."""
    from zf.core.skills.publication import MIRRORED_GROUPS, read_publication
    from zf.core.config.schema import ProjectConfig, ZfConfig
    from zf.runtime.channel_skill_materialization import _materialize_channel_skill_refs
    from zf.runtime.channel_templates import CHANNEL_TEMPLATES, materialize_channel_template

    publication = read_publication(ROOT) or {}
    development = {n for n, group in publication.items() if group in MIRRORED_GROUPS}
    bindings = {row["role"]: row for row in footprint["roles_summary"]}
    issues = []

    def check(surface: str, names: list[str]) -> None:
        seen = set()
        pending = list(names)
        while pending:
            name = pending.pop()
            if name in seen:
                continue
            seen.add(name)
            if name not in catalog:
                issues.append({"surface": surface, "unknown": name})
                continue
            if name in development or name in INTERNAL:
                issues.append({"surface": surface, "internal": name})
            pending.extend(read_skill_metadata(catalog[name] / "SKILL.md", expected_name=name).dependencies)

    if footprint["config"] in {"zf.yaml", "zf-prd-v5.yaml"}:
        for role, row in bindings.items():
            check(role, row["required_names"] + row["on_demand_names"])
        for role, target in (("risk_critic", "zf-project-suggest"), ("plan-critic", "zf-yoke-critic-role-context")):
            binding = bindings.get(role)
            if not binding or binding["required_names"] != [target] or binding["on_demand_names"]:
                issues.append({"surface": role, "expected": target,
                               "required": binding["required_names"] if binding else [],
                               "on_demand": binding["on_demand_names"] if binding else []})
    channels = {}
    with tempfile.TemporaryDirectory(prefix="zf-channel-eval-") as tmp:
        outside = Path(tmp) / "target"
        outside.mkdir()
        config = ZfConfig(project=ProjectConfig(name="external"))
        for key in CHANNEL_TEMPLATES:
            template, error = materialize_channel_template(key, overrides={"backend": "fake"})
            if error:
                raise ValueError(error)
            for member in template["members"]:
                label = key + "/" + member["channel_role"]
                missing, refs = _materialize_channel_skill_refs(
                    member["skill_refs"], project_root=outside, state_dir=Path(tmp) / "state", config=config,
                )
                paths = {r["logical_ref"].split("/")[1]: Path(r["resolved_path"]).parent for r in refs}
                if missing:
                    issues.append({"surface": label, "unresolved": missing})
                channels[label] = list(paths)
                check(label, list(paths))
                for name in paths:
                    issues.extend(dict(issue, surface=label) for issue in resource_issues(name, paths))
    return {"developer": sorted(development), "channel_bindings": channels, "issues": issues}


def tier1_hygiene(catalog: dict[str, Path], *, max_lines: int = 150) -> dict:
    issues: list[dict] = []
    oversized: list[dict] = []
    all_names = set(catalog)
    for name, directory in sorted(catalog.items()):
        md = directory / "SKILL.md"
        text = md.read_text(encoding="utf-8")
        lines = len(text.splitlines())
        meta = read_skill_metadata(md, expected_name=name)
        issues.extend(resource_issues(name, catalog))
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
    issues = []
    with tempfile.TemporaryDirectory(prefix="zf-skill-eval-") as tmp:
        state_dir = Path(tmp) / "state"
        state_dir.mkdir(parents=True)
        for role in cfg.roles:
            pack = materialize_role_skills(config=cfg, project_root=ROOT, state_dir=state_dir, role=role)
            req_bytes = 0
            opt_bytes = 0
            req_names: list[str] = []
            opt_names: list[str] = []
            paths = pack.materialized_paths_under(ROOT) if pack else {}
            entries = pack.skills if pack else ()
            for entry in entries:
                path = paths.get(entry.name)
                if entry.status != "resolved" or path is None or not (path / "SKILL.md").is_file():
                    issues.append({"role": role.instance_id, "unresolved": entry.name})
                else:
                    issues.extend(dict(issue, role=role.instance_id) for issue in resource_issues(entry.name, paths))
                distinct.add(entry.name)
                md = path / "SKILL.md" if path else None
                size = md.stat().st_size if md and md.is_file() else 0
                if entry.auto_inject:
                    distinct_required.add(entry.name)
                    req_names.append(entry.name)
                    req_bytes += size
                else:
                    opt_names.append(entry.name)
                    opt_bytes += size
            total_slots += len(entries)
            total_required_bytes += req_bytes
            total_ondemand_bytes += opt_bytes
            roles_summary.append({
                "role": role.instance_id,
                "total": len(entries),
                "required_names": req_names,
                "on_demand_names": opt_names,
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
        "issues": issues,
    }


def _extract_tool_texts(record: dict) -> list[str]:
    texts: list[str] = []
    payload = record.get("payload")
    if isinstance(payload, dict):
        tool_input = payload.get("tool_input")
        if isinstance(tool_input, dict):
            for key in ("command", "cmd", "file_path", "path"):
                val = tool_input.get(key)
                if isinstance(val, str) and val:
                    texts.append(val)
        elif isinstance(tool_input, str) and tool_input:
            texts.append(tool_input)
        for key in ("command", "arguments", "input"):
            val = payload.get(key)
            if isinstance(val, str) and val:
                texts.append(val)
    item = record.get("item")
    if isinstance(item, dict):
        for key in ("command", "arguments", "input"):
            val = item.get(key)
            if isinstance(val, str) and val:
                texts.append(val)
    for key in ("arguments", "command"):
        val = record.get(key)
        if isinstance(val, str) and val:
            texts.append(val)
    return texts


def _extract_materialized_names(raw: object) -> list[str]:
    names: list[str] = []
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, str) and entry:
                names.append(entry)
            elif isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"]:
                names.append(entry["name"])
    return names


def tier4_live_read_telemetry(
    state_dirs: list[Path],
    *,
    catalog: dict[str, Path] | None = None,
) -> dict:
    """Retain legacy path counters separately from read-only, dispatch-bound observations."""
    from zf.runtime.skill_evaluation_projection import project_skill_decisions

    state_dirs = list(dict.fromkeys(path.resolve() for path in state_dirs))
    observations = []
    for index, path in enumerate(state_dirs):
        for row in project_skill_decisions(path):
            # Do not export dispatch IDs or infer usage from a tool argument.
            observations.append({"state_index": index, **{k: v for k, v in row.items() if k != "evidence"}})
    catalog = catalog if catalog is not None else _catalog_dirs()
    materialized_roles: dict[str, set[str]] = defaultdict(set)
    materialized_count: dict[str, int] = defaultdict(int)
    skill_reads: dict[str, int] = defaultdict(int)
    reference_reads: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    events_scanned = 0
    manifests_scanned = 0
    rollout_files_scanned = 0

    for state_dir in state_dirs:
        if not state_dir.is_dir():
            continue
        seen_manifest_pairs: set[tuple[str, str]] = set()
        for manifest_path in sorted(state_dir.glob("workdirs/*/runtime/skills-manifest.json")):
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            manifests_scanned += 1
            role = manifest_path.parents[1].name
            for name in _extract_materialized_names(manifest.get("skills")):
                key = (role, name)
                if key not in seen_manifest_pairs:
                    seen_manifest_pairs.add(key)
                    materialized_roles[name].add(role)
                    materialized_count[name] += 1

        events_path = state_dir / "events.jsonl"
        if events_path.is_file():
            with events_path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    events_scanned += 1
                    ev_type = str(rec.get("type") or "")
                    payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
                    if ev_type == "skills.materialized":
                        role = str(payload.get("role") or payload.get("role_instance") or rec.get("actor") or "unknown")
                        names = (
                            _extract_materialized_names(payload.get("skills"))
                            or _extract_materialized_names(payload.get("skill_names"))
                            or _extract_materialized_names(payload.get("materialized"))
                        )
                        for name in names:
                            key = (role, name)
                            if key not in seen_manifest_pairs:
                                seen_manifest_pairs.add(key)
                                materialized_roles[name].add(role)
                                materialized_count[name] += 1
                    elif "hook" in ev_type or ev_type in {"tool.result", "tool.called"}:
                        for text in _extract_tool_texts(rec):
                            for match in SKILL_MD_PATH_RE.findall(text):
                                skill_reads[match] += 1
                            for sk, ref_name in SKILL_REF_PATH_RE.findall(text):
                                reference_reads[sk][ref_name] += 1

        rollout_paths: list[Path] = []
        workdirs_root = state_dir / "workdirs"
        if workdirs_root.is_dir():
            rollout_paths.extend(sorted(workdirs_root.glob("*/codex-home/sessions/**/*.jsonl")))
            rollout_paths.extend(sorted(workdirs_root.glob("*/trace.jsonl")))
        for rollout_path in rollout_paths:
            if not rollout_path.is_file():
                continue
            rollout_files_scanned += 1
            with rollout_path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    rec_type = str(rec.get("type") or "")
                    payload_type = str((rec.get("payload") or {}).get("type") or "") if isinstance(rec.get("payload"), dict) else ""
                    if rec_type in {"response_item", "item.completed"} or payload_type in {"function_call", "custom_tool_call"}:
                        for text in _extract_tool_texts(rec):
                            for match in SKILL_MD_PATH_RE.findall(text):
                                skill_reads[match] += 1
                            for sk, ref_name in SKILL_REF_PATH_RE.findall(text):
                                reference_reads[sk][ref_name] += 1

    all_seen_skills = sorted(set(materialized_count) | set(skill_reads) | set(reference_reads))
    per_skill: dict[str, dict] = {}
    unused_materialized_skills: list[str] = []
    unused_references: list[str] = []

    for skill in all_seen_skills:
        mat_n = materialized_count.get(skill, 0)
        reads_n = skill_reads.get(skill, 0)
        ref_map = dict(sorted(reference_reads.get(skill, {}).items()))
        known_refs: list[str] = []
        if skill in catalog:
            ref_dir = catalog[skill] / "references"
            if ref_dir.is_dir():
                known_refs = sorted(p.name for p in ref_dir.iterdir() if p.is_file())
        unopened_refs = [r for r in known_refs if ref_map.get(r, 0) == 0]
        if mat_n > 0 and reads_n == 0 and not ref_map:
            unused_materialized_skills.append(skill)
        if mat_n > 0:
            for r in unopened_refs:
                unused_references.append(f"{skill}/references/{r}")
        read_rate = round(min(1.0, reads_n / mat_n), 3) if mat_n > 0 else None
        per_skill[skill] = {
            "materialized_roles": sorted(materialized_roles.get(skill, set())),
            "materialized_count": mat_n,
            "skill_reads": reads_n,
            "read_rate": read_rate,
            "reference_reads": ref_map,
            "unused_references": unopened_refs,
        }

    return {
        "state_dirs": [str(p) for p in state_dirs],
        "dispatch_observations": {
            "status": "available" if observations else "unknown",
            "basis": "latest projected dispatch cards, observed_reads counts header evidence only",
            "groups": observations,
        },
        "legacy_counter_basis": (
            "skill_reads, read_rate, reference_reads and unused lists are tool path mentions or absence "
            "of mentions. They cannot prove a read, application, disuse or outcome."
        ),
        "sources_scanned": {
            "events": events_scanned,
            "manifests": manifests_scanned,
            "rollout_files": rollout_files_scanned,
        },
        "per_skill": per_skill,
        "unused_materialized_skills": sorted(unused_materialized_skills),
        "unused_references": sorted(unused_references),
    }


def lifecycle_evidence(catalog: dict[str, Path], footprint: dict, groups: list[dict]) -> dict:
    """Join dispatch groups by exact body digest. Never infer a removal decision from silence."""
    from zf.core.security.hash import sha256_file
    from zf.core.skills.publication import read_publication

    publication = read_publication(ROOT) or {}
    roles = footprint["roles_summary"]
    rows = {}
    for name, folder in catalog.items():
        source = folder / "SKILL.md"
        digest = sha256_file(source)
        matching = [i for i, row in enumerate(groups) if row["name"] == name and row.get("digest") == digest]
        required = [r["role"] for r in roles if name in r["required_names"]]
        rows[name] = {
            "publication": publication.get(name, "independent" if folder.parent.name == "yoke" else "undeclared"),
            "entry_sha256": digest,
            "entry_bytes": source.stat().st_size,
            "required_roles": required,
            "on_demand_roles": [r["role"] for r in roles if name in r["on_demand_names"]],
            "required_slot_bytes": source.stat().st_size * len(required),
            "matching_groups": matching,
            "unmatched_groups": [i for i, row in enumerate(groups) if row["name"] == name and i not in matching],
            "read_evidence": ("unknown" if not matching else
                              "observed_header" if any(groups[i]["observed_reads"] for i in matching)
                              else "no_header_observed"),
        }
    return {
        "basis": "Roles belong to this config. Group indices reference tier4 dispatch observations across "
                 "the supplied states. Matching SKILL.md alone does not bind attachments, scope or quality.",
        "entries": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="zf-prd-v5.yaml", help="Controller config relative to repo root.")
    parser.add_argument("--max-lines", type=int, default=150)
    parser.add_argument("--overlap-threshold", type=float, default=0.35)
    parser.add_argument(
        "--state-dir",
        action="append",
        default=[],
        help="Runtime state dir(s) to scan for Tier 4 live SKILL.md and references/ read telemetry.",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    catalog = _catalog_dirs()
    report: dict = {
        "tier1_hygiene": tier1_hygiene(catalog, max_lines=args.max_lines),
        "tier2_overlap": tier2_overlap(catalog, threshold=args.overlap_threshold),
        "tier3_footprint": tier3_workflow_footprint(ROOT / args.config),
    }
    report["delivery_scope"] = delivery_scope(report["tier3_footprint"], catalog)
    issues = (report["tier1_hygiene"]["hygiene_issues"] + report["tier3_footprint"]["issues"]
              + report["delivery_scope"]["issues"])
    if args.state_dir:
        report["tier4_live_reads"] = tier4_live_read_telemetry(
            [Path(p) for p in args.state_dir],
            catalog=catalog,
        )

    groups = report.get("tier4_live_reads", {}).get("dispatch_observations", {}).get("groups", [])
    report["lifecycle"] = lifecycle_evidence(catalog, report["tier3_footprint"], groups)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        t1 = report["tier1_hygiene"]
        t3 = report["tier3_footprint"]
        print(f"[Tier 1] total_skills={t1['total_skills']} issues={len(t1['hygiene_issues'])} oversized(>{args.max_lines}L)={t1['oversized_count']}")
        for issue in issues:
            print("  issue", issue)
        for row in t1["oversized"]:
            print(f"  oversized: {row['skill']} ({row['lines']}L, {row['bytes']}B)")
        print(f"[Tier 2] lexical overlap pairs (>={args.overlap_threshold}): {len(report['tier2_overlap'])}")
        for row in report["tier2_overlap"][:10]:
            print(f"  overlap {row['jaccard']:.3f}: {row['left']} <-> {row['right']}")
        print(
            f"[Tier 3] {t3['config']}: roles={t3['roles']} distinct={t3['distinct_skills']} "
            f"required={t3['distinct_required']} slots={t3['total_role_skill_slots']} "
            f"req_bytes={t3['total_required_bytes']} ondemand_bytes={t3['total_ondemand_bytes']}"
        )
        if "tier4_live_reads" in report:
            t4 = report["tier4_live_reads"]
            scanned = t4["sources_scanned"]
            print(
                f"[Tier 4] state_dirs={len(t4['state_dirs'])} events={scanned['events']} "
                f"manifests={scanned['manifests']} rollouts={scanned['rollout_files']} "
                f"dispatch_evidence={t4['dispatch_observations']['status']} "
                f"without_path_mentions={len(t4['unused_materialized_skills'])} "
                f"refs_without_path_mentions={len(t4['unused_references'])}"
            )
            for row in t4["dispatch_observations"]["groups"]:
                print(f"  skill={row['name']} role={row['role']} dispatches={row['dispatches']} "
                      f"observed_headers={row['observed_reads']} reviewed={row['reviewed_dispatches']} "
                      f"confirmed_false_releases={row['confirmed_false_releases']}")
            for sk, stats in t4["per_skill"].items():
                print(
                    f"  skill={sk} mat={stats['materialized_count']} path_mentions={stats['skill_reads']} "
                    f"ref_mentions={sum(stats['reference_reads'].values())} refs_without_mentions={len(stats['unused_references'])}"
                )
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
