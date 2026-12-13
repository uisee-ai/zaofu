"""Filesystem metering and summary aggregation for retention inventory."""

from __future__ import annotations

import json
import os
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any


STORAGE_ESTIMATION_LIMITATIONS = (
    "sparse_files_may_have_physical_bytes_less_than_logical_bytes",
    "filesystem_compression_and_cow_reflink_shared_blocks_cannot_be_proven_from_stat_blocks_alone",
)


class StorageMeter:
    """Measure logical, deduplicated physical, and hardlink-shared bytes via lstat."""

    def __init__(self) -> None:
        self._seen_inodes: set[tuple[int, int]] = set()

    def measure(self, path: Path) -> tuple[int, int, int]:
        try:
            st = path.lstat()
        except OSError:
            return 0, 0, 0
        logical = int(st.st_size)
        raw_physical = int(st.st_blocks) * 512 if hasattr(st, "st_blocks") else logical
        inode_key = (int(st.st_dev), int(st.st_ino))
        if inode_key in self._seen_inodes:
            return logical, 0, raw_physical
        self._seen_inodes.add(inode_key)
        return logical, raw_physical, 0


def storage_accounting_metadata() -> dict[str, Any]:
    return {
        "hardlink_dedup": "per_device_inode_first_seen",
        "symlink_policy": "lstat_link_only_no_external_traversal",
        "estimation_limitations": list(STORAGE_ESTIMATION_LIMITATIONS),
    }


def measure_group(paths: Iterable[Path], meter: StorageMeter) -> tuple[int, int, int]:
    logical_total = 0
    physical_total = 0
    shared_total = 0
    for path in paths:
        logical, physical, shared = meter.measure(path)
        logical_total += logical
        physical_total += physical
        shared_total += shared
    return logical_total, physical_total, shared_total


def iter_entries(root: Path) -> Iterable[Path]:
    """Walk regular directories without following symlinks; yield symlink dirs as leaves."""
    for current, dirs, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        kept_dirs: list[str] = []
        symlink_dirs: list[str] = []
        for name in sorted(dirs):
            if (current_path / name).is_symlink():
                symlink_dirs.append(name)
            else:
                kept_dirs.append(name)
        dirs[:] = kept_dirs
        for name in sorted([*files, *symlink_dirs]):
            yield current_path / name


def make_item(
    *,
    path: str,
    category: str,
    status: str,
    reason: str,
    file_count: int,
    byte_count: int,
    physical_bytes: int | None = None,
    shared_bytes: int = 0,
) -> dict[str, Any]:
    logical = int(byte_count)
    physical = logical if physical_bytes is None else int(physical_bytes)
    return {
        "path": path,
        "category": category,
        "status": status,
        "reason": reason,
        "file_count": int(file_count),
        "bytes": logical,
        "logical_bytes": logical,
        "physical_bytes": physical,
        "shared_bytes": int(shared_bytes),
    }


def coalesce_items(
    items: list[dict[str, Any]],
    *,
    w_rel_prefix: str = "workdirs",
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    w_parts = PurePosixPath(w_rel_prefix).parts
    w_depth = len(w_parts)
    for item in items:
        path = str(item["path"])
        category = str(item["category"])
        status = str(item["status"])
        reason = str(item["reason"])
        group_path = path
        if category in {"audit_required_sidecar", "sidecar", "provider_transcript", "unknown"}:
            parts = PurePosixPath(path).parts
            in_workdirs = bool(w_depth and len(parts) > w_depth and parts[:w_depth] == w_parts)
            if in_workdirs:
                if parts[w_depth] == "tasks" and len(parts) >= w_depth + 4:
                    base = "/".join(parts[: w_depth + 4])
                else:
                    base = "/".join(parts[: w_depth + 1])
                group_path = (
                    f"{base}/**/provider-transcripts"
                    if category == "provider_transcript"
                    else f"{base}/**"
                )
            elif parts:
                group_path = f"{parts[0]}/**"
        key = (group_path, category, status, reason)
        row = grouped.setdefault(key, make_item(
            path=group_path,
            category=category,
            status=status,
            reason=reason,
            file_count=0,
            byte_count=0,
            physical_bytes=0,
            shared_bytes=0,
        ))
        row["file_count"] += int(item.get("file_count") or 0)
        row["bytes"] += int(item.get("bytes") or 0)
        row["logical_bytes"] += int(item.get("logical_bytes", item.get("bytes")) or 0)
        row["physical_bytes"] += int(item.get("physical_bytes") or 0)
        row["shared_bytes"] += int(item.get("shared_bytes") or 0)
    return sorted(
        grouped.values(),
        key=lambda item: (
            str(item["status"]),
            str(item["category"]),
            str(item["path"]),
            str(item["reason"]),
        ),
    )


def category_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    summary: dict[str, dict[str, int]] = defaultdict(lambda: {
        "file_count": 0,
        "bytes": 0,
        "logical_bytes": 0,
        "physical_bytes": 0,
        "shared_bytes": 0,
        "eligible_file_count": 0,
        "eligible_bytes": 0,
        "protected_file_count": 0,
        "protected_bytes": 0,
        "blocked_file_count": 0,
        "blocked_bytes": 0,
    })
    for item in items:
        row = summary[str(item["category"])]
        count = int(item.get("file_count") or 0)
        size = int(item.get("bytes") or 0)
        logical = int(item.get("logical_bytes", size) or 0)
        physical = int(item.get("physical_bytes") or 0)
        shared = int(item.get("shared_bytes") or 0)
        status = str(item.get("status") or "blocked")
        row["file_count"] += count
        row["bytes"] += size
        row["logical_bytes"] += logical
        row["physical_bytes"] += physical
        row["shared_bytes"] += shared
        row[f"{status}_file_count"] += count
        row[f"{status}_bytes"] += size
    return {key: summary[key] for key in sorted(summary)}


def totals_summary(items: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "file_count": sum(int(item.get("file_count") or 0) for item in items),
        "bytes": sum(int(item.get("bytes") or 0) for item in items),
        "logical_bytes": sum(int(item.get("logical_bytes", item.get("bytes")) or 0) for item in items),
        "physical_bytes": sum(int(item.get("physical_bytes") or 0) for item in items),
        "shared_bytes": sum(int(item.get("shared_bytes") or 0) for item in items),
        "eligible_file_count": sum(
            int(item.get("file_count") or 0)
            for item in items
            if item.get("status") == "eligible"
        ),
        "estimated_reclaim_bytes": sum(
            int(item.get("bytes") or 0)
            for item in items
            if item.get("status") == "eligible"
        ),
        "protected_bytes": sum(
            int(item.get("bytes") or 0)
            for item in items
            if item.get("status") == "protected"
        ),
        "blocked_bytes": sum(
            int(item.get("bytes") or 0)
            for item in items
            if item.get("status") == "blocked"
        ),
    }


_TRANSCRIPT_MARKERS = frozenset({
    "operator/threads",
    "transcripts",
})


def is_provider_transcript(rel: str) -> bool:
    lowered = rel.lower()
    if any(lowered == marker or lowered.startswith(f"{marker}/") for marker in _TRANSCRIPT_MARKERS):
        return True
    return bool(
        "/sessions/" in lowered
        or "/transcripts/" in lowered
        or "/rollout-" in lowered
        or lowered.endswith("/transcript.jsonl")
        or lowered.endswith("/transcript.json")
    )


def path_or_descendant_referenced(path: str, refs: set[str]) -> bool:
    prefix = path.rstrip("/") + "/"
    return any(ref == path or ref.startswith(prefix) for ref in refs)


def _read_json_mapping(path: Path) -> Mapping[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, Mapping) else None


def classify_task_workdirs_tree(
    *,
    root: Path,
    tasks_dir: Path,
    w_rel_prefix: str,
    w_inside_root: bool,
    active_task_ids: set[str],
    active_refs: set[str],
    forced_blocked: Mapping[str, str],
    meter: StorageMeter,
) -> tuple[list[dict[str, Any]], set[str]]:
    rows: list[dict[str, Any]] = []
    consumed: set[str] = set()
    claimed_paths: set[Path] = set()
    for run_dir in sorted(tasks_dir.iterdir(), key=lambda p: p.name):
        if run_dir.is_symlink() or not run_dir.is_dir():
            continue
        for task_dir in sorted(run_dir.iterdir(), key=lambda p: p.name):
            if task_dir.is_symlink() or not task_dir.is_dir():
                continue
            for gen_dir in sorted(task_dir.iterdir(), key=lambda p: p.name):
                if gen_dir.is_symlink() or not gen_dir.is_dir():
                    continue
                rel_gen = f"{w_rel_prefix}/tasks/{run_dir.name}/{task_dir.name}/{gen_dir.name}"
                files = list(iter_entries(gen_dir))
                claimed_paths.update(files)
                if w_inside_root:
                    consumed.update(p.relative_to(root).as_posix() for p in files)
                rel_by_path = {
                    p: f"{rel_gen}/{p.relative_to(gen_dir).as_posix()}"
                    for p in files
                }
                transcripts = [p for p in files if is_provider_transcript(rel_by_path[p])]
                ordinary = [p for p in files if p not in transcripts]
                meta_obj = _read_json_mapping(gen_dir / "meta.json")
                task_id = str(meta_obj.get("task_id") or "").strip() if meta_obj else ""
                active = (
                    (bool(task_id) and task_id in active_task_ids)
                    or path_or_descendant_referenced(rel_gen, active_refs)
                )
                if forced_blocked.get(f"{rel_gen}/meta.json") or meta_obj is None:
                    category, status, reason = "unknown", "blocked", "workdir_manifest_parse_failed"
                elif active:
                    category, status, reason = "active_workdir", "protected", "active_role_or_task_reference"
                else:
                    category, status, reason = "recoverable_workdir", "protected", "workdir_may_be_resumable"
                if ordinary:
                    logical, physical, shared = measure_group(ordinary, meter)
                    rows.append(make_item(
                        path=f"{rel_gen}/**",
                        category=category,
                        status=status,
                        reason=reason,
                        file_count=len(ordinary),
                        byte_count=logical,
                        physical_bytes=physical,
                        shared_bytes=shared,
                    ))
                if transcripts:
                    logical, physical, shared = measure_group(transcripts, meter)
                    rows.append(make_item(
                        path=f"{rel_gen}/**/provider-transcripts",
                        category="provider_transcript",
                        status="protected",
                        reason="provider_transcript_audit_required",
                        file_count=len(transcripts),
                        byte_count=logical,
                        physical_bytes=physical,
                        shared_bytes=shared,
                    ))
    for stray in iter_entries(tasks_dir):
        if stray in claimed_paths:
            continue
        if w_inside_root:
            consumed.add(stray.relative_to(root).as_posix())
        logical, physical, shared = meter.measure(stray)
        rel_stray = f"{w_rel_prefix}/tasks/{stray.relative_to(tasks_dir).as_posix()}"
        rows.append(make_item(
            path=rel_stray,
            category="unknown",
            status="blocked",
            reason="retention_class_unproven",
            file_count=1,
            byte_count=logical,
            physical_bytes=physical,
            shared_bytes=shared,
        ))
    return rows, consumed


def classify_candidate_dir(
    *,
    root: Path,
    cand_dir: Path,
    manifest_blocked: bool,
    meter: StorageMeter,
) -> tuple[list[dict[str, Any]], set[str]]:
    rel_root = cand_dir.relative_to(root).as_posix()
    files = list(iter_entries(cand_dir))
    consumed = {path.relative_to(root).as_posix() for path in files}
    manifest_obj = _read_json_mapping(cand_dir / "manifest.json")
    has_worktree = (cand_dir / "worktree").is_dir()
    if manifest_blocked or (manifest_obj is None and not has_worktree):
        category, status, reason = "unknown", "blocked", "candidate_manifest_unproven"
    else:
        category, status, reason = "active_candidate", "protected", "active_candidate_protected"
    rows: list[dict[str, Any]] = []
    if files:
        logical, physical, shared = measure_group(files, meter)
        rows.append(make_item(
            path=f"{rel_root}/**",
            category=category,
            status=status,
            reason=reason,
            file_count=len(files),
            byte_count=logical,
            physical_bytes=physical,
            shared_bytes=shared,
        ))
    return rows, consumed


__all__ = [
    "STORAGE_ESTIMATION_LIMITATIONS",
    "StorageMeter",
    "category_summary",
    "classify_candidate_dir",
    "classify_task_workdirs_tree",
    "coalesce_items",
    "is_provider_transcript",
    "iter_entries",
    "make_item",
    "measure_group",
    "path_or_descendant_referenced",
    "storage_accounting_metadata",
    "totals_summary",
]
