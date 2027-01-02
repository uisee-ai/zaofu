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
import json
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any

from zf.core.config.schema import ZfConfig
from zf.core.events import EventWriter
from zf.core.events.model import ZfEvent
from zf.core.workflow.flow_metadata import flow_metadata_for
from zf.runtime.workflow_paths import PathGuardError, project_path
from zf.core.security.redaction import redact_obj
from zf.core.task.schema import Task, TaskContract
from zf.core.task.store import TaskStore
from zf.runtime.channel_prd_document import prd_markdown_lines, prd_view_index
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
from zf.runtime.prd_review import (
    APPROVED as MAIN_BOT_PRD_APPROVED_EVENT,
    PUBLISHED as MAIN_BOT_PRD_PUBLISHED_EVENT,
    REMATCHED,
    prd_revisions,
)
from zf.runtime.task_map_mechanical_gate import recommend_prd_routing
from zf.runtime.task_workflow_plans import (
    build_task_workflow_plan_request,
    workflow_route_missing_parameters,
    workflow_route_task_eligibility_error,
)
from zf.runtime.workflow_route_catalog import workflow_route_catalog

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
    """Keep whole AC blocks in order. Goals are a fallback for older drafts."""
    items: list[str] = []
    goals: list[str] = []
    section = ""
    block: list[str] = []
    numbered = False
    ac_depth = 0

    def flush() -> None:
        if block:
            (goals if section == "goals" else items).append("\n".join(block).strip())
            block.clear()

    for line, fenced in prd_markdown_lines(markdown):
        if fenced:
            if block:
                block.append(line.rstrip())
            continue
        text = line.strip()
        heading = re.match(r"^(#{1,6})\s+(.+)", text)
        depth = len(heading[1]) if heading else 0
        content = heading[2] if heading else re.sub(
            r"^(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s*)?", "", text)
        is_ac = bool(re.match(r"^(?:\*\*|__|\x60)?AC[-_ ]?\d+(?!\d)", content, re.I))
        if heading and not is_ac:
            if ac_depth and depth > ac_depth:
                block.append(line.rstrip())
                continue
            flush()
            ac_depth = 0
            section = ""
            if re.search(r"验收|acceptance|success criteria|criteria", content, re.I):
                section = "acceptance"
            elif (re.search(r"目标|goals?|success", content, re.I)
                  and not re.search(r"非目标|non[- ]?goals?", content, re.I)):
                section = "goals"
            continue
        if is_ac:
            flush()
            ac_depth = depth
            section = "acceptance"
            numbered = True
            block.append(content)
        elif section and content != text and (not block or (not numbered and line == line.lstrip())):
            flush()
            numbered = False
            block.append(content)
        elif block:
            block.append(line.rstrip())
    flush()
    return items or goals or [
        "Verify implementation and automated checks satisfy the approved PRD requirements."
    ]


_PRD_ROUTING_FIELD = re.compile(
    r"^(?:[-*]\s*)?(?:\*\*|`)?(?:change[_\s-]*surface|变更面|prd_readiness|plan_mode|"
    r"skip_scan|plan_review|source_ref|source_digest|prd_revision)(?:\*\*|`)?\s*[:：]",
    re.IGNORECASE,
)


def _extract_summary(markdown: str, title: str, supplied: str = "") -> str:
    """Use the declared product summary, then the first prose paragraph, never routing metadata."""
    for text in (supplied, markdown):
        prose = re.sub(r"\A---[ \t]*\r?\n.*?^(?:---|\.\.\.)[ \t]*\r?$", "", text.strip(), count=1, flags=re.M | re.S)
        prose = re.sub(r"(?s)```.*?```|<!--.*?-->", "", prose)
        paragraphs: list[str] = []
        for line in prose.splitlines():
            s = line.strip()
            if (not s or s.startswith(("#", ">", "```")) or s == "---" or _PRD_ROUTING_FIELD.match(s)
                    or re.match(r"^\*\*(?:类型|状态|type|status)[:：]?\*\*(?:\s|[:：])", s, re.I)):
                if paragraphs:
                    break
                continue
            paragraphs.append(s)
            if len(" ".join(paragraphs)) >= 220:
                break
        if paragraphs:
            return " ".join(paragraphs)[:280]
    return f"Deliver approved PRD: {title}"


def _detect_workspace_prd_files(project_root: Path | None) -> list[dict[str, Any]]:
    if project_root is None:
        return []
    prd_dir = Path(project_root) / "docs" / "prd"
    if not prd_dir.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for md in sorted(prd_dir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:12]:
        try:
            if not md.resolve().is_relative_to(project_root.resolve()):
                continue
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
    ordered = prd_revisions(events, project_id, thread_id)
    latest = next((row for row in reversed(ordered) if not row["withdrawn"]), None)
    approved = [row["approval"] for row in ordered if row["approval"]]
    linked_task_ids = list(dict.fromkeys(a["task_id"] for a in approved if a["task_id"]))
    latest_rev = latest["revision"] if latest else 0
    approval_state = latest["approval_state"] if latest else "none"

    return {
        "schema_version": "main-bot-prd-list.v1",
        "project_id": project_id,
        "thread_id": thread_id,
        "latest_revision": latest_rev,
        "latest": latest,
        "approval_state": approval_state,
        "approved_revision": approved[-1]["revision"] if approved else 0,
        "approved_digest": latest["artifact_digest"] if approval_state == "approved" else "",
        "revisions": ordered,
        "linked_task_ids": linked_task_ids,
        "detected_prd_files": _detect_workspace_prd_files(project_root),
    }


def validate_publication(
    events: list[ZfEvent], listing: dict[str, Any], conversation_id: str, turn_id: str,
    key: str, fingerprint: str, revises_revision: int, revises_digest: str, source_event_id: str,
) -> dict[str, Any] | None:
    project_id, thread_id = listing["project_id"], listing["thread_id"]
    latest = listing["latest"]
    if any(r["conversation_id"] not in {"", conversation_id} for r in listing["revisions"]):
        raise MainBotPrdError(409, "prd_origin_mismatch", "PRD conversation does not match")
    if turn_id and not any(
        (e.type == "kanban.agent.reply" or (e.type == "kanban.agent.turn.started" and e.id == source_event_id))
        and e.origin in {"", "kernel"}
        and e.payload.get("turn_id") == turn_id and e.payload.get("project_id") == project_id
        and e.payload.get("thread_key") == thread_id and e.payload.get("conversation_id") == conversation_id
        for e in events
    ):
        raise MainBotPrdError(409, "prd_origin_mismatch", "PRD turn does not belong to this conversation")
    for event in reversed(events):
        if event.type != MAIN_BOT_PRD_PUBLISHED_EVENT or event.origin not in {"", "kernel"}:
            continue
        body = event.payload
        if (body.get("publication_key") != key or body.get("project_id") != project_id
                or body.get("thread_id") != thread_id):
            continue
        # Clients predating idempotency keys can only replay the most recent identical publication.
        if not key and (not latest or event.id != latest["event_id"] or body.get("publication_digest") != fingerprint):
            continue
        if body.get("publication_digest") != fingerprint:
            raise MainBotPrdError(409, "prd_intent_conflict", "Publication already bound to a different draft")
        previous = next(r for r in listing["revisions"] if r["event_id"] == event.id)
        return {"ok": True, "project_id": project_id, "thread_id": thread_id, **previous}
    if revises_revision or revises_digest:
        if (not latest or latest["revision"] != revises_revision
                or _clean_digest(revises_digest) != _clean_digest(latest["artifact_digest"])):
            raise MainBotPrdError(409, "prd_revision_stale", "Refresh the PRD before revising")
    return None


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
    idempotency_key: str = "",
    revises_revision: int = 0,
    revises_digest: str = "",
    metadata: dict[str, Any] | None = None,
    source_event_id: str = "",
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
        state_dir, events, project_id=project_id, thread_id=thread_id,
    )

    fingerprint = hashlib.sha256(json.dumps(
        [title, rel_source, raw_md, turn_id, revises_revision, revises_digest, metadata],
        ensure_ascii=False,
    ).encode()).hexdigest()
    key = f"turn:{turn_id}" if turn_id else f"manual:{idempotency_key}" if idempotency_key else ""
    replay = validate_publication(
        events, listing, conversation_id, turn_id, key, fingerprint, revises_revision, revises_digest, source_event_id,
    )
    if replay:
        return replay
    next_rev = max((row["revision"] for row in listing["revisions"]), default=0) + 1
    metadata = metadata or {}

    resolved_title = str(title or "").strip() or _extract_title(raw_md, fallback=f"PRD v{next_rev}")
    slug = _safe_slug(thread_id) + "-" + hashlib.sha256(f"{project_id}:{thread_id}".encode()).hexdigest()[:16]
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
        causation_id=source_event_id or None,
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
            "publication_key": key,
            "publication_digest": fingerprint,
            "revises_revision": revises_revision,
            "summary": _extract_summary(raw_md, resolved_title, str(metadata.get("summary") or "")),
            "acceptance": metadata.get("acceptance") or _extract_acceptance_criteria(raw_md),
            "exclusions": metadata.get("exclusions") or [],
            "changes": str(metadata.get("changes") or "")[:280],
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
        or (entry.get("conversation_id") and doc.get("conversation_id") != entry["conversation_id"])
        or int(doc.get("revision") or 0) != int(entry["revision"])
    ):
        raise MainBotPrdError(409, "prd_identity_mismatch", "PRD sidecar identity mismatch")
    body = doc.get("body") if isinstance(doc.get("body"), dict) else {}
    markdown = body.get("markdown") if isinstance(body.get("markdown"), str) else ""
    if not markdown.strip():
        raise MainBotPrdError(409, "prd_markdown_missing", "PRD markdown body is missing")
    return doc, markdown, int(hydrated.byte_count)


def _prd_routing(markdown: str, config: ZfConfig | None, *, approved: bool, task: Task | None = None) -> dict[str, Any]:
    policy = recommend_prd_routing(markdown, prd_approved=approved)
    metadata = flow_metadata_for(config, "prd")
    if metadata.get("flow_kind") == "prd" and metadata.get("topology") == "light":
        from zf.runtime.light_prd_admission import light_prd_conflict, light_prd_limits

        limits = light_prd_limits(config)
        # A draft can be previewed before its file declaration is validated at approval.
        declarations = _scope_declarations(markdown)
        scope = list(dict.fromkeys(re.findall(r"`([^`]+)`", declarations[0]))) if len(declarations) == 1 else []
        if task:
            conflict = light_prd_conflict(limits, task.contract.acceptance_criteria, task.contract.scope)
        else:
            conflict = light_prd_conflict(limits, _extract_acceptance_criteria(markdown), scope)
        if conflict:
            # Scan and review policy belong to the registered candidate at configuration review.
            for key in ("recommended_plan_role", "recommended_plan_review", "recommended_skip_scan"):
                policy.pop(key, None)
            policy.update(flow_topology="fanout", recommended_plan_mode="full",
                          light_conflict=conflict, reason=conflict["message"])
            return policy
        policy.update(flow_topology="light", recommended_skip_scan=True, recommended_skip_flow_discovery=True,
                      reason="Light PRD dispatches one task directly to implementation, Verify and Judge.")
        for key in ("recommended_plan_mode", "recommended_plan_role", "recommended_plan_review"):
            policy.pop(key, None)
    elif config and policy["recommended_plan_mode"] == "full":
        plan = next((stage for stage in config.workflow.stages if stage.id == "prd-plan"), None)
        if plan and len(plan.roles) == 1:
            policy["recommended_plan_role"] = plan.roles[0]
            if metadata.get("skip_scan") and (metadata.get("plan_review") or {}).get("mode") == "none":
                policy.update(
                    recommended_skip_scan=True, recommended_plan_review="none",
                    reason=f"{plan.roles[0]} reads the PRD and code directly and produces a full plan and task map.",
                )
    return policy


def preview_main_bot_prd(
    state_dir: Path,
    events: list[ZfEvent],
    *,
    project_id: str,
    thread_id: str,
    revision: int,
    digest: str = "",
    config: ZfConfig | None = None,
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
    previous = entry["revises_revision"] or next((
        r["revision"] for r in reversed(listing["revisions"])
        if r["revision"] < revision and not r["withdrawn"] and not r["approval"]
        and entry["source_path"] and entry["source_path"] == r["source_path"]
    ), 0)
    diff_status = "initial"
    if previous:
        diff_status = "unavailable"
        prev_entry = next((r for r in listing["revisions"] if r["revision"] == previous), None)
        if prev_entry is not None:
            try:
                _, prev_md, _ = _hydrate_prd_doc(
                    state_dir, prev_entry, project_id=project_id, thread_id=thread_id, purpose="main-bot-prd-diff",
                )
                diff_lines = list(
                    difflib.unified_diff(
                        prev_md.splitlines(),
                        markdown.splitlines(),
                        fromfile=f"PRD v{previous}",
                        tofile=f"PRD v{revision}",
                        lineterm="",
                    )
                )
                diff_from_previous = "\n".join(diff_lines)
                diff_status = "changed" if diff_lines else "unchanged"
            except MainBotPrdError:
                diff_from_previous = ""

    body = doc.get("body") if isinstance(doc.get("body"), dict) else {}
    approval_state = str(entry.get("approval_state") or "draft")
    routing_now = _prd_routing(markdown, config, approved=approval_state == "approved")
    routing_if_approved = _prd_routing(markdown, config, approved=True)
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
        "diff_status": diff_status,
        "previous_revision": previous,
        "withdrawn": entry["withdrawn"],
        "withdrawable": entry["withdrawable"],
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


def _scope_declarations(markdown: str) -> list[str]:
    return re.findall(
        r"(?mi)^[ \t]*(?:[-*] )?(?:Allowed files[：:]|允许修改的文件仅为)[ \t]*(.*)$", markdown,
    )


def _light_write_scope(markdown: str, root: Path) -> list[str]:
    """Honor an explicit literal file list. The source document is a read input."""
    declarations = _scope_declarations(markdown)
    if not declarations:
        return []  # Inherit the approved target root, as for CLI Light requests.
    if len(declarations) != 1 or not re.fullmatch(
        r"`[^`]+`(?:\s*(?:、|，|,|和|and)\s*`[^`]+`)*[。.]?\s*", declarations[0],
    ):
        raise MainBotPrdError(422, "invalid_prd_scope", "Provide one list of literal project files")
    paths = re.findall(r"`([^`]+)`", declarations[0])
    for name in paths:
        if (not re.fullmatch(r"[\w. /-]+", name) or name.strip() != name
                or any(part in {"", ".", "..", ".git"} for part in name.split("/"))):
            raise MainBotPrdError(422, "invalid_prd_scope", "Expected a relative project file")
        try:
            path = project_path(root, name, field="allowed file")
        except PathGuardError as exc:
            raise MainBotPrdError(422, "invalid_prd_scope", str(exc)) from exc
        if path.is_dir():
            raise MainBotPrdError(422, "invalid_prd_scope", "Expected a file, got a directory")
    return list(dict.fromkeys(paths))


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
    rematch_event_id: str | None = None,
    actor: str = "web",
) -> dict[str, Any]:
    """Approve a digest-bound PRD, bind/create a strict-compliant Task, and publish a workflow route Plan.

    NEVER ignites workers or invokes workflow-submit / _research_start.
    """
    events = writer.event_log.read_all()
    listing = list_thread_prds(state_dir, events, project_id=project_id, thread_id=thread_id)
    latest = listing.get("latest")
    if rematch_event_id is not None:
        latest = next((r for r in listing["revisions"] if r["revision"] == revision
                       and r["approval_state"] == "approved"), None)
    if latest is None:
        raise MainBotPrdError(404, "prd_not_found", "No published PRD found for this thread")
    if latest["conversation_id"] and latest["conversation_id"] != conversation_id:
        raise MainBotPrdError(409, "prd_origin_mismatch", "PRD conversation does not match")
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
    if rematch_event_id is not None:
        if not existing_app or existing_app["workflow_plan_event_id"] != rematch_event_id:
            raise MainBotPrdError(409, "stale_plan", "Review the current approved PRD and its matching plan")
        if rematch_event_id and not existing_app["workflow_deferred"]:
            raise MainBotPrdError(409, "active_plan", "Resume the existing workflow plan")
        task_id = existing_app["task_id"]
    elif existing_app:
        return {
            **existing_app,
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
    objective = _extract_summary(markdown, title, latest["summary"])
    source_path = str(latest.get("source_path") or "")
    canonical_digest = str(latest["artifact_digest"])
    canonical_ref = str(latest["artifact_ref"])

    # Bind or create a strict-compliant Task carrying product_contract_ref
    task_store = TaskStore(state_dir / "kanban.json")
    bound_task: Task | None = task_store.get(task_id.strip()) if task_id.strip() else None
    task_event_id = ""
    if task_id and not existing_app and any(
        e.type == MAIN_BOT_PRD_APPROVED_EVENT and e.payload.get("task_id") == task_id.strip()
        and e.payload.get("artifact_digest") != canonical_digest for e in events
    ):
        raise MainBotPrdError(409, "prd_task_mismatch", "The task already belongs to another PRD revision")
    if rematch_event_id is not None and not bound_task:
        raise MainBotPrdError(409, "missing_task", "The approved PRD task is unavailable")
    if bound_task is None:
        short_id = _clean_digest(canonical_digest)[:8].upper()
        new_tid = f"TASK-PRD-{short_id}"
        existing = task_store.get(new_tid)
        if existing is not None:
            bound_task = existing
        else:
            from zf.runtime.light_flow import light_anchor_verification, light_flow_metadata

            light = (light_flow_metadata(config, flow_kind="prd") or {}).get("flow_kind") == "prd"
            scope = (_light_write_scope(markdown, project_root) if light
                     else [source_path] if source_path else ["docs/prd/"])
            criteria = _extract_acceptance_criteria(markdown)
            bound_task = Task(
                id=new_tid,
                title=title[:120],
                status="todo",
                priority=2,
                contract=TaskContract(
                    behavior=objective,
                    verification=(light_anchor_verification(config) if light else
                                  "Verify implementation, tests, and browser/runtime checks satisfy the approved PRD."),
                    scope=scope,
                    acceptance="; ".join(criteria),
                    acceptance_criteria=criteria,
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
    elif rematch_event_id is None:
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
    route_blockers: list[str] = []
    routing_rec = _prd_routing(markdown, config, approved=True, task=bound_task)
    if auto_match_workflow and routing_rec.get("light_conflict"):
        workflow_plan_warning = routing_rec["reason"]
    elif auto_match_workflow and config is not None:
        catalog = workflow_route_catalog(config)
        routes = list(catalog.get("routes") or [])
        plan_options: list[dict[str, Any]] = []
        delivery_options: list[dict[str, Any]] = []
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
            if reason := workflow_route_task_eligibility_error(route, bound_task):
                route_blockers.append(f"{route_id}: {reason}")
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
                and route.get("flow_topology") != "light"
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
            missing = workflow_route_missing_parameters(route, objective=objective, parameters=params)
            if missing:
                route_blockers.append(f"{route_id}: missing {', '.join(missing)}")
                continue
            label = str(route.get("label") or route_id)
            kind_label = str(route.get("kind") or "workflow")
            if is_fast_prd:
                desc_roles = [
                    r for r in (route.get("roles") or [])
                    if r not in {"orchestrator", "product-scan", "tech-scan", "planner", "plan-critic"}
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
                "recommended": False,
                "guidance": {
                    "source": "Approved PRD route matching",
                    "evidence": [f"PRD v{latest['revision']} · {canonical_ref} · {canonical_digest}",
                                 f"zf.yaml · {route_id} · {catalog['config_digest']}"],
                    "fit": (f"Deliver the approved acceptance criteria for {bound_task.id}." if kind_label == "prd"
                            else f"Use {label} for {objective}."),
                    "benefit": ("Prepare a delivery plan bound to the approved PRD." if kind_label == "prd"
                                else str(route.get("description") or desc)),
                    "cost": desc,
                    "steps": ["Preview this route and check its parameters.", "Review the launch proposal before starting."],
                    "reconsider": "Recheck this route if the approved PRD, task scope or registered configuration changes.",
                },
                "route_id": route_id,
                "objective": objective,
                "parameters": params,
            })
            if kind_label == "prd":
                delivery_options.append(plan_options[-1])
            matched_routes.append(route_id)
            # `build_task_workflow_plan_request` strictly accepts 2..3 total options;
            # reserve 1 slot for the safe `defer` ("Hold for now") option so 3+ route
            # configs never silently fail validation.
            if len(plan_options) >= 2:
                break

        if plan_options:
            if len(delivery_options) == 1:
                delivery_options[0]["recommended"] = True
            plan_options.append({
                "id": "defer-route",
                "label": "Hold for now",
                "description": "Keep PRD approved and Task created without selecting a Workflow route yet.",
                "recommended": False,
                "mode": "defer",
                "guidance": {
                    "fit": "The owner wants to decide later.",
                    "benefit": "Preserve the approved requirements and existing task.",
                    "cost": "Delivery waits for a new route selection.",
                    "steps": ["Record the deferral.", "Reopen the approved PRD to match routes again."],
                    "reconsider": "Return when the owner is ready to choose a workflow.",
                },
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
                    "turn_id": latest["turn_id"],
                },
            )
            if workflow_plan is not None:
                if rematch_event_id:
                    previous_plan = next((e for e in events if e.id == rematch_event_id), None)
                    if previous_plan:
                        workflow_plan["revision"] = int(previous_plan.payload["request"]["revision"]) + 1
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

    if auto_match_workflow and not workflow_plan_event_id:
        workflow_plan_warning = workflow_plan_warning or " · ".join(route_blockers[:4]) or (
            "No eligible workflow with complete inputs. Review configuration and retry matching."
        )
    approval_ev = writer.emit(
        REMATCHED if existing_app else MAIN_BOT_PRD_APPROVED_EVENT,
        actor=actor,
        causation_id=latest["event_id"],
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
            "workflow_plan_warning": workflow_plan_warning,
            "full_prd_recommended": bool(routing_rec.get("light_conflict") and auto_match_workflow),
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
        "approval_event_id": existing_app["approval_event_id"] if existing_app else approval_ev.id,
        "actor": existing_app["actor"] if existing_app else approval_ev.actor,
        "ts": existing_app["ts"] if existing_app else approval_ev.ts,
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
