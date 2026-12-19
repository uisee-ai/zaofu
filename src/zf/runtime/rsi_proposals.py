"""Pre-trial 4-question gate, orthogonal INVxDOM checks, conservative attribution & domain library.

Combines high-discipline offline RSI controls from RELAI (``check_candidate.py``)
and Google ``Harness²`` (``core/prompts.py``, ``core/selection.py``, ``core/library.py``):
  1. Pre-trial 4-question gate (``Plan``, ``Challenge``, ``Fires``, ``Detectable``)
     before spending evaluation budget on a candidate;
  2. Orthogonal ``INV`` (tooling/scripts/hooks/procedure) vs ``DOM`` (domain skills/
     reconciliation/contracts) boundary check;
  3. Conservative attribution reflection (``helped``, ``hurt``, ``no_observed_effect``,
     ``confounded`` — defaulting to ``confounded`` whenever multiple components
     changed together without isolation, emitting ``NO_ENTRY`` instead of
     poisoning memory);
  4. Per-domain full-tree harness library with ``retain(prior_task_ids)`` to
     guarantee zero future-task leakage in streaming evaluation.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from zf.runtime.rsi_eval_controls import assert_tree_has_no_grader_verdicts
from zf.runtime.rsi_surface import SurfaceSpec, read_surface_tree, validate_surface_tree

PLAN_GATE_SCHEMA = "rsi-candidate-plan-gate.v1"
REFLECTION_SCHEMA = "rsi-conservative-reflection.v1"
LIBRARY_SCHEMA = "rsi-domain-library.v1"

_REQUIRED_PLAN_FIELDS: tuple[str, ...] = ("Plan", "Challenge", "Fires", "Detectable")


def validate_candidate_plan(plan_text: str) -> dict[str, Any]:
    """Mechanically verify RELAI's 4 pre-trial fields (Plan/Challenge/Fires/Detectable)."""
    text = str(plan_text or "")
    extracted: dict[str, str] = {}
    missing: list[str] = []
    too_short: list[str] = []

    for field in _REQUIRED_PLAN_FIELDS:
        m = re.search(
            rf"(?:^|\n)\s*(?:\*\*|##\s*)?{field}(?:\*\*)?\s*:\s*(.+?)(?=\n\s*(?:\*\*|##\s*)?(?:Plan|Challenge|Fires|Detectable)(?:\*\*)?\s*:|\Z)",
            text,
            re.IGNORECASE | re.DOTALL,
        )
        if not m:
            missing.append(field)
            continue
        val = " ".join(m.group(1).strip().split())
        extracted[field] = val
        if len(val) < 12:
            too_short.append(field)

    passed = not missing and not too_short
    return {
        "schema_version": PLAN_GATE_SCHEMA,
        "passed": passed,
        "missing_fields": missing,
        "too_short_fields": too_short,
        "fields": extracted,
    }


def validate_orthogonal_dimension(
    *,
    dimension: str,
    changed_paths: Sequence[str],
    surface: SurfaceSpec,
) -> dict[str, Any]:
    """Check whether a proposal respects orthogonal ``INV`` vs ``DOM`` boundaries."""
    dim = str(dimension or "").strip().upper()
    if dim not in {"INV", "DOM", "COMPOSE"}:
        return {"passed": False, "dimension": dim, "violations": [f"unknown dimension {dimension!r}"]}
    if dim == "COMPOSE":
        return {"passed": True, "dimension": dim, "violations": []}

    violations: list[str] = []
    for rel in changed_paths:
        norm = str(rel).strip().replace("\\", "/")
        is_script_or_hook = (
            norm.startswith("scripts/")
            or (surface.hooks_file is not None and norm == surface.hooks_file)
            or norm.startswith(surface.subagent_dir + "/")
        )
        is_domain_skill = norm.startswith(surface.skill_dir + "/") and norm.endswith("SKILL.md")
        if dim == "DOM" and is_script_or_hook:
            violations.append(f"DOM proposal must not edit invariant machinery ({norm})")
        if dim == "INV" and is_domain_skill and "domain" in norm.lower():
            violations.append(f"INV proposal should not author domain-specific skill ({norm})")

    return {
        "passed": not violations,
        "dimension": dim,
        "violations": violations,
    }


def reflect_trial_attribution(
    *,
    base_tree: Mapping[str, str],
    candidate_tree: Mapping[str, str],
    verdict: Mapping[str, Any],
    cue: str = "",
    lesson: str = "",
    min_paired_tasks_for_lesson: int = 3,
    ablation_isolated: bool = False,
    always_on_paths: Sequence[str] = ("AGENTS.md", "CLAUDE.md"),
) -> dict[str, Any]:
    """Produce a conservative per-component attribution record and optional transferable lesson.

    Discipline (adapted from Google ``Harness²`` ``prompts.experience``):
    - Defaults to ``confounded`` whenever multiple editable components changed
      simultaneously (no single-component isolation) or paired task evidence is
      below ``min_paired_tasks_for_lesson``.
    - When ``ablation_isolated=True`` (explicit single-lever ablation experiment),
      a single non-always-on component paired ONLY with its required always-on
      trigger file (e.g. ``AGENTS.md`` + one skill OR ``AGENTS.md`` + one script)
      is treated as one atomic isolated lever; changing 2+ non-always-on
      components remains strictly ``confounded`` even with ``ablation_isolated=True``.
    - Emits ``status = "NO_ENTRY"`` whenever no non-confounded causal evidence
      supports a durable memory entry — preventing library poisoning.
    """
    changed_files = sorted(
        k for k in (set(base_tree) | set(candidate_tree))
        if base_tree.get(k) != candidate_tree.get(k)
    )
    tier = str(verdict.get("verdict_tier") or "too_close")
    n_tasks = int(verdict.get("paired_task_count") or 0)
    p_better = float((verdict.get("posterior") or {}).get("p_candidate_better") or 0.5)
    cand_layers = verdict.get("candidate_layers") or {}
    fire_rate = cand_layers.get("trigger_fire_rate")

    always_on_set = set(always_on_paths)
    non_always_on_changed = [p for p in changed_files if p not in always_on_set]
    atomic_single_lever = (
        ablation_isolated
        and len(non_always_on_changed) == 1
        and len(changed_files) <= 2
    )
    multi_component = (len(changed_files) > 1) and not atomic_single_lever
    edit_rows: list[dict[str, Any]] = []
    for path in changed_files:
        if fire_rate is not None and float(fire_rate) == 0.0:
            row_verdict = "no_observed_effect"
            note = "mechanism trigger_fire_rate == 0.0 across valid trials"
        elif multi_component or n_tasks < min_paired_tasks_for_lesson:
            row_verdict = "confounded"
            note = (
                "multiple components changed together without ablation"
                if multi_component
                else f"paired_task_count={n_tasks} < {min_paired_tasks_for_lesson}"
            )
        elif tier in {"clear_win", "leaning_win", "cheaper_within_margin"}:
            row_verdict = "helped"
            note = f"isolated component edit supported by verdict={tier} (P={p_better:.4f}, n_tasks={n_tasks})"
        elif tier in {"clear_loss", "leaning_loss"}:
            row_verdict = "hurt"
            note = f"isolated component regression observed (verdict={tier}, P={p_better:.4f})"
        else:
            row_verdict = "no_observed_effect"
            note = f"verdict={tier} (P={p_better:.4f})"
        edit_rows.append({
            "component": path,
            "verdict": row_verdict,
            "observed": note,
        })

    non_confounded_positive = [r for r in edit_rows if r["verdict"] == "helped"]
    if non_confounded_positive and cue.strip() and lesson.strip():
        confidence = "high" if tier == "clear_win" and n_tasks >= 6 else "medium"
        experience = {
            "status": "RECORDED",
            "cue": cue.strip(),
            "lesson": lesson.strip(),
            "evidence": "; ".join(f"{r['component']}:{r['observed']}" for r in non_confounded_positive),
            "confidence": confidence,
        }
        assert_tree_has_no_grader_verdicts({"EXPERIENCE.md": json.dumps(experience)})
    else:
        experience = {
            "status": "NO_ENTRY",
            "reason": (
                "all_edits_confounded_or_unisolated"
                if multi_component and tier in {"clear_win", "leaning_win", "cheaper_within_margin"}
                else "insufficient_isolated_causal_contrast"
            ),
        }

    return {
        "schema_version": REFLECTION_SCHEMA,
        "changed_components": changed_files,
        "verdict_tier": tier,
        "paired_task_count": n_tasks,
        "edits": edit_rows,
        "experience": experience,
    }


class DomainHarnessLibrary:
    """Per-domain full-tree library storing adopted harnesses with ``retain()`` anti-leakage."""

    def __init__(self, root: Path, domain: str, surface: SurfaceSpec) -> None:
        self.root = Path(root)
        self.domain = re.sub(r"\s*[/\\]\s*", "__", str(domain or "generic")).strip() or "generic"
        self.surface = surface

    @property
    def dir(self) -> Path:
        return self.root / self.domain

    def entries(self) -> list[str]:
        hroot = self.dir / "harnesses"
        return sorted(p.name for p in hroot.iterdir() if p.is_dir()) if hroot.is_dir() else []

    def add(
        self,
        entry_id: str,
        tree: Mapping[str, str],
        *,
        experience: Mapping[str, Any],
    ) -> Path | None:
        """Persist full validated harness tree + EXPERIENCE.md (refuses NO_ENTRY or grader leaks)."""
        if str(experience.get("status") or "") != "RECORDED":
            return None
        val = validate_surface_tree(self.surface, tree, check_grader_leaks=True)
        if not val["passed"]:
            raise ValueError("refused invalid harness tree for library: " + "; ".join(val["errors"]))
        assert_tree_has_no_grader_verdicts({"EXPERIENCE.md": json.dumps(dict(experience))})

        safe_id = entry_id.replace("/", "__")
        ed = self.dir / "harnesses" / safe_id
        shutil.rmtree(ed, ignore_errors=True)
        hdir = ed / "harness"
        for rel, body in sorted(tree.items()):
            target = hdir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(body), encoding="utf-8")

        exp_md = (
            f"# {entry_id}\n\n"
            f"- **cue**: {experience['cue']}\n"
            f"- **lesson**: {experience['lesson']}\n"
            f"- **evidence**: {experience['evidence']}\n"
            f"- **confidence**: {experience.get('confidence', 'medium')}\n"
        )
        (ed / "EXPERIENCE.md").write_text(exp_md, encoding="utf-8")
        self.rebuild_index()
        return ed

    def retain(self, allowed_entry_ids: Sequence[str]) -> None:
        """Keep only entries preceding the current stream position (prevents future leakage)."""
        keep = {str(eid).replace("/", "__") for eid in allowed_entry_ids}
        removed = False
        for name in self.entries():
            if name not in keep:
                shutil.rmtree(self.dir / "harnesses" / name, ignore_errors=True)
                removed = True
        if removed:
            self.rebuild_index()

    def rebuild_index(self) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        lines = [f"# Domain Harness Library — {self.domain}", ""]
        for name in self.entries():
            ed = self.dir / "harnesses" / name
            tree = read_surface_tree(self.surface, ed / "harness")
            lines.append(f"## `{name}`")
            lines.append(f"- files: {', '.join(sorted(tree.keys()))}")
            exp = ed / "EXPERIENCE.md"
            if exp.is_file():
                for ln in exp.read_text(encoding="utf-8").splitlines():
                    if ln.startswith("- **cue**:"):
                        lines.append(ln)
            lines.append("")
        idx = self.dir / "INDEX.md"
        idx.write_text("\n".join(lines), encoding="utf-8")
        return idx


__all__ = [
    "DomainHarnessLibrary",
    "LIBRARY_SCHEMA",
    "PLAN_GATE_SCHEMA",
    "REFLECTION_SCHEMA",
    "reflect_trial_attribution",
    "validate_candidate_plan",
    "validate_orthogonal_dimension",
]
