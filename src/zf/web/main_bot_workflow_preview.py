"""Unified read-only Workflow Preview builder for Main Bot (ZF-SPEC-009).

Supports BOTH:
1. ``request_graph`` mode: when a ``workflow-request`` has already created a
   ``request_id``, exposes metadata, effective YAML, config diff, and flags so
   the UI embeds ``WorkflowGraphWorkbench`` + ``WorkflowPreviewReview`` directly.
2. ``static_route`` mode: for pre-request Delivery routes AND Research routes
   (``research:fixed``, ``research:adaptive-pilot``), runs ``WorkflowStartService.preview``
   (when a task is bound) and deterministically builds a clean stage/role topology
   DAG from ``zf.yaml`` so EVERY route is previewable before ignition.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from zf.core.config.schema import ZfConfig
from zf.core.events.factory import event_log_from_project
from zf.core.security.redaction import redact_obj
from zf.core.workflow.flow_metadata import flow_metadata_for
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_route_catalog import resolve_workflow_route, workflow_route_catalog
from zf.runtime.workflow_start import WorkflowStartService

WORKFLOW_PREVIEW_SCHEMA_VERSION = "main-bot-workflow-preview.v1"
_REQUEST_PREPARABLE_ADAPTERS = frozenset({
    "delivery_request_submit",
    "light_delivery_request_submit",
    "registered_general",
})


def swarm_workflow_options(config: Any) -> list[dict[str, str]]:
    """Only expose configured routes supported by the existing request review UI."""
    catalog = workflow_route_catalog(config)
    return [
        {"routeId": route["route_id"], "configDigest": catalog["config_digest"]}
        for route in catalog["routes"]
        if route.get("available") and route["start_adapter"] in _REQUEST_PREPARABLE_ADAPTERS
    ]


def _is_approved_prd_fast_path(route: dict[str, Any], params: dict[str, Any]) -> bool:
    if route.get("kind") != "prd" or route.get("flow_topology") == "light":
        return False
    mode = str(params.get("plan_mode") or "").strip().lower()
    if mode:
        return mode == "task_map_only"
    return str(params.get("prd_readiness") or "").strip().lower() == "approved"


def _build_static_graph_for_route(
    config: ZfConfig | None,
    route: dict[str, Any],
    parameters: dict[str, Any] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Deterministically synthesize a lightweight preview DAG from zf.yaml + route metadata."""
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    seen_nodes: set[str] = set()
    params = parameters if isinstance(parameters, dict) else {}

    def add_node(node_id: str, label: str, kind: str, stage: str = "") -> None:
        if not node_id or node_id in seen_nodes:
            return
        seen_nodes.add(node_id)
        nodes.append({"id": node_id, "label": label, "kind": kind, "stage": stage})

    route_id = str(route.get("route_id") or "")
    adapter = str(route.get("start_adapter") or "")
    roles = [str(r) for r in (route.get("roles") or []) if str(r)]
    writer_roles = set(str(r) for r in (route.get("writer_roles") or []) if str(r))
    verify_roles = set(str(r) for r in (route.get("verify_roles") or []) if str(r))
    is_approved_prd_fast_path = _is_approved_prd_fast_path(route, params)
    skip_discovery_by_surface = (
        is_approved_prd_fast_path
        and str(params.get("change_surface") or "").strip().lower() in {"library", "backend_library"}
    )

    # 1. Research fixed fanout / adaptive routes -> derive from matching workflow stage if present
    stages = list(getattr(getattr(config, "workflow", None), "stages", None) or [])
    if adapter == "fixed_research":
        stage = next((s for s in stages if str(getattr(s, "id", "")) == "research-fanout"), None)
        add_node("intake", "Task & Inputs", "entry", "intake")
        children = list(getattr(stage, "children", None) or []) if stage is not None else []
        agg = getattr(stage, "aggregate", None) if stage is not None else None
        synth = str(getattr(agg, "synth_role", "") or "synthesizer")
        if children:
            for child in children:
                cid = str(getattr(child, "role_instance", "") or "")
                kind = "verify" if cid in verify_roles else "reader"
                add_node(cid, cid.replace("_", " ").title(), kind, "fanout")
                edges.append({"source": "intake", "target": cid, "label": "fanout"})
                edges.append({"source": cid, "target": synth, "label": "child.completed"})
            add_node(synth, synth.replace("_", " ").title(), "synth", "aggregate")
        else:
            for r in roles:
                if r == synth:
                    continue
                add_node(r, r.replace("_", " ").title(), "verify" if r in verify_roles else "reader", "fanout")
                edges.append({"source": "intake", "target": r, "label": "fanout"})
                edges.append({"source": r, "target": synth, "label": "completed"})
            add_node(synth, synth.replace("_", " ").title(), "synth", "aggregate")
        add_node("report", "Research Report", "output", "done")
        edges.append({"source": synth, "target": "report", "label": "fanout.completed"})
        return {"nodes": nodes, "edges": edges}

    if adapter == "adaptive_research":
        add_node("intake", "Task & Inputs", "entry", "intake")
        root_role = roles[0] if roles else "research_root"
        add_node(root_role, root_role.replace("_", " ").title(), "reader", "adaptive")
        add_node("report", "Evidence Memo", "output", "done")
        edges.append({"source": "intake", "target": root_role, "label": "adaptive.start"})
        edges.append({"source": root_role, "target": "report", "label": "research.completed"})
        return {"nodes": nodes, "edges": edges}

    # 2. Delivery / General routes -> derive sequential / DAG stages from zf.yaml workflow stages
    if stages:
        # A mixed project may have a full PRD sequence next to a light Issue.
        selected = set(route.get("stages") or []) if route.get("family") == "delivery" else set()
        non_research = [
            s for s in stages
            if not str(getattr(s, "id", "")).startswith("research-")
            and (not selected or getattr(s, "id", "") in selected)
        ]
        if is_approved_prd_fast_path or (route.get("kind") == "prd" and params.get("skip_scan")):
            non_research = [
                s for s in non_research
                if str(getattr(s, "id", "")) != "prd-scan"
                and not (skip_discovery_by_surface and str(getattr(s, "id", "")) == "prd-post-verify-discovery")
            ]
        # Lane expansion appends verification after the auxiliary reader. The
        # route outline and its sequential edges must show their execution order.
        kind = route.get("kind")
        if kind in {"prd", "issue", "refactor"} and not any(getattr(s, "dependencies", None) for s in non_research):
            ids = [s.id for s in non_research]
            reader, verify = f"{kind}-post-verify-discovery", f"{kind}-lanes-verify"
            if (reader in ids and verify in ids and ids.index(reader) < ids.index(verify)
                    and non_research[ids.index(reader)].trigger == "flow.discovery.requested"):
                non_research.insert(ids.index(verify), non_research.pop(ids.index(reader)))
        if non_research:
            entry_label = (
                f"Approved PRD ({route_id})"
                if is_approved_prd_fast_path
                else f"PRD / Task ({route_id})"
            )
            add_node("intake", entry_label, "entry", "intake")
            prev_id = "intake"
            for st in non_research[:10]:
                sid = str(getattr(st, "id", "") or "")
                st_roles = [str(r) for r in (getattr(st, "roles", None) or []) if str(r)]
                if is_approved_prd_fast_path and sid == "prd-plan":
                    add_node("prd-plan", "OA Task-Map Compile (orchestrator · mechanical gate)", "stage", "task_map_only")
                    edges.append({"source": prev_id, "target": "prd-plan", "label": "prd.requested"})
                    prev_id = "prd-plan"
                    continue
                kind = (
                    "writer"
                    if any(r in writer_roles for r in st_roles)
                    else ("verify" if any(r in verify_roles for r in st_roles) else "stage")
                )
                label = sid.replace("-", " ").replace("_", " ").title()
                if st_roles:
                    label = f"{label} ({', '.join(st_roles[:2])})"
                add_node(sid, label, kind, str(getattr(st, "topology", "") or "stage"))
                edges.append({"source": prev_id, "target": sid, "label": str(getattr(st, "trigger", "") or "next")})
                prev_id = sid
            add_node("delivery", "Verified Candidate", "output", "done")
            edges.append({"source": prev_id, "target": "delivery", "label": "gate.passed"})
            return {"nodes": nodes, "edges": edges}

    # 3. Generic fallback from route roles
    add_node("intake", f"Start ({route_id or 'workflow'})", "entry", "intake")
    prev_id = "intake"
    for r in (roles or ["worker"]):
        kind = "writer" if r in writer_roles else ("verify" if r in verify_roles else "reader")
        add_node(r, r.replace("_", " ").title(), kind, "stage")
        edges.append({"source": prev_id, "target": r, "label": "dispatch"})
        prev_id = r
    add_node("done", "Completed Output", "output", "done")
    edges.append({"source": prev_id, "target": "done", "label": "done"})
    return {"nodes": nodes, "edges": edges}


def build_main_bot_workflow_preview(
    state_dir: Path,
    project_root: Path,
    config: ZfConfig | None,
    *,
    project_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Build a unified read-only workflow preview for Main Bot's right-rail Workflow Tab."""
    from zf.runtime.prd_review import prd_review_state
    from zf.runtime.workflow_task_binding import project_request_task_id

    request_id = str(payload.get("request_id") or "").strip()
    route_id = str(payload.get("route_id") or "").strip()
    task_id = str(payload.get("task_id") or "").strip()

    # Mode A: Existing workflow-request -> full request_graph preview
    if request_id:
        from zf.runtime.workflow_requests import (
            WorkflowRequestError,
            hydrate_workflow_requirement,
            load_workflow_request,
        )
        from zf.runtime.workflow_review_candidate import review_candidate

        wf_req = load_workflow_request(state_dir, request_id)
        if wf_req:
            try:
                requirement = hydrate_workflow_requirement(state_dir, wf_req)
            except WorkflowRequestError as exc:
                return {"ok": False, "reason": str(exc)}
            events = event_log_from_project(state_dir, config=config).read_all()
            bound_task = project_request_task_id(state_dir, wf_req)
            submitted = wf_req.get("run_id") or wf_req.get("status") in {"running", "submitted"}
            try:
                proposal, _ = review_candidate(state_dir, wf_req, events)
            except Exception:
                proposal = {}
            effective_yaml = ""
            config_diff = ""
            short_flow: Any = None
            compiled_stages: list[str] = []
            for key in ("effective_config_ref", "config_diff_ref", "short_flow_spec_ref"):
                descriptor = proposal.get(key)
                if not isinstance(descriptor, dict):
                    continue
                try:
                    hydrated = hydrate_sidecar_ref(state_dir, descriptor).payload
                    if key == "effective_config_ref":
                        if isinstance(hydrated, dict):
                            effective_yaml = str(hydrated.get("yaml") or "")
                            wf_cfg = ((hydrated.get("config") or {}).get("workflow") or {})
                            compiled_stages = [
                                str(s.get("id") or "")
                                for s in (wf_cfg.get("stages") or [])
                                if isinstance(s, dict) and s.get("id")
                            ]
                        else:
                            effective_yaml = str(hydrated)
                    elif key == "config_diff_ref":
                        if isinstance(hydrated, dict):
                            config_diff = str(hydrated.get("unified_diff") or "")
                        else:
                            config_diff = str(hydrated)
                    elif key == "short_flow_spec_ref":
                        short_flow = hydrated
                except Exception:
                    pass
            resolved_route = (
                resolve_workflow_route(config, route_id)
                if (config is not None and route_id)
                else {}
            ) or {}
            params_in = payload.get("parameters") if isinstance(payload.get("parameters"), dict) else {}
            errors = [str(item.get("message") or item.get("kind")) for item in proposal.get("blockers") or []
                      if isinstance(item, dict) and item.get("severity") == "STOP"]
            if (not submitted and bound_task and wf_req.get("kind") == "prd"
                    and proposal.get("change_mode") != "config_change"):
                from zf.runtime.light_prd_admission import check_preview_task

                if conflict := check_preview_task(config, state_dir, bound_task):
                    if conflict["message"] not in errors:
                        errors.append(conflict["message"])
            return redact_obj({
                "schema_version": WORKFLOW_PREVIEW_SCHEMA_VERSION,
                "ok": True,
                "preview_mode": "request_graph",
                "project_id": project_id,
                "request_id": request_id,
                "origin_binding": wf_req.get("origin_binding") or {},
                "run_id": str(wf_req.get("run_id") or ""),
                "objective": str(requirement.get("objective") or ""),
                "scope": requirement.get("scope") or [],
                "acceptance": requirement.get("acceptance") or [],
                "revision": str(wf_req.get("revision") or "1"),
                "task_id": bound_task or str(wf_req.get("task_id") or task_id),
                **prd_review_state(events, "" if submitted else bound_task),
                "kind": str(wf_req.get("kind") or resolved_route.get("kind") or "workflow"),
                "status": str(wf_req.get("status") or "ready"),
                "change_mode": str(proposal.get("change_mode") or "unchanged"),
                "proposal_digest": str(wf_req.get("proposal_digest") or proposal.get("proposal_digest") or ""),
                "compiled_stages": compiled_stages,
                "route": resolved_route,
                "static_graph": _build_static_graph_for_route(config, resolved_route, params_in) if resolved_route else {"nodes": [], "edges": []},
                "effective_config_yaml": effective_yaml,
                "config_diff": config_diff,
                "short_flow_spec": short_flow,
                "can_prepare_request": False,
                "supports_preview_review": True,
                "preflight": "preflight_blocked" if errors else "ready",
                "preflight_errors": errors,
            })
        return {"ok": False, "reason": "Workflow request no longer available"}

    # Mode B: Static route preview (works for Research routes & pre-request Delivery routes)
    if config is None:
        return {
            "schema_version": WORKFLOW_PREVIEW_SCHEMA_VERSION,
            "ok": False,
            "reason": "project zf.yaml configuration is required for workflow preview",
            "preview_mode": "static_route",
            "static_graph": {"nodes": [], "edges": []},
        }

    catalog = workflow_route_catalog(config)
    route = resolve_workflow_route(config, route_id) if route_id else None
    if route is None and not route_id:
        routes = list(catalog.get("routes") or [])
        route = routes[0] if routes else None
    if route is None:
        return {
            "schema_version": WORKFLOW_PREVIEW_SCHEMA_VERSION,
            "ok": False,
            "reason": f"workflow route {route_id!r} not found in zf.yaml",
            "preview_mode": "static_route",
            "static_graph": {"nodes": [], "edges": []},
        }

    resolved_route_id = str(route.get("route_id") or route_id)
    preflight_status = "ready"
    preflight_errors: list[str] = []
    prepared: dict[str, Any] = {}
    if task_id:
        svc_preview = WorkflowStartService(state_dir, config, project_root=project_root).preview(
            {
                "task_id": task_id,
                "route_id": resolved_route_id,
                "objective": str(payload.get("objective") or ""),
                "parameters": payload.get("parameters") if isinstance(payload.get("parameters"), dict) else {},
                "config_digest": str(payload.get("config_digest") or catalog.get("config_digest") or ""),
            },
            require_bindings=False,
            origin="web",
        )
        if svc_preview.get("ok"):
            prepared = svc_preview["payload"]
        else:
            preflight_status = str(svc_preview.get("status") or "preflight_blocked")
            reason = str(svc_preview.get("reason") or "").strip()
            if reason:
                preflight_errors.append(reason)

    review = prd_review_state(event_log_from_project(state_dir, config=config).read_all() if task_id else [], task_id)
    if blocker := review["prd_blocker"]:
        preflight_status = "prd_revision_stale"
        preflight_errors.append(blocker)
    adapter = str(route.get("start_adapter") or "")
    params_in = prepared.get("parameters") or (payload.get("parameters") if isinstance(payload.get("parameters"), dict) else {})
    static_graph = _build_static_graph_for_route(config, route, params_in)
    is_fast_prd = _is_approved_prd_fast_path(route, params_in)
    metadata = flow_metadata_for(config, "prd") if route.get("kind") == "prd" else {}
    plan_review = params_in.get("plan_review") or metadata.get("plan_review") or {}
    review_mode = plan_review.get("mode") if isinstance(plan_review, dict) else plan_review
    skip_disc = is_fast_prd and str(params_in.get("change_surface") or "").strip().lower() in {"library", "backend_library"}
    effective_roles = list(route.get("roles") or [])
    if is_fast_prd:
        effective_roles = ["orchestrator"] + [
            r for r in effective_roles
            if r not in {"orchestrator", "product-scan", "tech-scan", "planner", "plan-critic"}
            and not (skip_disc and r == "flow-discovery")
        ]
    return redact_obj({
        "schema_version": WORKFLOW_PREVIEW_SCHEMA_VERSION,
        "ok": True,
        "preview_mode": "static_route",
        "project_id": project_id,
        "request_id": "",
        "revision": "0",
        "task_id": task_id,
        "task_contract_digest": prepared.get("task_contract_digest", ""),
        "objective": prepared.get("objective") or str(payload.get("objective") or ""),
        "acceptance": params_in["acceptance"] if isinstance(params_in.get("acceptance"), list) else [],
        "scope": params_in["scope"] if isinstance(params_in.get("scope"), list) else [],
        "kind": str(route.get("kind") or "workflow"),
        "status": preflight_status,
        "fast_path": {"enabled": False} if route.get("flow_topology") == "light" else {
            "enabled": is_fast_prd,
            "plan_mode": str(params_in.get("plan_mode") or ("task_map_only" if is_fast_prd else "full")),
            "skip_scan": params_in.get("skip_scan", is_fast_prd or bool(metadata.get("skip_scan"))),
            "plan_review": "none" if is_fast_prd else review_mode or "default",
            "change_surface": str(params_in.get("change_surface") or "auto"),
        },
        "route": {
            "route_id": resolved_route_id,
            "family": str(route.get("family") or ""),
            "kind": str(route.get("kind") or ""),
            "tier": str(route.get("tier") or ""),
            "start_adapter": adapter,
            "entry_pattern_id": str(route.get("entry_pattern_id") or ""),
            "topology": "approved_prd_fast_path" if is_fast_prd else str(route.get("topology") or ""),
            "roles": effective_roles,
            "writer_roles": list(route.get("writer_roles") or []),
            "verify_roles": list(route.get("verify_roles") or []),
            "lane_count": int(route.get("lane_count") or 0),
            "output_profile": str(route.get("output_profile") or ""),
            "config_digest": str(catalog.get("config_digest") or ""),
        },
        "static_graph": static_graph,
        "effective_config_yaml": "",
        "config_diff": "",
        "short_flow_spec": None,
        "can_prepare_request": adapter in _REQUEST_PREPARABLE_ADAPTERS and preflight_status == "ready",
        "supports_preview_review": False,
        "preflight": preflight_status,
        **review,
        "preflight_errors": preflight_errors,
    })


__all__ = [
    "WORKFLOW_PREVIEW_SCHEMA_VERSION",
    "build_main_bot_workflow_preview",
]
