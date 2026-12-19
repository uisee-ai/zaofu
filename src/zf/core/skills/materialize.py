"""Materialize enabled role skills into runtime/provider directories."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Mapping

from zf.core.config.schema import RoleConfig, ZfConfig
from zf.core.skills.provenance import (
    _display_path,
    _format_collision_candidates,
    _normalize_dependency_name,
    _projection_path,
    _sha256,
    read_skill_metadata,
    role_skill_metadata,
    resolve_skill,
)
from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import locked_path


@dataclass(frozen=True)
class MaterializedSkill:
    name: str
    source: str | None
    source_name: str | None
    materialized_to: str | None
    sha256: str | None
    description: str | None
    status: str
    collision_candidates: tuple[str, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple)
    stages: tuple[str, ...] = field(default_factory=tuple)
    roles: tuple[str, ...] = field(default_factory=tuple)
    backends: tuple[str, ...] = field(default_factory=tuple)
    tags: tuple[str, ...] = field(default_factory=tuple)
    dependencies: tuple[str, ...] = field(default_factory=tuple)
    dependency_of: tuple[str, ...] = field(default_factory=tuple)
    auto_inject: bool = False
    load_on_demand: bool = True


@dataclass(frozen=True)
class SkillMaterializationResult:
    role: str
    instance_id: str
    backend: str
    task_id: str | None
    mode: str
    manifest_path: str
    generated_at: str
    skills: tuple[MaterializedSkill, ...]

    def materialized_paths(self) -> dict[str, Path]:
        paths: dict[str, Path] = {}
        for skill in self.skills:
            if skill.materialized_to:
                paths[skill.name] = Path(skill.materialized_to)
        return paths

    def materialized_paths_under(self, project_root: Path) -> dict[str, Path]:
        paths: dict[str, Path] = {}
        for skill in self.skills:
            if not skill.materialized_to:
                continue
            path = Path(skill.materialized_to)
            paths[skill.name] = path if path.is_absolute() else project_root / path
        return paths

    def to_payload(self) -> dict:
        return {
            "role": self.role,
            "instance_id": self.instance_id,
            "backend": self.backend,
            "task_id": self.task_id,
            "mode": self.mode,
            "manifest_path": self.manifest_path,
            "generated_at": self.generated_at,
            "skills": [asdict(skill) for skill in self.skills],
        }


def materialize_role_skills(
    *,
    config: ZfConfig,
    project_root: Path,
    state_dir: Path,
    role: RoleConfig,
    task_id: str | None = None,
    execution_project_root: Path | None = None,
    execution_runtime_root: Path | None = None,
    skill_overrides: Mapping[str, Path] | None = None,
    provider_skill_root: Path | None = None,
) -> SkillMaterializationResult | None:
    overrides = {
        str(name): Path(path)
        for name, path in (skill_overrides or {}).items()
        if str(name).strip()
    }
    mode = config.runtime.skills.materialize
    if mode in {"immutable", "project_shared"} and provider_skill_root is None:
        published = publish_immutable_skill_set(
            config=config,
            project_root=project_root,
            state_dir=state_dir,
            role=role,
            task_id=task_id,
            execution_runtime_root=execution_runtime_root,
            skill_overrides=overrides,
            skip_project_local=(mode == "project_shared"),
        )
        return published

    target_root = (
        Path(provider_skill_root)
        if provider_skill_root is not None
        else _target_root_for_role(
            state_dir,
            role,
            execution_project_root=execution_project_root,
        )
    )
    manifest_path = (
        (
            Path(execution_runtime_root)
            if execution_runtime_root is not None
            else state_dir / "workdirs" / role.instance_id
        )
        / "runtime"
        / "skills-manifest.json"
    )
    if not role.skills and not overrides and not target_root.is_dir():
        return None

    # An affinity lane may reuse one provider home across task-specific manifests.
    # Serialize changes to that actual discovery root, including on cold restart.
    home_key = hashlib.sha256(str(target_root.resolve()).encode()).hexdigest()
    inventory = state_dir / "skill-projections" / f"{home_key}.json"
    with locked_path(inventory):
        previous = _managed_projections(
            inventory, manifest_path, state_dir, target_root, project_root, role,
        )
        if not role.skills and not overrides and not previous:
            return None
        target_root.mkdir(parents=True, exist_ok=True)
        projections = list(_resolve_projections(config, project_root, state_dir, role, overrides, target_root))
        current = {entry.name for entry, source in projections if source is not None}
        # Claim only resolved, configured destinations before modifying the home.
        # A retry can then retire a partial copy even with a different next binding.
        if current - previous:
            atomic_write_text(inventory, json.dumps(sorted(previous | current)) + "\n")
        projection_mode = "copy" if mode in {"immutable", "project_shared"} else mode
        for entry, source in projections:
            if source is not None:
                _replace_projection(source_dir=source, dest_dir=target_root / entry.name, mode=projection_mode)
        retired = previous - current
        archive = None
        for name in sorted(retired):
            path = target_root / name
            if path.exists() or path.is_symlink():
                if archive is None:
                    archive = Path(tempfile.mkdtemp(prefix="retired-", dir=inventory.parent))
                shutil.move(str(path), archive / name)
        result = SkillMaterializationResult(
            role=role.name,
            instance_id=role.instance_id,
            backend=role.backend,
            task_id=task_id,
            mode=mode,
            manifest_path=_display_path(manifest_path, project_root),
            generated_at=datetime.now(timezone.utc).isoformat(),
            skills=tuple(entry for entry, _ in projections),
        )
        atomic_write_text(manifest_path, json.dumps(result.to_payload(), ensure_ascii=False, indent=2) + "\n")
        atomic_write_text(inventory, json.dumps(sorted(current)) + "\n")
        return result


def _managed_projections(
    inventory: Path, manifest_path: Path, state_dir: Path, target_root: Path,
    project_root: Path, role: RoleConfig,
) -> set[str]:
    def safe_name(name: object) -> bool:
        return isinstance(name, str) and name not in {"", ".", ".."} and Path(name).name == name

    if inventory.is_file():
        return {name for name in json.loads(inventory.read_text()) if safe_name(name)}
    if not target_root.is_dir():
        return set()

    # Older versions recorded ownership in the manifest and the per-task lock.
    # Only honor their exact projection path. Other provider or user skills stay put.
    owned = set()
    for source in (manifest_path, state_dir / "skills.lock.json"):
        if not source.is_file():
            continue
        data = json.loads(source.read_text())
        for row in data.get("skills", []):
            name = row.get("name")
            if not safe_name(name) or row.get("instance_id", data.get("instance_id")) != role.instance_id:
                continue
            path = target_root / name
            recorded = row.get("materialized_to")
            if recorded == _projection_path(path, project_root):
                owned.add(name)
            elif (
                path.is_symlink() and recorded == _display_path(path, project_root)
                and (source == manifest_path or target_root == _target_root_for_role(state_dir, role))
                and row.get("source") == _display_path(path / "SKILL.md", project_root)
            ):
                # Early symlink manifests sometimes recorded the resolved source path.
                owned.add(name)
    return owned


def _resolve_projections(
    config: ZfConfig, project_root: Path, state_dir: Path, role: RoleConfig,
    overrides: Mapping[str, Path], target_root: Path,
) -> Iterator[tuple[MaterializedSkill, Path | None]]:
    for skill, dependency_of in _expanded_role_skill_requests(
        config=config,
        project_root=project_root,
        state_dir=state_dir,
        role=role,
        skill_overrides=overrides,
    ):
        override_path = overrides.get(skill)
        resolution = (
            None
            if override_path is not None
            else resolve_skill(
                project_root=project_root,
                state_dir=state_dir,
                name=skill,
                config=config,
            )
        )
        source_path = override_path or (resolution.path if resolution else None)
        if source_path is None:
            yield MaterializedSkill(
                name=skill,
                source=None,
                source_name=None,
                materialized_to=None,
                sha256=None,
                description=None,
                status="missing",
                dependency_of=tuple(dependency_of),
            ), None
            continue

        metadata = role_skill_metadata(source_path, role, skill)
        collision_candidates = (
            ()
            if override_path is not None
            else _format_collision_candidates(
                resolution=resolution,
                project_root=project_root,
            )
        )
        dest = target_root / skill
        yield MaterializedSkill(
            name=skill,
            source=(
                f"evolution-overlay://{skill}"
                if override_path is not None
                else _display_path(source_path, project_root)
            ),
            source_name=(
                "evolution-overlay"
                if override_path is not None
                else resolution.source_name
            ),
            materialized_to=_projection_path(dest, project_root),
            sha256=_sha256(source_path),
            description=metadata.description or None,
            status="invalid" if metadata.warnings else "resolved",
            collision_candidates=collision_candidates,
            warnings=metadata.warnings,
            stages=metadata.stages,
            roles=metadata.roles,
            backends=metadata.backends,
            tags=metadata.tags,
            dependencies=metadata.dependencies,
            dependency_of=tuple(dependency_of),
            auto_inject=metadata.auto_inject,
            load_on_demand=metadata.load_on_demand,
        ), source_path.parent


def _expanded_role_skill_requests(
    *,
    config: ZfConfig,
    project_root: Path,
    state_dir: Path,
    role: RoleConfig,
    skill_overrides: Mapping[str, Path] | None = None,
) -> list[tuple[str, tuple[str, ...]]]:
    requests: list[tuple[str, tuple[str, ...]]] = []
    queue: list[tuple[str, tuple[str, ...]]] = [
        (_normalize_dependency_name(skill), ())
        for skill in role.skills
        if str(skill).strip()
    ]
    queue.extend(
        (_normalize_dependency_name(skill), ())
        for skill in (skill_overrides or {})
        if str(skill).strip()
    )
    seen: set[str] = set()
    while queue:
        skill, dependency_of = queue.pop(0)
        if skill in seen:
            continue
        seen.add(skill)
        requests.append((skill, dependency_of))
        override_path = (skill_overrides or {}).get(skill)
        resolution = (
            None
            if override_path is not None
            else resolve_skill(
                project_root=project_root,
                state_dir=state_dir,
                name=skill,
                config=config,
            )
        )
        source_path = Path(override_path) if override_path is not None else (
            resolution.path if resolution is not None else None
        )
        if source_path is None:
            continue
        metadata = read_skill_metadata(source_path, expected_name=skill)
        for dependency in metadata.dependencies:
            queue.append((
                _normalize_dependency_name(dependency),
                (*dependency_of, skill),
            ))
    return requests


def _target_root_for_role(
    state_dir: Path,
    role: RoleConfig,
    *,
    execution_project_root: Path | None = None,
) -> Path:
    if role.backend == "codex":
        return state_dir / "workdirs" / role.instance_id / "codex-home" / "skills"
    if role.backend == "claude-code":
        # Materialize into the worktree's project-level `.claude/skills/`,
        # which Claude Code natively discovers relative to cwd. The old
        # `claude-code/skills/` sibling dir was never loaded: it would only
        # work as `$CLAUDE_CONFIG_DIR/skills`, but the spawn never sets
        # CLAUDE_CONFIG_DIR (claude uses the operator's ~/.claude for
        # auth/trust). Project-level discovery is additive — it does not
        # relocate auth/settings — so no per-role home pre-seed is needed.
        project = (
            Path(execution_project_root)
            if execution_project_root is not None
            else state_dir / "workdirs" / role.instance_id / "project"
        )
        return project / ".claude" / "skills"
    from zf.core.config.provider_registry import get_provider_descriptor

    desc = get_provider_descriptor(role.backend)
    if desc is not None and desc.skill_discovery_dirs:
        project = (
            Path(execution_project_root)
            if execution_project_root is not None
            else state_dir / "workdirs" / role.instance_id / "project"
        )
        return project / desc.skill_discovery_dirs[0]
    return state_dir / "workdirs" / role.instance_id / "runtime" / "skills"


def _replace_projection(*, source_dir: Path, dest_dir: Path, mode: str) -> None:
    if dest_dir.exists() or dest_dir.is_symlink():
        if dest_dir.is_symlink() or dest_dir.is_file():
            dest_dir.unlink()
        else:
            shutil.rmtree(dest_dir)

    if mode == "symlink":
        dest_dir.parent.mkdir(parents=True, exist_ok=True)
        dest_dir.symlink_to(source_dir.resolve(strict=False), target_is_directory=True)
        return

    if mode != "copy":
        raise ValueError(f"unsupported skill materialize mode: {mode!r}")
    shutil.copytree(source_dir, dest_dir)


def _hash_skill_tree(source_dir: Path) -> str:
    root = source_dir.resolve()
    hasher = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink()):
        rel = path.relative_to(root).as_posix()
        data = path.read_bytes()
        hasher.update(f"{rel}\0{len(data)}\0{hashlib.sha256(data).hexdigest()}\n".encode("utf-8"))
    return hasher.hexdigest()


def _is_project_local_skill(source_dir: Path, project_root: Path) -> bool:
    try:
        resolved = source_dir.resolve()
        root = project_root.resolve()
    except OSError:
        return False
    for rel in ("yoke", "skills", ".agents/skills", ".claude/skills"):
        base = (root / rel).resolve()
        if resolved == base or resolved.is_relative_to(base):
            return True
    return False


def publish_immutable_skill_set(
    *,
    config: ZfConfig,
    project_root: Path,
    state_dir: Path,
    role: RoleConfig,
    task_id: str | None = None,
    set_name: str = "",
    execution_runtime_root: Path | None = None,
    skill_overrides: Mapping[str, Path] | None = None,
    skip_project_local: bool = False,
) -> SkillMaterializationResult | None:
    """Publish a content-addressed read-only skill set under runtime-skills/<set>/<digest>/.

    When ``skip_project_local=True`` (``project_shared`` mode), skills that already
    live inside the project's canonical ``yoke/`` / ``skills/`` / ``.agents/skills/`` /
    ``.claude/skills/`` trees are referenced in place with zero copying, and
    ``.zf/runtime-skills/`` is only created if external/role-scoped skills exist.
    """
    overrides = {
        str(name): Path(path)
        for name, path in (skill_overrides or {}).items()
        if str(name).strip()
    }
    if not role.skills and not overrides:
        return None
    resolved_set_name = (
        "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in (set_name or role.name)).strip(".-")
        or "default"
    )
    provisional_root = Path(state_dir) / "runtime-skills" / resolved_set_name
    projections = list(
        _resolve_projections(config, project_root, state_dir, role, overrides, provisional_root)
    )
    copy_projections: list[tuple[MaterializedSkill, Path]] = []
    project_shared_names: list[str] = []
    set_hasher = hashlib.sha256()
    for entry, source_dir in sorted(projections, key=lambda item: item[0].name):
        if source_dir is None:
            set_hasher.update(f"{entry.name}\0missing\n".encode("utf-8"))
        else:
            tree_digest = _hash_skill_tree(source_dir)
            set_hasher.update(f"{entry.name}\0{tree_digest}\n".encode("utf-8"))
            if skip_project_local and _is_project_local_skill(source_dir, project_root):
                project_shared_names.append(entry.name)
            else:
                copy_projections.append((entry, source_dir))
    set_digest = set_hasher.hexdigest()

    immutable_root: Path | None = None
    if copy_projections:
        immutable_root = provisional_root / set_digest[:16]
        lock_file = provisional_root / f".{set_digest[:16]}.lock"
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        with locked_path(lock_file):
            marker = immutable_root / ".skill-set-manifest.json"
            if not marker.is_file():
                staging = Path(tempfile.mkdtemp(prefix=f".stage-{set_digest[:16]}-", dir=provisional_root))
                try:
                    for entry, source_dir in copy_projections:
                        shutil.copytree(source_dir, staging / entry.name)
                    atomic_write_text(
                        staging / ".skill-set-manifest.json",
                        json.dumps(
                            {
                                "schema_version": "immutable-skill-set.v1",
                                "set_name": resolved_set_name,
                                "set_digest": set_digest,
                                "skills": [entry.name for entry, _ in copy_projections],
                            },
                            ensure_ascii=False,
                            indent=2,
                            sort_keys=True,
                        ) + "\n",
                    )
                    if not immutable_root.exists():
                        staging.rename(immutable_root)
                    else:
                        shutil.rmtree(staging, ignore_errors=True)
                except Exception:
                    shutil.rmtree(staging, ignore_errors=True)
                    raise

    project_shared_set = set(project_shared_names)
    final_skills = tuple(
        MaterializedSkill(
            **{
                **asdict(entry),
                "materialized_to": (
                    _projection_path(source_dir, project_root)
                    if source_dir is not None and entry.name in project_shared_set
                    else (
                        _projection_path(immutable_root / entry.name, project_root)
                        if source_dir is not None and immutable_root is not None
                        else None
                    )
                ),
            }
        )
        for entry, source_dir in projections
    )
    manifest_path = (
        (
            Path(execution_runtime_root)
            if execution_runtime_root is not None
            else Path(state_dir) / "workdirs" / role.instance_id
        )
        / "runtime"
        / "skills-manifest.json"
    )
    result = SkillMaterializationResult(
        role=role.name,
        instance_id=role.instance_id,
        backend=role.backend,
        task_id=task_id,
        mode="project_shared" if skip_project_local else "immutable",
        manifest_path=_display_path(manifest_path, project_root),
        generated_at=datetime.now(timezone.utc).isoformat(),
        skills=final_skills,
    )
    payload = result.to_payload()
    payload["immutable_root"] = str(immutable_root) if immutable_root is not None else ""
    payload["set_digest"] = set_digest
    if skip_project_local:
        payload["project_shared_skills"] = sorted(project_shared_names)
        payload["external_immutable_skills"] = sorted(entry.name for entry, _ in copy_projections)
    atomic_write_text(manifest_path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return result


def sync_project_skill_entrypoints(
    project_root: Path,
    *,
    link_mode: str = "copy",
) -> dict[str, dict[str, str]]:
    """Sync published methods into provider entry points by digest."""
    root = Path(project_root).resolve()
    source_root = root / ("yoke" if (root / "yoke/publication.json").is_file() else "skills")
    if not source_root.is_dir():
        return {"source": {}, "agents": {}, "claude": {}}
    from zf.core.skills.publication import MIRRORED_GROUPS, read_publication

    publication = read_publication(root)
    source_digests: dict[str, str] = {}
    for skill_dir in sorted(p for p in source_root.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()):
        if publication is not None and publication.get(skill_dir.name) not in MIRRORED_GROUPS:
            continue
        source_digests[skill_dir.name] = _hash_skill_tree(skill_dir)
    out: dict[str, dict[str, str]] = {"source": source_digests}
    for label, rel_target in (("agents", ".agents/skills"), ("claude", ".claude/skills")):
        target_root = root / rel_target
        target_root.mkdir(parents=True, exist_ok=True)
        digests: dict[str, str] = {}
        for name, expected_digest in source_digests.items():
            dest = target_root / name
            src_skill = source_root / name
            needs_update = (
                (link_mode == "symlink" and (not dest.is_symlink() or dest.resolve() != src_skill.resolve()))
                or (link_mode != "symlink" and (not dest.exists() or dest.is_symlink() or _hash_skill_tree(dest) != expected_digest))
            )
            if needs_update:
                if dest.exists() or dest.is_symlink():
                    if dest.is_symlink() or dest.is_file():
                        dest.unlink()
                    else:
                        shutil.rmtree(dest)
                if link_mode == "symlink":
                    dest.symlink_to(Path("../..") / source_root.name / name, target_is_directory=True)
                else:
                    shutil.copytree(src_skill, dest)
            digests[name] = _hash_skill_tree(dest)
        out[label] = digests
    return out
