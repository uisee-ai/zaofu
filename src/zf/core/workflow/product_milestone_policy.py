"""Owner-selected mechanical obligations for a registered PRD software program."""

import re
from collections.abc import Mapping


def parse_policy(raw: Mapping) -> dict:
    fields = {"required_milestones", "minimum_milestones", "independent", "retry_reader_execution_once"}
    if not isinstance(raw, Mapping) or set(raw) - fields:
        raise ValueError("productMilestonePolicy accepts only " + ", ".join(sorted(fields)))
    names = raw.get("required_milestones", [])
    if (not isinstance(names, list) or len(names) > 32
            or any(not isinstance(n, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", n) for n in names)
            or len(set(names)) != len(names)):
        raise ValueError("required_milestones must contain distinct valid milestone IDs (at most 32)")
    minimum = raw.get("minimum_milestones", 0)
    if type(minimum) is not int or not 0 <= minimum <= 32:
        raise ValueError("minimum_milestones must be an integer between 0 and 32")
    for key in ("independent", "retry_reader_execution_once"):
        if key in raw and type(raw[key]) is not bool:
            raise ValueError(f"productMilestonePolicy.{key} requires a boolean")
    if raw.get("independent") and len(names) < 2:
        raise ValueError("independent requires at least two named milestones")
    return dict(raw)
