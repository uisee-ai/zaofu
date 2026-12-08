"""Unified read-only Session Catalog across Workflow, ZaoFu Agent, and Web Terminal.

Aggregates ZaoFu's three canonical session stores without creating a conflicting
second writer:
  1. Workflow roles & task_stage_bindings -> `<state_dir>/role_sessions.yaml`
  2. ZaoFu / Kanban Agent threads         -> `<state_dir>/operator/threads/*.json` (+ webchat.sqlite3)
  3. Web Terminal sessions                -> `<state_dir>/terminal-resource-registry.v1.json`

Provides one consistent view of every session ID used by ZaoFu (distinguishing
active vs sealed/stopped/retired) plus unambiguous resolution for targeted
recovery (`zf resume --session <zf_session_key | provider_session_id>`).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from zf.core.config.schema import ZfConfig
from zf.core.state.role_sessions import RoleSessionRegistry


def _read_json_safe(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _dispatched_tasks_by_role(state_dir: Path) -> dict[str, list[str]]:
    """Map role_instance -> ordered unique task IDs observed in task.dispatched events."""
    by_role: dict[str, list[str]] = {}
    events_path = state_dir / "events.jsonl"
    if not events_path.is_file():
        return by_role
    try:
        for raw in events_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            raw = raw.strip()
            if not raw or "task.dispatched" not in raw:
                continue
            ev = json.loads(raw)
            if ev.get("type") != "task.dispatched":
                continue
            tid = str(ev.get("task_id") or "").strip()
            payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
            inst = str(payload.get("role_instance") or payload.get("role") or payload.get("assignee") or "").strip()
            if tid and inst:
                bucket = by_role.setdefault(inst, [])
                if tid not in bucket:
                    bucket.append(tid)
    except Exception:
        pass
    return by_role


def _collect_workflow_sessions(
    state_dir: Path,
    project_root: Path,
) -> list[dict[str, Any]]:
    registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root)
    dispatched_by_role = _dispatched_tasks_by_role(state_dir)
    records: list[dict[str, Any]] = []
    active_task_slots: set[str] = set()

    # 1. Task-stage bindings (authoritative workflow task sessions)
    for raw_key, binding in sorted(registry._task_stage_bindings.items()):
        if not isinstance(binding, dict):
            continue
        run_id = str(binding.get("workflow_run_id") or "manual")
        task_id = str(binding.get("task_id") or "")
        stage = str(binding.get("stage") or "impl")
        slot = str(binding.get("bound_role_instance") or binding.get("current_role_instance") or "")
        provider = str(binding.get("provider") or binding.get("backend") or "")
        sid = str(binding.get("provider_session_id") or binding.get("session_id") or "")
        status = str(binding.get("status") or "active")

        slot_meta = registry._meta.get(slot, {}) if slot else {}
        lease = slot_meta.get("takeover_lease") if isinstance(slot_meta.get("takeover_lease"), dict) else {}
        if status == "active" and str(lease.get("write_owner") or "kernel") != "kernel":
            status = "taken_over"
        if slot and status in {"active", "taken_over"}:
            active_task_slots.add(slot)

        zf_key = f"wf:{run_id}:{task_id}:{stage}" if task_id else f"wf:{raw_key}"
        records.append({
            "zf_session_key": zf_key,
            "raw_key": raw_key,
            "entry_kind": "workflow_task",
            "source_store": "role_sessions.yaml",
            "workflow_run_id": run_id,
            "task_id": task_id,
            "stage": stage,
            "slot_instance": slot,
            "provider": provider,
            "provider_session_id": sid,
            "cwd": str(binding.get("cwd") or slot_meta.get("active_task_workspace") or slot_meta.get("cwd") or project_root),
            "status": status,
            "binding_source": str(binding.get("binding_source") or "kernel_dispatch"),
            "linked_task_ids": [task_id] if task_id else [],
            "display_title": str(binding.get("display_title") or ""),
            "updated_at": str(binding.get("updated_at") or ""),
            "resumable": bool(sid) and status in {"active", "taken_over", "sealed", "archived"},
            "resume_command": f"zf resume --session {zf_key}",
        })

    # 2. Resident / role-slot sessions & retired tombstones
    seen_task_binding_sids = {
        str(row.get("provider_session_id") or "").strip()
        for row in records
        if str(row.get("provider_session_id") or "").strip()
    }
    runtime_stopped = False
    session_yaml = state_dir / "session.yaml"
    if session_yaml.is_file():
        try:
            import yaml as _yaml

            sess_meta = _yaml.safe_load(session_yaml.read_text(encoding="utf-8")) or {}
            runtime_stopped = str(sess_meta.get("runtime_state") or "").strip().lower() == "stopped"
        except Exception:
            runtime_stopped = False

    all_instances = sorted(set(registry._entries) | set(registry._meta))
    for instance_id in all_instances:
        meta = registry._meta.get(instance_id, {}) if isinstance(registry._meta.get(instance_id), dict) else {}
        synthetic_seed = bool(meta.get("session_id_synthetic")) and not str(meta.get("provider_session_id") or "").strip()
        sid = "" if synthetic_seed else str(meta.get("provider_session_id") or registry._entries.get(instance_id) or "")
        provider = str(meta.get("backend") or "")
        lease = meta.get("takeover_lease") if isinstance(meta.get("takeover_lease"), dict) else {}
        write_owner = str(lease.get("write_owner") or "kernel")

        # Skip emitting a duplicate active resident row when this slot or provider_session_id
        # is already projected as a task/stage binding (preserve explicit suspended/stopped slots).
        raw_lifecycle = str(meta.get("lifecycle_state") or "").strip().lower()
        duplicate_active_sid = (
            bool(sid)
            and sid in seen_task_binding_sids
            and write_owner == "kernel"
            and raw_lifecycle not in {"suspended", "dormant", "stopped", "suspending"}
        )
        if instance_id not in active_task_slots and not duplicate_active_sid and (sid or provider or write_owner != "kernel"):
            zf_key = f"wf:resident:{instance_id}"
            if write_owner != "kernel":
                status = "taken_over"
            elif raw_lifecycle in {"suspended", "dormant", "stopped", "suspending"}:
                status = raw_lifecycle
            elif runtime_stopped:
                status = "stopped"
            else:
                status = "active"
            linked_tasks: list[str] = []
            hb_payload = meta.get("last_heartbeat_payload") if isinstance(meta.get("last_heartbeat_payload"), dict) else {}
            for cand in [
                str(lease.get("task_id") or "").strip(),
                *dispatched_by_role.get(instance_id, []),
                str(meta.get("lifecycle_activation_task_id") or "").strip(),
                str(hb_payload.get("current_task_id") or "").strip(),
            ]:
                if cand and cand not in linked_tasks:
                    linked_tasks.append(cand)
            default_wt = state_dir / "workdirs" / instance_id / "project"
            resolved_cwd = str(
                meta.get("cwd")
                or (str(default_wt) if default_wt.is_dir() else str(project_root))
            )
            records.append({
                "zf_session_key": zf_key,
                "raw_key": instance_id,
                "entry_kind": "workflow_resident",
                "source_store": "role_sessions.yaml",
                "workflow_run_id": "",
                "task_id": str(lease.get("task_id") or (linked_tasks[-1] if linked_tasks else "")),
                "stage": "",
                "slot_instance": instance_id,
                "provider": provider,
                "provider_session_id": sid,
                "cwd": resolved_cwd,
                "status": status,
                "binding_source": "role_slot",
                "linked_task_ids": linked_tasks,
                "display_title": instance_id,
                "updated_at": str(meta.get("observed_at") or meta.get("spawned_at") or ""),
                "resumable": bool(sid) and status != "retired",
                "resume_command": f"zf resume --session {zf_key}" if sid else "",
            })

        retired_ids = meta.get("retired_codex_session_ids") or []
        if isinstance(retired_ids, list):
            for old_sid in retired_ids:
                old_text = str(old_sid or "").strip()
                if not old_text:
                    continue
                records.append({
                    "zf_session_key": f"wf:retired:{instance_id}:{old_text[:12]}",
                    "raw_key": instance_id,
                    "entry_kind": "workflow_retired",
                    "source_store": "role_sessions.yaml",
                    "workflow_run_id": "",
                    "task_id": "",
                    "stage": "",
                    "slot_instance": instance_id,
                    "provider": "codex",
                    "provider_session_id": old_text,
                    "cwd": str(meta.get("cwd") or project_root),
                    "status": "retired",
                    "binding_source": "retired_tombstone",
                    "linked_task_ids": [],
                    "display_title": f"{instance_id} (retired)",
                    "updated_at": str(meta.get("rotated_at") or ""),
                    "resumable": False,
                    "resume_command": "",
                })
    return records


def _collect_agent_sessions(state_dir: Path, project_root: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    seen_thread_ids: set[str] = set()
    seen_thread_keys: set[str] = set()
    seen_provider_sids: set[str] = set()

    # 1. HeadlessThreadStore JSON files (<state_dir>/operator/threads/*.json)
    threads_dir = state_dir / "operator" / "threads"
    if threads_dir.is_dir():
        for path in sorted(threads_dir.glob("*.json")):
            data = _read_json_safe(path)
            if not data:
                continue
            tid = str(data.get("thread_id") or path.stem)
            seen_thread_ids.add(tid)
            tkey = str(data.get("thread_key") or "").strip()
            if tkey:
                seen_thread_keys.add(tkey)
            task_id = str(data.get("task_id") or "")
            scope = str(data.get("scope") or "project")
            last_backend = str(data.get("last_backend") or "")
            providers_raw = data.get("providers") if isinstance(data.get("providers"), dict) else {}
            provider_sessions: dict[str, str] = {}
            synced_cursors: dict[str, int] = {}
            for b_name, p_state in providers_raw.items():
                if not isinstance(p_state, dict):
                    continue
                psid = str(p_state.get("provider_session_id") or "").strip()
                if psid:
                    provider_sessions[str(b_name)] = psid
                    seen_provider_sids.add(psid)
                if p_state.get("synced_up_to_seq") is not None:
                    synced_cursors[str(b_name)] = int(p_state.get("synced_up_to_seq") or 0)
            active_sid = provider_sessions.get(last_backend, "") or next(iter(provider_sessions.values()), "")
            zf_key = f"agent:{tid[:12]}"
            records.append({
                "zf_session_key": zf_key,
                "raw_key": tid,
                "entry_kind": "kanban_agent",
                "source_store": "operator/threads",
                "workflow_run_id": "",
                "task_id": task_id,
                "stage": "",
                "slot_instance": "",
                "provider": last_backend or (next(iter(provider_sessions), "") if provider_sessions else ""),
                "provider_session_id": active_sid,
                "provider_sessions": provider_sessions,
                "synced_cursors": synced_cursors,
                "turn_seq": int(data.get("turn_seq") or 0),
                "scope": scope,
                "thread_key": tkey,
                "cwd": str(data.get("active_workdir") or project_root),
                "status": "active" if str(data.get("status") or "idle") != "archived" else "archived",
                "binding_source": "zaofu_agent_thread",
                "linked_task_ids": [task_id] if task_id else [],
                "display_title": tkey or f"{scope}:{task_id or tid[:8]}",
                "updated_at": str(data.get("updated_at") or ""),
                "resumable": True,
                "resume_command": f"zf resume --session {zf_key}",
            })

    # 2. webchat.sqlite3 fallback for conversations not mirrored in operator/threads
    db_path = state_dir / "operator" / "webchat.sqlite3"
    if db_path.is_file():
        try:
            conn = sqlite3.connect(str(db_path), timeout=5)
            conn.row_factory = sqlite3.Row
            try:
                tables = {
                    row[0]
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "webchat_turn" in tables:
                    # Fetch turns ordered newest-first so each conversation_id keeps its exact
                    # matching (backend, provider_session_id) pair without cross-row MAX() mixing.
                    rows = conn.execute(
                        "SELECT conversation_id, provider_session_id, backend, updated_at "
                        "FROM webchat_turn WHERE provider_session_id != '' "
                        "ORDER BY updated_at DESC, rowid DESC"
                    ).fetchall()
                    seen_cids: set[str] = set()
                    for row in rows:
                        cid = str(row["conversation_id"] or "").strip()
                        psid = str(row["provider_session_id"] or "").strip()
                        if not cid or cid in seen_cids:
                            continue
                        seen_cids.add(cid)
                        if (
                            cid in seen_thread_ids
                            or cid in seen_thread_keys
                            or (psid and psid in seen_provider_sids)
                        ):
                            continue
                        zf_key = f"agent:{cid[:12]}"
                        records.append({
                            "zf_session_key": zf_key,
                            "raw_key": cid,
                            "entry_kind": "kanban_agent",
                            "source_store": "operator/webchat.sqlite3",
                            "workflow_run_id": "",
                            "task_id": "",
                            "stage": "",
                            "slot_instance": "",
                            "provider": str(row["backend"] or ""),
                            "provider_session_id": psid,
                            "cwd": str(project_root),
                            "status": "active",
                            "binding_source": "webchat_turn",
                            "linked_task_ids": [],
                            "display_title": cid,
                            "updated_at": str(row["updated_at"] or ""),
                            "resumable": True,
                            "resume_command": f"zf resume --session {zf_key}",
                        })
            finally:
                conn.close()
        except sqlite3.Error:
            pass
    return records


def _collect_terminal_sessions(state_dir: Path, project_root: Path) -> list[dict[str, Any]]:
    reg_path = state_dir / "terminal-resource-registry.v1.json"
    data = _read_json_safe(reg_path)
    if not data:
        return []
    raw_sessions = data.get("sessions")
    if not isinstance(raw_sessions, list):
        return []
    records: list[dict[str, Any]] = []
    for item in raw_sessions:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("session_id") or "").strip()
        if not sid:
            continue
        linked_task = str(item.get("linked_task_id") or "").strip()
        link_mode = str(item.get("link_mode") or "standalone").strip() or "standalone"
        provider_sid = str(item.get("provider_session_id") or item.get("herdr_native_id") or "").strip()
        state = str(item.get("state") or "active")
        zf_key = f"term:{sid}"
        records.append({
            "zf_session_key": zf_key,
            "raw_key": sid,
            "entry_kind": "web_terminal",
            "source_store": "terminal-resource-registry.v1.json",
            "workflow_run_id": "",
            "task_id": linked_task,
            "stage": "",
            "slot_instance": str(item.get("slot") or ""),
            "provider": str(item.get("provider") or ""),
            "provider_session_id": provider_sid,
            "cwd": str(item.get("cwd") or item.get("project_root") or project_root),
            "status": state,
            "binding_source": f"web_terminal:{link_mode}",
            "linked_task_ids": [linked_task] if linked_task else [],
            "linked_binding_key": str(item.get("linked_binding_key") or ""),
            "link_mode": link_mode,
            "display_title": str(item.get("title") or sid),
            "updated_at": str(item.get("updated_at") or ""),
            "resumable": True,
            "resume_command": f"zf resume --session {zf_key}",
        })
    return records


def build_session_catalog(
    state_dir: Path,
    project_root: Path,
    *,
    config: ZfConfig | None = None,
    scope: str = "all",
    task_id: str = "",
    active_only: bool = False,
) -> dict[str, Any]:
    """Aggregate all ZaoFu sessions across Workflow, ZaoFu Agent, and Web Terminal."""
    del config  # reserved for future provider capability enrichment
    state_path = Path(state_dir)
    proj_path = Path(project_root).resolve(strict=False)
    wanted_scope = str(scope or "all").strip().lower()

    entries: list[dict[str, Any]] = []
    if wanted_scope in {"all", "workflow"}:
        entries.extend(_collect_workflow_sessions(state_path, proj_path))
    if wanted_scope in {"all", "agent"}:
        entries.extend(_collect_agent_sessions(state_path, proj_path))
    if wanted_scope in {"all", "terminal"}:
        entries.extend(_collect_terminal_sessions(state_path, proj_path))

    if task_id:
        wanted_task = task_id.strip()
        entries = [
            item for item in entries
            if item.get("task_id") == wanted_task or wanted_task in (item.get("linked_task_ids") or [])
        ]
    if active_only:
        entries = [
            item for item in entries
            if str(item.get("status") or "") in {"active", "taken_over"}
        ]

    counts = {"workflow": 0, "agent": 0, "terminal": 0, "active": 0, "retired": 0}
    for item in entries:
        kind = str(item.get("entry_kind") or "")
        if kind.startswith("workflow"):
            counts["workflow"] += 1
        elif kind == "kanban_agent":
            counts["agent"] += 1
        elif kind == "web_terminal":
            counts["terminal"] += 1
        st = str(item.get("status") or "")
        if st in {"active", "taken_over"}:
            counts["active"] += 1
        elif st == "retired":
            counts["retired"] += 1

    return {
        "schema_version": "session-catalog.v1",
        "project_root": str(proj_path),
        "state_dir": str(state_path),
        "scope": wanted_scope,
        "counts": counts,
        "sessions": entries,
    }


def resolve_catalog_session(
    catalog: dict[str, Any],
    identifier: str,
) -> tuple[dict[str, Any] | None, str]:
    """Resolve one session record by exact zf_session_key, raw_key, provider_session_id, or unique prefix."""
    needle = str(identifier or "").strip()
    if not needle:
        return None, "empty session identifier"
    sessions = catalog.get("sessions") or []

    # 1. Exact matches across canonical identifiers
    exact: list[dict[str, Any]] = []
    for item in sessions:
        if not isinstance(item, dict):
            continue
        candidates = {
            str(item.get("zf_session_key") or ""),
            str(item.get("raw_key") or ""),
            str(item.get("provider_session_id") or ""),
        }
        prov_map = item.get("provider_sessions")
        if isinstance(prov_map, dict):
            candidates.update(str(v) for v in prov_map.values() if v)
        if needle in candidates:
            exact.append(item)
    if len(exact) == 1:
        return exact[0], ""
    if len(exact) > 1:
        # Prefer active non-retired record if exact provider_session_id appears on both active and archived
        active_exact = [e for e in exact if str(e.get("status") or "") in {"active", "taken_over"}]
        if len(active_exact) == 1:
            return active_exact[0], ""
        keys = ", ".join(str(e.get("zf_session_key")) for e in exact[:5])
        return None, f"ambiguous session identifier {needle!r}; matches: {keys}"

    # 2. Unique prefix match on zf_session_key or provider_session_id
    prefix_matches: list[dict[str, Any]] = []
    for item in sessions:
        if not isinstance(item, dict):
            continue
        if (
            str(item.get("zf_session_key") or "").startswith(needle)
            or str(item.get("provider_session_id") or "").startswith(needle)
            or str(item.get("raw_key") or "").startswith(needle)
        ):
            prefix_matches.append(item)
    if len(prefix_matches) == 1:
        return prefix_matches[0], ""
    if len(prefix_matches) > 1:
        keys = ", ".join(str(e.get("zf_session_key")) for e in prefix_matches[:5])
        return None, f"ambiguous session prefix {needle!r}; matches: {keys}"
    return None, f"session {needle!r} not found in project session catalog"


__all__ = [
    "build_session_catalog",
    "resolve_catalog_session",
]
