"""Mechanical Task Map skill-requirement normalization."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


def task_skill_policy(config: Any) -> dict[str, Any]:
    """Pin only the resolution inputs used by the signed Plan preflight."""
    skills = getattr(getattr(config, "runtime", None), "skills", None)
    return {
        "strict": bool(getattr(skills, "strict", False)),
        "sources": [
            {"name": source.name, "path": str(source.path)}
            for source in getattr(config, "skill_sources", ())
        ],
    }


def plan_task_skill_issues(
    selected: list[dict[str, Any]], *, policy: dict[str, Any], project_root: Path, state_dir: Path,
) -> list[str]:
    """Resolve selected tasks using the kernel policy, never candidate-provided roots."""
    from zf.core.config.schema import SkillSourceConfig, ZfConfig
    from zf.core.skills.provenance import validate_task_stage_skills

    if not any(t.get("skills_required") or t.get("stage_skills_required") for t in selected):
        return []
    config = ZfConfig(skill_sources=[SkillSourceConfig(**s) for s in policy["sources"]])
    return validate_task_stage_skills(
        selected, config=config, project_root=project_root, state_dir=state_dir,
    )


def validated_writer_task_skills(
    task: dict[str, Any],
    *,
    task_id: str,
) -> list[str]:
    if "skills_required" not in task:
        return []
    raw = task.get("skills_required")
    if not isinstance(raw, list):
        raise RuntimeError(
            f"writer fanout task {task_id or '<unknown>'} skills_required must be a list"
        )
    skills: list[str] = []
    for index, value in enumerate(raw):
        if not isinstance(value, str) or not value.strip():
            raise RuntimeError(
                "writer fanout task "
                f"{task_id or '<unknown>'} skills_required[{index}] "
                "must be a non-empty string"
            )
        skill = value.strip()
        if skill in skills:
            raise RuntimeError(
                f"writer fanout task {task_id or '<unknown>'} "
                f"duplicates required skill {skill!r}"
            )
        skills.append(skill)
    return skills


def validated_stage_skills(task: dict[str, Any], *, task_id: str) -> dict[str, list[str]]:
    stages = task.get("stage_skills_required", {})
    if not isinstance(stages, dict) or set(stages) - {"impl", "verify", "acceptance_review"}:
        raise RuntimeError(f"task {task_id} stage_skills_required requires valid task pipeline stages")
    result = {}
    for stage, names in stages.items():
        skills = validated_writer_task_skills({"skills_required": names}, task_id=f"{task_id}/{stage}")
        if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name) for name in skills):
            raise RuntimeError(f"task {task_id}/{stage} requires Skill identifiers")
        result[stage] = skills
    return result


__all__ = ["plan_task_skill_issues", "task_skill_policy", "validated_stage_skills", "validated_writer_task_skills"]
