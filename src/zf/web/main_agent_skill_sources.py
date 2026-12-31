"""Bounded, checkout-scoped Main Agent method discovery. No role materialization."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat

import yaml

from zf.core.config.provider_registry import get_provider_descriptor
from zf.core.skills.provenance import COMPANION_METHODS, builtin_yoke_root
from zf.core.skills.publication import DEVELOPER_MIRRORS, parse_publication
from zf.web.project_sandbox import pinned

NAME = r"[a-zA-Z0-9_][a-zA-Z0-9_-]{0,79}"
UNAVAILABLE = (OSError, ValueError, RecursionError, yaml.YAMLError)
MAX_FILE = 65_536


def _read(path: Path, *, header: bool = False, limit: int = MAX_FILE) -> str:
    """Reject links, device files and partial bodies even after discovery."""
    with pinned(path.parent) as fd:
        file = os.open(path.name, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(file, "rb") as stream:
            info = os.fstat(file)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
                raise ValueError
            raw = stream.read(8192 if header else limit + 1)
    if len(raw) > limit or b"\0" in raw:
        raise ValueError
    return _header(raw) if header else raw.decode("utf-8")


def _header(raw: bytes) -> str:
    parts = re.split(rb"^---[ \t]*\r?$", raw, maxsplit=2, flags=re.MULTILINE)
    if len(parts) != 3 or parts[0]:
        raise ValueError
    return parts[1].decode("utf-8")


def _publication(folder: Path):
    return parse_publication(_read(folder / "publication.json", limit=256_000))


def _package_names(folder: Path) -> set[str]:
    try:
        with pinned(folder) as parent:
            fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY, dir_fd=parent)
            try:
                with os.scandir(fd) as entries:
                    names = set()
                    for item in entries:
                        if not re.fullmatch(NAME, item.name):
                            continue
                        if item.is_dir(follow_symlinks=False):
                            try:
                                with pinned(folder / item.name) as package:
                                    os.stat("SKILL.md", dir_fd=package, follow_symlinks=False)
                            except FileNotFoundError:
                                continue  # Ignore leftover cache folders after a migration.
                        elif not item.is_symlink():
                            continue
                        names.add(item.name)
                        if len(names) > 512:
                            raise ValueError
                    return names
            finally:
                os.close(fd)
    except FileNotFoundError:
        return set()


@dataclass(frozen=True)
class Method:
    name: str
    folder: Path
    scope: str
    description: str
    explicit: bool

    def row(self) -> dict[str, str]:
        return {"name": self.name, "scope": self.scope, "description": self.description}

    def read(self, path: str) -> str:
        if path != "SKILL.md" and not re.fullmatch(
            r"references/(?:[A-Za-z0-9_-]{1,64}/){0,3}[A-Za-z0-9_-]{1,96}\.md", path
        ):
            raise ValueError
        text = _read(self.folder / path)
        if path == "SKILL.md":
            header = _header(text.encode()[:8192])
            if _metadata(self.folder, self.scope, self.explicit, header=header) != self:
                raise ValueError
        return text


def _metadata(folder: Path, scope: str, explicit: bool, *, header: str | None = None) -> Method:
    meta = yaml.safe_load(header if header is not None else _read(folder / "SKILL.md", header=True))
    if not isinstance(meta, dict) or meta.get("name") != folder.name:
        raise ValueError
    description = meta.get("description")
    if not isinstance(description, str) or not description.strip():
        raise ValueError
    try:
        policy = yaml.safe_load(_read(folder / "agents/openai.yaml", limit=8192))
    except FileNotFoundError:
        policy = {}
    if not isinstance(policy, dict) or not isinstance(policy.get("policy", {}), dict):
        raise ValueError
    explicit |= (meta.get("disable-model-invocation", False) is not False
                 or policy.get("policy", {}).get("allow_implicit_invocation", True) is not True)
    summary = " ".join(description.split())[:180]
    summary.encode("utf-8")  # Reject invalid Unicode escapes in untrusted YAML.
    return Method(folder.name, folder, scope, summary, explicit)


def _installation() -> tuple[dict[str, str], dict[str, Method]]:
    """Only the installation may export a method across projects."""
    folder = builtin_yoke_root()
    try:
        groups, names = _publication(folder)
    except UNAVAILABLE:
        return {}, {}
    methods = {}
    for name in names:
        try:
            methods[name] = _metadata(folder / name, "delivery", False)
        except UNAVAILABLE:
            continue
    return groups, methods


def _local_packages(root: Path, provider: str) -> dict[str, Path]:
    descriptor = get_provider_descriptor(provider)
    folders = ["skills", "yoke"]
    if descriptor:
        folders.extend(descriptor.skill_discovery_dirs)
        if mirror := DEVELOPER_MIRRORS.get(descriptor.family):
            folders.append(mirror)
    local = {}
    for folder in dict.fromkeys(folders):
        for name in _package_names(root / folder):
            local.setdefault(name, root / folder / name)
    return local


def delivery_suggestions(root: Path, provider: str) -> list[Method]:
    """Supplement the checkout's UI catalog without exporting host paths."""
    _, methods = _installation()
    local = _local_packages(root, provider)
    return [method for name, method in methods.items() if name not in local]


def discover(root: Path, provider: str, state: Path, requested: set[str]) -> dict[str, Method]:
    """Prefer the selected checkout. Invalid overrides never fall through to a host copy."""
    root, state = root.resolve(), state.resolve()
    installed, methods = _installation()
    groups = {}
    for folder in ("yoke", "skills"):
        try:
            groups, _ = _publication(root / folder)
            break
        except FileNotFoundError:
            continue
    local = _local_packages(root, provider)
    for name in groups.keys() - local.keys():
        methods.pop(name, None)
    for name in sorted(local, key=lambda n: (n not in requested, n)):
        folder = local[name]
        portable = methods.pop(name, None)
        group = groups.get(name)
        # Linked chat worktrees can live below the primary project's state directory.
        if state.is_relative_to(root) and folder.is_relative_to(state):
            continue
        if group and folder.parent not in (root / "yoke", root / "skills"):
            continue
        # Initialized projects also contain role packages without a publication manifest.
        policy = group or installed.get(name)
        if name not in requested and (
            policy == "explicit_only" or name in COMPANION_METHODS
            or (policy == "role_or_on_demand" and not portable)
            or (policy == "developer_mirrors" and not group)
        ):
            continue
        if len(methods) >= 64 and name not in requested:
            continue
        scope = "project"
        if portable and folder.parent == builtin_yoke_root():
            scope = "delivery"
        elif not portable and group and installed.get(name) == group:
            scope = "development"
        try:
            methods[name] = _metadata(folder, scope, group == "explicit_only")
        except UNAVAILABLE:
            continue
    return methods
