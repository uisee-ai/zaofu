"""zf workflow — workflow topology + per-task audit utilities."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Iterable

from zf.core.config.loader import ConfigError, load_config
from zf.core.config.project_context import resolve_project_context
from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.core.security.redaction import redact_obj
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.core.workflow.inspection import (
    build_workflow_inspection_report,
    inspection_failed,
)
from zf.core.workflow.inspection_render import (
    render_workflow_inspection_markdown,
    write_workflow_inspection_artifacts,
)
from zf.core.workflow.topology import WorkflowEventSets, WorkflowTopology
from zf.runtime.gate_projection import project_gate_projection
from zf.runtime.hook_registry import project_hook_registry
from zf.runtime.profile_policy import gate_policy_for_task
from zf.runtime.stage_contract import evaluate_stage_contract
from zf.runtime.workflow_anchor import is_workflow_fanout_anchor_task
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.workflow_start import (
    WORKFLOW_START_ACTION,
    WorkflowStartService,
    workflow_start_proposal,
)


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("workflow", help="Inspect workflow topology")
    sub = parser.add_subparsers(dest="workflow_cmd")
    from zf.cli.workflow_prepare import register as register_prepare
    register_prepare(sub)
    from zf.cli.workflow_run import register as register_run
    register_run(sub)
    from zf.cli.workflow_team import register as register_team
    register_team(sub)
    from zf.cli.workflow_schedule import register as register_schedule

    register_schedule(sub)
    from zf.cli.artifact_milestone import register_operator
    register_operator(sub)

    render = sub.add_parser("render", help="Render linear and star topology")
    render.set_defaults(func=_run_render)

    inspect = sub.add_parser(
        "inspect",
        help="Preflight inspect workflow graph, handoff, affinity, and skills",
    )
    inspect.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to zf.yaml (default: nearest project zf.yaml)",
    )
    inspect.add_argument("--format", choices=["md", "json"], default="md")
    inspect.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 on WARN as well as STOP",
    )
    inspect.add_argument(
        "--write-artifact",
        action="store_true",
        help="Write inspect JSON/MD under project.state_dir artifacts",
    )
    inspect.set_defaults(func=_run_inspect)

    routes = sub.add_parser(
        "routes",
        help="List active workflow routes bound to a Task",
    )
    routes.add_argument("--task", required=True)
    routes.add_argument("--format", choices=["md", "json"], default="md")
    routes.add_argument("--state-dir", default=None)
    routes.set_defaults(func=_run_routes)

    start = sub.add_parser(
        "start",
        help="Preview, propose, or apply a Task-bound workflow route",
    )
    mode = start.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--propose", action="store_true")
    mode.add_argument("--apply", action="store_true")
    start.add_argument("--task", default="")
    start.add_argument("--route", default="")
    start.add_argument("--objective", default="")
    start.add_argument(
        "--parameters-json",
        default="{}",
        help="Route parameters as one JSON object",
    )
    start.add_argument("--proposal-event-id", default="")
    start.add_argument("--authorization-ref", default="")
    start.add_argument(
        "--authorization-token",
        default="",
        help=(
            "Operator token matching ZF_WORKFLOW_ACTION_TOKEN; "
            "never expose it to a provider session"
        ),
    )
    start.add_argument("--format", choices=["md", "json"], default="md")
    start.add_argument("--state-dir", default=None)
    start.set_defaults(func=_run_start)

    # EVAL-WORKFLOW-AUDIT-001 (doc 43 §2.3): per-task completeness audit
    audit = sub.add_parser(
        "audit",
        help="Audit task workflow completeness (required_events, stage_order)",
    )
    audit.add_argument(
        "--task", default=None,
        help="Single task id (otherwise audits all in_progress tasks)",
    )
    audit.add_argument(
        "--since", default=None,
        help="Time window (e.g. 24h, 7d); only audit tasks active in the window",
    )
    audit.add_argument(
        "--format", choices=["md", "json"], default="md",
    )
    audit.add_argument(
        "--strict", action="store_true",
        help="Exit 1 if any task is partial / non-compliant",
    )
    audit.add_argument(
        "--state-dir", default=None,
    )
    audit.set_defaults(func=_run_audit)

    gates = sub.add_parser(
        "gates",
        help="Render the effective read-only gate projection",
    )
    gates.add_argument("--format", choices=["md", "json"], default="md")
    gates.add_argument("--state-dir", default=None)
    gates.set_defaults(func=_run_gates)

    hooks = sub.add_parser(
        "hooks",
        help="Render the effective read-only hook registry",
    )
    hooks.add_argument("--format", choices=["md", "json"], default="md")
    hooks.add_argument("--state-dir", default=None)
    hooks.set_defaults(func=_run_hooks)

    parser.set_defaults(func=_run)


def _run(args: argparse.Namespace) -> int:
    print(
        "Usage: zf workflow render | zf workflow inspect | "
        "zf workflow routes | zf workflow run | zf workflow start | "
        "zf workflow audit | zf workflow gates | zf workflow hooks",
        file=sys.stderr,
    )
    return 2


def _run_render(args: argparse.Namespace) -> int:
    try:
        config = load_config(Path.cwd() / "zf.yaml")
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    topology = WorkflowTopology.from_config(config)
    print(topology.full_ascii_render())
    return 0


def _run_inspect(args: argparse.Namespace) -> int:
    try:
        if args.config is not None:
            config_path = args.config.expanduser().resolve()
            config = load_config(config_path)
            project_root = config_path.parent
            state_dir = Path(config.project.state_dir)
            if not state_dir.is_absolute():
                state_dir = project_root / state_dir
        else:
            context = resolve_project_context(require_config=True)
            if context.config is None:
                raise ConfigError(f"Config file not found: {context.config_path}")
            config = context.config
            project_root = context.project_root
            state_dir = context.state_dir
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    report = build_workflow_inspection_report(
        config,
        project_root=project_root,
        state_dir=state_dir,
    )
    artifact_refs = {}
    if args.write_artifact:
        artifact_refs = write_workflow_inspection_artifacts(
            report,
            state_dir=state_dir,
        )
        report["artifact_refs"] = artifact_refs
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_workflow_inspection_markdown(report), end="")
        if artifact_refs:
            print("Artifacts:")
            for kind, path in artifact_refs.items():
                print(f"  - {kind}: {path}")
    return 1 if inspection_failed(report, strict=args.strict) else 0


def _workflow_context(state_dir: str | None):
    context = resolve_project_context(
        explicit_state_dir=state_dir,
        require_config=True,
        load_config_with_explicit=True,
    )
    if context.config is None:
        raise ConfigError(f"Config file not found: {context.config_path}")
    return context


def _run_routes(args: argparse.Namespace) -> int:
    try:
        context = _workflow_context(args.state_dir)
    except ConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    result = WorkflowStartService(
        context.state_dir,
        context.config,
        project_root=context.project_root,
    ).routes(task_id=args.task)
    _print_start_result(result, output_format=args.format)
    return 0 if result.get("ok") else 1


def _run_start(args: argparse.Namespace) -> int:
    try:
        context = _workflow_context(args.state_dir)
        parameters = json.loads(args.parameters_json)
    except (ConfigError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if not isinstance(parameters, dict):
        print("Error: --parameters-json must be a JSON object", file=sys.stderr)
        return 2

    service = WorkflowStartService(
        context.state_dir,
        context.config,
        project_root=context.project_root,
    )
    if args.apply:
        result = _apply_workflow_start(
            context=context,
            proposal_event_id=str(args.proposal_event_id or "").strip(),
            authorization_ref=str(args.authorization_ref or "").strip(),
            authorization_token=str(args.authorization_token or ""),
        )
    else:
        payload = {
            "task_id": str(args.task or "").strip(),
            "route_id": str(args.route or "").strip(),
            "objective": str(args.objective or "").strip(),
            "parameters": parameters,
            "origin": "cli",
        }
        if args.propose:
            writer = EventWriter(
                event_log_from_project(
                    context.state_dir,
                    config=context.config,
                )
            )
            result = service.propose(
                writer,
                payload,
                actor="operator:cli",
                origin="cli",
            )
        else:
            result = service.preview(
                payload,
                require_bindings=False,
                origin="cli",
            )
            if result.get("ok"):
                result["status"] = "preview"
    _print_start_result(result, output_format=args.format)
    return _start_exit_code(result)


def _apply_workflow_start(
    *,
    context,
    proposal_event_id: str,
    authorization_ref: str,
    authorization_token: str,
) -> dict[str, Any]:
    if not proposal_event_id:
        return {
            "ok": False,
            "status": "invalid_payload",
            "action": WORKFLOW_START_ACTION,
            "reason": "proposal_event_id is required for --apply",
        }
    if not authorization_ref:
        return {
            "ok": False,
            "status": "authorization_required",
            "action": WORKFLOW_START_ACTION,
            "reason": "authorization_ref is required for --apply",
        }
    expected_token = os.environ.get("ZF_WORKFLOW_ACTION_TOKEN", "")
    if not expected_token:
        return {
            "ok": False,
            "status": "authorization_not_configured",
            "action": WORKFLOW_START_ACTION,
            "reason": (
                "ZF_WORKFLOW_ACTION_TOKEN must be configured by the operator"
            ),
        }
    if not authorization_token:
        return {
            "ok": False,
            "status": "authorization_required",
            "action": WORKFLOW_START_ACTION,
            "reason": "authorization token is required for --apply",
        }
    if not secrets.compare_digest(
        authorization_token.encode("utf-8"),
        expected_token.encode("utf-8"),
    ):
        return {
            "ok": False,
            "status": "authorization_invalid",
            "action": WORKFLOW_START_ACTION,
            "reason": "authorization token is invalid",
        }
    writer = EventWriter(
        event_log_from_project(context.state_dir, config=context.config)
    )
    proposal = workflow_start_proposal(
        writer.event_log.read_all(),
        proposal_event_id,
    )
    if proposal is None:
        return {
            "ok": False,
            "status": "proposal_not_found",
            "action": WORKFLOW_START_ACTION,
            "reason": "valid workflow-start proposal was not found",
        }
    payload = dict(proposal.get("payload") or {})
    payload.update({
        "proposal_event_id": proposal_event_id,
        "authorization_ref": authorization_ref,
    })
    # The controlled service checks exact proposal replay under its lock before
    # validating current bindings. First apply may legitimately bind a Request
    # to the Task, so repeating a pre-start preview here rejects a valid replay.
    requested = writer.emit(
        "control.action.requested",
        actor="operator:cli",
        task_id=str(payload.get("task_id") or ""),
        payload=redact_obj({
            "action": WORKFLOW_START_ACTION,
            "proposal_event_id": proposal_event_id,
            "authorization_ref": authorization_ref,
        }),
    )
    return ControlledActionService(
        context.state_dir,
        writer,
        config=context.config,
        project_root=context.project_root,
        actor="operator:cli",
        source="cli",
        surface="cli",
    ).execute(
        action=WORKFLOW_START_ACTION,
        requested_action="zf workflow start --apply",
        payload=payload,
        requested=requested,
    )


def _print_start_result(
    result: dict[str, Any],
    *,
    output_format: str,
) -> None:
    if output_format == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    status = str(result.get("status") or "unknown")
    print(f"workflow start: {status}")
    for key in (
        "task_id",
        "kind",
        "route_id",
        "route_selection_reason",
        "proposal_event_id",
        "workflow_run_id",
        "event_id",
    ):
        value = result.get(key)
        if value:
            print(f"- {key}: `{value}`")
    runtime_start = result.get("runtime_start")
    if isinstance(runtime_start, dict) and runtime_start:
        rt_status = runtime_start.get("status") or "unknown"
        rt_pid = runtime_start.get("pid") or ""
        rt_launched = runtime_start.get("launched")
        print(
            f"- runtime: `{rt_status}`"
            + (f" (pid={rt_pid})" if rt_pid else "")
            + (" [auto-launched]" if rt_launched else "")
        )
        if runtime_start.get("log_ref"):
            print(f"- runtime_log: `{runtime_start['log_ref']}`")
    pkg = result.get("workflow_package")
    if isinstance(pkg, dict) and pkg.get("name"):
        prog = pkg.get("compiled_program") or {}
        prog_note = (
            f", compiled={str(prog.get('compiled_sha256') or '')[:12]}"
            if isinstance(prog, dict) and prog.get("compiled_sha256")
            else ""
        )
        print(f"- workflow_package: `{pkg['name']}` (`{pkg.get('manifest_ref') or ''}`{prog_note})")
    ctx_slice = result.get("context_slice")
    if isinstance(ctx_slice, dict) and ctx_slice.get("sources"):
        ref_note = f" -> `{ctx_slice['ref']}`" if ctx_slice.get("ref") else ""
        print(f"- context_slice: `{', '.join(ctx_slice['sources'])}`{ref_note}")
    wait_res = result.get("wait_result")
    if isinstance(wait_res, dict) and wait_res:
        wait_note = (
            f" ({wait_res['terminal_event_type']}, {wait_res.get('elapsed_seconds', 0)}s)"
            if wait_res.get("terminal_event_type")
            else f" (async after {wait_res.get('elapsed_seconds', 0)}s)"
        )
        print(f"- wait: `{wait_res.get('status') or 'unknown'}`{wait_note}")
        if wait_res.get("phases"):
            print(f"- phases: `{', '.join(wait_res['phases'])}`")
    routes = result.get("routes")
    if isinstance(routes, list):
        for route in routes:
            if not isinstance(route, dict):
                continue
            print(
                "- "
                f"`{route.get('route_id') or ''}` "
                f"({route.get('topology') or 'unknown'}, "
                f"roles={len(route.get('roles') or [])})"
            )
    if not result.get("ok"):
        print(f"- reason: {result.get('reason') or 'workflow start failed'}")


def _start_exit_code(result: dict[str, Any]) -> int:
    if result.get("ok"):
        return 0
    status = str(result.get("status") or "")
    if status.startswith("authorization_"):
        return 3
    if status in {
        "preflight_blocked",
        "workflow_route_unavailable",
        "workflow_task_stale",
    }:
        return 4
    if status in {"invalid_payload", "proposal_not_found"}:
        return 2
    return 1


# ---------------------------------------------------------------------------
# EVAL-WORKFLOW-AUDIT-001
# ---------------------------------------------------------------------------


# Stage order — derived from WorkflowEventSets baseline. Used to detect
# stage_order violations (e.g. judge.passed before static_gate.passed).
_DEFAULT_STAGE_ORDER: tuple[str, ...] = (
    "task.dispatched",
    "arch.proposal.done",
    "design.critique.done",
    "dev.build.done",
    "static_gate.passed",
    "review.approved",
    "test.passed",
    "judge.passed",
)

_LANE_STAGE_ORDER: tuple[str, ...] = (
    "task.dispatched",
    "dev.build.done",
    "static_gate.passed",
    "verify.passed",
    "test.passed",
    "judge.passed",
)

_FEATURE_LEVEL_AUDIT_EVENTS = frozenset({
    "candidate.integration.completed",
    "test.passed",
    "judge.passed",
})


def _event_payload(event: Any) -> dict[str, Any]:
    payload = getattr(event, "payload", {})
    return payload if isinstance(payload, dict) else {}


def _list_contains_task(value: object, task_id: str) -> bool:
    return isinstance(value, list) and task_id in {
        str(item) for item in value
    }


def _event_matches_task(event: Any, task_id: str, task: Task | None) -> bool:
    """Return whether an event is evidence for one concrete task.

    Fanout aggregate events intentionally omit ``event.task_id``.  They still
    carry a canonical task id in payload, a task-suffixed child id, or a
    feature/pdd id.  Keep this association local to the read-only audit: it
    must not alter EventLog truth or task state.
    """
    if str(getattr(event, "task_id", "") or "") == task_id:
        return True
    payload = _event_payload(event)
    if str(payload.get("task_id") or "") == task_id:
        return True
    if str(payload.get("upstream_task_id") or "") == task_id:
        return True
    for key in ("completed_task_ids", "required_task_ids", "task_ids"):
        if _list_contains_task(payload.get(key), task_id):
            return True
    child_id = str(payload.get("child_id") or "")
    if child_id.endswith(f"-{task_id}"):
        return True

    # Candidate/test/judge aggregates are feature scoped.  Associate only
    # known terminal aggregate types to avoid treating unrelated plan/scan
    # telemetry for the same feature as task evidence.
    feature_id = str(getattr(getattr(task, "contract", None), "feature_id", "") or "")
    if feature_id and getattr(event, "type", "") in _FEATURE_LEVEL_AUDIT_EVENTS:
        return feature_id in {
            str(payload.get("feature_id") or ""),
            str(payload.get("pdd_id") or ""),
        }
    return False


def _lane_pipeline_audit(task_events: list[Any]) -> bool:
    return any(
        event.type == "lane.stage.completed"
        or str(_event_payload(event).get("stage_slot") or "") in {"impl", "verify"}
        for event in task_events
    )


def _canonical_audit_events(
    task_events: list[Any],
    *,
    lane_pipeline: bool,
) -> dict[str, Any]:
    """Map lane aggregate evidence to the canonical audit vocabulary."""
    seen: dict[str, Any] = {}
    for event in task_events:
        seen.setdefault(event.type, event)
        if not lane_pipeline:
            continue
        payload = _event_payload(event)
        if event.type == "fanout.child.dispatched":
            seen.setdefault("task.dispatched", event)
        elif event.type == "lane.stage.completed":
            slot = str(payload.get("stage_slot") or "")
            if slot == "impl":
                seen.setdefault("impl.child.completed", event)
            elif slot == "verify":
                seen.setdefault("verify.passed", event)
        elif (
            event.type == "candidate.integration.completed"
            and str(payload.get("quality_status") or "") == "passed"
        ):
            seen.setdefault("static_gate.passed", event)
    return seen


def _parse_since(since: str | None) -> datetime | None:
    """Parse '24h' / '7d' / '30m' into a cutoff datetime in UTC."""
    if not since:
        return None
    s = since.strip().lower()
    if s.endswith("h"):
        hours = float(s[:-1])
        return datetime.now(timezone.utc) - timedelta(hours=hours)
    if s.endswith("d"):
        days = float(s[:-1])
        return datetime.now(timezone.utc) - timedelta(days=days)
    if s.endswith("m"):
        minutes = float(s[:-1])
        return datetime.now(timezone.utc) - timedelta(minutes=minutes)
    return None


def audit_task(
    task_id: str,
    events: Iterable,
    event_sets: WorkflowEventSets,
    *,
    task: Task | None = None,
    config=None,
    state_dir: Path | None = None,
    project_root: Path | None = None,
) -> dict:
    """Audit one task. Returns a dict suitable for both md + json output."""
    if task is not None and is_workflow_fanout_anchor_task(task):
        return {
            "task_id": task_id,
            "status": "not_applicable",
            "evidence_completeness": 1.0,
            "covered_events": [],
            "missing_events": [],
            "stage_order_violations": [],
            "reason": "workflow_fanout_anchor",
        }
    events_list = list(events)
    task_events = [
        event for event in events_list
        if _event_matches_task(event, task_id, task)
    ]
    if not task_events:
        return {
            "task_id": task_id,
            "status": "no_events",
            "evidence_completeness": 0.0,
            "covered_events": [],
            "missing_events": [],
            "stage_order_violations": [],
        }

    # Determine which stages this task reached.
    lane_pipeline = _lane_pipeline_audit(task_events)
    seen_types = _canonical_audit_events(
        task_events,
        lane_pipeline=lane_pipeline,
    )

    # Fanout lane workflows have a different, equally canonical evidence
    # shape: per-task dispatch/build, candidate static gate, verify lane,
    # aggregate test, and feature-level judge.  Do not require legacy
    # arch/critic/review events that this configured flow never emits.
    required = (
        list(_LANE_STAGE_ORDER)
        if lane_pipeline
        else list(event_sets.handoff_success_events) + ["task.dispatched"]
    )
    covered = []
    missing = []
    for req in required:
        if req in seen_types:
            covered.append({
                "type": req,
                "event_id": getattr(seen_types[req], "id", ""),
                "ts": getattr(seen_types[req], "ts", ""),
            })
        else:
            missing.append(req)

    # Stage order check — find any event later in _DEFAULT_STAGE_ORDER
    # that has timestamp earlier than an event before it.
    violations = []
    stage_order = _LANE_STAGE_ORDER if lane_pipeline else _DEFAULT_STAGE_ORDER
    stage_events = [
        (st, seen_types[st]) for st in stage_order
        if st in seen_types
    ]
    for i in range(1, len(stage_events)):
        prev_st, prev_ev = stage_events[i - 1]
        curr_st, curr_ev = stage_events[i]
        prev_ts = getattr(prev_ev, "ts", "")
        curr_ts = getattr(curr_ev, "ts", "")
        if prev_ts and curr_ts and curr_ts < prev_ts:
            violations.append(
                f"{curr_st} ({curr_ts}) emitted before {prev_st} ({prev_ts})"
            )

    # Completeness — covered / required.
    completeness = len(covered) / len(required) if required else 1.0
    status = "complete" if not missing and not violations else "partial"

    report = {
        "task_id": task_id,
        "status": status,
        "audit_profile": "lane_pipeline" if lane_pipeline else "baseline",
        "evidence_completeness": completeness,
        "covered_events": covered,
        "missing_events": missing,
        "stage_order_violations": violations,
    }
    if task is not None and config is not None:
        report["gate_policy"] = gate_policy_for_task(
            task,
            config=config,
        ).to_dict()
    if task is not None and config is not None and state_dir is not None:
        stage_contracts = [
            evaluate_stage_contract(
                stage=stage,
                task=task,
                events=events_list,
                state_dir=state_dir,
                project_root=project_root,
            ).to_dict()
            for stage in config.workflow.stages
            if (
                stage.criteria.success_criteria
                or stage.criteria.output.required_keys
                or stage.criteria.output.required_artifacts
                or stage.criteria.output.artifact_kinds
            )
        ]
        if stage_contracts:
            report["stage_contracts"] = stage_contracts
    return report


def _run_audit(args: argparse.Namespace) -> int:
    """EVAL-WORKFLOW-AUDIT-001: per-task completeness audit."""
    try:
        context = resolve_project_context(
            explicit_state_dir=getattr(args, "state_dir", None),
        )
    except ConfigError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    state_dir = context.state_dir
    if not state_dir.exists():
        print(f"Error: state dir {state_dir} does not exist", file=sys.stderr)
        return 1

    config = context.config
    event_log = event_log_from_project(state_dir, config=config)
    task_store = TaskStore(state_dir / "kanban.json")
    event_sets = WorkflowEventSets.baseline()

    cutoff = _parse_since(getattr(args, "since", None))
    all_events = event_log.read_all()
    if cutoff:
        cutoff_iso = cutoff.isoformat()
        all_events = [e for e in all_events if (e.ts or "") >= cutoff_iso]

    # Determine which tasks to audit.
    if args.task:
        task_ids = [args.task]
    else:
        tasks = task_store.list_all_with_archive()
        if cutoff:
            # Only tasks with at least one event in window
            tasks_with_events = {
                e.task_id for e in all_events if getattr(e, "task_id", "")
            }
            task_ids = [t.id for t in tasks if t.id in tasks_with_events]
        else:
            task_ids = [
                t.id for t in tasks
                if t.status in ("in_progress", "review", "test", "judge", "done")
            ]
    task_ids = sorted(set(task_ids))

    task_by_id = {task.id: task for task in task_store.list_all_with_archive()}
    reports = [
        audit_task(
            tid,
            all_events,
            event_sets,
            task=task_by_id.get(tid),
            config=config,
            state_dir=state_dir,
            project_root=context.project_root,
        )
        for tid in task_ids
    ]
    has_partial = any(
        r["status"] in {"partial", "no_events"}
        for r in reports
    )

    if args.format == "json":
        out = {
            "audited": len(reports),
            "complete": sum(1 for r in reports if r["status"] == "complete"),
            "partial": sum(1 for r in reports if r["status"] == "partial"),
            "no_events": sum(1 for r in reports if r["status"] == "no_events"),
            "not_applicable": sum(
                1 for r in reports if r["status"] == "not_applicable"
            ),
            "tasks": reports,
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        window = args.since or "all"
        print(f"Workflow Audit - {window} window - {len(reports)} task(s)\n")
        for r in reports:
            status_icon = {
                "complete": "PASS",
                "partial": "WARNING",
                "no_events": "NONE",
                "not_applicable": "N/A",
            }.get(r["status"], "?")
            print(f"{r['task_id']}: {status_icon} {r['status']}")
            if r["status"] in {"no_events", "not_applicable"}:
                if r["status"] == "not_applicable":
                    print(f"  reason: {r.get('reason', 'not_applicable')}")
                continue
            print(f"  evidence_completeness: "
                  f"{len(r['covered_events'])}/"
                  f"{len(r['covered_events']) + len(r['missing_events'])} "
                  f"({r['evidence_completeness']*100:.0f}%)")
            for ev in r["covered_events"]:
                print(f"    PASS {ev['type']} ({ev['event_id']})")
            for miss in r["missing_events"]:
                print(f"    FAIL {miss} - MISSING")
            for viol in r["stage_order_violations"]:
                print(f"    WARNING stage_order: {viol}")
            print()

    if args.strict and has_partial:
        return 1
    return 0


def _run_gates(args: argparse.Namespace) -> int:
    try:
        context = resolve_project_context(
            explicit_state_dir=getattr(args, "state_dir", None),
            load_config_with_explicit=True,
        )
    except ConfigError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    event_log = event_log_from_project(context.state_dir, config=context.config)
    projection = project_gate_projection(
        context.state_dir,
        config=context.config,
        project_root=context.project_root,
        events=event_log.read_all(),
    )
    if args.format == "json":
        print(json.dumps(projection, indent=2, ensure_ascii=False))
    else:
        _print_gate_projection_md(projection)
    return 0


def _run_hooks(args: argparse.Namespace) -> int:
    try:
        context = resolve_project_context(
            explicit_state_dir=getattr(args, "state_dir", None),
            load_config_with_explicit=True,
        )
    except ConfigError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    event_log = event_log_from_project(context.state_dir, config=context.config)
    registry = project_hook_registry(
        context.state_dir,
        config=context.config,
        project_root=context.project_root,
        events=event_log.read_all(),
    )
    if args.format == "json":
        print(json.dumps(registry, indent=2, ensure_ascii=False))
    else:
        _print_hook_registry_md(registry)
    return 0


def _print_gate_projection_md(projection: dict) -> None:
    summary = projection.get("summary", {}) or {}
    print("Gate Projection\n")
    print(f"- schema: {projection.get('schema_version', '')}")
    print(f"- gates: {summary.get('gates', 0)}")
    print(f"- blocking: {summary.get('blocking', 0)}")
    print(f"- warnings: {summary.get('warnings', 0)}")
    print()
    for gate in projection.get("gates", []) or []:
        print(
            f"- {gate.get('id', '')}: {gate.get('status', '')} "
            f"[{gate.get('surface', '')}]"
        )
        reason = gate.get("reason")
        if reason:
            print(f"  reason: {reason}")


def _print_hook_registry_md(registry: dict) -> None:
    summary = registry.get("summary", {}) or {}
    print("Hook Registry\n")
    print(f"- schema: {registry.get('schema_version', '')}")
    print(f"- hooks: {summary.get('hooks', 0)}")
    print(f"- configured: {summary.get('configured', 0)}")
    print(f"- wired: {summary.get('wired', 0)}")
    print(f"- experimental_unwired: {summary.get('experimental_unwired', 0)}")
    print()
    for hook in registry.get("hooks", []) or []:
        print(
            f"- {hook.get('id', '')}: {hook.get('status', '')} "
            f"{hook.get('event_type', '')}"
        )
        reason = hook.get("reason")
        if reason:
            print(f"  reason: {reason}")
