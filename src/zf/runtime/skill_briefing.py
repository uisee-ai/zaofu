"""Render provider-neutral Skill activation instructions for worker briefings."""

from __future__ import annotations

import json
from pathlib import Path

from zf.core.config.schema import RoleConfig

OPTIONAL_SKILL_GUIDANCE = (
    "Follow required and explicitly requested skills within your authorized scope. "
    "Load optional skills only when they match the task and improve the result. "
    "You may skip all optional skills and work directly."
)


def render_skill_briefing_section(
    role: RoleConfig,
    skill_entries: list | None = None,
) -> list[str]:
    if not role.skills:
        return []

    # Role order first, transitive dependencies last. Do not mutate the frozen bindings.
    entries_by_name = {name: entry for entry in skill_entries or []
                       if (name := str(getattr(entry, "name", "") or "").strip())}
    auto_lines: list[str] = []
    demand_lines: list[str] = []
    for skill in dict.fromkeys([*role.skills, *entries_by_name]):
        entry = entries_by_name.get(skill)
        group = auto_lines if getattr(entry, "auto_inject", False) else demand_lines
        group.append(_render_skill_line(skill, entry))

    lines = [
        "## Enabled Skills",
        "",
        "Use only listed skills. Follow the `SKILL.md` instructions for each skill you use.",
    ]
    if auto_lines:
        lines.extend([
            "",
            "### Auto-Injected Skills (Required)",
            "",
            "Invoke or read every skill in this section before stage work.",
            *auto_lines,
        ])
    if demand_lines:
        lines.extend([
            "",
            "### Load-On-Demand Skills",
            "",
            *demand_lines,
            "",
            OPTIONAL_SKILL_GUIDANCE,
        ])
    lines.append("")
    return lines


def recovery_skill_locators(*, project_root: Path, state_dir: Path, role: RoleConfig) -> str:
    """Give resumed sessions exact installed bodies, including older role indexes."""
    from zf.core.security.hash import sha256_file

    index_path = state_dir / "instructions" / f"{role.instance_id}.md"
    manifest_path = state_dir / "workdirs" / role.instance_id / "runtime" / "skills-manifest.json"
    try:
        lines = index_path.read_text(encoding="utf-8").splitlines()
        indexed = {line.split("`", 2)[1]: line.partition("; dependency of: ")[0].removesuffix(")")
                   for line in lines if line.startswith("- `/") and "; mode: " in line}
        if not indexed:
            return ""
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return ""
    if not isinstance(manifest, dict) or (manifest.get("instance_id"), manifest.get("backend")) != (
        role.instance_id, role.backend,
    ):
        return ""
    installed = manifest.get("skills")
    if not isinstance(installed, list):
        return ""
    locators = []
    for row in installed:
        if not isinstance(row, dict) or not isinstance(row.get("materialized_to"), str) or not row.get("sha256"):
            continue
        name = row.get("name")
        location = row["materialized_to"]
        suffix = f"; source: {row.get('source')}; runtime: {location}"
        body = project_root / location / "SKILL.md"
        if not indexed.get(f"/{name}", "").endswith((suffix, f"; read `{body}`")):
            continue
        try:
            digest = sha256_file(body)
        except OSError:
            continue
        if digest == row["sha256"]:
            locators.append(f"- `/{name}`: `{body}`")
    if not locators:
        return ""
    return ("\nCurrent installed skill read locators follow. "
            "Preserve the role index activation rules. Read applicable skills at these exact files "
            "even if an earlier locator failed.\n"
            + "\n".join(locators))


def auto_injected_skill_entries(skill_entries: list | None) -> list:
    return [
        entry
        for entry in (skill_entries or [])
        if bool(getattr(entry, "auto_inject", False))
    ]


def _render_skill_line(skill: str, entry: object | None) -> str:
    description = str(getattr(entry, "description", "") or "").strip()
    status = str(getattr(entry, "status", "") or "").strip()
    dependency_of = getattr(entry, "dependency_of", ()) or ()
    suffix_parts = [status] if status else []
    if dependency_of:
        suffix_parts.append(f"dependency of: {', '.join(dependency_of)}")
    suffix = f" [{'; '.join(suffix_parts)}]" if suffix_parts else ""
    description_suffix = f" - {description}" if description else ""
    return f"- `/{skill}`{description_suffix}{suffix}"


__all__ = ["OPTIONAL_SKILL_GUIDANCE", "auto_injected_skill_entries", "render_skill_briefing_section"]
