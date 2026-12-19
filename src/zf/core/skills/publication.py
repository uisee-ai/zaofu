"""Repository developer mirrors, distinct from provider runtime discovery."""

from __future__ import annotations

import json
import re
from pathlib import Path

MIRRORED_GROUPS = ("developer_mirrors", "explicit_only")
DEVELOPER_MIRRORS = {"codex": ".codex/skills", "claude": ".claude/skills"}


def read_publication(root: Path) -> dict[str, str] | None:
    """Read an optional distribution declaration, never select a runtime bundle."""
    path = root / "yoke/publication.json"
    if not path.exists():
        path = root / "skills/publication.json"
    if not path.exists():
        return None
    if not path.resolve().is_relative_to(root.resolve()) or not path.is_file() or path.stat().st_size > 256_000:
        raise ValueError("Invalid skill publication path")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != "zf-skill-publication.v1":
        raise ValueError("Invalid skill publication version")
    entries: dict[str, str] = {}
    for group in (*MIRRORED_GROUPS, "role_or_on_demand"):
        names = data.get(group, [] if group == "explicit_only" else None)
        if not isinstance(names, list):
            raise ValueError(f"Invalid skill publication group {group}")
        for name in names:
            if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name) or name in entries:
                raise ValueError("Invalid or duplicate skill in publication declaration")
            entries[name] = group
    return entries
