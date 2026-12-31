"""B-93-03 (doc 93 §4): plan-digest 投影 —— task_map → 人读审核摘要。

纯函数(task_items in → markdown out),CLI/Web/Feishu 三方共用同一份
digest,避免各自重算/漂移。落盘与事件由调用方做。

digest = 任务表(task_id/wave/affinity/根owner/allowed_paths 摘要/
verification 一行式)+ 机械 checklist(R25 监工预检制度化:根 owner 唯一?
assembly 在位?verification 可执行形?scope 重叠?)。
"""

from __future__ import annotations

from collections import defaultdict
import json
import re
from pathlib import Path
from typing import Any

from zf.runtime.verification_commands import VerificationCommandError, task_map_verification_commands


def _verification_summary(item: dict) -> str:
    try:
        return "; ".join(command["command"] for command in task_map_verification_commands(item))
    except VerificationCommandError:
        return ""


def _is_assembly(item: dict) -> bool:
    return str(item.get("root_owner_class") or "").strip().lower() == "assembly"


def _root_paths(item: dict) -> list[str]:
    """根级路径 = allowed_paths 里不含 '/' 的条目(scaffolding 标志)。"""
    out = []
    for path in item.get("allowed_paths", []) or []:
        p = str(path).strip()
        if p and "/" not in p.rstrip("/"):
            out.append(p)
    return out


def _assembly_check(items: list[dict]) -> tuple[bool | None, str]:
    """Project the same owner/dependency topology used by Task Map admission."""
    from zf.runtime.task_map_assembly import assembly_ownership_errors, read_only_verification_ids

    ids = [str(item.get("task_id") or "") for item in items]
    if (not items or not all(ids) or len(set(ids)) != len(ids)
            or any(not str(item.get("owner_role") or "").strip() for item in items)):
        return None, "owner/任务身份不完整，无法确认 assembly 拓扑；请核对完整任务图"
    dependencies = {}
    assemblies, bundles = {}, {}
    for item in items:
        task_id = str(item["task_id"])
        blocked = item.get("blocked_by", [])
        if not isinstance(blocked, list) or any(not isinstance(dep, str) or dep not in ids for dep in blocked):
            return None, "依赖身份不完整，无法确认 assembly 拓扑"
        dependencies[task_id] = blocked
        target = assemblies if str(item.get("root_owner_class") or "").strip().lower() == "assembly" else bundles
        target[task_id] = str(item["owner_role"]).strip()
    errors = assembly_ownership_errors(assembly_owner_roles=assemblies,
        bundle_owner_roles=bundles, task_dependencies=dependencies, read_only_task_ids=read_only_verification_ids(items))
    if errors:
        return False, "; ".join(errors)
    if assemblies:
        return True, ", ".join(assemblies)
    return True, "串行或单一 owner 拓扑，不要求独立 assembly 任务；集成验收责任仍须保留"


def plan_digest_checklist(
    task_items: list[dict],
    *,
    allowed_owner_roles: list[str] | None = None,
    require_unique_owner_roles: bool = False,
    assembly_context_items: list[dict] | None = None,
) -> list[dict[str, Any]]:
    """机械核结果(每项 {key,label,ok,detail})—— 红绿一眼可见。"""
    items = list(task_items or [])
    assembly_items = assembly_context_items if assembly_context_items is not None else items
    root_owners = [i for i in items if _root_paths(i)]
    root_path_owners: dict[str, set[str]] = defaultdict(set)
    for item in root_owners:
        for path in _root_paths(item):
            root_path_owners[path].add(str(item.get("task_id") or "?"))
    root_conflicts = [
        f"{path}: {', '.join(sorted(owners))}"
        for path, owners in sorted(root_path_owners.items()) if len(owners) > 1
    ]
    missing_verify = [
        str(i.get("task_id") or "?")
        for i in items
        if not _verification_summary(i)
    ]
    # scope 重叠:任一 allowed_path 被两个 task 同时声明(粗判,精判在 W1 门)
    seen: dict[str, str] = {}
    overlaps: list[str] = []
    for i in items:
        tid = str(i.get("task_id") or "?")
        for path in i.get("allowed_paths", []) or []:
            p = str(path).strip()
            if p in seen and seen[p] != tid:
                overlaps.append(f"{p} ({seen[p]} ∩ {tid})")
            else:
                seen[p] = tid
    assembly_ok, assembly_detail = _assembly_check(assembly_items)
    if assembly_context_items is not None:
        assembly_detail += "（完整任务图）"
    checks = [
        {"key": "assembly_present", "label": "assembly/根 owner 在位",
         "ok": assembly_ok,
         "detail": assembly_detail},
        {"key": "root_owner_unique", "label": "根文件唯一 owner",
         "ok": not root_conflicts,
         "detail": "各根路径 owner 唯一" if not root_conflicts
                   else "同根路径多 owner: " + "; ".join(root_conflicts)},
        {"key": "verification_present", "label": "每任务有 verification",
         "ok": not missing_verify,
         "detail": "齐" if not missing_verify else "缺: " + ", ".join(missing_verify)},
        {"key": "scope_no_overlap", "label": "allowed_paths 无重叠",
         "ok": not overlaps,
         "detail": "无重叠" if not overlaps else "; ".join(overlaps)},
    ]
    if allowed_owner_roles is not None:
        allowed = {str(role).strip() for role in allowed_owner_roles if str(role).strip()}
        missing = []
        unconfigured = []
        owner_to_tasks_by_wave: dict[tuple[str, str], list[str]] = defaultdict(list)
        for i in items:
            tid = str(i.get("task_id") or "?")
            owner = str(i.get("owner_role") or "").strip()
            if not owner:
                missing.append(tid)
                continue
            wave = str(i.get("wave") or "?").strip() or "?"
            owner_to_tasks_by_wave[(owner, wave)].append(tid)
            if owner not in allowed:
                unconfigured.append(f"{tid}:{owner}")
        role_errors = []
        if missing:
            role_errors.append("缺 owner_role: " + ", ".join(missing))
        if unconfigured:
            role_errors.append("未配置 owner_role: " + ", ".join(unconfigured))
        checks.append({
            "key": "owner_role_configured",
            "label": "owner_role 属于 writer stage",
            "ok": not role_errors,
            "detail": "齐" if not role_errors else "; ".join(role_errors),
        })
        if require_unique_owner_roles:
            duplicates = [
                f"{owner}@wave {wave}: {', '.join(task_ids)}"
                for (owner, wave), task_ids in sorted(owner_to_tasks_by_wave.items())
                if owner in allowed and len(task_ids) > 1
            ]
            checks.append({
                "key": "owner_role_unique",
                "label": "owner_role 唯一占用并行 writer",
                "ok": not duplicates,
                "detail": "同 wave 唯一" if not duplicates else "; ".join(duplicates),
            })
    return checks


def _table_literal(value: str) -> str:
    """Render technical text literally inside a Markdown table cell."""
    text = " ".join(value.splitlines()).replace("|", r"\|")
    fence = '`' * (1 + max((len(run) for run in re.findall(r"`+", text)), default=0))
    pad = " " if text.startswith('`') or text.endswith('`') else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def render_plan_digest(
    task_items: list[dict],
    *,
    plan_id: str = "",
    task_map_ref: str = "",
    allowed_owner_roles: list[str] | None = None,
    require_unique_owner_roles: bool = False,
    assembly_context_items: list[dict] | None = None,
) -> str:
    """投影出人读 markdown digest(任务表 + checklist)。"""
    items = list(task_items or [])
    lines: list[str] = [f"# Plan Digest — {plan_id or '(plan)'}", ""]
    if task_map_ref:
        lines += [f"task_map_ref: `{task_map_ref}`", ""]
    lines += [
        "## 任务表",
        "",
        "| task_id | owner_role | wave | affinity | 根owner | allowed_paths | verification |",
        "|---|---|---|---|---|---|---|",
    ]
    for i in items:
        paths = ", ".join(_table_literal(str(p)) for p in (i.get("allowed_paths") or [])[:4])
        if len(i.get("allowed_paths") or []) > 4:
            paths += " …"
        command = _verification_summary(i)
        verify = _table_literal(command[:60]) + (" …" if len(command) > 60 else "") if command else "—"
        lines.append(
            f"| {i.get('task_id','?')} | {i.get('owner_role') or i.get('owner_instance') or '-'} | "
            f"{i.get('wave','-')} | "
            f"{i.get('affinity_tag') or i.get('affinity') or '-'} | "
            f"{'✓' if _is_assembly(i) or _root_paths(i) else '-'} | "
            f"{paths or '—'} | {verify} |"
        )
    lines += ["", "## Checklist（机械预检）", "",
              "以下是路径与结构摘要，不替代计划准入；层级路径冲突、显式政策和证据以实际准入结果为准。", ""]
    for c in plan_digest_checklist(
        items,
        allowed_owner_roles=allowed_owner_roles,
        require_unique_owner_roles=require_unique_owner_roles,
        assembly_context_items=assembly_context_items,
    ):
        lines.append(f"- {'⚪' if c['ok'] is None else '🟢' if c['ok'] else '🔴'} **{c['label']}** — {c['detail']}")
    lines.append("")
    return "\n".join(lines)


def render_bound_plan_digest(
    task_items: list[dict], *, plan_id: str, task_map_ref: str,
    state_dir: Path, project_root: Path | None,
) -> str:
    """Use the bound full map for assembly presence and dispatch scope for other checks."""
    from zf.runtime.plan_preview_artifacts import read_preview_artifact

    context = None
    unavailable = False
    if task_map_ref:
        try:
            data = json.loads(read_preview_artifact(task_map_ref, state_dir=state_dir, project_root=project_root))
            if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
                raise ValueError("invalid task map")
            context = [item for item in data["tasks"] if isinstance(item, dict)]
        except (OSError, ValueError):
            unavailable = True
    digest = render_plan_digest(task_items, plan_id=plan_id, task_map_ref=task_map_ref,
                                assembly_context_items=context)
    if unavailable:
        digest += "\n完整任务图不可读取；检查仅覆盖当前派发任务。\n"
    return digest
