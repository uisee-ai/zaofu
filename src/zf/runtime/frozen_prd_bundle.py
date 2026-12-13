"""Digest-frozen single-copy PRD bundles and zero-checkout / lazy workdir policy (T06)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

from zf.core.config.schema import RoleConfig
from zf.core.state.atomic_io import atomic_write_text
from zf.core.state.locks import locked_path


PRD_BUNDLE_SCHEMA_VERSION = "frozen-prd-bundle.v1"


def should_defer_eager_workdir(role: RoleConfig, *, eager_startup: bool = False) -> bool:
    """Defer creating a checkout at startup for on_demand roles (e.g. idle Verify lanes)."""
    if not eager_startup:
        return False
    return str(getattr(getattr(role, "lifecycle", None), "mode", "eager") or "eager") == "on_demand"


def role_is_pure_report_judge(role: RoleConfig) -> bool:
    """Identify pure report-adjudication Judge roles that only read frozen artifacts."""
    name = str(getattr(role, "name", "") or "").strip().lower()
    role_kind = str(getattr(role, "role_kind", "auto") or "auto").strip().lower()
    if role_kind == "writer":
        return False
    return name in {"judge", "final-judge", "product-judge"} or name.endswith("-judge")


def role_is_baseline_readonly_planner(role: RoleConfig) -> bool:
    """Identify read-only scan/plan/critic/orchestrator roles that read the repo baseline."""
    name = str(getattr(role, "name", "") or "").strip().lower()
    inst = str(getattr(role, "instance_id", "") or "").strip().lower()
    role_kind = str(getattr(role, "role_kind", "auto") or "auto").strip().lower()
    if role_kind == "writer":
        return False
    baseline_names = {
        "orchestrator",
        "planner",
        "plan-critic",
        "product-scan",
        "tech-scan",
        "code-probe",
    }
    for token in (name, inst):
        if not token:
            continue
        if token in baseline_names or token.endswith(("-scan", "-critic", "-planner", "-probe")):
            return True
    return False


def _hash_tree(source_dir: Path) -> tuple[str, list[dict[str, Any]], int]:
    root = source_dir.resolve()
    files: list[dict[str, Any]] = []
    tree_hasher = hashlib.sha256()
    total_bytes = 0
    for path in sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink()):
        rel = path.relative_to(root).as_posix()
        data = path.read_bytes()
        file_sha = hashlib.sha256(data).hexdigest()
        size = len(data)
        total_bytes += size
        tree_hasher.update(f"{rel}\0{size}\0{file_sha}\n".encode("utf-8"))
        files.append({"rel_path": rel, "bytes": size, "sha256": file_sha})
    return tree_hasher.hexdigest(), files, total_bytes


def freeze_prd_directory(
    state_dir: Path,
    source_dir: Path,
    *,
    bundle_name: str = "prd",
) -> dict[str, Any]:
    """Freeze a PRD directory (Markdown, images, relative assets) once by content digest.

    Multiple lanes reuse the single read-only physical copy instead of copying
    hundreds of MiB into each worktree.
    """
    src = Path(source_dir).expanduser().resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"PRD source directory does not exist: {src}")
    safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in bundle_name).strip(".-") or "prd"
    digest, files, total_bytes = _hash_tree(src)
    bundle_root = Path(state_dir).resolve() / "artifacts" / "prd-bundles" / safe_name / digest[:16]
    content_root = bundle_root / "content"
    manifest_path = bundle_root / "manifest.json"

    lock_file = bundle_root.parent / f".{digest[:16]}.lock"
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with locked_path(lock_file):
        reused = manifest_path.is_file() and content_root.is_dir()
        if not reused:
            staging = bundle_root.parent / f".staging-{digest[:16]}-{os.getpid()}"
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            staging_content = staging / "content"
            staging_content.mkdir(parents=True, exist_ok=True)
            for item in files:
                rel = item["rel_path"]
                dst = staging_content / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src / rel, dst)
            manifest = {
                "schema_version": PRD_BUNDLE_SCHEMA_VERSION,
                "bundle_name": safe_name,
                "digest": digest,
                "source_dir": str(src),
                "file_count": len(files),
                "total_bytes": total_bytes,
                "files": files,
            }
            atomic_write_text(
                staging / "manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            )
            if not bundle_root.exists():
                staging.rename(bundle_root)
            else:
                shutil.rmtree(staging, ignore_errors=True)
                reused = True

    return {
        "schema_version": PRD_BUNDLE_SCHEMA_VERSION,
        "bundle_name": safe_name,
        "digest": digest,
        "bundle_root": str(bundle_root),
        "content_root": str(content_root),
        "manifest_path": str(manifest_path),
        "file_count": len(files),
        "total_bytes": total_bytes,
        "reused": reused,
    }


def attach_frozen_prd_readonly(content_root: Path, target_link: Path) -> Path:
    """Expose the single frozen PRD bundle inside a lane workspace via symlink (zero extra copies)."""
    src = Path(content_root).resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"frozen PRD content root missing: {src}")
    link = Path(target_link)
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink():
        if link.resolve(strict=False) == src:
            return link
        link.unlink()
    elif link.exists():
        raise FileExistsError(f"cannot replace non-symlink path with PRD link: {link}")
    link.symlink_to(src, target_is_directory=True)
    return link


__all__ = [
    "PRD_BUNDLE_SCHEMA_VERSION",
    "attach_frozen_prd_readonly",
    "freeze_prd_directory",
    "role_is_baseline_readonly_planner",
    "role_is_pure_report_judge",
    "should_defer_eager_workdir",
]
