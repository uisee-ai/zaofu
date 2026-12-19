"""`zf prd run` — ergonomic single-command PRD workflow admission wrapper.

Drives the exact canonical WorkflowStartService + ControlledActionService
transaction (same authorization token, proposal audit trail, and preflight
checks as `zf workflow start --propose` + `--apply`), while eliminating manual
Kanban task creation and multi-step proposal-id plumbing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
from pathlib import Path
from typing import Any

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
from zf.runtime.task_map_mechanical_gate import (
    extract_prd_acceptance_ids,
    extract_prd_change_surface,
)
from zf.runtime.workflow_route_catalog import workflow_route_catalog
from zf.runtime.workflow_runtime_start import ensure_minimal_runtime_state
from zf.runtime.workflow_start import WorkflowStartService


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "prd",
        help="PRD workflow entry helpers (drives canonical workflow-start admission)",
    )
    sub = parser.add_subparsers(dest="prd_cmd")

    p_run = sub.add_parser(
        "run",
        help="Preview, propose, or apply a PRD delivery workflow from a PRD markdown file",
    )
    p_run.add_argument("prd_file", help="Path to the PRD markdown file")
    p_run.add_argument("--task", default="", help="Anchor Kanban task ID (auto-derived if omitted)")
    p_run.add_argument("--route", default="", help="Workflow route ID (auto-selects PRD route if omitted)")
    p_run.add_argument("--objective", default="", help="Override objective text (defaults to PRD heading)")
    p_run.add_argument("--target-root", default=".", help="Target repository root (default: .)")
    p_run.add_argument("--propose", action="store_true", help="Create anchor task if absent and emit proposal")
    p_run.add_argument(
        "--apply",
        action="store_true",
        help="Propose and apply via canonical ControlledActionService (requires authorization token)",
    )
    p_run.add_argument(
        "--keep-alive",
        action="store_true",
        help="Keep an auto-launched runtime resident instead of exiting after idle",
    )
    p_run.add_argument("--authorization-ref", default="", help="Operator authorization reference for --apply")
    p_run.add_argument("--authorization-token", default="", help="Operator token matching ZF_WORKFLOW_ACTION_TOKEN")
    p_run.add_argument("--state-dir", default=None, help="Explicit state directory override")
    p_run.add_argument("--format", choices=["text", "json"], default="text")
    p_run.set_defaults(func=_run_prd)

    parser.set_defaults(func=lambda _a: (parser.print_help(), 0)[1])


def _extract_prd_title(prd_path: Path, text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            title = stripped.lstrip("#").strip()
            if title:
                return title
    return prd_path.stem.replace("-", " ").replace("_", " ").strip() or "PRD Delivery"


def _derive_task_id(prd_path: Path) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", prd_path.stem).strip("-").upper()
    slug = (slug or "DELIVERY")[:24].strip("-")
    return slug if slug.startswith("PRD-") else f"PRD-{slug}"


def _resolve_prd_rel_path(prd_arg: str, project_root: Path) -> tuple[Path, str]:
    raw = Path(prd_arg)
    resolved = raw.resolve() if raw.is_absolute() else (project_root / raw).resolve()
    if not resolved.exists() or not resolved.is_file():
        raise FileNotFoundError(f"PRD file not found: {prd_arg}")
    try:
        rel = resolved.relative_to(project_root.resolve()).as_posix()
    except ValueError as exc:
        raise ValueError(f"PRD file must live inside project root {project_root}: {resolved}") from exc
    return resolved, rel


def _select_prd_route(config: Any, explicit_route: str) -> str:
    if explicit_route:
        return explicit_route
    catalog = workflow_route_catalog(config)
    routes = catalog.get("routes") if isinstance(catalog, dict) else []
    for route in routes or []:
        if isinstance(route, dict) and str(route.get("route_id") or "").startswith("delivery:prd:"):
            return str(route["route_id"])
    for route in routes or []:
        if isinstance(route, dict) and str(route.get("kind") or "") == "prd":
            return str(route.get("route_id") or "")
    return "delivery:prd:standard"


def _resolve_anchor_verification(
    config: Any,
    *,
    route_id: str,
    rel_prd_path: str,
) -> str:
    """Resolve an executable verification command for light-topology PRD flows.

    In ``light`` topology, ``light_flow.maybe_synthesize_light_task_map`` lifts
    ``TaskContract.verification`` directly into ``validation.commands[0]``
    (``light-verification-1``). Emitting English prose there causes every
    worker's ``impl_self_check`` to fail with exit 127 (``Verify: command not
    found``). Prefer the project's declared ``quality_gates.*.required_checks``
    on light routes, falling back to an executable test command.
    """
    from zf.runtime.light_flow import light_flow_metadata

    is_light = route_id.endswith(":light") or light_flow_metadata(config, flow_kind="prd") is not None
    if is_light:
        for gate in (getattr(config, "quality_gates", None) or {}).values():
            if not getattr(gate, "enabled", True):
                continue
            for check in getattr(gate, "required_checks", None) or []:
                cmd = str(check or "").strip()
                if cmd:
                    return cmd
        return "python3 -m pytest -q"
    return f"Verify all acceptance criteria in {rel_prd_path} and pass automated test suite."


def _ensure_anchor_task(
    *,
    state_dir: Path,
    task_id: str,
    title: str,
    rel_prd_path: str,
    ac_ids: list[str],
    owner_role: str = "orchestrator",
    verification: str = "",
) -> None:
    store = TaskStore(state_dir / "kanban.json")
    if store.get(task_id) is not None:
        return
    criteria = [f"Satisfy {ac} defined in {rel_prd_path}" for ac in ac_ids] or [
        f"Deliver approved PRD requirements in {rel_prd_path}"
    ]
    resolved_verification = (
        str(verification or "").strip()
        or f"Verify all acceptance criteria in {rel_prd_path} and pass automated test suite."
    )
    store.add(Task(
        id=task_id,
        title=title,
        status="ready",
        contract=TaskContract(
            spec_ref=rel_prd_path,
            behavior=f"Deliver PRD {title} ({rel_prd_path}) satisfying all acceptance criteria.",
            verification=resolved_verification,
            verification_tiers=["static", "runtime"],
            owner_role=owner_role,
            acceptance_criteria=criteria,
        ),
    ))


def _run_prd(args: argparse.Namespace) -> int:
    try:
        context = _workflow_context(args.state_dir)
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    try:
        prd_path, rel_prd = _resolve_prd_rel_path(args.prd_file, context.project_root)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    prd_text = prd_path.read_text(encoding="utf-8")
    title = _extract_prd_title(prd_path, prd_text)
    ac_ids = sorted(extract_prd_acceptance_ids(prd_text))
    change_surface = extract_prd_change_surface(prd_text)
    task_id = str(args.task or "").strip() or _derive_task_id(prd_path)
    objective = str(args.objective or "").strip() or f"{title} ({rel_prd})"

    service = WorkflowStartService(
        context.state_dir,
        context.config,
        project_root=context.project_root,
    )
    route_id = _select_prd_route(context.config, str(args.route or "").strip())
    parameters: dict[str, Any] = {
        "prd_ref": rel_prd,
        "target_root": str(args.target_root or ".").strip() or ".",
    }
    payload: dict[str, Any] = {
        "task_id": task_id,
        "route_id": route_id,
        "objective": objective,
        "parameters": parameters,
        "origin": "cli",
    }

    if not args.propose and not args.apply:
        existing_task = TaskStore(context.state_dir / "kanban.json").get(task_id)
        if existing_task is not None:
            preview = service.preview(payload, require_bindings=False, origin="cli")
            if preview.get("ok"):
                preview["status"] = "preview"
        else:
            catalog = workflow_route_catalog(context.config)
            routes = catalog.get("routes") if isinstance(catalog, dict) else []
            matched = next(
                (r for r in (routes or []) if isinstance(r, dict) and str(r.get("route_id") or "") == route_id),
                None,
            )
            if matched is None:
                preview = {
                    "ok": False,
                    "status": "workflow_route_unavailable",
                    "task_id": task_id,
                    "route_id": route_id,
                    "reason": f"workflow route {route_id!r} is not configured in zf.yaml",
                }
            else:
                preview = {
                    "ok": True,
                    "status": "preview",
                    "task_id": task_id,
                    "route_id": route_id,
                    "objective": objective,
                    "parameters": parameters,
                    "will_create_anchor_task": True,
                    "route": matched,
                }
        preview["prd_ref"] = rel_prd
        preview["detected_change_surface"] = change_surface
        preview["acceptance_ids"] = ac_ids
        _print_start_result(preview, output_format=args.format)
        return _start_exit_code(preview)

    if args.apply:
        expected_token = os.environ.get("ZF_WORKFLOW_ACTION_TOKEN", "")
        supplied_token = str(args.authorization_token or "")
        if not expected_token:
            denied = {
                "ok": False,
                "status": "authorization_not_configured",
                "reason": "ZF_WORKFLOW_ACTION_TOKEN must be configured by the operator",
                "prd_ref": rel_prd,
            }
            _print_start_result(denied, output_format=args.format)
            return _start_exit_code(denied)
        if not supplied_token or not secrets.compare_digest(
            supplied_token.encode("utf-8"),
            expected_token.encode("utf-8"),
        ):
            denied = {
                "ok": False,
                "status": "authorization_invalid" if supplied_token else "authorization_required",
                "reason": "authorization token is invalid" if supplied_token else "authorization token is required for --apply",
                "prd_ref": rel_prd,
            }
            _print_start_result(denied, output_format=args.format)
            return _start_exit_code(denied)

    ensure_minimal_runtime_state(
        context.project_root,
        context.state_dir,
        config=context.config,
    )
    role_names = [str(getattr(r, "name", "") or "").strip() for r in (context.config.roles or [])]
    if "orchestrator" in role_names:
        plan_role = "orchestrator"
    elif "planner" in role_names:
        plan_role = "planner"
    elif role_names:
        plan_role = role_names[0]
    else:
        plan_role = "planner"
    _ensure_anchor_task(
        state_dir=context.state_dir,
        task_id=task_id,
        title=title,
        rel_prd_path=rel_prd,
        ac_ids=ac_ids,
        owner_role=plan_role,
        verification=_resolve_anchor_verification(
            context.config,
            route_id=route_id,
            rel_prd_path=rel_prd,
        ),
    )
    writer = EventWriter(event_log_from_project(context.state_dir, config=context.config))
    proposal = service.propose(writer, payload, actor="operator:cli", origin="cli")
    if not proposal.get("ok") or not args.apply:
        proposal["prd_ref"] = rel_prd
        _print_start_result(proposal, output_format=args.format)
        return _start_exit_code(proposal)

    auth_ref = str(args.authorization_ref or "").strip() or f"approval:prd-run:{task_id}"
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
    applied["prd_ref"] = rel_prd
    applied.setdefault("proposal_event_id", str(proposal.get("proposal_event_id") or ""))
    if args.format == "json":
        print(json.dumps(applied, ensure_ascii=False, indent=2))
    else:
        _print_start_result(applied, output_format="text")
    return _start_exit_code(applied)
