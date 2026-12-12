"""Main Bot PRD artifact publish, digest-bound preview, and approval workflow bridge (ZF-SPEC-009).

Keeps Main Bot PRD artifacts independent of Channels while sharing the exact
sidecar integrity, digest binding, and ``prd_view_index`` reading primitives.
Approving a PRD binds/creates a contract-compliant Task and publishes a
deterministic ``task_workflow`` route-selection Plan without ever igniting
workers directly.
"""

from __future__ import annotations

import difflib
import hashlib
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any

from zf.core.config.schema import ZfConfig
from zf.core.events import EventWriter
from zf.core.events.model import ZfEvent
from zf.runtime.workflow_paths import PathGuardError, project_path
from zf.core.security.redaction import redact_obj
from zf.core.task.schema import Task, TaskContract
from zf.core.task.store import TaskStore
from zf.runtime.channel_prd_document import prd_view_index
from zf.runtime.kanban_plan_requests import (
    PLAN_REQUEST_SCHEMA_VERSION,
    PLAN_REQUESTED_EVENT,
    normalize_plan_request_revision,
)
from zf.runtime.sidecar_refs import (
    SidecarRefError,
    hydrate_sidecar_ref,
    write_sidecar_json,
)
from zf.runtime.task_map_mechanical_gate import recommend_prd_routing
from zf.runtime.task_workflow_plans import (
    build_task_workflow_plan_request,
    workflow_route_missing_parameters,
    workflow_route_task_eligibility_error,
)
from zf.runtime.workflow_route_catalog import workflow_route_catalog

MAIN_BOT_PRD_PUBLISHED_EVENT = "main_bot.prd.published"
MAIN_BOT_PRD_APPROVED_EVENT = "main_bot.prd.approved"
MAIN_BOT_PRD_SCHEMA_VERSION = "main-bot-prd.v1"
MAIN_BOT_PRD_PREVIEW_SCHEMA_VERSION = "main-bot-prd-preview.v1"


class MainBotPrdError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def _clean_digest(value: object) -> str:
    return str(value or "").strip().removeprefix("sha256:")


def _safe_slug(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(raw or "").strip()).strip("-.")
    return (cleaned or "thread")[:48]


def _extract_title(markdown: str, fallback: str = "PRD") -> str:
    for line in markdown.splitlines():
        s = line.strip()
        if s.startswith("#"):
            heading = s.lstrip("#").strip()
            if heading:
                return heading[:140]
    return fallback


def _extract_acceptance_criteria(markdown: str) -> list[str]:
    criteria: list[str] = []
    in_section = False
    for line in markdown.splitlines():
        s = line.strip()
        if re.match(r"^#{1,4}\s+.*(验收|acceptance|success|目标|goals|criteria)", s, re.IGNORECASE):
            in_section = True
            continue
        if in_section and s.startswith("#"):
            in_section = False
        if in_section and re.match(r"^[-*+]\s+\S+|^\d+\.\s+\S+", s):
            item = re.sub(r"^([-*+]|\d+\.)\s+(\[[ xX]\]\s*)?", "", s).strip()
            if item:
                criteria.append(item[:220])
        if len(criteria) >= 6:
            break
    if not criteria:
        criteria.append("Verify implementation and automated checks satisfy the approved PRD requirements.")
    return criteria


def _extract_summary(markdown: str, title: str) -> str:
    paragraphs: list[str] = []
    for line in markdown.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(">") or s.startswith("```"):
            if paragraphs:
                break
            continue
        paragraphs.append(s)
        if len(" ".join(paragraphs)) >= 220:
            break
    summary = " ".join(paragraphs).strip()
    return summary[:280] if summary else f"Deliver approved PRD: {title}"


def _detect_workspace_prd_files(project_root: Path | None) -> list[dict[str, Any]]:
    if project_root is None:
        return []
    prd_dir = Path(project_root) / "docs" / "prd"
    if not prd_dir.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for md in sorted(prd_dir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:12]:
        try:
            text = md.read_text(encoding="utf-8", errors="ignore")
            rel = md.relative_to(project_root).as_posix()
            rows.append({
                "path": rel,
                "title": _extract_title(text, fallback=md.stem),
                "bytes": md.stat().st_size,
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            })
        except OSError:
            continue
    return rows


def list_thread_prds(
    state_dir: Path,
    events: list[ZfEvent],
    *,
    project_id: str,
    thread_id: str,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Fold published & approved PRD events for one Main Bot thread."""
    revisions: dict[int, dict[str, Any]] = {}
    approvals: dict[int, dict[str, Any]] = {}
    linked_task_ids: list[str] = []

    for ev in events:
        payload = ev.payload if isinstance(ev.payload, dict) else {}
        ev_proj = str(payload.get("project_id") or "")
        ev_tid = str(payload.get("thread_id") or payload.get("thread_key") or "")
        if ev_proj and project_id and ev_proj != project_id:
            continue
        if ev_tid != thread_id:
            continue
        if ev.type == MAIN_BOT_PRD_PUBLISHED_EVENT:
            rev = int(payload.get("revision") or 0)
            if rev <= 0:
                continue
            revisions[rev] = {
                "revision": rev,
                "event_id": ev.id,
                "ts": ev.ts,
                "title": str(payload.get("title") or "PRD"),
                "source_path": str(payload.get("source_path") or ""),
                "artifact_ref": str(payload.get("artifact_ref") or ""),
                "artifact_digest": str(payload.get("artifact_digest") or ""),
                "byte_count": int(payload.get("byte_count") or 0),
                "turn_id": str(payload.get("turn_id") or ""),
            }
        elif ev.type == MAIN_BOT_PRD_APPROVED_EVENT:
            rev = int(payload.get("revision") or 0)
            if rev <= 0:
                continue
            approvals[rev] = {
                "revision": rev,
                "approval_event_id": ev.id,
                "ts": ev.ts,
                "artifact_ref": str(payload.get("artifact_ref") or ""),
                "artifact_digest": str(payload.get("artifact_digest") or ""),
                "task_id": str(payload.get("task_id") or ""),
                "workflow_plan_event_id": str(payload.get("workflow_plan_event_id") or ""),
                "actor": ev.actor,
            }
            tid = str(payload.get("task_id") or "").strip()
            if tid and tid not in linked_task_ids:
                linked_task_ids.append(tid)

    ordered = [revisions[k] for k in sorted(revisions.keys())]
    latest = ordered[-1] if ordered else None
    latest_rev = int(latest["revision"]) if latest else 0

    for item in ordered:
        rev = int(item["revision"])
        app = approvals.get(rev)
        if app and _clean_digest(app.get("artifact_digest")) == _clean_digest(item.get("artifact_digest")):
            item["approval_state"] = "approved" if rev == latest_rev else "superseded"
            item["approval"] = app
        else:
            item["approval_state"] = "draft" if rev == latest_rev else "superseded"
            item["approval"] = None

    approved_latest = approvals.get(latest_rev) if latest_rev else None
    latest_approved = bool(
        latest
        and approved_latest
        and _clean_digest(approved_latest.get("artifact_digest")) == _clean_digest(latest.get("artifact_digest"))
    )
    approval_state = "approved" if latest_approved else ("draft" if latest else "none")

    return {
        "schema_version": "main-bot-prd-list.v1",
        "project_id": project_id,
        "thread_id": thread_id,
        "latest_revision": latest_rev,
        "latest": latest,
        "approval_state": approval_state,
        "approved_revision": latest_rev if latest_approved else (max(approvals.keys()) if approvals else 0),
        "approved_digest": str(approved_latest.get("artifact_digest") or "") if latest_approved else "",
        "revisions": ordered,
        "linked_task_ids": linked_task_ids,
        "detected_prd_files": _detect_workspace_prd_files(project_root),
    }


def publish_main_bot_prd(
    state_dir: Path,
    project_root: Path,
    writer: EventWriter,
    *,
    project_id: str,
    conversation_id: str,
    thread_id: str,
    title: str = "",
    markdown: str = "",
    source_path: str = "",
    turn_id: str = "",
    actor: str = "web",
) -> dict[str, Any]:
    """Atomically store a Main Bot PRD revision as a digest-bound sidecar and emit event."""
    rel_source = ""
    raw_md = str(markdown or "")
    if source_path.strip():
        try:
            resolved = project_path(project_root, source_path.strip(), field="source_path")
        except PathGuardError as exc:
            raise MainBotPrdError(422, "invalid_source_path", str(exc)) from exc
        if not resolved.is_file():
            raise MainBotPrdError(404, "source_path_not_found", f"PRD file not found: {source_path}")
        rel_source = resolved.relative_to(project_root.resolve()).as_posix()
        if not raw_md.strip():
            raw_md = resolved.read_text(encoding="utf-8", errors="replace")

    if not raw_md.strip():
        raise MainBotPrdError(422, "empty_prd", "PRD markdown content is required")

    events = writer.event_log.read_all()
    listing = list_thread_prds(
        state_dir, events, project_id=project_id, thread_id=thread_id, project_root=project_root,
    )
    next_rev = int(listing["latest_revision"]) + 1
    resolved_title = str(title or "").strip() or _extract_title(raw_md, fallback=f"PRD v{next_rev}")
    slug = _safe_slug(thread_id)
    rel_ref = f"artifacts/main-bot-prd/{slug}-v{next_rev}.json"

    body_doc = {
        "schema_version": MAIN_BOT_PRD_SCHEMA_VERSION,
        "project_id": project_id,
        "conversation_id": conversation_id,
        "thread_id": thread_id,
        "revision": next_rev,
        "source_path": rel_source,
        "body": {
            "title": resolved_title,
            "markdown": raw_md,
        },
    }
    desc = write_sidecar_json(
        state_dir,
        rel_ref,
        body_doc,
        kind="main_bot_prd",
        schema_version=MAIN_BOT_PRD_SCHEMA_VERSION,
        created_by=actor,
        access_scope={"project_id": project_id, "thread_id": thread_id},
        required=True,
        preview=resolved_title[:160],
    )
    artifact_ref = str(desc["ref"])
    artifact_digest = f"sha256:{_clean_digest(desc['sha256'])}"
    byte_count = int(desc.get("byte_count") or len(raw_md.encode("utf-8")))

    ev = writer.emit(
        MAIN_BOT_PRD_PUBLISHED_EVENT,
        actor=actor,
        payload=redact_obj({
            "schema_version": MAIN_BOT_PRD_SCHEMA_VERSION,
            "project_id": project_id,
            "conversation_id": conversation_id,
            "thread_id": thread_id,
            "revision": next_rev,
            "title": resolved_title,
            "source_path": rel_source,
            "artifact_ref": artifact_ref,
            "artifact_digest": artifact_digest,
            "byte_count": byte_count,
            "turn_id": turn_id,
        }),
    )
    return {
        "ok": True,
        "event_id": ev.id,
        "project_id": project_id,
        "thread_id": thread_id,
        "revision": next_rev,
        "title": resolved_title,
        "source_path": rel_source,
        "artifact_ref": artifact_ref,
        "artifact_digest": artifact_digest,
        "byte_count": byte_count,
        "approval_state": "draft",
    }


def _hydrate_prd_doc(
    state_dir: Path,
    entry: dict[str, Any],
    *,
    project_id: str,
    thread_id: str,
    purpose: str,
) -> tuple[dict[str, Any], str, int]:
    try:
        hydrated = hydrate_sidecar_ref(
            state_dir,
            {
                "ref": entry["artifact_ref"],
                "sha256": _clean_digest(entry["artifact_digest"]),
                "content_type": "application/json",
            },
            purpose=purpose,
            actor="web",
        )
    except SidecarRefError as exc:
        code = 413 if exc.code == "payload_too_large" else 409
        raise MainBotPrdError(code, exc.code, f"PRD sidecar verification failed ({exc.code})") from exc
    doc = hydrated.payload
    if (
        not isinstance(doc, dict)
        or doc.get("schema_version") != MAIN_BOT_PRD_SCHEMA_VERSION
        or str(doc.get("project_id") or "") != project_id
        or str(doc.get("thread_id") or "") != thread_id
        or int(doc.get("revision") or 0) != int(entry["revision"])
    ):
        raise MainBotPrdError(409, "prd_identity_mismatch", "PRD sidecar identity mismatch")
    body = doc.get("body") if isinstance(doc.get("body"), dict) else {}
    markdown = body.get("markdown") if isinstance(body.get("markdown"), str) else ""
    if not markdown.strip():
        raise MainBotPrdError(409, "prd_markdown_missing", "PRD markdown body is missing")
    return doc, markdown, int(hydrated.byte_count)


def preview_main_bot_prd(
    state_dir: Path,
    events: list[ZfEvent],
    *,
    project_id: str,
    thread_id: str,
    revision: int,
    digest: str = "",
) -> dict[str, Any]:
    """Return a digest-verified full PRD preview with Product/Engineering read views & revision diff."""
    listing = list_thread_prds(state_dir, events, project_id=project_id, thread_id=thread_id)
    entry = next((r for r in listing["revisions"] if int(r["revision"]) == int(revision)), None)
    if entry is None:
        raise MainBotPrdError(404, "prd_not_found", f"PRD revision {revision} not found for thread {thread_id}")
    if digest and _clean_digest(digest) != _clean_digest(entry["artifact_digest"]):
        raise MainBotPrdError(409, "prd_digest_mismatch", "PRD digest mismatch; reopen the latest PRD preview")

    doc, markdown, byte_count = _hydrate_prd_doc(
        state_dir, entry, project_id=project_id, thread_id=thread_id, purpose="main-bot-prd-preview",
    )
    diff_from_previous = ""
    if revision > 1:
        prev_entry = next((r for r in listing["revisions"] if int(r["revision"]) == int(revision) - 1), None)
        if prev_entry is not None:
            try:
                _, prev_md, _ = _hydrate_prd_doc(
                    state_dir, prev_entry, project_id=project_id, thread_id=thread_id, purpose="main-bot-prd-diff",
                )
                diff_lines = list(
                    difflib.unified_diff(
                        prev_md.splitlines(),
                        markdown.splitlines(),
                        fromfile=f"PRD v{revision - 1}",
                        tofile=f"PRD v{revision}",
                        lineterm="",
                    )
                )
                diff_from_previous = "\n".join(diff_lines)
            except MainBotPrdError:
                diff_from_previous = ""

    body = doc.get("body") if isinstance(doc.get("body"), dict) else {}
    approval_state = str(entry.get("approval_state") or "draft")
    routing_now = recommend_prd_routing(markdown, prd_approved=(approval_state == "approved"))
    routing_if_approved = recommend_prd_routing(markdown, prd_approved=True)
    return {
        "schema_version": MAIN_BOT_PRD_PREVIEW_SCHEMA_VERSION,
        "project_id": project_id,
        "thread_id": thread_id,
        "revision": int(entry["revision"]),
        "latest_revision": int(listing["latest_revision"]),
        "title": str(body.get("title") or entry["title"]),
        "source_path": str(entry.get("source_path") or ""),
        "artifact_ref": str(entry["artifact_ref"]),
        "artifact_digest": str(entry["artifact_digest"]),
        "byte_count": byte_count,
        "approval_state": approval_state,
        "approval": entry.get("approval"),
        "markdown": markdown,
        "read_views": prd_view_index(markdown),
        "diff_from_previous": diff_from_previous,
        "routing_recommendation": routing_now,
        "routing_if_approved": routing_if_approved,
        "readiness": {
            "verdict": "ready",
            "gaps": [],
            "risks": [],
        },
        "evaluations": [],
    }


def _select_owner_role(config: ZfConfig | None) -> str:
    if config is not None and getattr(config, "roles", None):
        preferred = ("planner", "dev-lane-0", "architect", "research_root", "orchestrator")
        role_names = [str(getattr(r, "name", "") or "") for r in config.roles]
        for cand in preferred:
            if cand in role_names:
                return cand
        for name in role_names:
            if name:
                return name
    return "planner"


def approve_main_bot_prd(
    state_dir: Path,
    project_root: Path,
    config: ZfConfig | None,
    writer: EventWriter,
    *,
    project_id: str,
    conversation_id: str,
    thread_id: str,
    revision: int,
    artifact_ref: str,
    artifact_digest: str,
    task_id: str = "",
    auto_match_workflow: bool = True,
    actor: str = "web",
) -> dict[str, Any]:
    """Approve a digest-bound PRD, bind/create a strict-compliant Task, and publish a workflow route Plan.

    NEVER ignites workers or invokes workflow-submit / _research_start.
    """
    events = writer.event_log.read_all()
    listing = list_thread_prds(state_dir, events, project_id=project_id, thread_id=thread_id)
    latest = listing.get("latest")
    if latest is None:
        raise MainBotPrdError(404, "prd_not_found", "No published PRD found for this thread")
    if int(revision) != int(latest["revision"]):
        raise MainBotPrdError(
            409,
            "prd_revision_stale",
            f"PRD revision v{revision} is stale; latest revision is v{latest['revision']}",
        )
    if (
        str(artifact_ref or "").strip() != str(latest["artifact_ref"])
        or _clean_digest(artifact_digest) != _clean_digest(latest["artifact_digest"])
    ):
        raise MainBotPrdError(
            409,
            "prd_digest_mismatch",
            "PRD artifact_ref or sha256 digest does not match latest revision",
        )

    # Idempotent replay if already approved for this exact (revision, digest)
    existing_app = latest.get("approval")
    if isinstance(existing_app, dict) and existing_app.get("approval_event_id"):
        return {
            "ok": True,
            "status": "already_approved",
            "project_id": project_id,
            "thread_id": thread_id,
            "revision": int(latest["revision"]),
            "artifact_ref": str(latest["artifact_ref"]),
            "artifact_digest": str(latest["artifact_digest"]),
            "approval_event_id": str(existing_app["approval_event_id"]),
            "task_id": str(existing_app.get("task_id") or ""),
            "workflow_plan_event_id": str(existing_app.get("workflow_plan_event_id") or ""),
        }

    # Verify sidecar bytes match digest before approving
    _, markdown, _ = _hydrate_prd_doc(
        state_dir, latest, project_id=project_id, thread_id=thread_id, purpose="main-bot-prd-approve",
    )
    title = str(latest.get("title") or "PRD")
    source_path = str(latest.get("source_path") or "")
    canonical_digest = str(latest["artifact_digest"])
    canonical_ref = str(latest["artifact_ref"])

    # Bind or create a strict-compliant Task carrying product_contract_ref
    task_store = TaskStore(state_dir / "kanban.json")
    bound_task: Task | None = task_store.get(task_id.strip()) if task_id.strip() else None
    task_event_id = ""
    if bound_task is None:
        short_id = _clean_digest(canonical_digest)[:8].upper()
        new_tid = f"TASK-PRD-{short_id}"
        existing = task_store.get(new_tid)
        if existing is not None:
            bound_task = existing
        else:
            scope = [source_path] if source_path else ["docs/prd/"]
            criteria = _extract_acceptance_criteria(markdown)
            bound_task = Task(
                id=new_tid,
                title=title[:120],
                status="todo",
                priority=2,
                contract=TaskContract(
                    behavior=_extract_summary(markdown, title),
                    verification="Verify implementation, tests, and browser/runtime checks satisfy the approved PRD.",
                    scope=scope,
                    acceptance="; ".join(criteria),
                    verification_tiers=["static"],
                    owner_role=_select_owner_role(config),
                    product_contract_ref=source_path or canonical_ref,
                    source_ref=source_path or canonical_ref,
                ),
            )
            task_store.add(bound_task)
            task_ev = writer.emit(
                "task.created",
                actor=actor,
                task_id=bound_task.id,
                payload={
                    "source": "main-bot-prd-approve",
                    "task": redact_obj(asdict(bound_task)),
                    "prd_ref": canonical_ref,
                    "prd_digest": canonical_digest,
                },
            )
            task_event_id = task_ev.id
    else:
        if isinstance(bound_task.contract, TaskContract):
            if not bound_task.contract.product_contract_ref:
                bound_task.contract.product_contract_ref = source_path or canonical_ref
                bound_task.contract.source_ref = bound_task.contract.source_ref or (source_path or canonical_ref)
                task_store.update(bound_task)

    # Auto-match eligible workflow routes from zf.yaml without starting any worker
    workflow_plan_event_id = ""
    workflow_plan_warning = ""
    workflow_preview: dict[str, Any] = {}
    matched_routes: list[str] = []
    routing_rec = recommend_prd_routing(markdown, prd_approved=True)
    if auto_match_workflow and config is not None:
        catalog = workflow_route_catalog(config)
        routes = list(catalog.get("routes") or [])
        plan_options: list[dict[str, Any]] = []
        # Prefer PRD delivery route first for approved PRDs, then other eligible routes
        sorted_routes = sorted(
            routes,
            key=lambda r: (
                0 if str(r.get("kind") or "") == "prd" else 1,
                0 if str(r.get("route_id") or "") == "research:fixed" else 1,
                str(r.get("route_id") or ""),
            ),
        )
        for route in sorted_routes:
            route_id = str(route.get("route_id") or "").strip()
            if not route_id:
                continue
            if workflow_route_task_eligibility_error(route, bound_task):
                continue
            params: dict[str, Any] = {
                "target_root": str(project_root.resolve()),
                "source_root": str(project_root.resolve()),
                "prd_revision": int(latest["revision"]),
                "source_digest": canonical_digest,
            }
            if source_path:
                params["source_ref"] = source_path
            else:
                # For inline PRDs without workspace path, write a stable reference file under docs/prd/ or pass sidecar ref
                params["source_ref"] = canonical_ref
            is_fast_prd = (
                str(route.get("kind") or "") == "prd"
                and str(routing_rec.get("recommended_prd_readiness") or "") == "approved"
            )
            if is_fast_prd:
                params["prd_readiness"] = "approved"
                params["plan_mode"] = str(routing_rec.get("recommended_plan_mode") or "task_map_only")
                params["skip_scan"] = bool(routing_rec.get("recommended_skip_scan", True))
                params["plan_review"] = {
                    "mode": "none",
                    "reason": "approved PRD preview uses OA task-map compilation with Kernel mechanical gate",
                }
                surface = str(routing_rec.get("detected_change_surface") or "auto")
                if surface and surface != "auto":
                    params["change_surface"] = surface
            objective = _extract_summary(markdown, title)
            missing = workflow_route_missing_parameters(route, objective=objective, parameters=params)
            if missing:
                continue
            is_recommended = len(plan_options) == 0
            label = str(route.get("label") or route_id)
            kind_label = str(route.get("kind") or "workflow")
            if is_fast_prd:
                desc_roles = [
                    r for r in (route.get("roles") or [])
                    if r not in {"product-scan", "tech-scan", "planner", "plan-critic"}
                    and not (routing_rec.get("recommended_skip_flow_discovery") and r == "flow-discovery")
                ]
                desc = (
                    f"Approved-PRD Fast-Path (OA task-map-only · skip_scan · Kernel gate) "
                    f"· roles: orchestrator, {', '.join(desc_roles) or 'dev/verify/judge'}"
                )
            else:
                desc = (
                    f"Adapter {route.get('start_adapter') or 'workflow'} · topology {route.get('topology') or 'standard'} "
                    f"· roles: {', '.join(route.get('roles') or []) or 'default'}"
                )
            plan_options.append({
                "id": f"route-{len(plan_options) + 1}",
                "label": f"{label} ({kind_label})",
                "description": desc,
                "recommended": is_recommended,
                "route_id": route_id,
                "objective": objective,
                "parameters": params,
            })
            matched_routes.append(route_id)
            # `build_task_workflow_plan_request` strictly accepts 2..3 total options;
            # reserve 1 slot for the safe `defer` ("Hold for now") option so 3+ route
            # configs never silently fail validation.
            if len(plan_options) >= 2:
                break

        if plan_options:
            plan_options.append({
                "id": "defer-route",
                "label": "Hold for now",
                "description": "Keep PRD approved and Task created without selecting a Workflow route yet.",
                "recommended": False,
                "mode": "defer",
            })
            raw_workflow_plan = {
                "question": f"Approved PRD '{title}' ({bound_task.id}) — which Workflow route should we preview & run?",
                "reason": f"Matched {len(matched_routes)} eligible workflow route(s) from zf.yaml for approved PRD v{latest['revision']}.",
                "options": plan_options,
            }
            workflow_plan, workflow_plan_warning = build_task_workflow_plan_request(
                raw_workflow_plan,
                task=bound_task,
                task_event_id=task_event_id or str(latest["event_id"]),
                config=config,
                context={
                    "project_id": project_id,
                    "conversation_id": conversation_id,
                    "thread_id": thread_id,
                    "originating_message_event_id": str(latest["event_id"]),
                },
            )
            if workflow_plan is not None:
                workflow_plan = normalize_plan_request_revision(
                    writer.event_log.read_all(),
                    workflow_plan,
                )
                plan_event = ZfEvent(
                    type=PLAN_REQUESTED_EVENT,
                    actor=actor,
                    task_id=bound_task.id,
                    causation_id=task_event_id or str(latest["event_id"]),
                )
                workflow_plan["request_event_id"] = plan_event.id
                plan_event.payload = {
                    "schema_version": PLAN_REQUEST_SCHEMA_VERSION,
                    "source": "main-bot-prd-approve",
                    "project_id": project_id,
                    "conversation_id": conversation_id,
                    "thread_key": thread_id,
                    "plan_request": redact_obj(workflow_plan),
                    "request": redact_obj(workflow_plan),
                }
                writer.append(plan_event)
                workflow_plan_event_id = plan_event.id
                workflow_preview = redact_obj(workflow_plan["options"][0]["submit_payload"])

    approval_ev = writer.emit(
        MAIN_BOT_PRD_APPROVED_EVENT,
        actor=actor,
        task_id=bound_task.id,
        payload=redact_obj({
            "schema_version": MAIN_BOT_PRD_SCHEMA_VERSION,
            "project_id": project_id,
            "conversation_id": conversation_id,
            "thread_id": thread_id,
            "revision": int(latest["revision"]),
            "title": title,
            "source_path": source_path,
            "artifact_ref": canonical_ref,
            "artifact_digest": canonical_digest,
            "task_id": bound_task.id,
            "workflow_plan_event_id": workflow_plan_event_id,
            "matched_routes": matched_routes,
        }),
    )
    return {
        "ok": True,
        "status": "approved",
        "project_id": project_id,
        "thread_id": thread_id,
        "revision": int(latest["revision"]),
        "title": title,
        "artifact_ref": canonical_ref,
        "artifact_digest": canonical_digest,
        "approval_event_id": approval_ev.id,
        "task_id": bound_task.id,
        "workflow_plan_event_id": workflow_plan_event_id,
        "workflow_plan_warning": workflow_plan_warning,
        "workflow_preview": workflow_preview,
        "matched_routes": matched_routes,
        "routing_recommendation": routing_rec,
    }


__all__ = [
    "MAIN_BOT_PRD_APPROVED_EVENT",
    "MAIN_BOT_PRD_PREVIEW_SCHEMA_VERSION",
    "MAIN_BOT_PRD_PUBLISHED_EVENT",
    "MAIN_BOT_PRD_SCHEMA_VERSION",
    "MainBotPrdError",
    "approve_main_bot_prd",
    "list_thread_prds",
    "preview_main_bot_prd",
    "publish_main_bot_prd",
]
