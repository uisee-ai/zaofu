"""Read-only, fail-closed retention inventory for one runtime state tree."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from zf.runtime.retention_storage import (
    StorageMeter as _StorageMeter,
    category_summary as _category_summary,
    classify_candidate_dir as _classify_candidate_dir,
    classify_task_workdirs_tree as _classify_task_workdirs_tree,
    coalesce_items as _coalesce_items,
    is_provider_transcript as _is_provider_transcript,
    iter_entries as _iter_entries,
    make_item as _item,
    measure_group as _measure_group,
    path_or_descendant_referenced as _path_or_descendant_referenced,
    storage_accounting_metadata as _storage_accounting_metadata,
    totals_summary as _totals,
)
from zf.runtime.sidecar_refs import (
    KNOWN_SIDECAR_ROOTS,
    SidecarRefError,
    iter_sidecar_ref_descriptors,
    normalize_sidecar_ref_descriptor,
)


SCHEMA_VERSION = "runtime-retention-inventory.v1"

_EVENT_TERMINAL_TYPES = frozenset({
    "workdir.retired",
    "autoscale.scale_down.completed",
    "run.completed",
    "run.cancelled",
    "run.abandoned",
    "run.goal.completed",
    "run.goal.blocked",
    "workflow.operation.settled",
    "workflow.operation.failed",
    "workflow.operation.blocked",
    "workflow.operation.superseded",
    "workflow.operation.cancelled",
})
_ACTIVE_REFERENCE_TYPES = frozenset({
    "task.dispatched",
    "fanout.child.dispatched",
    "fanout.synth.dispatched",
    "workflow.operation.requested",
    "workflow.operation.reserved",
    "workflow.operation.started",
    "workflow.operation.retry_started",
    "workflow.operation.interrupted",
    "human.escalate",
    "approval.requested",
    "plan.approval.requested",
    "run.manager.action.effect.pending",
    "run.manager.action.blocked",
})
_CANONICAL_TOP_LEVEL = frozenset({
    "actions",
    "attestations",
    "config",
    "dispatch-terminal-ledger.json",
    "feature_list.json",
    "goal-dossiers",
    "kanban",
    "kanban.json",
    "last-shutdown",
    "memory",
    "refs",
    "role_sessions.yaml",
    "runs",
    "session.yaml",
    "skills.lock.json",
    "state",
    "task-attempts",
    "task_attempts.json",
    "terminal-cost.jsonl",
    "terminal-resource-registry.v1.json",
    "web-actions",
})
_AUDIT_TOP_LEVEL_DIRS = frozenset({
    "autoresearch",
    "briefings",
    "fanouts",
    "resume_packets",
    "task_docs",
    "workflow-requests",
})
_COORDINATION_TOP_LEVEL_DIRS = frozenset({
    "locks",
    "private",
    "processes",
    "steer",
})
_ACTIVE_ATTEMPT_STATUSES = frozenset({"prepared", "delivering", "sent"})
_REBUILDABLE_TOP_LEVEL_DIRS = frozenset({
    "hooks",
    "instructions",
    "runtime-skills",
    "tmp",
})
_REBUILDABLE_TOP_LEVEL_FILES = frozenset({
    "cost.jsonl",
    "event_index.json",
    "kanban-terminal-index.json",
    "pane_bindings.json",
    "progress.md",
    "runtime_consumers.json",
})
_AUDIT_RETENTION_CLASSES = frozenset({
    "audit_required",
    "handoff_required",
    "workflow_required",
    "required",
})
_ACTIVE_ROLE_STATES = frozenset({
    "active",
    "busy",
    "blocked",
    "working",
    "refreshing",
    "stopping",
})
_TERMINAL_TASK_STATES = frozenset({"done", "cancelled", "archived"})


def build_retention_inventory(
    state_dir: Path,
    *,
    workdirs_root: Path | None = None,
) -> dict[str, Any]:
    """Classify files without writing state, caches, locks, or timestamps."""

    root = Path(state_dir).expanduser().resolve()
    effective_w = (
        Path(workdirs_root).expanduser().resolve()
        if workdirs_root is not None
        else (root / "workdirs").resolve(strict=False)
    )
    if not root.exists() or not root.is_dir():
        return _missing_state_projection(root, workdirs_root=effective_w)

    try:
        w_rel_prefix = effective_w.relative_to(root).as_posix()
        w_inside_root = True
    except ValueError:
        w_rel_prefix = "workdirs"
        w_inside_root = False

    event_scan = _scan_events(root, workdirs_root=effective_w, w_rel_prefix=w_rel_prefix)
    canonical_scan = _scan_canonical_state(
        root,
        workdirs_root=effective_w,
        w_rel_prefix=w_rel_prefix,
    )
    parse_issues = [*event_scan["issues"], *canonical_scan["issues"]]
    truth_scan_complete = not any(
        bool(issue.get("truth_scan_incomplete")) for issue in parse_issues
    )
    all_refs = set(event_scan["all_refs"]) | set(canonical_scan["all_refs"])
    active_refs = set(event_scan["active_refs"]) | set(canonical_scan["active_refs"])
    descriptors = dict(event_scan["descriptors"])
    active_assignees = set(canonical_scan["active_assignees"])
    active_task_ids = set(canonical_scan["active_task_ids"])
    role_meta = dict(canonical_scan["role_meta"])
    workdir_lifecycle = dict(event_scan["workdir_lifecycle"])

    items: list[dict[str, Any]] = []
    consumed: set[str] = set()
    meter = _StorageMeter()
    forced_blocked = _manifest_parse_failures(
        root,
        workdirs_root=effective_w,
        w_rel_prefix=w_rel_prefix,
        w_inside_root=w_inside_root,
    )
    parse_issues.extend({
        "code": "manifest_parse_failed",
        "path": path,
        "truth_scan_incomplete": False,
    } for path in forced_blocked)

    if effective_w.exists() and effective_w.is_dir() and not effective_w.is_symlink():
        for entry in sorted(effective_w.iterdir(), key=lambda path: path.name):
            if entry.is_symlink() or not entry.is_dir():
                if not w_inside_root:
                    logical, physical, shared = meter.measure(entry)
                    items.append(_item(
                        path=f"{w_rel_prefix}/{entry.name}",
                        category="unknown",
                        status="blocked",
                        reason="retention_class_unproven",
                        file_count=1,
                        byte_count=logical,
                        physical_bytes=physical,
                        shared_bytes=shared,
                    ))
                continue
            if entry.name == "tasks":
                task_items, task_paths = _classify_task_workdirs_tree(
                    root=root,
                    tasks_dir=entry,
                    w_rel_prefix=w_rel_prefix,
                    w_inside_root=w_inside_root,
                    active_task_ids=active_task_ids,
                    active_refs=active_refs,
                    forced_blocked=forced_blocked,
                    meter=meter,
                )
                items.extend(task_items)
                if w_inside_root:
                    consumed.update(task_paths)
                continue
            workdir_items, paths = _classify_workdir(
                root=root,
                workdir=entry,
                rel_root=f"{w_rel_prefix}/{entry.name}",
                w_inside_root=w_inside_root,
                role_meta=role_meta,
                active_assignees=active_assignees,
                lifecycle=workdir_lifecycle,
                active_refs=active_refs,
                truth_scan_complete=truth_scan_complete,
                manifest_blocked=bool(
                    forced_blocked.get(f"{w_rel_prefix}/{entry.name}/meta.json")
                ),
                meter=meter,
            )
            items.extend(workdir_items)
            if w_inside_root:
                consumed.update(paths)

    candidates_root = root / "candidates"
    if candidates_root.exists() and candidates_root.is_dir() and not candidates_root.is_symlink():
        for cand_dir in sorted(candidates_root.iterdir(), key=lambda path: path.name):
            if cand_dir.is_symlink() or not cand_dir.is_dir():
                continue
            cand_items, cand_paths = _classify_candidate_dir(
                root=root,
                cand_dir=cand_dir,
                manifest_blocked=bool(
                    forced_blocked.get(f"candidates/{cand_dir.name}/manifest.json")
                ),
                meter=meter,
            )
            items.extend(cand_items)
            consumed.update(cand_paths)

    for path in _iter_entries(root):
        rel = path.relative_to(root).as_posix()
        if rel in consumed:
            continue
        logical, physical, shared = meter.measure(path)
        category, status, reason = _classify_file(
            rel=rel,
            descriptors=descriptors,
            all_refs=all_refs,
            truth_scan_complete=truth_scan_complete,
        )
        if rel in forced_blocked:
            category, status, reason = "unknown", "blocked", forced_blocked[rel]
        items.append(_item(
            path=rel,
            category=category,
            status=status,
            reason=reason,
            file_count=1,
            byte_count=logical,
            physical_bytes=physical,
            shared_bytes=shared,
        ))

    existing = {path.relative_to(root).as_posix() for path in _iter_entries(root)}
    dangling = sorted(ref for ref in descriptors if ref not in existing)
    for ref in dangling:
        items.append(_item(
            path=ref,
            category="unknown",
            status="blocked",
            reason="dangling_sidecar_ref",
            file_count=0,
            byte_count=0,
        ))
        parse_issues.append({
            "code": "dangling_sidecar_ref",
            "path": ref,
            "truth_scan_incomplete": False,
        })

    if not truth_scan_complete:
        items = [
            {
                **item,
                "status": "blocked",
                "reason": "truth_reference_scan_incomplete",
            }
            if item["status"] == "eligible"
            else item
            for item in items
        ]

    items = _coalesce_items(items, w_rel_prefix=w_rel_prefix)
    categories = _category_summary(items)
    totals = _totals(items)
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "dry-run",
        "status": "degraded" if parse_issues else "ready",
        "state_dir": str(root),
        "workdirs_root": str(effective_w),
        "delete_supported": False,
        "truth_reference_scan_complete": truth_scan_complete,
        "totals": totals,
        "categories": categories,
        "candidates": [item for item in items if item["status"] == "eligible"],
        "protected": [item for item in items if item["status"] == "protected"],
        "blocked": [item for item in items if item["status"] == "blocked"],
        "issues": sorted(
            parse_issues,
            key=lambda issue: (
                str(issue.get("path") or ""),
                str(issue.get("code") or ""),
            ),
        ),
        "storage_accounting": _storage_accounting_metadata(),
        "policy": {
            "truth_sources": [
                "events.jsonl + events/*.jsonl",
                "kanban.json",
                "feature_list.json",
                "session.yaml",
                "role_sessions.yaml",
                "task_attempts.json",
            ],
            "eligible_classes": [
                "unreferenced_rebuildable_projection",
                "proven_terminal_workdir_non_transcript",
            ],
            "fail_closed": True,
            "provider_transcripts_default": "audit_required",
        },
    }


def _scan_events(
    root: Path,
    *,
    workdirs_root: Path | None = None,
    w_rel_prefix: str = "workdirs",
) -> dict[str, Any]:
    paths = sorted((root / "events").rglob("*.jsonl")) if (root / "events").exists() else []
    active = root / "events.jsonl"
    if active.exists():
        paths.append(active)
    all_refs: set[str] = set()
    active_refs: set[str] = set()
    descriptors: dict[str, dict[str, Any]] = {}
    issues: list[dict[str, Any]] = []
    workdir_lifecycle: dict[str, str] = {}
    for path in paths:
        rel = path.relative_to(root).as_posix()
        try:
            handle = path.open("r", encoding="utf-8")
        except OSError as exc:
            issues.append({
                "code": "event_segment_unreadable",
                "path": rel,
                "detail": str(exc),
                "truth_scan_incomplete": True,
            })
            continue
        with handle:
            for line_no, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    decoded = json.loads(line)
                except json.JSONDecodeError as exc:
                    issues.append({
                        "code": "event_line_invalid_json",
                        "path": f"{rel}:{line_no}",
                        "detail": str(exc),
                        "truth_scan_incomplete": True,
                    })
                    continue
                event = decoded.get("event") if isinstance(decoded, Mapping) and isinstance(decoded.get("event"), Mapping) else decoded
                if not isinstance(event, Mapping) or not isinstance(event.get("type"), str):
                    issues.append({
                        "code": "event_line_invalid_shape",
                        "path": f"{rel}:{line_no}",
                        "truth_scan_incomplete": True,
                    })
                    continue
                event_type = str(event.get("type") or "")
                payload = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
                for descriptor in iter_sidecar_ref_descriptors(payload):
                    ref = str(descriptor.get("ref") or "")
                    if ref:
                        descriptors[ref] = dict(descriptor)
                        all_refs.add(ref)
                for invalid in _invalid_descriptors(payload):
                    issues.append({
                        "code": "sidecar_descriptor_invalid",
                        "path": f"{rel}:{line_no}",
                        "detail": invalid,
                        "truth_scan_incomplete": True,
                    })
                event_refs = _path_refs(
                    payload,
                    root,
                    workdirs_root=workdirs_root,
                    w_rel_prefix=w_rel_prefix,
                )
                all_refs.update(event_refs)
                if event_type in _ACTIVE_REFERENCE_TYPES:
                    active_refs.update(event_refs)
                if event_type in {"workdir.retired", "workdir.retire_failed"}:
                    instance_id = str(payload.get("instance_id") or payload.get("role") or "")
                    if instance_id:
                        workdir_lifecycle[instance_id] = event_type
    return {
        "all_refs": all_refs,
        "active_refs": active_refs,
        "descriptors": descriptors,
        "issues": issues,
        "workdir_lifecycle": workdir_lifecycle,
    }


def _scan_canonical_state(
    root: Path,
    *,
    workdirs_root: Path | None = None,
    w_rel_prefix: str = "workdirs",
) -> dict[str, Any]:
    all_refs: set[str] = set()
    active_refs: set[str] = set()
    active_assignees: set[str] = set()
    active_task_ids: set[str] = set()
    role_meta: dict[str, dict[str, Any]] = {}
    issues: list[dict[str, Any]] = []

    for name in ("kanban.json", "feature_list.json"):
        path = root / name
        if not path.exists():
            continue
        value, issue = _read_json(path, root)
        if issue:
            issues.append(issue)
            continue
        refs = _path_refs(value, root, workdirs_root=workdirs_root, w_rel_prefix=w_rel_prefix)
        all_refs.update(refs)
        active_refs.update(refs)
        if name == "kanban.json":
            tasks = _task_rows(value)
            for task in tasks:
                if str(task.get("status") or "") in _TERMINAL_TASK_STATES:
                    continue
                task_id = str(task.get("id") or "").strip()
                if task_id:
                    active_task_ids.add(task_id)
                assignee = str(task.get("assigned_to") or "").strip()
                if assignee:
                    active_assignees.add(assignee)

    attempts_path = root / "task_attempts.json"
    if attempts_path.exists():
        value, issue = _read_json(attempts_path, root)
        if issue:
            issues.append(issue)
        elif isinstance(value, Mapping):
            all_refs.update(_path_refs(
                value, root, workdirs_root=workdirs_root, w_rel_prefix=w_rel_prefix,
            ))
            attempts_map = value.get("attempts")
            rows = (
                list(attempts_map.values())
                if isinstance(attempts_map, Mapping)
                else (attempts_map if isinstance(attempts_map, list) else [])
            )
            for row in rows:
                if not isinstance(row, Mapping):
                    continue
                status = str(row.get("status") or "").lower()
                if status not in _ACTIVE_ATTEMPT_STATUSES:
                    continue
                active_refs.update(_path_refs(
                    row, root, workdirs_root=workdirs_root, w_rel_prefix=w_rel_prefix,
                ))
                inst = str(row.get("instance_id") or "").strip()
                if inst:
                    active_assignees.add(inst)
                tid = str(row.get("task_id") or "").strip()
                if tid:
                    active_task_ids.add(tid)

    for name in ("session.yaml", "role_sessions.yaml"):
        path = root / name
        if not path.exists():
            continue
        value, issue = _read_yaml(path, root)
        if issue:
            issues.append(issue)
            continue
        all_refs.update(_path_refs(
            value, root, workdirs_root=workdirs_root, w_rel_prefix=w_rel_prefix,
        ))
        if name == "session.yaml":
            active_refs.update(_path_refs(
                value, root, workdirs_root=workdirs_root, w_rel_prefix=w_rel_prefix,
            ))
            continue
        raw_meta = value.get("instance_meta") if isinstance(value, Mapping) else {}
        if isinstance(raw_meta, Mapping):
            role_meta = {
                str(instance): dict(meta) if isinstance(meta, Mapping) else {}
                for instance, meta in raw_meta.items()
            }
        for instance, meta in role_meta.items():
            heartbeat = meta.get("last_heartbeat_payload")
            heartbeat = heartbeat if isinstance(heartbeat, Mapping) else {}
            state = str(heartbeat.get("state") or meta.get("status") or "").lower()
            current_task = str(heartbeat.get("current_task_id") or "").strip()
            if state in _ACTIVE_ROLE_STATES or current_task:
                active_assignees.add(instance)
                if current_task:
                    active_task_ids.add(current_task)
                active_refs.update(_path_refs(
                    meta, root, workdirs_root=workdirs_root, w_rel_prefix=w_rel_prefix,
                ))
    return {
        "all_refs": all_refs,
        "active_refs": active_refs,
        "active_assignees": active_assignees,
        "active_task_ids": active_task_ids,
        "role_meta": role_meta,
        "issues": issues,
    }


def _classify_workdir(
    *,
    root: Path,
    workdir: Path,
    rel_root: str,
    w_inside_root: bool,
    role_meta: Mapping[str, Mapping[str, Any]],
    active_assignees: set[str],
    lifecycle: Mapping[str, str],
    active_refs: set[str],
    truth_scan_complete: bool,
    manifest_blocked: bool,
    meter: _StorageMeter,
) -> tuple[list[dict[str, Any]], set[str]]:
    instance_id = workdir.name
    files = list(_iter_entries(workdir))
    consumed = {path.relative_to(root).as_posix() for path in files} if w_inside_root else set()
    rel_by_path = {
        path: f"{rel_root}/{path.relative_to(workdir).as_posix()}"
        for path in files
    }
    transcript_files = [path for path in files if _is_provider_transcript(rel_by_path[path])]
    ordinary = [path for path in files if path not in transcript_files]
    meta = role_meta.get(instance_id, {})
    heartbeat = meta.get("last_heartbeat_payload") if isinstance(meta, Mapping) else {}
    heartbeat = heartbeat if isinstance(heartbeat, Mapping) else {}
    heartbeat_state = str(heartbeat.get("state") or "").lower()
    current_task = str(heartbeat.get("current_task_id") or "").strip()
    active = (
        instance_id in active_assignees
        or bool(current_task)
        or heartbeat_state in _ACTIVE_ROLE_STATES
        or _path_or_descendant_referenced(rel_root, active_refs)
    )
    retired = (
        str(meta.get("status") or "").lower() == "retired"
        and lifecycle.get(instance_id) == "workdir.retired"
    )
    meta_path = workdir / "meta.json"
    meta_valid = True
    if meta_path.exists():
        value, issue = _read_json(
            meta_path,
            root if w_inside_root else workdir.parent,
            truth_scan_incomplete=False,
        )
        meta_valid = not issue and isinstance(value, Mapping)
    elif (workdir / "project").exists():
        meta_valid = False
    else:
        # Lightweight role runtime dir (e.g. Task Pipeline lane whose git worktree
        # lives under workdirs/tasks/... rather than workdirs/<role>/project).
        meta_valid = not manifest_blocked
    if manifest_blocked or not meta_valid:
        category, status, reason = "unknown", "blocked", "workdir_manifest_parse_failed"
    elif active:
        category, status, reason = "active_workdir", "protected", "active_role_or_task_reference"
    elif retired and meta_valid and truth_scan_complete:
        category, status, reason = "terminal_workdir", "eligible", "retired_role_and_workdir_proven"
    elif lifecycle.get(instance_id) == "workdir.retire_failed" or not retired:
        category, status, reason = "recoverable_workdir", "protected", "workdir_may_be_resumable"
    else:
        category, status, reason = "terminal_workdir", "blocked", "terminal_workdir_manifest_unproven"
    rows: list[dict[str, Any]] = []
    if ordinary:
        logical, physical, shared = _measure_group(ordinary, meter)
        rows.append(_item(
            path=f"{rel_root}/**",
            category=category,
            status=status,
            reason=reason,
            file_count=len(ordinary),
            byte_count=logical,
            physical_bytes=physical,
            shared_bytes=shared,
        ))
    if transcript_files:
        logical, physical, shared = _measure_group(transcript_files, meter)
        rows.append(_item(
            path=f"{rel_root}/**/provider-transcripts",
            category="provider_transcript",
            status="protected",
            reason="provider_transcript_audit_required",
            file_count=len(transcript_files),
            byte_count=logical,
            physical_bytes=physical,
            shared_bytes=shared,
        ))
    return rows, consumed


def _classify_file(
    *,
    rel: str,
    descriptors: Mapping[str, Mapping[str, Any]],
    all_refs: set[str],
    truth_scan_complete: bool,
) -> tuple[str, str, str]:
    path = PurePosixPath(rel)
    top = path.parts[0] if path.parts else rel
    if rel == "events.jsonl" or (top == "events" and rel.endswith(".jsonl")):
        return "event_log", "protected", "append_only_event_truth"
    if rel.endswith(".lock") or rel == "loop.lock" or top in _COORDINATION_TOP_LEVEL_DIRS:
        return "runtime_coordination", "protected", "runtime_coordination_file"
    if _is_provider_transcript(rel):
        return "provider_transcript", "protected", "provider_transcript_audit_required"
    if top in _AUDIT_TOP_LEVEL_DIRS:
        return "audit_required_sidecar", "protected", "runtime_audit_context"
    if top in KNOWN_SIDECAR_ROOTS:
        descriptor = descriptors.get(rel, {})
        retention = descriptor.get("retention") if isinstance(descriptor, Mapping) else {}
        retention = retention if isinstance(retention, Mapping) else {}
        retention_class = str(retention.get("class") or "audit_required")
        if retention_class in _AUDIT_RETENTION_CLASSES:
            return "audit_required_sidecar", "protected", f"retention:{retention_class}"
        if rel in all_refs:
            return "sidecar", "protected", "referenced_by_event_truth"
        return "sidecar", "blocked", "orphan_sidecar_retention_unproven"
    if rel == "events/manifest.json":
        if rel in all_refs:
            return "rebuildable_projection", "protected", "projection_referenced_by_truth"
        return "rebuildable_projection", "eligible", "event_manifest_rebuildable"
    if top == "projections" or top in _REBUILDABLE_TOP_LEVEL_DIRS or rel in _REBUILDABLE_TOP_LEVEL_FILES:
        if rel in all_refs:
            return "rebuildable_projection", "protected", "projection_referenced_by_truth"
        if not truth_scan_complete:
            return "rebuildable_projection", "blocked", "truth_reference_scan_incomplete"
        return "rebuildable_projection", "eligible", "unreferenced_rebuildable_projection"
    if top == "logs":
        if rel.endswith(".1") or ".bak." in rel:
            return "rebuildable_projection", "eligible", "rotated_log_archive"
        return "rebuildable_projection", "blocked", "log_retention_policy_unproven"
    if top in _CANONICAL_TOP_LEVEL or rel in _CANONICAL_TOP_LEVEL:
        return "canonical_store", "protected", "canonical_runtime_state"
    return "unknown", "blocked", "retention_class_unproven"


def _manifest_parse_failures(
    root: Path,
    *,
    workdirs_root: Path | None = None,
    w_rel_prefix: str = "workdirs",
    w_inside_root: bool = True,
) -> dict[str, str]:
    failures: dict[str, str] = {}
    for path in _iter_entries(root):
        if path.is_symlink():
            continue
        rel = path.relative_to(root).as_posix()
        if path.name not in {"manifest.json", "meta.json"}:
            continue
        if not (
            rel.startswith("workdirs/")
            or (w_inside_root and rel.startswith(f"{w_rel_prefix}/"))
            or rel.startswith("candidates/")
            or rel == "events/manifest.json"
        ):
            continue
        _value, issue = _read_json(path, root, truth_scan_incomplete=False)
        if issue:
            failures[rel] = "manifest_parse_failed"
    if (
        workdirs_root is not None
        and not w_inside_root
        and workdirs_root.exists()
        and workdirs_root.is_dir()
        and not workdirs_root.is_symlink()
    ):
        for path in _iter_entries(workdirs_root):
            if path.is_symlink() or path.name not in {"manifest.json", "meta.json"}:
                continue
            rel = f"{w_rel_prefix}/{path.relative_to(workdirs_root).as_posix()}"
            _value, issue = _read_json(path, workdirs_root, truth_scan_incomplete=False)
            if issue:
                failures[rel] = "manifest_parse_failed"
    return failures


def _invalid_descriptors(value: Any) -> list[str]:
    invalid: list[str] = []
    if isinstance(value, Mapping):
        descriptor_like = (
            str(value.get("ref_schema_version") or "") == "sidecar-ref.v1"
            or (
                isinstance(value.get("retention"), Mapping)
                and any(key in value for key in ("ref", "raw_ref", "path"))
            )
        )
        if descriptor_like:
            try:
                normalize_sidecar_ref_descriptor(dict(value))
            except SidecarRefError as exc:
                invalid.append(f"{exc.code}:{exc}")
        for item in value.values():
            invalid.extend(_invalid_descriptors(item))
    elif isinstance(value, list):
        for item in value:
            invalid.extend(_invalid_descriptors(item))
    return invalid


def _path_refs(
    value: Any,
    root: Path,
    *,
    workdirs_root: Path | None = None,
    w_rel_prefix: str = "workdirs",
) -> set[str]:
    refs: set[str] = set()
    if isinstance(value, Mapping):
        for item in value.values():
            refs.update(_path_refs(
                item, root, workdirs_root=workdirs_root, w_rel_prefix=w_rel_prefix,
            ))
    elif isinstance(value, list):
        for item in value:
            refs.update(_path_refs(
                item, root, workdirs_root=workdirs_root, w_rel_prefix=w_rel_prefix,
            ))
    elif isinstance(value, str):
        normalized = _normalize_ref(
            value, root, workdirs_root=workdirs_root, w_rel_prefix=w_rel_prefix,
        )
        if normalized:
            refs.add(normalized)
    return refs


def _normalize_ref(
    value: str,
    root: Path,
    *,
    workdirs_root: Path | None = None,
    w_rel_prefix: str = "workdirs",
) -> str:
    text = str(value or "").strip()
    if not text or "\n" in text or "\r" in text:
        return ""
    candidate = Path(text).expanduser()
    if candidate.is_absolute():
        resolved = candidate.resolve(strict=False)
        try:
            return resolved.relative_to(root).as_posix()
        except ValueError:
            pass
        if workdirs_root is not None:
            try:
                rel = resolved.relative_to(workdirs_root).as_posix()
                return f"{w_rel_prefix}/{rel}" if rel and rel != "." else w_rel_prefix
            except ValueError:
                pass
        return ""
    normalized = text.removeprefix("./").removeprefix(".zf/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        return ""
    if not path.parts:
        return ""
    known = set(KNOWN_SIDECAR_ROOTS) | {
        "events",
        "workdirs",
        w_rel_prefix.split("/", 1)[0],
        "candidates",
        "projections",
        "runs",
        "refs",
        "kanban",
        "logs",
    }
    if path.parts[0] in known or normalized in _REBUILDABLE_TOP_LEVEL_FILES:
        return path.as_posix()
    return ""


def _read_json(
    path: Path,
    root: Path,
    *,
    truth_scan_incomplete: bool = True,
) -> tuple[Any, dict[str, Any] | None]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, json.JSONDecodeError) as exc:
        return None, {
            "code": "json_parse_failed",
            "path": path.relative_to(root).as_posix(),
            "detail": str(exc),
            "truth_scan_incomplete": truth_scan_incomplete,
        }


def _read_yaml(path: Path, root: Path) -> tuple[Any, dict[str, Any] | None]:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        return None, {
            "code": "yaml_parse_failed",
            "path": path.relative_to(root).as_posix(),
            "detail": str(exc),
            "truth_scan_incomplete": True,
        }
    if not isinstance(value, Mapping):
        return None, {
            "code": "yaml_shape_invalid",
            "path": path.relative_to(root).as_posix(),
            "truth_scan_incomplete": True,
        }
    return value, None


def _task_rows(value: Any) -> list[Mapping[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, Mapping)]
    if isinstance(value, Mapping):
        rows = value.get("tasks")
        if isinstance(rows, list):
            return [item for item in rows if isinstance(item, Mapping)]
        return [item for item in value.values() if isinstance(item, Mapping)]
    return []


def _missing_state_projection(
    root: Path,
    *,
    workdirs_root: Path | None = None,
) -> dict[str, Any]:
    effective_w = workdirs_root or (root / "workdirs")
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "dry-run",
        "status": "missing",
        "state_dir": str(root),
        "workdirs_root": str(effective_w),
        "delete_supported": False,
        "truth_reference_scan_complete": False,
        "totals": {
            "file_count": 0,
            "bytes": 0,
            "logical_bytes": 0,
            "physical_bytes": 0,
            "shared_bytes": 0,
            "eligible_file_count": 0,
            "estimated_reclaim_bytes": 0,
            "protected_bytes": 0,
            "blocked_bytes": 0,
        },
        "categories": {},
        "candidates": [],
        "protected": [],
        "blocked": [],
        "issues": [{
            "code": "state_dir_missing",
            "path": str(root),
            "truth_scan_incomplete": True,
        }],
        "storage_accounting": _storage_accounting_metadata(),
        "policy": {"fail_closed": True},
    }


__all__ = ["SCHEMA_VERSION", "build_retention_inventory"]
