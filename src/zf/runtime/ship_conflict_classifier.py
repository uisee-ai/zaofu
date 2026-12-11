"""Zero-token preflight merge-tree conflict detection & low/high risk classifier (Design 219 §5.3)."""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
import re
import subprocess
from typing import Iterable

DEFAULT_HIGH_RISK_GLOBS: tuple[str, ...] = (
    "src/zf/core/events/**",
    "src/zf/core/task/schema.py",
    "src/zf/core/config/schema.py",
    "**/migrations/**",
    "**/schema.py",
    "**/*auth*",
    "**/*security*",
    "**/*permission*",
    "**/*.sql",
)

# Only unambiguously mechanical paths may ever qualify as low-risk when not
# overlapping any high-risk glob. Everything else fails closed to high-risk.
_MECHANICAL_LOW_RISK_PATTERNS: tuple[str, ...] = (
    "**/INDEX.md",
    "INDEX.md",
    "**/00-index.md",
    "docs/**/*.md",
    "CHANGELOG.md",
    "*.txt",
    "*.md",
)

_CONFLICT_LINE_RE = re.compile(r"^CONFLICT\s*\([^)]+\):\s*Merge conflict in\s+(.+)$")


@dataclass(frozen=True)
class PreflightMergeResult:
    ok: bool
    has_conflict: bool
    behind_count: int
    conflict_files: list[str]
    tree_oid: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class ConflictClassification:
    risk_level: str  # "low" | "high"
    conflict_files: list[str]
    high_risk_reasons: list[str]


def _matches_glob(path: str, pattern: str) -> bool:
    norm = path.replace("\\", "/").lstrip("./")
    pat = pattern.replace("\\", "/").lstrip("./")
    if fnmatch(norm, pat):
        return True
    if "**/" in pat:
        # Also allow root-level match when **/ prefix is optional
        if fnmatch(norm, pat.replace("**/", "")):
            return True
    if pat.endswith("/**"):
        prefix = pat[:-3].rstrip("/")
        if norm == prefix or norm.startswith(prefix + "/"):
            return True
    return False


def preflight_merge_tree_check(
    project_root: Path,
    target_branch: str,
    candidate_ref: str,
) -> PreflightMergeResult:
    """Run zero-token read-only ``git merge-tree --write-tree`` conflict preflight."""
    behind_proc = subprocess.run(
        ["git", "-C", str(project_root), "rev-list", "--count", f"{candidate_ref}..{target_branch}"],
        capture_output=True,
        text=True,
        check=False,
    )
    behind_count = int(behind_proc.stdout.strip()) if behind_proc.returncode == 0 and behind_proc.stdout.strip().isdigit() else 0

    proc = subprocess.run(
        ["git", "-C", str(project_root), "merge-tree", "--write-tree", target_branch, candidate_ref],
        capture_output=True,
        text=True,
        check=False,
    )
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if proc.returncode == 0:
        tree_oid = lines[0] if lines else ""
        return PreflightMergeResult(
            ok=True,
            has_conflict=False,
            behind_count=behind_count,
            conflict_files=[],
            tree_oid=tree_oid,
        )

    conflicts: list[str] = []
    for ln in lines:
        m = _CONFLICT_LINE_RE.match(ln)
        if m:
            f = m.group(1).strip()
            if f not in conflicts:
                conflicts.append(f)
    # Fallback parse if git outputs stage info lines ("100644 <oid> 2\tpath")
    if not conflicts:
        for ln in proc.stdout.splitlines():
            if "\t" in ln and any(f" {stage}\t" in ln for stage in ("1", "2", "3")):
                path_part = ln.split("\t", 1)[1].strip()
                if path_part and path_part not in conflicts:
                    conflicts.append(path_part)
    return PreflightMergeResult(
        ok=False,
        has_conflict=True,
        behind_count=behind_count,
        conflict_files=conflicts,
        stderr=proc.stderr.strip(),
    )


def classify_conflict(
    conflict_files: Iterable[str],
    *,
    high_risk_globs: Iterable[str] | None = None,
) -> ConflictClassification:
    """Classify merge conflict files into ``low`` (mechanical) or ``high`` (human decision).

    Fail-closed policy (Design 219 §5.3C): empty lists, mixed lists, or any
    file not provably mechanical escalate as ``high``.
    """
    files = [str(f).strip() for f in conflict_files if str(f).strip()]
    globs = list(high_risk_globs) if high_risk_globs is not None else list(DEFAULT_HIGH_RISK_GLOBS)
    if not files:
        return ConflictClassification(
            risk_level="high",
            conflict_files=[],
            high_risk_reasons=["empty or unknown conflict file list (fail-closed)"],
        )

    reasons: list[str] = []
    for path in files:
        matched_high = [g for g in globs if _matches_glob(path, g)]
        if matched_high:
            reasons.append(f"{path}: matches protected glob {', '.join(matched_high)}")
            continue
        if not any(_matches_glob(path, pat) for pat in _MECHANICAL_LOW_RISK_PATTERNS):
            reasons.append(f"{path}: non-mechanical business/code path requires human arbitration")

    if reasons:
        return ConflictClassification(
            risk_level="high",
            conflict_files=files,
            high_risk_reasons=reasons,
        )
    return ConflictClassification(
        risk_level="low",
        conflict_files=files,
        high_risk_reasons=[],
    )


__all__ = [
    "ConflictClassification",
    "DEFAULT_HIGH_RISK_GLOBS",
    "PreflightMergeResult",
    "classify_conflict",
    "preflight_merge_tree_check",
]
