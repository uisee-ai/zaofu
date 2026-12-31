"""Deterministic 0-LLM-cost mechanical admission gate for Task Maps.

Validates structural invariants before canonical TaskStore materialization:
1. Dependency DAG acyclicity (`blocked_by` / `depends_on` cycle detection).
2. Parallel write-scope non-overlap (`allowed_paths` / `write_scope` / `target_files`
   must not overlap between tasks that have no dependency ordering between them).
3. Frozen PRD acceptance coverage closure (`AC-xxx` extraction and task `covers_ac` /
   `acceptance_criteria` / `validation.commands[].acceptance_ids` check).
4. Executable verification contract presence (every task declares at least one
   executable verification command).
5. Risk escalation advisory (`needs_targeted_critic` when task count > 4 or
   cross-module `shared_contracts` are modified).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Mapping, Sequence


_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_AC_ID_RE = re.compile(r"\b(AC-\d+[A-Za-z0-9_-]*)\b", re.IGNORECASE)
_CHANGE_SURFACE_RE = re.compile(
    r"(?:^|\n)\s*(?:[-*]\s*)?(?:\*\*)?(?:change[_\s-]*surface|变更面)(?:\*\*)?\s*[:：]\s*`?([a-zA-Z0-9_-]+)`?",
    re.IGNORECASE,
)

VALID_CHANGE_SURFACES = frozenset({"auto", "library", "backend_library", "api", "ui", "fullstack"})
LIBRARY_SURFACES = frozenset({"library", "backend_library"})
TASK_MAP_REF_PREFILL = "artifacts/plan/task_map.json"


def uses_inline_task_map(metadata: Mapping[str, Any]) -> bool:
    if not isinstance(metadata, Mapping):
        return False
    review = metadata.get("plan_review")
    return (metadata.get("plan_mode") == "task_map_only"
            and isinstance(review, Mapping) and review.get("mode") == "none")


@dataclass(frozen=True)
class TaskMapMechanicalGateResult:
    passed: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    cycles: list[list[str]] = field(default_factory=list)
    write_scope_conflicts: list[dict[str, Any]] = field(default_factory=list)
    missing_ac_ids: list[str] = field(default_factory=list)
    missing_verification_tasks: list[str] = field(default_factory=list)
    missing_stage_skills: list[str] = field(default_factory=list)
    needs_targeted_critic: bool = False
    risk_reasons: list[str] = field(default_factory=list)
    detected_change_surface: str = ""


def _strip_code_fences(text: str) -> str:
    return _FENCE_RE.sub("", text or "")


def extract_prd_acceptance_ids(prd_text: str) -> list[str]:
    """Extract ordered unique numbered AC IDs (e.g. AC-001) from a PRD document."""
    cleaned = _strip_code_fences(prd_text)
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _AC_ID_RE.finditer(cleaned):
        ac_id = match.group(1).upper()
        if ac_id not in seen:
            seen.add(ac_id)
            ordered.append(ac_id)
    return ordered


def extract_prd_change_surface(prd_text: str) -> str:
    """Extract an explicit change_surface declaration from PRD text, if present."""
    cleaned = _strip_code_fences(prd_text)
    match = _CHANGE_SURFACE_RE.search(cleaned)
    if not match:
        return ""
    raw = match.group(1).strip().lower()
    return raw if raw in VALID_CHANGE_SURFACES else ""


def _task_id(item: Mapping[str, Any]) -> str:
    return str(item.get("task_id") or item.get("id") or "").strip()


def _task_deps(item: Mapping[str, Any]) -> list[str]:
    deps: list[str] = []
    for key in ("blocked_by", "depends_on"):
        raw = item.get(key)
        if isinstance(raw, (list, tuple)):
            for dep in raw:
                text = str(dep or "").strip()
                if text and text not in deps:
                    deps.append(text)
    return deps


def _normalize_scope_path(raw: str) -> str:
    cleaned = str(raw or "").strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.rstrip("/")
    # Strip trailing glob wildcards so prefix overlap checks catch `src/**` vs `src/foo.py`
    for suffix in ("/**", "/*"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].rstrip("/")
    return cleaned


def _task_write_paths(item: Mapping[str, Any]) -> list[str]:
    paths: list[str] = []
    for key in ("allowed_paths", "write_scope", "target_files"):
        raw = item.get(key)
        if isinstance(raw, (list, tuple)):
            for entry in raw:
                norm = _normalize_scope_path(str(entry or ""))
                if norm and norm not in paths:
                    paths.append(norm)
    return paths


def _paths_overlap(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    return a.startswith(f"{b}/") or b.startswith(f"{a}/")


def detect_dependency_cycles(task_items: Sequence[Mapping[str, Any]]) -> list[list[str]]:
    """Detect directed cycles in `blocked_by`/`depends_on` via 3-color DFS."""
    graph: dict[str, list[str]] = {}
    for item in task_items:
        tid = _task_id(item)
        if tid:
            graph[tid] = [d for d in _task_deps(item) if d]

    color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[str] = []
    cycles: list[list[str]] = []
    seen_cycles: set[tuple[str, ...]] = set()

    def dfs(node: str) -> None:
        color[node] = 1
        stack.append(node)
        for dep in graph.get(node, ()):
            if dep not in graph:
                continue
            state = color.get(dep, 0)
            if state == 1:
                idx = stack.index(dep)
                cyc = [*stack[idx:], dep]
                sig = tuple(sorted(set(cyc)))
                if sig not in seen_cycles:
                    seen_cycles.add(sig)
                    cycles.append(cyc)
            elif state == 0:
                dfs(dep)
        stack.pop()
        color[node] = 2

    for node in graph:
        if color.get(node, 0) == 0:
            dfs(node)
    return cycles


def detect_parallel_write_scope_conflicts(
    task_items: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Flag overlapping write scopes between unordered (potentially parallel) tasks."""
    ids: list[str] = []
    deps_map: dict[str, set[str]] = {}
    scopes: dict[str, list[str]] = {}
    for item in task_items:
        tid = _task_id(item)
        if not tid:
            continue
        ids.append(tid)
        deps_map[tid] = set(_task_deps(item))
        scopes[tid] = _task_write_paths(item)

    # Transitive ancestor closure (bounded by DAG size)
    ancestors: dict[str, set[str]] = {}

    def get_ancestors(node: str, visiting: set[str]) -> set[str]:
        if node in ancestors:
            return ancestors[node]
        if node in visiting:
            return set()
        visiting.add(node)
        acc: set[str] = set()
        for dep in deps_map.get(node, ()):
            if dep in deps_map:
                acc.add(dep)
                acc.update(get_ancestors(dep, visiting))
        visiting.discard(node)
        ancestors[node] = acc
        return acc

    for tid in ids:
        get_ancestors(tid, set())

    conflicts: list[dict[str, Any]] = []
    for i in range(len(ids)):
        a = ids[i]
        if not scopes[a]:
            continue
        for j in range(i + 1, len(ids)):
            b = ids[j]
            if not scopes[b]:
                continue
            # Ordered tasks (a depends on b or b depends on a) are serialized, not parallel
            if b in ancestors[a] or a in ancestors[b]:
                continue
            overlaps: list[tuple[str, str]] = []
            for pa in scopes[a]:
                for pb in scopes[b]:
                    if _paths_overlap(pa, pb):
                        overlaps.append((pa, pb))
            if overlaps:
                conflicts.append({
                    "task_a": a,
                    "task_b": b,
                    "overlaps": [{"path_a": pa, "path_b": pb} for pa, pb in overlaps],
                })
    return conflicts


def _covered_ac_ids_for_task(item: Mapping[str, Any]) -> set[str]:
    covered: set[str] = set()
    for key in ("covers_ac", "acceptance_ids", "goal_claim_ids"):
        raw = item.get(key)
        if isinstance(raw, (list, tuple)):
            for entry in raw:
                text = str(entry or "").strip().upper()
                if text:
                    covered.add(text)
    raw_ac = item.get("acceptance_criteria")
    if isinstance(raw_ac, list):
        for entry in raw_ac:
            if isinstance(entry, Mapping):
                aid = str(entry.get("id") or "").strip().upper()
                if aid:
                    covered.add(aid)
                stmt = str(entry.get("statement") or "")
                for m in _AC_ID_RE.finditer(stmt):
                    covered.add(m.group(1).upper())
            elif isinstance(entry, str):
                for m in _AC_ID_RE.finditer(entry):
                    covered.add(m.group(1).upper())
    validation = item.get("validation")
    if isinstance(validation, Mapping):
        cmds = validation.get("commands")
        if isinstance(cmds, list):
            for cmd in cmds:
                if isinstance(cmd, Mapping):
                    for aid in cmd.get("acceptance_ids") or ():
                        text = str(aid or "").strip().upper()
                        if text:
                            covered.add(text)
    return covered


def check_ac_coverage(
    task_items: Sequence[Mapping[str, Any]],
    required_ac_ids: Sequence[str],
) -> list[str]:
    """Return any required PRD AC IDs missing from all task coverage declarations."""
    if not required_ac_ids:
        return []
    covered: set[str] = set()
    for item in task_items:
        covered.update(_covered_ac_ids_for_task(item))
    return [ac_id for ac_id in required_ac_ids if ac_id.upper() not in covered]


def check_executable_contracts(task_items: Sequence[Mapping[str, Any]]) -> list[str]:
    """Return task IDs that lack any executable verification command."""
    missing: list[str] = []
    for item in task_items:
        tid = _task_id(item) or "<unknown>"
        has_cmd = bool(str(item.get("verification") or "").strip())
        if not has_cmd:
            validation = item.get("validation")
            if isinstance(validation, Mapping):
                cmds = validation.get("commands")
                if isinstance(cmds, list) and any(
                    isinstance(c, Mapping) and str(c.get("command") or "").strip()
                    for c in cmds
                ):
                    has_cmd = True
        if not has_cmd:
            missing.append(tid)
    return missing


def evaluate_task_map_mechanical_gate(
    data: Mapping[str, Any] | None,
    task_items: Sequence[Mapping[str, Any]],
    *,
    prd_path: Path | None = None,
    prd_text: str = "",
    strict_ac_coverage: bool = False,
    strict_write_scope: bool = True,
    require_verification: bool = False,
    risk_task_threshold: int = 4,
    parallel_task_ids: set[str] | None = None,
    project_root: Path | None = None,
    state_dir: Path | None = None,
    skill_config: Any | None = None,
    strict_stage_skills: bool = False,
    skill_task_items: Sequence[Mapping[str, Any]] | None = None,
) -> TaskMapMechanicalGateResult:
    """Run all deterministic 0-LLM-cost task-map mechanical checks."""
    errors: list[str] = []
    warnings: list[str] = []

    cycles = detect_dependency_cycles(task_items)
    for cyc in cycles:
        errors.append("dependency cycle detected: " + " -> ".join(cyc))

    conflicts = detect_parallel_write_scope_conflicts(task_items)
    if parallel_task_ids is not None:
        # Historical tasks still participate in cycle and transitive dependency
        # checks. Only simultaneous writers can conflict in a gap-only replay.
        conflicts = [pair for pair in conflicts
                     if {pair["task_a"], pair["task_b"]} <= parallel_task_ids]
    for conflict in conflicts:
        desc = ", ".join(
            f"{ov['path_a']} vs {ov['path_b']}" for ov in conflict["overlaps"][:3]
        )
        msg = (
            f"parallel write_scope overlap between {conflict['task_a']} and "
            f"{conflict['task_b']} ({desc}); add blocked_by dependency or narrow allowed_paths"
        )
        if strict_write_scope:
            errors.append(msg)
        else:
            warnings.append(msg)

    raw_prd = prd_text
    if not raw_prd and prd_path is not None:
        try:
            p = Path(prd_path)
            if p.is_file():
                raw_prd = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            raw_prd = ""

    required_acs = extract_prd_acceptance_ids(raw_prd) if raw_prd else []
    missing_acs = check_ac_coverage(task_items, required_acs)
    if missing_acs:
        msg = "frozen PRD acceptance criteria uncovered by task_map: " + ", ".join(missing_acs)
        if strict_ac_coverage:
            errors.append(msg)
        else:
            warnings.append(msg)

    missing_ver = check_executable_contracts(task_items)
    if missing_ver and require_verification:
        errors.append(
            "tasks missing executable verification command: " + ", ".join(missing_ver)
        )

    missing_stage_skills: list[str] = []
    if project_root is not None and skill_config is not None:
        from zf.core.skills.provenance import validate_task_stage_skills

        missing_stage_skills = validate_task_stage_skills(
            task_items if skill_task_items is None else skill_task_items,
            config=skill_config,
            project_root=Path(project_root),
            state_dir=Path(state_dir) if state_dir is not None else None,
        )
        for skill_issue in missing_stage_skills:
            if strict_stage_skills:
                errors.append(skill_issue)
            else:
                warnings.append(skill_issue)

    risk_reasons: list[str] = []
    if len(task_items) > risk_task_threshold:
        risk_reasons.append(f"task_count={len(task_items)} exceeds {risk_task_threshold}")
    if isinstance(data, Mapping) and data.get("shared_contracts"):
        risk_reasons.append("shared_contracts declared across multiple tasks")

    detected_surface = ""
    if isinstance(data, Mapping):
        raw_s = str(data.get("change_surface") or "").strip().lower()
        if raw_s in VALID_CHANGE_SURFACES:
            detected_surface = raw_s
    if not detected_surface and raw_prd:
        detected_surface = extract_prd_change_surface(raw_prd)

    return TaskMapMechanicalGateResult(
        passed=not errors,
        errors=errors,
        warnings=warnings,
        cycles=cycles,
        write_scope_conflicts=conflicts,
        missing_ac_ids=missing_acs,
        missing_verification_tasks=missing_ver,
        missing_stage_skills=missing_stage_skills,
        needs_targeted_critic=bool(risk_reasons),
        risk_reasons=risk_reasons,
        detected_change_surface=detected_surface,
    )


def recommend_prd_routing(
    prd_text: str,
    *,
    prd_approved: bool = False,
) -> dict[str, Any]:
    """Derive a deterministic routing recommendation for PRD Preview approval."""
    ac_ids = extract_prd_acceptance_ids(prd_text)
    surface = extract_prd_change_surface(prd_text) or "auto"
    qualifies_fast = bool(prd_approved and ac_ids)
    skip_discovery = surface in LIBRARY_SURFACES
    return {
        "schema_version": "prd-routing-recommendation.v1",
        "recommended_prd_readiness": "approved" if qualifies_fast else "raw",
        "recommended_plan_mode": "task_map_only" if qualifies_fast else "full",
        "recommended_plan_role": "orchestrator" if qualifies_fast else "planner",
        "recommended_skip_scan": qualifies_fast,
        "recommended_plan_review": "none" if qualifies_fast else "targeted",
        "detected_change_surface": surface,
        "recommended_skip_flow_discovery": skip_discovery,
        "extracted_ac_ids": ac_ids,
        "extracted_ac_count": len(ac_ids),
        "reason": (
            "PRD approved with numbered acceptance criteria; OA compiles task_map directly under Kernel mechanical gate"
            if qualifies_fast
            else "PRD lacks approved preview or numbered AC-xxx IDs; keep scan and targeted review available"
        ),
    }


def should_skip_post_verify_discovery(
    *,
    state_dir: Path,
    project_root: Path,
    metadata: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> bool:
    """True when library-only change_surface allows skipping UI/API post-verify discovery."""
    if payload.get("force_post_verify_discovery"):
        return False
    if (metadata.get("post_verify_discovery") == "product_completeness"
            and (metadata.get("product_acceptance") or {}).get("mode") == "blocking"):
        return False
    surface = str(payload.get("change_surface") or metadata.get("change_surface") or "").strip().lower()
    if not surface:
        tm_ref = str(payload.get("task_map_ref") or "").strip()
        if tm_ref:
            tm_path = Path(tm_ref)
            if not tm_path.is_absolute():
                tm_path = Path(state_dir) / tm_path
                if not tm_path.is_file():
                    tm_path = Path(project_root) / tm_ref
            if tm_path.is_file():
                try:
                    tm_data = json.loads(tm_path.read_text(encoding="utf-8"))
                    if isinstance(tm_data, dict):
                        surface = str(tm_data.get("change_surface") or "").strip().lower()
                except Exception:
                    pass
    return surface in LIBRARY_SURFACES


def materialize_inline_plan_outputs(
    *,
    state_dir: Path,
    project_root: Path,
    fanout_id: str,
    artifact_payload: Mapping[str, Any],
    report: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Materialize inline plan_ports (task_map, source_index) & plan_md when ref is missing/unwritten.

    When `plan_review: none` runs directly on a read-only planner/OA without a
    separate Critic/synth stage, the agent submits `task_map` inline in
    `plan_ports[]` (or top-level `task_map`) and `plan_md` in its signed result.
    The Kernel atomically writes these sidecar artifacts under `<state_dir>/artifacts/fanouts/<fid>/`
    and binds `task_map_ref` / `plan_artifact_ref` / `source_index_ref` so downstream
    `task_map.ready` and Plan Artifact Package admission succeed without requiring
    a read-only role to mutate the source tree.
    """
    from zf.core.state.atomic_io import atomic_write_text

    payload = dict(artifact_payload)
    rep = dict(report or {}) if isinstance(report, Mapping) else {}
    safe_fid = re.sub(r"[^A-Za-z0-9._-]+", "-", str(fanout_id or "plan")).strip("-") or "plan"
    out_dir = Path(state_dir) / "artifacts" / "fanouts" / safe_fid

    def _ref_exists(raw_ref: str) -> bool:
        cleaned = str(raw_ref or "").strip()
        if not cleaned:
            return False
        p = Path(cleaned)
        if p.is_absolute():
            return p.is_file()
        return (Path(state_dir) / p).is_file() or (Path(project_root) / p).is_file()

    def _append_artifact_ref(rel_ref: str) -> None:
        refs = [str(x) for x in (payload.get("artifact_refs") or []) if str(x)]
        if rel_ref not in refs:
            refs.append(rel_ref)
        payload["artifact_refs"] = refs

    ports = payload.get("plan_ports") if isinstance(payload.get("plan_ports"), list) else []
    if not ports and isinstance(rep.get("plan_ports"), list):
        ports = list(rep["plan_ports"])

    # 1. Materialize task_map_ref from inline plan_ports or top-level task_map
    cur_tm_ref = str(payload.get("task_map_ref") or "").strip()
    if not _ref_exists(cur_tm_ref):
        tm_body: dict[str, Any] | None = None
        for port in ports:
            if not isinstance(port, Mapping):
                continue
            lname = str(port.get("logical_name") or "").strip().lower()
            sver = str(port.get("schema_version") or "").strip().lower()
            if lname == "task_map" or sver == "task-map.v1":
                if isinstance(port.get("body"), Mapping) and port["body"]:
                    tm_body = dict(port["body"])
                    break
                pref = str(port.get("ref") or "").strip()
                if _ref_exists(pref):
                    payload["task_map_ref"] = pref
                    _append_artifact_ref(pref)
                    break
        if tm_body is None and isinstance(rep.get("task_map"), Mapping) and rep["task_map"]:
            tm_body = dict(rep["task_map"])
        if tm_body is None and isinstance(payload.get("task_map"), Mapping) and payload["task_map"]:
            tm_body = dict(payload["task_map"])
        if tm_body is not None:
            out_dir.mkdir(parents=True, exist_ok=True)
            tm_file = out_dir / "task_map.json"
            atomic_write_text(tm_file, json.dumps(tm_body, ensure_ascii=False, indent=2) + "\n")
            rel_tm = f"artifacts/fanouts/{safe_fid}/task_map.json"
            payload["task_map_ref"] = rel_tm
            _append_artifact_ref(rel_tm)
            if tm_body.get("change_surface") and not payload.get("change_surface"):
                payload["change_surface"] = str(tm_body["change_surface"]).strip().lower()

    # 2. Materialize source_index_ref from inline plan_ports if missing
    cur_si_ref = str(payload.get("source_index_ref") or "").strip()
    if not _ref_exists(cur_si_ref):
        for port in ports:
            if not isinstance(port, Mapping):
                continue
            lname = str(port.get("logical_name") or "").strip().lower()
            sver = str(port.get("schema_version") or "").strip().lower()
            if lname == "source_index" or sver == "source-index.v1":
                if isinstance(port.get("body"), Mapping) and port["body"]:
                    out_dir.mkdir(parents=True, exist_ok=True)
                    si_file = out_dir / "source_index.json"
                    atomic_write_text(si_file, json.dumps(dict(port["body"]), ensure_ascii=False, indent=2) + "\n")
                    rel_si = f"artifacts/fanouts/{safe_fid}/source_index.json"
                    payload["source_index_ref"] = rel_si
                    _append_artifact_ref(rel_si)
                    break

    # 3. Materialize plan_artifact_ref from inline plan_md if missing or points to unwritten repo file
    cur_plan_ref = str(payload.get("plan_artifact_ref") or "").strip()
    plan_md = str(payload.get("plan_md") or rep.get("plan_md") or "").strip()
    if not _ref_exists(cur_plan_ref) and plan_md:
        out_dir.mkdir(parents=True, exist_ok=True)
        plan_file = out_dir / "plan.md"
        atomic_write_text(plan_file, plan_md + "\n")
        rel_plan = f"artifacts/fanouts/{safe_fid}/plan.md"
        # Replace broken non-existent ref in artifact_refs if present
        refs = [str(x) for x in (payload.get("artifact_refs") or []) if str(x) and str(x) != cur_plan_ref]
        if rel_plan not in refs:
            refs.insert(0, rel_plan)
        payload["artifact_refs"] = refs
        payload["plan_artifact_ref"] = rel_plan

    return payload


__all__ = [
    "LIBRARY_SURFACES",
    "TASK_MAP_REF_PREFILL",
    "TaskMapMechanicalGateResult",
    "VALID_CHANGE_SURFACES",
    "check_ac_coverage",
    "check_executable_contracts",
    "detect_dependency_cycles",
    "detect_parallel_write_scope_conflicts",
    "evaluate_task_map_mechanical_gate",
    "extract_prd_acceptance_ids",
    "extract_prd_change_surface",
    "materialize_inline_plan_outputs",
    "recommend_prd_routing",
    "should_skip_post_verify_discovery",
    "uses_inline_task_map",
]
