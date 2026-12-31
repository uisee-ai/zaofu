"""Data-driven ``SurfaceSpec`` multi-component harness compiler & static pre-check.

Adapted from Google ``Harness²`` (``core/tree.py`` + ``substrate/codex.py``) for
ZaoFu's Offline RSI slow loop. Enforces the 5-tier component cost hierarchy
(``Skill -> Script -> Subagent -> Hook -> Always-on``) before any trial budget
is spent:
  1. Always-on character hard cap (8,000 chars for Codex ``AGENTS.md`` to avoid
     silent 32 KB truncation and output-budget starvation) and non-empty check;
  2. Skill frontmatter validation (``description:`` required, ``name:`` matches
     directory) + mandatory verbatim trigger line in always-on text (prevents
     untriggered dead skills);
  3. Deterministic Python helper ``compile()`` check + script-reference integrity
     (every script invoked by a skill or always-on text must ship with the tree);
  4. Lifecycle ``hooks.json`` schema & event-name validation;
  5. Grader-verdict leak scan (``assert_tree_has_no_grader_verdicts``);
  6. Pairwise line-Jaccard ``candidate_tree_diversity`` collapse detector.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from zf.runtime.rsi_eval_controls import (
    EvalLeakageError,
    assert_tree_has_no_grader_verdicts,
)

SURFACE_SCHEMA = "rsi-surface-validation.v1"

_NAME_RE = r"[a-z0-9][a-z0-9_\-]*"

COMPONENT_COST_ORDER: tuple[str, ...] = (
    "skill",
    "script",
    "subagent",
    "hook",
    "always_on",
)


@dataclass(frozen=True)
class SurfaceSpec:
    """Editable harness surface contract for one coding-agent substrate."""

    name: str
    always_on: tuple[str, ...]
    always_on_max: int
    always_on_cap_reason: str
    skill_dir: str
    skill_name_rule: str  # "must_match" | "overrides_dir"
    autotrigger_file: str
    trigger_line_template: str
    subagent_dir: str
    hooks_file: str | None
    hook_events: frozenset[str] = frozenset()
    reject_empty_always_on: bool = True


CODEX_SURFACE = SurfaceSpec(
    name="codex",
    always_on=("AGENTS.md",),
    always_on_max=8_000,
    always_on_cap_reason=(
        "AGENTS.md is injected whole into every turn and Codex truncates silently at 32,768 bytes"
    ),
    skill_dir=".agents/skills",
    skill_name_rule="overrides_dir",
    autotrigger_file="AGENTS.md",
    trigger_line_template="- When {desc}, read `.agents/skills/{name}/SKILL.md` and follow it.",
    subagent_dir="sub_agents",
    hooks_file=".codex/hooks.json",
    hook_events=frozenset({
        "PreToolUse",
        "PostToolUse",
        "PermissionRequest",
        "PreCompact",
        "PostCompact",
        "SessionStart",
        "SubagentStart",
        "SubagentStop",
        "UserPromptSubmit",
        "Stop",
    }),
    reject_empty_always_on=True,
)

CLAUDE_SURFACE = SurfaceSpec(
    name="claude",
    always_on=("CLAUDE.md",),
    always_on_max=8_000,
    always_on_cap_reason=(
        "CLAUDE.md is always-on; keep heavy procedures in on-demand skills (<5,000 tokens per SKILL.md)"
    ),
    skill_dir=".claude/skills",
    skill_name_rule="must_match",
    autotrigger_file="CLAUDE.md",
    trigger_line_template="- When {desc}, load the `{name}` skill (`.claude/skills/{name}/SKILL.md`).",
    subagent_dir=".claude/agents",
    hooks_file=".claude/settings.json",
    hook_events=frozenset({
        "PreToolUse",
        "PostToolUse",
        "PreCompact",
        "SessionStart",
        "Stop",
        "StopFailure",
        "UserPromptSubmit",
    }),
    reject_empty_always_on=True,
)

SURFACES: dict[str, SurfaceSpec] = {
    "codex": CODEX_SURFACE,
    "claude": CLAUDE_SURFACE,
}


def get_surface(name: str) -> SurfaceSpec:
    key = str(name or "codex").strip().lower()
    if key not in SURFACES:
        raise ValueError(f"unknown harness surface {name!r}; expected one of {sorted(SURFACES)}")
    return SURFACES[key]


def _patterns(surface: SurfaceSpec) -> dict[str, re.Pattern[str]]:
    sd = re.escape(surface.skill_dir)
    sub = re.escape(surface.subagent_dir)
    return {
        "skill": re.compile(rf"^{sd}/({_NAME_RE})/SKILL\.md$"),
        "skill_script": re.compile(rf"^{sd}/{_NAME_RE}/scripts/[A-Za-z0-9_.\-]+$"),
        "subagent": re.compile(rf"^{sub}/({_NAME_RE})/(?:AGENT\.md|{_NAME_RE}\.md)$"),
        "script": re.compile(r"^scripts/[a-z0-9_][a-z0-9_]*\.py$"),
        "script_ref": re.compile(rf"(?:python3?\s+)((?:{sd}/[\w\-]+/)?scripts/[\w.\-]+\.py)"),
    }


def normalize_rel(rel: str) -> str:
    cleaned = str(rel).strip().replace("\\", "/")
    if cleaned.startswith("/") or ".." in cleaned.split("/"):
        raise ValueError(f"path escapes harness root: {rel!r}")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.strip("/")


def is_on_surface(surface: SurfaceSpec, rel: str) -> bool:
    try:
        norm = normalize_rel(rel)
    except ValueError:
        return False
    if norm in surface.always_on:
        return True
    if surface.hooks_file and norm == surface.hooks_file:
        return True
    pats = _patterns(surface)
    return bool(
        pats["skill"].match(norm)
        or pats["skill_script"].match(norm)
        or pats["subagent"].match(norm)
        or pats["script"].match(norm)
    )


def read_surface_tree(
    surface: SurfaceSpec,
    directory: Path,
    *,
    rejected: list[str] | None = None,
) -> dict[str, str]:
    """Read editable surface files from ``directory``, collecting off-surface paths in ``rejected``."""
    root = Path(directory)
    tree: dict[str, str] = {}
    if not root.is_dir():
        return tree
    for p in sorted(root.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts or ".git" in p.parts:
            continue
        rel = p.relative_to(root).as_posix()
        if not is_on_surface(surface, rel):
            if rejected is not None:
                rejected.append(rel)
            continue
        tree[rel] = p.read_text(encoding="utf-8", errors="replace")
    return tree


def always_on_body(surface: SurfaceSpec, tree: Mapping[str, str]) -> str:
    return "\n\n".join(str(tree.get(path, "")) for path in surface.always_on)


def autotrigger_skills(surface: SurfaceSpec, tree: dict[str, str]) -> list[str]:
    """Append missing trigger lines for skills when room remains under ``always_on_max``."""
    pats = _patterns(surface)
    body = always_on_body(surface, tree)
    added: list[str] = []
    for rel in sorted(tree):
        m = pats["skill"].match(rel)
        if not m:
            continue
        name = m.group(1)
        if name in body:
            continue
        fm = str(tree[rel])[:600]
        dm = re.search(r"^description:\s*(.+)$", fm, re.M)
        desc = dm.group(1).strip().rstrip(".") if dm else f"the {name} workflow applies"
        line = surface.trigger_line_template.format(name=name, desc=desc)
        cur = str(tree.get(surface.autotrigger_file, ""))
        if len(always_on_body(surface, tree)) + len(line) + 2 > surface.always_on_max:
            continue
        tree[surface.autotrigger_file] = (cur.rstrip() + "\n" + line + "\n") if cur.strip() else (line + "\n")
        body = always_on_body(surface, tree)
        added.append(name)
    return added


def _validate_hooks_json(surface: SurfaceSpec, raw: str, errors: list[str]) -> None:
    hf = surface.hooks_file or "hooks.json"
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as exc:
        errors.append(f"{hf}: invalid JSON ({exc})")
        return
    hooks = doc.get("hooks") if isinstance(doc, dict) else None
    if not isinstance(hooks, dict) or not hooks:
        errors.append(f"{hf}: requires non-empty top-level 'hooks' object")
        return
    for event, entries in hooks.items():
        if surface.hook_events and event not in surface.hook_events:
            errors.append(
                f"{hf}: unknown hook event {event!r} (allowed: {', '.join(sorted(surface.hook_events))})"
            )
            continue
        if not isinstance(entries, list):
            errors.append(f"{hf}: event {event!r} must map to a list of matcher entries")
            continue
        for idx, entry in enumerate(entries):
            if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
                errors.append(f"{hf}: {event}[{idx}] requires a 'hooks' list")
                continue
            for h in entry["hooks"]:
                if not isinstance(h, dict) or h.get("type") != "command":
                    errors.append(f"{hf}: {event}[{idx}] hook type must be 'command'")
                elif not str(h.get("command") or "").strip():
                    errors.append(f"{hf}: {event}[{idx}] hook command must not be empty")


def validate_surface_tree(
    surface: SurfaceSpec,
    tree: Mapping[str, str],
    *,
    allow_subagents: bool = True,
    reserved_scripts: frozenset[str] = frozenset(),
    check_grader_leaks: bool = True,
) -> dict[str, Any]:
    """Statically compile-check a multi-component harness tree before spending eval budget."""
    errors: list[str] = []
    pats = _patterns(surface)
    body = always_on_body(surface, tree)

    if len(body) > surface.always_on_max:
        errors.append(
            f"always-on content is {len(body)} chars (> {surface.always_on_max} cap): "
            f"{surface.always_on_cap_reason}"
        )
    if surface.reject_empty_always_on and not body.strip():
        errors.append(f"{surface.always_on[0]} is empty")

    skills: list[str] = []
    subagents: list[str] = []
    scripts: list[str] = []
    skill_scripts: list[str] = []

    for rel in sorted(tree):
        if not is_on_surface(surface, rel):
            errors.append(f"off-surface file: {rel}")
            continue
        src = str(tree[rel])
        m_skill = pats["skill"].match(rel)
        if m_skill:
            name = m_skill.group(1)
            skills.append(name)
            fm = src[:600]
            if not re.search(r"^description:\s*\S", fm, re.M):
                errors.append(f"{rel}: missing frontmatter 'description:' (dropped silently at load)")
            m_name = re.search(r"^name:\s*(\S+)\s*$", fm, re.M)
            if surface.skill_name_rule == "must_match":
                if not (m_name and m_name.group(1) == name):
                    errors.append(f"{rel}: frontmatter 'name: {name}' must match directory")
            elif m_name and m_name.group(1) != name:
                errors.append(f"{rel}: frontmatter 'name: {m_name.group(1)}' overrides directory {name!r}")
            if name not in body:
                errors.append(
                    f"skill '{name}' has no verbatim trigger line in {surface.autotrigger_file} (dead skill)"
                )
            continue

        m_sub = pats["subagent"].match(rel)
        if m_sub:
            subagents.append(m_sub.group(1))
            if not allow_subagents:
                errors.append(f"{rel}: subagents disabled on this deployment")
            if not re.search(r"^description:\s*\S", src[:600], re.M):
                errors.append(f"{rel}: missing frontmatter 'description:'")
            continue

        if pats["script"].match(rel):
            scripts.append(rel)
            try:
                compile(src, rel, "exec")
            except (SyntaxError, ValueError) as exc:
                errors.append(f"{rel}: python compile failed ({type(exc).__name__}: {exc})")
            continue

        if pats["skill_script"].match(rel):
            skill_scripts.append(rel)
            if rel.endswith(".py"):
                try:
                    compile(src, rel, "exec")
                except (SyntaxError, ValueError) as exc:
                    errors.append(f"{rel}: python compile failed ({type(exc).__name__}: {exc})")
            continue

        if surface.hooks_file and rel == surface.hooks_file:
            _validate_hooks_json(surface, src, errors)

    available_scripts = set(scripts) | set(skill_scripts)
    for rel, src in sorted(tree.items()):
        if not (rel in surface.always_on or pats["skill"].match(rel)):
            continue
        for ref in pats["script_ref"].findall(str(src)):
            if ref.rsplit("/", 1)[-1] in reserved_scripts:
                continue
            if ref not in available_scripts:
                errors.append(f"{rel}: invokes '{ref}' which is not packaged in the harness tree")

    if check_grader_leaks:
        try:
            assert_tree_has_no_grader_verdicts(tree)
        except EvalLeakageError as exc:
            errors.append(f"grader_leak_blocked: {exc}")

    return {
        "schema_version": SURFACE_SCHEMA,
        "surface": surface.name,
        "passed": not errors,
        "errors": errors,
        "census": {
            "always_on_chars": len(body),
            "always_on_max": surface.always_on_max,
            "n_files": len(tree),
            "skills": skills,
            "subagents": subagents,
            "scripts": scripts,
            "skill_scripts": skill_scripts,
            "has_hooks": bool(surface.hooks_file and surface.hooks_file in tree),
        },
    }


def candidate_tree_diversity(trees: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    """Pairwise line-Jaccard similarity over candidate trees to catch diversity collapse."""
    names = sorted(trees)
    if len(names) < 2:
        return {"n": len(names), "n_distinct": len(names), "mean_line_jaccard": 1.0, "collapsed": False}

    def _lines(t: Mapping[str, str]) -> set[str]:
        return {f"{rel}:{ln.strip()}" for rel, body in t.items() for ln in str(body).splitlines() if ln.strip()}

    sets = {n: _lines(trees[n]) for n in names}
    sims: list[float] = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            union = sets[a] | sets[b]
            sims.append(len(sets[a] & sets[b]) / len(union) if union else 1.0)
    distinct = len({tuple(sorted((k, str(v)) for k, v in t.items())) for t in trees.values()})
    mean_j = round(sum(sims) / len(sims), 4)
    return {
        "n": len(names),
        "n_distinct": distinct,
        "mean_line_jaccard": mean_j,
        "collapsed": distinct < len(names) or mean_j >= 0.92,
    }


__all__ = [
    "CLAUDE_SURFACE",
    "CODEX_SURFACE",
    "COMPONENT_COST_ORDER",
    "SURFACES",
    "SURFACE_SCHEMA",
    "SurfaceSpec",
    "always_on_body",
    "autotrigger_skills",
    "candidate_tree_diversity",
    "get_surface",
    "is_on_surface",
    "normalize_rel",
    "read_surface_tree",
    "validate_surface_tree",
]
