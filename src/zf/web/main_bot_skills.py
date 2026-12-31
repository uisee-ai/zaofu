"""Read-only project skill discovery for a selected chat checkout."""

from __future__ import annotations

import re
from pathlib import Path

from zf.core.config.provider_registry import get_provider_descriptor
from zf.core.skills.provenance import COMPANION_METHODS, project_skill_path, read_skill_metadata
from zf.core.skills.publication import DEVELOPER_MIRRORS, MIRRORED_GROUPS, read_publication


def _entries(root: Path, directory: str) -> dict[str, Path]:
    folder = root / directory
    if not folder.is_dir() or not folder.resolve().is_relative_to(root):
        return {}
    entries = {}
    for entry in folder.glob("*/SKILL.md"):
        try:
            if (
                re.fullmatch(r"[\w.-]+", entry.parent.name)
                and entry.parent.resolve().is_relative_to(root)
                and entry.resolve().is_relative_to(root)
                and entry.is_file()
                and entry.stat().st_size <= 256_000
            ):
                entries[entry.parent.name] = entry
        except (OSError, RuntimeError):
            continue
    return entries


def _same_package(source: Path, mirror: Path) -> bool:
    """Check supporting files too. Refuse symlinks within a package or oversized comparisons."""
    if source.parent.resolve() == mirror.parent.resolve():
        return True

    def files(folder: Path) -> dict[Path, Path]:
        return {
            path.relative_to(folder): path for path in folder.rglob("*")
            if "__pycache__" not in path.parts and (path.is_symlink() or path.is_file())
        }

    left, right = files(source.parent), files(mirror.parent)
    if left.keys() != right.keys():
        return False
    size = 0
    for rel, path in left.items():
        other = right[rel]
        if path.is_symlink() or other.is_symlink():
            raise ValueError("Unsupported link within a skill package")
        if path.stat().st_size != other.stat().st_size:
            return False
        size += path.stat().st_size
        if size > 4_000_000:
            raise ValueError("Skill package exceeds the comparison limit")
        if path.read_bytes() != other.read_bytes():
            return False
    return True


def skill_catalog(project_root: Path, provider: str, *, include_delivery: bool = False) -> list[dict[str, str]]:
    """Report sources and discovery locations only. Neither proves a provider read."""
    root = project_root.resolve()
    publication = read_publication(root)
    descriptor = get_provider_descriptor(provider)
    paths = descriptor.skill_discovery_dirs if descriptor else ()
    mirror_path = DEVELOPER_MIRRORS.get(descriptor.family) if descriptor else None
    sources = _entries(root, "skills")
    for name, path in _entries(root, "yoke").items():
        if publication is not None and name in COMPANION_METHODS and name not in publication:
            continue
        if name not in sources or project_skill_path(root, name) == path:
            sources[name] = path
    native = {}
    for folder in reversed(paths):
        native.update(_entries(root, folder))
    mirrors = _entries(root, mirror_path) if mirror_path else {}
    rows = []
    for name in sorted(sources.keys() | native.keys() | mirrors.keys() | (publication or {}).keys()):
        source, mirror, entry = sources.get(name), mirrors.get(name), native.get(name)
        group = (publication or {}).get(name, "project")
        status = "not_applicable"
        selected = source or entry or mirror
        description = ""
        try:
            if selected:
                description = read_skill_metadata(selected, expected_name=name).description[:180]
            if publication is not None and name not in publication and source:
                status = "undeclared"
            elif group != "project" and not source:
                status = "missing_source"
            elif group in MIRRORED_GROUPS and mirror_path and not mirror:
                status = "missing_mirror"
            elif publication is not None and mirror and group not in MIRRORED_GROUPS:
                status = "undeclared"
            elif source and mirror:
                status = "matched" if _same_package(source, mirror) else "drifted"
            if source and entry and entry != mirror and not _same_package(source, entry):
                status = "drifted"
        except (OSError, ValueError, RuntimeError):
            status = "unverified"
        rows.append({
            "id": name, "name": f"${name}", "kind": "skill", "description": description,
            "source": selected.relative_to(root).as_posix() if selected else "",
            "publication": group, "mirror_status": status,
            "provider_source": entry.relative_to(root).as_posix() if entry else "",
            "mirror_source": mirror.relative_to(root).as_posix() if mirror else "",
        })
    if include_delivery:
        from zf.web.main_agent_skill_sources import delivery_suggestions

        existing = {row["id"] for row in rows}
        for method in delivery_suggestions(root, provider):
            name = method.name
            if name not in existing:
                rows.append({
                    "id": name, "name": f"${name}", "kind": "skill", "description": method.description,
                    "source": f"builtin:{name}", "publication": "role_or_on_demand",
                    "mirror_status": "not_applicable", "provider_source": "", "mirror_source": "",
                })
    return rows
