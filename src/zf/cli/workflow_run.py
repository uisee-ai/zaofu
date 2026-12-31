"""`zf workflow run` — universal single-command workflow launcher for any demand.

Supports every workflow family configured in `zf.yaml` (PRD/feat, issue/bugfix,
refactor/migration, research, general, bounded-agent, or explicit `--route`)
through the exact canonical `WorkflowStartService` + `ControlledActionService`
transaction and automatic runtime startup (`ensure_submitted_workflow_runtime`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
from pathlib import Path
from typing import Any

import yaml

from zf.cli.workflow import (
    _apply_workflow_start,
    _print_start_result,
    _start_exit_code,
    _workflow_context,
)
from zf.core.config.loader import ConfigError
from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.core.task.schema import Task, TaskContract
from zf.core.task.store import TaskStore
from zf.core.workflow.workflow_package import (
    LoadedWorkflowPackage,
    WorkflowPackageError,
    load_workflow_package,
)
from zf.runtime.task_map_mechanical_gate import (
    extract_prd_acceptance_ids,
    extract_prd_change_surface,
)
from zf.runtime.workflow_context_slice import (
    PreparedContextSlice,
    WorkflowContextSliceError,
    persist_workflow_context_slice,
    prepare_workflow_context_slice,
)
from zf.runtime.workflow_route_catalog import workflow_route_catalog
from zf.runtime.workflow_run_wait import wait_for_workflow_run
from zf.runtime.workflow_runtime_start import ensure_minimal_runtime_state
from zf.runtime.workflow_start import WorkflowStartService


_VALID_KINDS = ("auto", "issue", "prd", "feat", "refactor", "research", "workflow")

_KIND_PREFIX = {
    "issue": "ISSUE",
    "prd": "PRD",
    "refactor": "REFACTOR",
    "research": "RESEARCH",
    "workflow": "WF",
}


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "run",
        help="Preview, propose, or apply any demand as a workflow (issue, PRD, refactor, research, general)",
    )
    parser.add_argument(
        "objective_pos",
        nargs="?",
        default="",
        help="Demand objective text (or omit when providing --objective or --from)",
    )
    parser.add_argument(
        "--objective",
        default="",
        help="Explicit objective text (overrides positional objective or source heading)",
    )
    parser.add_argument(
        "--from",
        dest="source_file",
        default="",
        help="Optional markdown/spec/PRD/issue-candidate file inside the project root",
    )
    parser.add_argument(
        "--workflow",
        dest="workflow_package",
        default="",
        help="Saved workflow package dir or name containing workflow.json (and optional program.py)",
    )
    parser.add_argument(
        "--args",
        dest="workflow_args",
        default="{}",
        help="JSON arguments (or @path/to/args.json) validated against workflow.json args_schema",
    )
    parser.add_argument(
        "--kind",
        default="auto",
        choices=list(_VALID_KINDS),
        help="Demand kind (default: auto-detect from inputs and configured routes)",
    )
    parser.add_argument(
        "--route",
        default="",
        help="Explicit workflow route_id from `zf workflow routes` (overrides --kind)",
    )
    parser.add_argument(
        "--task",
        default="",
        help="Anchor Kanban task ID (auto-derived and created if omitted)",
    )
    parser.add_argument(
        "--source-root",
        default="",
        help="Source repository/directory root (required by refactor routes)",
    )
    parser.add_argument(
        "--target-root",
        default=".",
        help="Target repository root (default: .)",
    )
    parser.add_argument(
        "--verification",
        default="",
        help="Executable verification command for the anchor task contract (e.g. 'pytest -q')",
    )
    parser.add_argument(
        "--scope",
        action="append",
        default=[],
        help="Allowed file/glob write scope (repeatable, e.g. --scope 'src/**' --scope 'tests/**')",
    )
    parser.add_argument(
        "--parameters-json",
        default="{}",
        help="Additional route parameters as one JSON object",
    )
    parser.add_argument(
        "--context-file",
        dest="context_file",
        default="",
        help="Optional failure/evidence file (JSON, Markdown, or log) injected as a redacted pre-run context slice",
    )
    parser.add_argument(
        "--context-from-events",
        dest="context_from_events",
        default="",
        help="Optional prior run_id or task_id whose failure/evidence slice from events.jsonl is injected pre-run",
    )
    parser.add_argument(
        "--propose",
        action="store_true",
        help="Initialize minimal state, create anchor task if absent, and emit proposal",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Propose, apply via ControlledActionService, and auto-launch the runtime",
    )
    parser.add_argument(
        "--keep-alive",
        action="store_true",
        help="Keep an auto-launched runtime resident instead of exiting after idle",
    )
    parser.add_argument(
        "--wait",
        nargs="?",
        const=30.0,
        default=None,
        type=float,
        help="Wait up to N seconds (default 30s) for completion before returning async handle",
    )
    parser.add_argument(
        "--authorization-ref",
        default="",
        help="Operator authorization reference for --apply",
    )
    parser.add_argument(
        "--authorization-token",
        default="",
        help="Operator token matching ZF_WORKFLOW_ACTION_TOKEN",
    )
    parser.add_argument(
        "--state-dir",
        default=None,
        help="Explicit state directory override",
    )
    parser.add_argument(
        "--format",
        choices=["text", "md", "json"],
        default="text",
    )
    parser.set_defaults(func=_run_workflow_demand)


def _normalize_kind(kind: str) -> str:
    value = str(kind or "auto").strip().lower()
    if value == "feat":
        return "prd"
    return value or "auto"


def _resolve_source_file(source_arg: str, project_root: Path) -> tuple[Path, str]:
    raw = Path(source_arg)
    resolved = raw.resolve() if raw.is_absolute() else (project_root / raw).resolve()
    if not resolved.exists() or not resolved.is_file():
        raise FileNotFoundError(f"Source file not found: {source_arg}")
    try:
        rel = resolved.relative_to(project_root.resolve()).as_posix()
    except ValueError as exc:
        raise ValueError(
            f"Source file must live inside project root {project_root}: {resolved}"
        ) from exc
    return resolved, rel


def _extract_heading(text: str, fallback: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            title = stripped.lstrip("#").strip()
            if title:
                return title
    return fallback


def _parse_issue_frontmatter(text: str) -> dict[str, Any]:
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}
    try:
        parsed = yaml.safe_load(text[4 : end + 1])
    except yaml.YAMLError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    if str(parsed.get("schema") or "") != "issue-candidate.v1":
        return {}
    return parsed


def _derive_task_id(kind: str, *, source_path: Path | None, objective: str, issue_fm: dict[str, Any]) -> str:
    bug_id = str(issue_fm.get("bug_id") or "").strip()
    if bug_id:
        return bug_id
    prefix = _KIND_PREFIX.get(kind, "WF")
    if source_path is not None:
        slug = re.sub(r"[^A-Za-z0-9]+", "-", source_path.stem).strip("-").upper()
        slug = (slug or "RUN")[:24].strip("-")
        return slug if slug.startswith(f"{prefix}-") else f"{prefix}-{slug}"
    words = re.sub(r"[^A-Za-z0-9]+", "-", objective).strip("-").upper()
    digest = hashlib.sha256(objective.encode("utf-8")).hexdigest()[:6].upper()
    slug = (words[:18].strip("-") + "-" + digest) if words else digest
    return f"{prefix}-{slug}"


def select_route_for_demand(
    config: Any,
    *,
    explicit_route: str = "",
    requested_kind: str = "auto",
    has_source_file: bool = False,
    source_rel_path: str = "",
    has_source_root: bool = False,
    is_issue_candidate: bool = False,
) -> tuple[str, dict[str, Any] | None, str, str]:
    """Select the canonical route from `workflow_route_catalog(config)`.

    Returns `(route_id, matched_route, effective_kind, selection_reason)`.
    """
    catalog = workflow_route_catalog(config)
    routes = [
        r for r in (catalog.get("routes") or [])
        if isinstance(r, dict) and bool(r.get("available", True))
    ]
    if explicit_route:
        matched = next((r for r in routes if str(r.get("route_id") or "") == explicit_route), None)
        eff_kind = str((matched or {}).get("kind") or _normalize_kind(requested_kind) or "workflow")
        return explicit_route, matched, eff_kind, "explicit --route"

    kind = _normalize_kind(requested_kind)

    def _pick_by_kind(target_kind: str) -> dict[str, Any] | None:
        if target_kind == "research":
            for pref in ("research:adaptive:", "research:fixed:", "research:"):
                found = next((r for r in routes if str(r.get("route_id") or "").startswith(pref)), None)
                if found is not None:
                    return found
        if target_kind == "workflow":
            for family in ("agent", "general"):
                found = next((r for r in routes if str(r.get("family") or "") == family), None)
                if found is not None:
                    return found
        for pref in (f"delivery:{target_kind}:standard", f"delivery:{target_kind}:"):
            found = next((r for r in routes if str(r.get("route_id") or "").startswith(pref)), None)
            if found is not None:
                return found
        return next((r for r in routes if str(r.get("kind") or "") == target_kind), None)

    if kind != "auto":
        matched = _pick_by_kind(kind)
        if matched is not None:
            return str(matched["route_id"]), matched, str(matched.get("kind") or kind), f"matched --kind={kind}"
        fallback_id = (
            f"delivery:{kind}:standard"
            if kind in {"issue", "prd", "refactor"}
            else f"{kind}:standard"
        )
        return fallback_id, None, kind, f"no configured route for --kind={kind}"

    # Auto selection based strictly on mechanical input shape + configured catalog.
    if is_issue_candidate:
        # A typed bug report must not become a PRD when its route is disabled.
        matched = _pick_by_kind("issue")
        route_id = str(matched["route_id"]) if matched else "delivery:issue:standard"
        return route_id, matched, "issue", "auto: issue-candidate.v1 frontmatter"
    inferred_order: list[tuple[str, str]] = []
    if has_source_root:
        inferred_order.append(("refactor", "auto: --source-root provided"))
    if has_source_file and "prd" in Path(source_rel_path).name.lower():
        inferred_order.append(("prd", "auto: PRD source file"))
    if has_source_file:
        inferred_order.append(("prd", "auto: source spec file"))
    inferred_order.extend([
        ("issue", "auto: default issue delivery route"),
        ("workflow", "auto: default general/agent workflow route"),
        ("prd", "auto: default prd delivery route"),
        ("refactor", "auto: default refactor route"),
        ("research", "auto: default research route"),
    ])

    seen_kinds: set[str] = set()
    for candidate_kind, reason in inferred_order:
        if candidate_kind in seen_kinds:
            continue
        seen_kinds.add(candidate_kind)
        matched = _pick_by_kind(candidate_kind)
        if matched is not None:
            return str(matched["route_id"]), matched, str(matched.get("kind") or candidate_kind), reason

    if routes:
        first = routes[0]
        return (
            str(first["route_id"]),
            first,
            str(first.get("kind") or "workflow"),
            "auto: first available configured route",
        )
    return "delivery:issue:standard", None, "issue", "no routes configured in zf.yaml"


def _resolve_anchor_owner_role(config: Any, matched_route: dict[str, Any] | None) -> str:
    """Pick a valid configured role name for an auto-created anchor TaskContract."""
    roles = list(getattr(config, "roles", []) or [])
    names = [str(getattr(r, "name", "") or "").strip() for r in roles if str(getattr(r, "name", "") or "").strip()]
    if not names:
        return ""
    for preferred in ("orchestrator", "planner"):
        if preferred in names:
            return preferred
    route_roles = [str(x).strip() for x in ((matched_route or {}).get("roles") or []) if str(x).strip()]
    by_instance = {
        str(getattr(r, "instance_id", "") or "").strip(): str(getattr(r, "name", "") or "").strip()
        for r in roles
    }
    for candidate in route_roles:
        if candidate in names:
            return candidate
        if candidate in by_instance and by_instance[candidate]:
            return by_instance[candidate]
    return names[0]


def _ensure_demand_anchor_task(
    *,
    state_dir: Path,
    task_id: str,
    title: str,
    objective: str,
    effective_kind: str,
    source_rel: str,
    ac_ids: list[str],
    issue_fm: dict[str, Any],
    owner_role: str,
    explicit_verification: str = "",
    explicit_scope: list[str] | None = None,
    is_light_route: bool = False,
    context_slice_ref: dict[str, Any] | None = None,
    context_excerpt: str = "",
) -> bool:
    """Create the anchor Kanban Task if missing. Returns True when newly created."""
    store = TaskStore(state_dir / "kanban.json")
    if store.get(task_id) is not None:
        return False

    cleaned_scope = [str(p).strip() for p in (explicit_scope or []) if str(p).strip()]
    cleaned_verification = str(explicit_verification or "").strip()
    handoff_artifacts = [str(context_slice_ref["ref"])] if context_slice_ref and context_slice_ref.get("ref") else []
    source_excerpt = str(context_excerpt or "").strip()

    if issue_fm:
        repro = cleaned_verification or str(issue_fm.get("repro_command") or "").strip()
        allowed = cleaned_scope or [
            str(p) for p in (issue_fm.get("allowed_paths") or []) if str(p).strip()
        ]
        expected = str(issue_fm.get("expected") or "issue resolved and reproduction passes").strip()
        contract = TaskContract(
            behavior=objective or str(issue_fm.get("title") or title),
            scope=allowed,
            verification=repro,
            verification_tiers=["static", "runtime"],
            acceptance=f"reproduction passes: {repro}; expected: {expected}",
            owner_role=owner_role,
            source_ref=source_rel,
            spec_ref=source_rel,
            source_key=str(issue_fm.get("dedupe_key") or ""),
            source_excerpt=source_excerpt,
            handoff_artifacts=handoff_artifacts,
            acceptance_criteria=[f"Fix {task_id}: {expected}"],
        )
    else:
        criteria = [f"Satisfy {ac} defined in {source_rel}" for ac in ac_ids] or [
            f"Deliver objective: {objective}"
        ]
        if cleaned_verification:
            verification = cleaned_verification
        elif is_light_route:
            verification = "python -m pytest -q"
        elif source_rel:
            verification = f"Verify all acceptance criteria in {source_rel} and pass automated test suite."
        else:
            verification = f"Verify objective completion ({effective_kind}) with focused automated checks."
        contract = TaskContract(
            spec_ref=source_rel,
            source_ref=source_rel,
            spec_skip_reason=(
                ""
                if source_rel
                else f"inline {effective_kind} workflow demand submitted via zf workflow run"
            ),
            behavior=objective,
            scope=cleaned_scope or (["src/**", "tests/**"] if is_light_route else []),
            verification=verification,
            verification_tiers=["static", "runtime"],
            owner_role=owner_role,
            source_excerpt=source_excerpt,
            handoff_artifacts=handoff_artifacts,
            acceptance_criteria=criteria,
        )

    store.add(Task(
        id=task_id,
        title=title,
        status="ready",
        contract=contract,
    ))
    return True


def _check_apply_authorization(
    *,
    authorization_token: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    expected_token = os.environ.get("ZF_WORKFLOW_ACTION_TOKEN", "")
    supplied_token = str(authorization_token or "")
    base = dict(extra or {})
    if not expected_token:
        return {
            **base,
            "ok": False,
            "status": "authorization_not_configured",
            "reason": "ZF_WORKFLOW_ACTION_TOKEN must be configured by the operator",
        }
    if not supplied_token or not secrets.compare_digest(
        supplied_token.encode("utf-8"),
        expected_token.encode("utf-8"),
    ):
        return {
            **base,
            "ok": False,
            "status": "authorization_invalid" if supplied_token else "authorization_required",
            "reason": (
                "authorization token is invalid"
                if supplied_token
                else "authorization token is required for --apply"
            ),
        }
    return None


def _parse_json_object_arg(raw: str, flag_name: str, *, project_root: Path) -> dict[str, Any]:
    text = str(raw or "{}").strip() or "{}"
    if text.startswith("@"):
        file_ref = Path(text[1:].strip())
        resolved = file_ref.resolve() if file_ref.is_absolute() else (project_root / file_ref).resolve()
        if not resolved.is_file():
            raise ValueError(f"{flag_name} file not found: {file_ref}")
        text = resolved.read_text(encoding="utf-8")
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError(f"{flag_name} must be a JSON object")
    return parsed


def _run_workflow_demand(args: argparse.Namespace) -> int:
    try:
        context = _workflow_context(args.state_dir)
        extra_params = _parse_json_object_arg(
            args.parameters_json, "--parameters-json", project_root=context.project_root,
        )
        raw_pkg_args = _parse_json_object_arg(
            getattr(args, "workflow_args", "{}"), "--args", project_root=context.project_root,
        )
    except (ConfigError, json.JSONDecodeError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    loaded_package: LoadedWorkflowPackage | None = None
    pkg_spec = str(getattr(args, "workflow_package", "") or "").strip()
    if pkg_spec:
        try:
            loaded_package = load_workflow_package(
                pkg_spec,
                project_root=context.project_root,
                raw_args=raw_pkg_args,
            )
        except WorkflowPackageError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    prepared_context: PreparedContextSlice | None = None
    try:
        prepared_context = prepare_workflow_context_slice(
            project_root=context.project_root,
            state_dir=context.state_dir,
            config=context.config,
            context_file=str(getattr(args, "context_file", "") or ""),
            context_from_events=str(getattr(args, "context_from_events", "") or ""),
        )
    except WorkflowContextSliceError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    source_arg = str(args.source_file or "").strip()
    source_path: Path | None = None
    source_rel = ""
    source_text = ""
    issue_fm: dict[str, Any] = {}
    ac_ids: list[str] = []
    change_surface: dict[str, Any] = {}
    if source_arg:
        try:
            source_path, source_rel = _resolve_source_file(source_arg, context.project_root)
        except (FileNotFoundError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        source_text = source_path.read_text(encoding="utf-8")
        issue_fm = _parse_issue_frontmatter(source_text)
        ac_ids = sorted(extract_prd_acceptance_ids(source_text))
        change_surface = extract_prd_change_surface(source_text)

    objective_input = str(args.objective or "").strip() or str(args.objective_pos or "").strip()
    if not objective_input and loaded_package is not None:
        objective_input = loaded_package.objective
    if not objective_input and not source_path:
        print(
            "Error: provide an objective (positional or --objective), --from <file>, or --workflow <pkg>",
            file=sys.stderr,
        )
        return 2

    fallback_title = (
        str(issue_fm.get("title") or "").strip()
        or (loaded_package.name if loaded_package is not None else "")
        or (source_path.stem.replace("-", " ").replace("_", " ").strip() if source_path else "")
        or objective_input[:80]
        or "Workflow Demand"
    )
    title = (
        str(issue_fm.get("title") or "").strip()
        or (objective_input[:80] if objective_input and not source_path else "")
        or _extract_heading(source_text, fallback_title)
    )
    objective = objective_input or (f"{title} ({source_rel})" if source_rel else title)

    source_root = str(args.source_root or "").strip() or (loaded_package.source_root if loaded_package else "")
    cli_target_root = str(args.target_root or ".").strip() or "."
    target_root = (
        cli_target_root
        if cli_target_root != "." or loaded_package is None or not loaded_package.target_root
        else loaded_package.target_root
    )
    explicit_route = str(args.route or "").strip() or (loaded_package.route if loaded_package else "")
    requested_kind = (
        str(args.kind or "auto")
        if str(args.kind or "auto") != "auto" or loaded_package is None
        else loaded_package.kind
    )
    route_id, matched_route, effective_kind, selection_reason = select_route_for_demand(
        context.config,
        explicit_route=explicit_route,
        requested_kind=requested_kind,
        has_source_file=source_path is not None,
        source_rel_path=source_rel,
        has_source_root=bool(source_root),
        is_issue_candidate=bool(issue_fm),
    )

    task_id = str(args.task or "").strip() or _derive_task_id(
        effective_kind,
        source_path=source_path,
        objective=objective,
        issue_fm=issue_fm,
    )

    parameters: dict[str, Any] = dict(extra_params)
    parameters.setdefault("target_root", target_root)
    if source_root:
        parameters.setdefault("source_root", source_root)
    if source_rel:
        if effective_kind == "prd":
            parameters.setdefault("prd_ref", source_rel)
        else:
            parameters.setdefault("source_ref", source_rel)
    if loaded_package is not None:
        parameters.setdefault("workflow_package", loaded_package.summary_payload())
        if loaded_package.args:
            parameters.setdefault("workflow_args", dict(loaded_package.args))

    payload: dict[str, Any] = {
        "task_id": task_id,
        "route_id": route_id,
        "objective": objective,
        "parameters": parameters,
        "origin": "cli",
    }

    meta_fields: dict[str, Any] = {
        "kind": effective_kind,
        "route_selection_reason": selection_reason,
    }
    if loaded_package is not None:
        meta_fields["workflow_package"] = loaded_package.summary_payload()
    if prepared_context is not None:
        meta_fields["context_slice"] = prepared_context.preview_metadata()
    if source_rel:
        meta_fields["source_ref"] = source_rel
        if effective_kind == "prd":
            meta_fields["prd_ref"] = source_rel
    if ac_ids:
        meta_fields["acceptance_ids"] = ac_ids
    if change_surface:
        meta_fields["detected_change_surface"] = change_surface

    service = WorkflowStartService(
        context.state_dir,
        context.config,
        project_root=context.project_root,
    )

    if matched_route is None:
        unavailable = {
            "ok": False,
            "status": "workflow_route_unavailable",
            "task_id": task_id,
            "route_id": route_id,
            "reason": f"workflow route {route_id!r} is not configured in zf.yaml",
            **meta_fields,
        }
        _print_start_result(unavailable, output_format=args.format)
        return _start_exit_code(unavailable)

    verification = str(args.verification or "").strip() or (
        loaded_package.verification if loaded_package else ""
    )
    scope = list(args.scope or []) or (list(loaded_package.scope) if loaded_package else [])
    if issue_fm:
        from zf.cli.issue import _validate as validate_issue_candidate

        # Validate the same effective contract that will be bound to the task.
        candidate = dict(issue_fm)
        if verification:
            candidate["repro_command"] = verification
        if scope:
            candidate["allowed_paths"] = scope
        errors = validate_issue_candidate(candidate)
        if errors:
            invalid = {
                **meta_fields,
                "ok": False,
                "status": "invalid_payload",
                "task_id": task_id,
                "route_id": route_id,
                "reason": "; ".join(errors),
            }
            _print_start_result(invalid, output_format=args.format)
            return _start_exit_code(invalid)

    if not args.propose and not args.apply:
        kanban_path = context.state_dir / "kanban.json"
        existing_task = TaskStore(kanban_path).get(task_id) if kanban_path.exists() else None
        if existing_task is not None:
            preview = service.preview(payload, require_bindings=False, origin="cli")
            if preview.get("ok"):
                preview["status"] = "preview"
        else:
            preview = {
                "ok": True,
                "status": "preview",
                "task_id": task_id,
                "route_id": route_id,
                "objective": objective,
                "parameters": parameters,
                "will_create_anchor_task": True,
                "will_initialize_state_dir": not (context.state_dir / "session.yaml").exists(),
                "route": matched_route,
            }
        preview.update(meta_fields)
        _print_start_result(preview, output_format=args.format)
        return _start_exit_code(preview)

    if args.apply:
        denied = _check_apply_authorization(
            authorization_token=str(args.authorization_token or ""),
            extra=meta_fields,
        )
        if denied is not None:
            _print_start_result(denied, output_format=args.format)
            return _start_exit_code(denied)

    ensure_minimal_runtime_state(
        context.project_root,
        context.state_dir,
        config=context.config,
    )
    context_slice_ref: dict[str, Any] | None = None
    if prepared_context is not None:
        context_slice_ref = persist_workflow_context_slice(context.state_dir, prepared_context)
        parameters["context_slice_ref"] = context_slice_ref
        parameters["context_slice_summary"] = prepared_context.summary_text
        meta_fields["context_slice"] = prepared_context.preview_metadata(sidecar_ref=context_slice_ref)
    owner_role = _resolve_anchor_owner_role(context.config, matched_route)
    is_light_route = bool(
        matched_route
        and (
            str(matched_route.get("flow_topology") or "") == "light"
            or str(matched_route.get("entry_class") or "") == "light_adapter"
        )
    )
    _ensure_demand_anchor_task(
        state_dir=context.state_dir,
        task_id=task_id,
        title=title,
        objective=objective,
        effective_kind=effective_kind,
        source_rel=source_rel or (loaded_package.manifest_rel if loaded_package else ""),
        ac_ids=ac_ids,
        issue_fm=issue_fm,
        owner_role=owner_role,
        explicit_verification=verification,
        explicit_scope=scope,
        is_light_route=is_light_route,
        context_slice_ref=context_slice_ref,
        context_excerpt=prepared_context.excerpt_text if prepared_context is not None else "",
    )

    writer = EventWriter(event_log_from_project(context.state_dir, config=context.config))
    proposal = service.propose(writer, payload, actor="operator:cli", origin="cli")
    if not proposal.get("ok") or not args.apply:
        proposal.update(meta_fields)
        _print_start_result(proposal, output_format=args.format)
        return _start_exit_code(proposal)

    auth_ref = str(args.authorization_ref or "").strip() or f"approval:workflow-run:{task_id}"
    previous_keep = os.environ.get("ZF_RUNTIME_EXIT_ON_IDLE")
    try:
        if getattr(args, "keep_alive", False):
            os.environ["ZF_RUNTIME_EXIT_ON_IDLE"] = "0"
        applied = _apply_workflow_start(
            context=context,
            proposal_event_id=str(proposal.get("proposal_event_id") or "").strip(),
            authorization_ref=auth_ref,
            authorization_token=str(args.authorization_token or ""),
        )
    finally:
        if getattr(args, "keep_alive", False):
            if previous_keep is None:
                os.environ.pop("ZF_RUNTIME_EXIT_ON_IDLE", None)
            else:
                os.environ["ZF_RUNTIME_EXIT_ON_IDLE"] = previous_keep

    applied.update(meta_fields)
    applied.setdefault("proposal_event_id", str(proposal.get("proposal_event_id") or ""))
    wait_budget = getattr(args, "wait", None)
    if wait_budget is not None and applied.get("ok"):
        wait_result = wait_for_workflow_run(
            state_dir=context.state_dir,
            config=context.config,
            workflow_run_id=str(applied.get("workflow_run_id") or ""),
            request_id=str(applied.get("request_id") or ""),
            workflow_invoke_event_id=str(
                applied.get("workflow_invoke_event_id") or applied.get("event_id") or ""
            ),
            timeout_seconds=float(wait_budget),
        )
        applied["wait_result"] = wait_result
        if wait_result["status"] in {"failed", "blocked", "rejected"}:
            applied["ok"] = False
            applied["reason"] = str(
                wait_result.get("reason")
                or f"workflow run ended with {wait_result.get('terminal_event_type') or wait_result['status']}"
            )
    _print_start_result(applied, output_format=args.format)
    return _start_exit_code(applied)
